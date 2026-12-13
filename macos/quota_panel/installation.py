# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional per-user macOS installation and removal helpers."""

from __future__ import annotations

import fcntl
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import venv
from pathlib import Path
from pathlib import PurePosixPath

from . import LABEL
from .instance_lock import InstanceLock, InstanceLockError
from .launchagent import plist as make_plist

MANAGED_MODULES = (
    "__init__.py", "__main__.py", "app.py", "config.py", "execution.py",
    "instance_lock.py", "launchagent.py", "locator.py", "presentation.py", "quota_core.py",
    "settings_window.py", "simulation.py", "temporary.py", "temporary_runner.py",
)
PURGE_CONFIG = ("config.json", "codex-path.txt")
PURGE_LOGS = ("stdout.log", "stderr.log")


class InstallationError(RuntimeError):
    pass


def _require_directory(path: Path, *, create=False, uid=None) -> None:
    uid = os.getuid() if uid is None else uid
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = path.lstat()
    except OSError as error:
        raise InstallationError(f"Diretório inacessível: {path}: {error}") from error
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise InstallationError(f"Caminho inseguro ou pertencente a outro usuário: {path}")


def _require_regular_file(path: Path, *, uid=None) -> bool:
    uid = os.getuid() if uid is None else uid
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as error:
        raise InstallationError(f"Arquivo inacessível: {path}: {error}") from error
    if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
        raise InstallationError(f"Arquivo inseguro ou pertencente a outro usuário: {path}")
    return True


def _ensure_user_path(path: Path, home: Path, *, create=False, uid=None) -> None:
    uid = os.getuid() if uid is None else uid
    try:
        relative = path.relative_to(home)
    except ValueError as error:
        raise InstallationError(f"Caminho fora da pasta do usuário: {path}") from error
    _require_directory(home, uid=uid)
    current = home
    for component in relative.parts:
        current = current / component
        try:
            info = current.lstat()
        except FileNotFoundError:
            if not create:
                raise InstallationError(f"Diretório ausente: {current}")
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            info = current.lstat()
        except OSError as error:
            raise InstallationError(f"Diretório inacessível: {current}: {error}") from error
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
            raise InstallationError(f"Caminho simbólico, inseguro ou de outro usuário: {current}")


class LaunchAgent:
    """Conservative launchctl wrapper; unknown command results are failures."""

    def __init__(self, uid, runner=subprocess.run):
        self.uid = str(uid)
        self.label = LABEL
        self.runner = runner
        if not re.fullmatch(r"[0-9]+", self.uid):
            raise InstallationError("Identificador de usuário inválido para o domínio launchd.")
        if not re.fullmatch(r"io\.github\.kassio8\.quota-panel", self.label):
            raise InstallationError("Identificador do LaunchAgent não permitido.")

    @property
    def domain(self):
        return f"gui/{self.uid}"

    def loaded(self):
        # `launchctl print` is documented as diagnostic output, not a stable
        # machine-readable interface. Query the exact service and use only its
        # documented success/error status. 113 is launchd's ENOSERVICE result;
        # every other nonzero result (including an unavailable GUI domain) is
        # an error, never evidence that the agent is absent.
        result = self.runner(["launchctl", "print", f"{self.domain}/{self.label}"],
                             capture_output=True, text=True)
        if result.returncode == 0:
            return True
        if result.returncode == 113:
            return False
        detail = result.stderr.strip() or result.stdout.strip() or f"código {result.returncode}"
        raise InstallationError(f"Não foi possível confirmar o estado do LaunchAgent: {detail}")

    def bootout_if_loaded(self):
        if not self.loaded():
            return False
        result = self.runner(["launchctl", "bootout", f"{self.domain}/{self.label}"],
                             capture_output=True, text=True)
        if result.returncode != 0:
            raise InstallationError(f"Falha ao descarregar o LaunchAgent: {result.stderr.strip()}")
        if self.loaded():
            raise InstallationError("O LaunchAgent continua registrado após bootout; arquivos foram preservados.")
        return True

    def bootstrap(self, plist_path):
        if self.loaded():
            raise InstallationError("O LaunchAgent já está carregado; operação interrompida para evitar duplicação.")
        result = self.runner(["launchctl", "bootstrap", self.domain, str(plist_path)],
                             capture_output=True, text=True)
        if result.returncode != 0:
            raise InstallationError(f"Falha ao registrar o LaunchAgent: {result.stderr.strip()}")
        if not self.loaded():
            raise InstallationError("launchctl não confirmou o registro do LaunchAgent.")


class InstallationManager:
    def __init__(self, home=None, source=None, runner=subprocess.run, uid=None, venv_builder=None):
        self.home = Path(home if home is not None else Path.home())
        self.source = Path(source) if source is not None else Path(__file__).resolve().parents[1]
        self.runner = runner
        self.uid = os.getuid() if uid is None else uid
        self.app_dir = self.home / "Library" / "Application Support" / "QuotaPanel"
        self.versions_dir = self.app_dir / "versions"
        self.plist_dir = self.home / "Library" / "LaunchAgents"
        self.plist_path = self.plist_dir / f"{LABEL}.plist"
        self.codex_path_file = self.app_dir / "codex-path.txt"
        self.logs_dir = self.home / "Library" / "Logs" / "QuotaPanel"
        self.venv_builder = venv_builder or self._create_venv
        self.agent = LaunchAgent(self.uid, runner=runner)

    def _create_venv(self, path):
        venv.EnvBuilder(with_pip=True).create(path)

    def _lock(self):
        _ensure_user_path(self.app_dir, self.home, create=True, uid=self.uid)
        lock_path = self.app_dir / ".installation.lock"
        if _require_regular_file(lock_path, uid=self.uid):
            flags = os.O_RDWR
        else:
            flags = os.O_RDWR | os.O_CREAT | os.O_EXCL
        descriptor = None
        try:
            descriptor = os.open(lock_path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        except OSError as error:
            if descriptor is not None:
                os.close(descriptor)
            raise InstallationError(f"Não foi possível obter o bloqueio de instalação: {error}") from error
        return descriptor

    def _atomic_bytes(self, path, content):
        _ensure_user_path(path.parent, self.home, create=True, uid=self.uid)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _copy_source(self, target):
        source = self.source / "quota_panel"
        if source.is_symlink() or not source.is_dir():
            raise InstallationError(f"Código-fonte macOS ausente ou inseguro: {source}")
        shutil.copytree(source, target / "quota_panel", symlinks=False)
        missing = [name for name in MANAGED_MODULES if not (target / "quota_panel" / name).is_file()]
        if missing:
            raise InstallationError(f"Módulos necessários ausentes: {', '.join(missing)}")

    def _validate_owned_plist(self, data):
        if not isinstance(data, dict) or data.get("Label") != LABEL:
            raise InstallationError("O plist existente não pertence ao Quota Panel.")
        expected_keys = {
            "Label", "ProgramArguments", "RunAtLoad", "KeepAlive",
            "LimitLoadToSessionType", "EnvironmentVariables",
            "StandardOutPath", "StandardErrorPath",
        }
        if set(data) != expected_keys:
            raise InstallationError("O plist contém campos não reconhecidos; operação interrompida.")
        arguments = data.get("ProgramArguments")
        if (not isinstance(arguments, list) or len(arguments) != 3
                or not isinstance(arguments[0], str)
                or arguments[1:] != ["-m", "quota_panel"]):
            raise InstallationError("O plist não aponta para a entrada esperada do Quota Panel.")
        executable = Path(arguments[0])
        if not executable.is_absolute() or ".." in executable.parts:
            raise InstallationError("O executável declarado no plist está fora dos caminhos permitidos.")
        valid_python = self.app_dir / "venv" / "bin" / "python"
        release = None
        if executable != valid_python:
            try:
                relative = executable.relative_to(self.versions_dir)
            except ValueError as error:
                raise InstallationError("O plist aponta para um executável externo ao Quota Panel.") from error
            if (len(relative.parts) != 4 or not re.fullmatch(r"[0-9a-f]{32}", relative.parts[0])
                    or relative.parts[1:] != ("venv", "bin", "python")):
                raise InstallationError("O caminho de versão declarado no plist é inválido.")
            release = self.versions_dir / relative.parts[0]
        expected_python_path = str(release if release is not None else self.app_dir)
        environment = data.get("EnvironmentVariables")
        if (not isinstance(environment, dict) or set(environment) != {"PYTHONPATH"}
                or environment.get("PYTHONPATH") != expected_python_path):
            raise InstallationError("O plist declara um ambiente de módulos inesperado.")
        if (data.get("RunAtLoad") is not True
                or data.get("KeepAlive") != {"SuccessfulExit": False}
                or data.get("LimitLoadToSessionType") != "Aqua"):
            raise InstallationError("O plist contém regras de ciclo de vida inesperadas.")
        if (data.get("StandardOutPath") != str(self.logs_dir / "stdout.log")
                or data.get("StandardErrorPath") != str(self.logs_dir / "stderr.log")):
            raise InstallationError("Os caminhos de log declarados no plist são inesperados.")

    def _prepare(self, release):
        release.mkdir(mode=0o700)
        marker_data = {"label": LABEL, "release": release.name, "files": []}
        (release / ".quota-panel-install").write_text(json.dumps(marker_data), encoding="utf-8")
        self.venv_builder(release / "venv")
        python = release / "venv" / "bin" / "python"
        if not python.is_file():
            raise InstallationError("O ambiente virtual não contém o Python esperado.")
        result = self.runner([str(python), "-m", "pip", "install", "rumps==0.4.0"],
                             capture_output=True, text=True)
        if result.returncode != 0:
            raise InstallationError(f"Falha ao preparar rumps no ambiente próprio: {result.stderr.strip()}")
        self._copy_source(release)
        env = dict(os.environ, PYTHONPATH=str(release))
        result = self.runner([str(python), "-c",
                              "import quota_panel.config, quota_panel.app"],
                             capture_output=True, text=True, env=env)
        if result.returncode != 0:
            raise InstallationError(f"Falha ao validar a aplicação preparada: {result.stderr.strip()}")
        result = self.runner([str(python), "-c", "import rumps, AppKit, quota_panel.app"],
                             capture_output=True, text=True, env=env)
        if result.returncode != 0:
            raise InstallationError(f"Dependências da aplicação indisponíveis: {result.stderr.strip()}")
        marker_data["files"] = sorted(
            item.relative_to(release).as_posix()
            for item in release.rglob("*")
            if item.name != ".quota-panel-install"
        )
        self._atomic_bytes(release / ".quota-panel-install", json.dumps(marker_data).encode("utf-8"))
        return python, env

    def _installed_app_processes(self):
        result = self.runner(["ps", "-axo", "pid=,command="], capture_output=True, text=True)
        if result.returncode != 0:
            detail = result.stderr.strip() or f"código {result.returncode}"
            raise InstallationError(f"Não foi possível verificar processos instalados: {detail}")
        candidates = [self.app_dir / "venv" / "bin" / "python"]
        try:
            for release in self.versions_dir.iterdir():
                if release.is_dir() and not release.is_symlink():
                    candidates.append(release / "venv" / "bin" / "python")
        except FileNotFoundError:
            pass
        return [line for line in result.stdout.splitlines()
                if "-m quota_panel" in line and any(str(path) in line for path in candidates)]

    def _wait_for_installed_app_exit(self, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            running = self._installed_app_processes()
            if not running:
                return
            if time.monotonic() >= deadline:
                raise InstallationError(
                    "O processo instalado do Quota Panel ainda está ativo; arquivos foram preservados."
                )
            time.sleep(0.1)

    def install(self):
        if sys.platform != "darwin":
            raise InstallationError("A instalação convencional só pode ser executada no macOS.")
        if sys.version_info < (3, 9):
            raise InstallationError("Python 3.9 ou superior é necessário.")
        if not self.source.is_dir() or self.source.is_symlink():
            raise InstallationError("Diretório-fonte inválido.")
        descriptor = self._lock()
        release = self.versions_dir / uuid.uuid4().hex
        old_plist = None
        old_loaded = False
        transition_started = False
        plist_swapped = False
        old_codex_path = None
        codex_path_updated = False
        instance_guard = None
        safe_to_restore_agent = True
        old_agent_stopped = False
        try:
            _ensure_user_path(self.versions_dir, self.home, create=True, uid=self.uid)
            _ensure_user_path(self.plist_dir, self.home, create=True, uid=self.uid)
            _ensure_user_path(self.logs_dir, self.home, create=True, uid=self.uid)
            if _require_regular_file(self.plist_path, uid=self.uid):
                try:
                    old_data = plistlib.loads(self.plist_path.read_bytes())
                except (OSError, ValueError) as error:
                    raise InstallationError(f"Plist existente inválido; nenhuma alteração feita: {error}") from error
                self._validate_owned_plist(old_data)
                old_plist = self.plist_path.read_bytes()
            if _require_regular_file(self.codex_path_file, uid=self.uid):
                old_codex_path = self.codex_path_file.read_bytes()
            old_loaded = self.agent.loaded()
            safe_to_restore_agent = not old_loaded
            if old_loaded and old_plist is None:
                raise InstallationError(
                    "Há um LaunchAgent do Quota Panel carregado sem plist recuperável; instalação interrompida."
                )
            python, _env = self._prepare(release)
            plist_bytes = plistlib.dumps(make_plist(str(python), self.logs_dir, release))
            transition_started = True
            if old_loaded:
                self.agent.bootout_if_loaded()
                old_agent_stopped = True
            try:
                instance_guard = InstanceLock(self.home)
                if not instance_guard.acquire(timeout=5):
                    safe_to_restore_agent = False
                    raise InstallationError("A instância anterior ainda está encerrando; tente novamente.")
                self._wait_for_installed_app_exit()
                safe_to_restore_agent = True
            except (InstanceLockError, InstallationError):
                safe_to_restore_agent = False
                raise
            detected_codex = shutil.which("codex")
            if detected_codex:
                self._atomic_bytes(self.codex_path_file, (detected_codex + "\n").encode("utf-8"))
                codex_path_updated = True
            plist_swapped = True
            self._atomic_bytes(self.plist_path, plist_bytes)
            self.agent.bootstrap(self.plist_path)
            return release
        except Exception as error:
            recovery_error = None
            if transition_started:
                try:
                    currently_loaded = self.agent.loaded()
                    if currently_loaded and plist_swapped:
                        self.agent.bootout_if_loaded()
                    if plist_swapped:
                        if old_plist is None:
                            self.plist_path.unlink(missing_ok=True)
                        else:
                            self._atomic_bytes(self.plist_path, old_plist)
                    if codex_path_updated:
                        if old_codex_path is None:
                            self.codex_path_file.unlink(missing_ok=True)
                        else:
                            self._atomic_bytes(self.codex_path_file, old_codex_path)
                    if old_loaded and safe_to_restore_agent and (old_agent_stopped or not currently_loaded):
                        self.agent.bootstrap(self.plist_path)
                except Exception as recovery:
                    recovery_error = recovery
            if release.exists() and not release.is_symlink():
                try:
                    shutil.rmtree(release)
                except OSError as cleanup:
                    recovery_error = recovery_error or cleanup
            detail = f"Instalação não concluída: {error}"
            if recovery_error:
                detail += f". A recuperação não foi confirmada: {recovery_error}"
            raise InstallationError(detail) from error
        finally:
            if instance_guard is not None:
                instance_guard.release()
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _owned_release(self, release):
        if release.is_symlink() or not release.is_dir():
            return False
        marker = release / ".quota-panel-install"
        if marker.is_symlink() or not marker.is_file():
            return False
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return (data.get("label") == LABEL and data.get("release") == release.name
                and isinstance(data.get("files"), list))

    def _remove_owned_release(self, release):
        if not self._owned_release(release):
            return [str(release)]
        _require_directory(release, uid=self.uid)
        unknown = []
        data = json.loads((release / ".quota-panel-install").read_text(encoding="utf-8"))
        entries = []
        for relative in data["files"]:
            relative_path = PurePosixPath(relative)
            if relative_path.is_absolute() or ".." in relative_path.parts:
                unknown.append(str(release / relative))
                continue
            entries.append(release.joinpath(*relative_path.parts))
        for item in sorted(entries, key=lambda entry: len(entry.parts), reverse=True):
            try:
                info = item.lstat()
            except FileNotFoundError:
                continue
            if info.st_uid != self.uid:
                unknown.append(str(item))
            elif stat.S_ISDIR(info.st_mode):
                try:
                    item.rmdir()
                except OSError:
                    unknown.append(str(item))
            elif stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                item.unlink()
            else:
                unknown.append(str(item))
        marker = release / ".quota-panel-install"
        if _require_regular_file(marker, uid=self.uid):
            marker.unlink()
        try:
            release.rmdir()
        except OSError:
            unknown.append(str(release))
        return unknown

    def _preflight_uninstall(self, purge):
        if self.app_dir.exists() or self.app_dir.is_symlink():
            _require_directory(self.app_dir, uid=self.uid)
            for name in ("venv", "quota_panel"):
                path = self.app_dir / name
                if path.exists() or path.is_symlink():
                    _require_directory(path, uid=self.uid)
            for name in ("codex-path.txt",) + (PURGE_CONFIG if purge else ()):
                _require_regular_file(self.app_dir / name, uid=self.uid)
            versions = self.app_dir / "versions"
            if versions.exists() or versions.is_symlink():
                _require_directory(versions, uid=self.uid)
        if purge and (self.logs_dir.exists() or self.logs_dir.is_symlink()):
            _require_directory(self.logs_dir, uid=self.uid)
            for name in PURGE_LOGS:
                _require_regular_file(self.logs_dir / name, uid=self.uid)

    def uninstall(self, *, purge=False, confirmed=False):
        if sys.platform != "darwin":
            raise InstallationError("A desinstalação convencional só pode ser executada no macOS.")
        if sys.version_info < (3, 9):
            raise InstallationError("Python 3.9 ou superior é necessário.")
        if purge and not confirmed:
            raise InstallationError("A remoção completa exige confirmação explícita.")
        if not self.app_dir.exists() and not self.plist_path.exists():
            return []
        if self.plist_dir.exists() or self.plist_dir.is_symlink():
            _require_directory(self.plist_dir, uid=self.uid)
        if _require_regular_file(self.plist_path, uid=self.uid):
            try:
                initial_plist = plistlib.loads(self.plist_path.read_bytes())
            except (OSError, ValueError) as error:
                raise InstallationError(f"Plist inválido; arquivos preservados: {error}") from error
            self._validate_owned_plist(initial_plist)
        self._preflight_uninstall(purge)
        descriptor = self._lock()
        instance_guard = None
        preserved = []
        try:
            if self.plist_dir.exists() or self.plist_dir.is_symlink():
                _require_directory(self.plist_dir, create=False, uid=self.uid)
            if _require_regular_file(self.plist_path, uid=self.uid):
                try:
                    data = plistlib.loads(self.plist_path.read_bytes())
                except (OSError, ValueError) as error:
                    raise InstallationError(f"Plist inválido; arquivos preservados: {error}") from error
                self._validate_owned_plist(data)
            self.agent.bootout_if_loaded()
            instance_guard = InstanceLock(self.home)
            if not instance_guard.acquire(timeout=5):
                raise InstallationError("A instância instalada ainda está encerrando; nenhum arquivo foi removido.")
            self._wait_for_installed_app_exit()
            if _require_regular_file(self.plist_path, uid=self.uid):
                self.plist_path.unlink()

            if self.versions_dir.exists():
                _require_directory(self.versions_dir, uid=self.uid)
                for release in self.versions_dir.iterdir():
                    preserved.extend(self._remove_owned_release(release))
                try:
                    self.versions_dir.rmdir()
                except OSError:
                    preserved.append(str(self.versions_dir))

            # Clean the known legacy layout only when each path is a real, user-owned directory.
            for name in ("venv", "quota_panel"):
                path = self.app_dir / name
                if path.exists() or path.is_symlink():
                    try:
                        _require_directory(path, uid=self.uid)
                    except InstallationError:
                        preserved.append(str(path))
                    else:
                        if name == "venv" or self._legacy_package_is_known(path):
                            shutil.rmtree(path)
                        else:
                            preserved.append(str(path))
            codex_path = self.app_dir / "codex-path.txt"
            if _require_regular_file(codex_path, uid=self.uid):
                codex_path.unlink()

            if purge:
                for name in PURGE_CONFIG:
                    path = self.app_dir / name
                    if _require_regular_file(path, uid=self.uid):
                        path.unlink()
                if self.logs_dir.exists():
                    _require_directory(self.logs_dir, uid=self.uid)
                    for name in PURGE_LOGS:
                        path = self.logs_dir / name
                        if _require_regular_file(path, uid=self.uid):
                            path.unlink()
                    for item in self.logs_dir.iterdir():
                        preserved.append(str(item))
                    try:
                        self.logs_dir.rmdir()
                    except OSError:
                        preserved.append(str(self.logs_dir))
            if self.app_dir.exists():
                for item in self.app_dir.iterdir():
                    preserved.append(str(item))
            try:
                self.app_dir.rmdir()
            except OSError:
                preserved.append(str(self.app_dir))
            return sorted(set(preserved))
        finally:
            if instance_guard is not None:
                instance_guard.release()
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    @staticmethod
    def _legacy_package_is_known(path):
        if path.is_symlink() or not path.is_dir():
            return False
        allowed = set(MANAGED_MODULES) | {"__pycache__"}
        for root, dirs, files in os.walk(path, followlinks=False):
            for directory in dirs:
                child = Path(root) / directory
                if child.is_symlink() or directory not in allowed:
                    return False
            for filename in files:
                if filename not in allowed and not filename.endswith(".pyc"):
                    return False
        return True


def confirm_purge(input_fn=input, output_fn=print):
    output_fn("A remoção completa apagará config.json, codex-path.txt e os logs stdout.log/stderr.log do Quota Panel.")
    output_fn("Preferências e logs serão removidos; arquivos do Codex não serão tocados.")
    return input_fn("Digite REMOVER para confirmar: ").strip() == "REMOVER"


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Gerenciamento da instalação macOS do Quota Panel")
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("--source")
    parser.add_argument("--purge", action="store_true")
    args = parser.parse_args(argv)
    manager = InstallationManager(source=args.source)
    try:
        if args.action == "install":
            release = manager.install()
            print(f"Quota Panel instalado em {release}.")
        else:
            if args.purge and not confirm_purge():
                print("Desinstalação cancelada; nenhuma alteração foi feita.")
                return 0
            preserved = manager.uninstall(purge=args.purge, confirmed=args.purge)
            print("Quota Panel desinstalado. Configurações e logs foram preservados." if not args.purge
                  else "Quota Panel removido completamente.")
            if preserved:
                print("Itens preservados por não serem reconhecidos com segurança:")
                for item in preserved:
                    print(f"- {item}")
        return 0
    except InstallationError as error:
        print(f"Quota Panel: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"Quota Panel: operação interrompida por erro de arquivo ou sistema: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
