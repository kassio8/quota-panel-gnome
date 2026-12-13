# SPDX-License-Identifier: GPL-2.0-or-later
"""Configurações em ~/Library/Application Support/QuotaPanel/config.json.

No GNOME elas ficam no GSettings. No macOS é um JSON simples que a pessoa edita
pelo item "Configurações…" do menu; mudanças valem na próxima consulta, sem
reiniciar. Um arquivo ausente ou inválido nunca derruba o app: cai nos padrões.
"""

from __future__ import annotations

import json
import hashlib
import math
import os
import stat
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from . import APP_NAME

MIN_INTERVAL_SECONDS = 30
MAX_INTERVAL_SECONDS = 900
DEFAULT_INTERVAL_SECONDS = 60
MAX_CONFIG_BYTES = 1024 * 1024

DEFAULT_FILE_TEXT = """{
  "_ajuda": "intervalSeconds: de 30 a 900 (padrão 60). codexPath: caminho absoluto do Codex CLI, sem argumentos; deixe vazio para detectar sozinho. Salve o arquivo e a mudança vale na próxima consulta.",
  "intervalSeconds": 60,
  "codexPath": ""
}
"""

PathLike = Union[str, "os.PathLike[str]"]


def config_dir(home: Optional[PathLike] = None) -> Path:
    base = Path(home) if home is not None else Path.home()
    return base / "Library" / "Application Support" / APP_NAME


def config_path(home: Optional[PathLike] = None) -> Path:
    return config_dir(home) / "config.json"


def saved_codex_path_file(home: Optional[PathLike] = None) -> Path:
    """Caminho gravado pelo instalador; só é usado como último recurso."""
    return config_dir(home) / "codex-path.txt"


@dataclass(frozen=True)
class Settings:
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    codex_path: str = ""


class ConfigError(ValueError):
    """A configuration cannot safely be read or written."""


@dataclass(frozen=True)
class ConfigSnapshot:
    data: dict
    revision: object


def _reject_json_constant(_value):
    raise ValueError("Non-standard JSON constant")


def read_config_snapshot(path: Optional[PathLike] = None) -> ConfigSnapshot:
    target = Path(path) if path is not None else config_path()
    try:
        parent = target.parent.lstat()
    except FileNotFoundError:
        parent = None
    except OSError as error:
        raise ConfigError("Não foi possível verificar a pasta da configuração.") from error
    if parent is not None and (
        not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
    ):
        raise ConfigError("A pasta da configuração é simbólica ou pertence a outro usuário.")
    try:
        descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return ConfigSnapshot({}, None)
    except OSError as error:
        raise ConfigError("Não foi possível abrir a configuração com segurança.") from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid():
            raise ConfigError("A configuração não é um arquivo regular pertencente ao usuário.")
        if before.st_size > MAX_CONFIG_BYTES:
            raise ConfigError("O arquivo de configuração excede o limite de 1 MiB.")
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            raw = handle.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            raise ConfigError("O arquivo de configuração excede o limite de 1 MiB.")
        after = os.fstat(descriptor)
        before_signature = (before.st_dev, before.st_ino, before.st_size,
                            before.st_mtime_ns, before.st_ctime_ns)
        after_signature = (after.st_dev, after.st_ino, after.st_size,
                           after.st_mtime_ns, after.st_ctime_ns)
        if before_signature != after_signature or len(raw) != after.st_size:
            raise ConfigError("A configuração mudou durante a leitura; tente novamente.")
    finally:
        os.close(descriptor)
    try:
        data = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ConfigError("A configuração está inválida ou corrompida.") from error
    if not isinstance(data, dict):
        raise ConfigError("O arquivo de configuração precisa conter um objeto JSON.")
    revision = (*after_signature, hashlib.sha256(raw).hexdigest())
    return ConfigSnapshot(data, revision)


def read_config_data(path: Optional[PathLike] = None) -> dict:
    """Read the raw object so edits can retain fields unknown to this version."""
    return read_config_snapshot(path).data


def settings_for_edit(path: Optional[PathLike] = None) -> Settings:
    """Load settings strictly for the editor, surfacing corrupt files to the UI."""
    return parse_settings(read_config_data(path))


def validate_settings(interval_seconds: object, codex_path: object) -> Settings:
    if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
        raise ConfigError("Informe o intervalo como um número inteiro de segundos.")
    if not MIN_INTERVAL_SECONDS <= interval_seconds <= MAX_INTERVAL_SECONDS:
        raise ConfigError(
            f"O intervalo deve ficar entre {MIN_INTERVAL_SECONDS} e {MAX_INTERVAL_SECONDS} segundos."
        )
    if not isinstance(codex_path, str):
        raise ConfigError("O caminho do Codex CLI é inválido.")
    codex_path = codex_path.strip()
    if codex_path and (
        not os.path.isabs(codex_path)
        or not os.path.isfile(codex_path)
        or not os.access(codex_path, os.X_OK)
    ):
        raise ConfigError(
            "O caminho do Codex CLI precisa ser absoluto e apontar para um arquivo executável. "
            "Deixe o campo vazio para usar a detecção automática."
        )
    return Settings(interval_seconds=interval_seconds, codex_path=codex_path)


_SAVE_LOCK = threading.Lock()
_UNSET = object()


def save_settings(settings: Settings, path: Optional[PathLike] = None,
                  *, expected_revision=_UNSET) -> Settings:
    """Atomically save known values while retaining other valid JSON fields."""
    validated = validate_settings(settings.interval_seconds, settings.codex_path)
    target = Path(path) if path is not None else config_path()
    with _SAVE_LOCK:
        snapshot = read_config_snapshot(target)
        if expected_revision is not _UNSET and snapshot.revision != expected_revision:
            raise ConfigError("O arquivo mudou desde a abertura das configurações. Feche e reabra a janela antes de salvar.")
        data = dict(snapshot.data)
        data["intervalSeconds"] = validated.interval_seconds
        data["codexPath"] = validated.codex_path
        temporary_path = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            parent_info = target.parent.lstat()
            if not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.getuid():
                raise ConfigError("A pasta da configuração é simbólica ou pertence a outro usuário.")
            descriptor, temporary_path = tempfile.mkstemp(
                prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), stat.S_IRUSR | stat.S_IWUSR)
                json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if read_config_snapshot(target).revision != snapshot.revision:
                raise ConfigError("O arquivo mudou durante o salvamento. Nenhuma alteração foi aplicada.")
            os.replace(temporary_path, target)
            temporary_path = None
        except ConfigError:
            raise
        except (OSError, TypeError, ValueError) as error:
            raise ConfigError("Não foi possível salvar a configuração com segurança.") from error
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass
    return validated


def parse_settings(data: object) -> Settings:
    if not isinstance(data, dict):
        return Settings()
    interval = data.get("intervalSeconds")
    if isinstance(interval, int) and not isinstance(interval, bool):
        interval = min(MAX_INTERVAL_SECONDS, max(MIN_INTERVAL_SECONDS, interval))
    elif isinstance(interval, float) and math.isfinite(interval):
        interval = int(min(MAX_INTERVAL_SECONDS, max(MIN_INTERVAL_SECONDS, round(interval))))
    else:
        interval = DEFAULT_INTERVAL_SECONDS
    interval = int(interval)
    codex_path = data.get("codexPath")
    codex_path = codex_path.strip() if isinstance(codex_path, str) else ""
    return Settings(interval_seconds=interval, codex_path=codex_path)


def load(path: Optional[PathLike] = None) -> Settings:
    try:
        snapshot = read_config_snapshot(path)
        return parse_settings(snapshot.data) if snapshot.revision is not None else Settings()
    except ConfigError:
        print("Quota Panel: configuração inválida ou inacessível; usando valores padrão.", file=sys.stderr)
        return Settings()


def ensure_config(path: Optional[PathLike] = None) -> Path:
    """Cria o arquivo com os padrões se ainda não existir. Nunca sobrescreve."""
    target = Path(path) if path is not None else config_path()
    if read_config_snapshot(target).revision is not None:
        return target
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent = target.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid():
        raise ConfigError("A pasta da configuração é simbólica ou pertence a outro usuário.")
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), stat.S_IRUSR | stat.S_IWUSR)
            handle.write(DEFAULT_FILE_TEXT.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            pass
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return target


class SettingsStore:
    """Relê as preferências quando a identidade ou metadados do arquivo mudam."""

    def __init__(self, path: Optional[PathLike] = None) -> None:
        self._path = Path(path) if path is not None else config_path()
        self._lock = threading.Lock()
        self._stamp: object = _UNSET
        self._settings = Settings()

    def get(self) -> Settings:
        with self._lock:
            try:
                info = self._path.lstat()
                stamp: object = (info.st_dev, info.st_ino, info.st_mtime_ns,
                                 info.st_ctime_ns, info.st_size, info.st_mode)
            except OSError:
                stamp = None
            if stamp != self._stamp:
                self._settings = load(self._path) if stamp is not None else Settings()
                self._stamp = stamp
            return self._settings

    @property
    def path(self) -> Path:
        return self._path

    def invalidate(self) -> None:
        with self._lock:
            self._stamp = _UNSET
