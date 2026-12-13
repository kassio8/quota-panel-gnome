#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build an experimental, native-architecture Quota Panel .app on macOS."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


BUILD_DIR = Path(__file__).resolve().parent
MACOS_DIR = BUILD_DIR.parent
REPOSITORY = MACOS_DIR.parent
SPEC = BUILD_DIR / "QuotaPanel.spec"
OUTPUT_BASE = MACOS_DIR / "dist"


def fail(message: str) -> int:
    print(f"Erro: {message}", file=sys.stderr)
    return 1


def verify_adhoc_signature(app: Path) -> None:
    result = subprocess.run(
        ["/usr/bin/codesign", "--display", "--verbose=4", str(app)],
        check=True, capture_output=True, text=True,
    )
    details = (result.stdout + result.stderr).splitlines()
    if "Signature=adhoc" not in details:
        raise RuntimeError("o bundle não está assinado somente com assinatura ad-hoc.")


def parse_args():
    parser = argparse.ArgumentParser(description="Gera o bundle experimental do Quota Panel.")
    parser.add_argument("--arch", choices=("arm64", "x86_64"), required=True)
    parser.add_argument(
        "--output-dir", type=Path,
        help="diretório final inexistente (padrão: macos/dist/<arquitetura>)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if sys.platform != "darwin":
        return fail("o bundle macOS precisa ser compilado em um runner/macOS nativo; Linux não é compatível.")
    if sys.version_info[:2] != (3, 12):
        return fail("use CPython 3.12 para este build experimental.")
    machine = platform.machine().lower()
    aliases = {"aarch64": "arm64", "amd64": "x86_64"}
    machine = aliases.get(machine, machine)
    if machine != args.arch:
        return fail(f"o Python está executando como {machine}; o build solicitado é {args.arch}. Use um runner nativo.")
    if not SPEC.is_file():
        return fail(f"arquivo de especificação ausente: {SPEC}")

    output_root = args.output_dir or OUTPUT_BASE / args.arch
    output_root = Path(os.path.abspath(output_root.expanduser()))
    if output_root.exists() or output_root.is_symlink():
        return fail(f"o destino já existe; nenhum arquivo foi alterado: {output_root}")
    try:
        output_root.relative_to(REPOSITORY)
    except ValueError:
        return fail("o diretório final deve ficar dentro do checkout do projeto.")
    for parent in (output_root, *output_root.parents):
        if parent.is_symlink():
            return fail(f"caminho de saída contém link simbólico: {parent}")

    workspace = None
    try:
        output_root.parent.mkdir(parents=True, exist_ok=True)
        workspace = Path(tempfile.mkdtemp(prefix="quota-panel-pyinstaller-"))
        dist = workspace / "dist"
        work = workspace / "work"
        env = os.environ.copy()
        env["QUOTA_PANEL_TARGET_ARCH"] = args.arch
        command = [
            sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
            "--distpath", str(dist), "--workpath", str(work), str(SPEC),
        ]
        print("Gerando aplicativo para macOS (sem assinatura Developer ID)…")
        subprocess.run(command, cwd=REPOSITORY, env=env, check=True)
        app = dist / "Quota Panel.app"
        executable = app / "Contents" / "MacOS" / "Quota Panel"
        if not app.is_dir() or app.is_symlink() or not executable.is_file():
            return fail("o PyInstaller terminou sem gerar a estrutura esperada do bundle.")
        subprocess.run(
            [sys.executable, str(BUILD_DIR / "validate_bundle.py"), "--bundle", str(app), "--arch", args.arch],
            cwd=REPOSITORY, check=True,
        )
        subprocess.run([str(executable), "--smoke-test"], cwd=workspace, check=True)
        output_root.mkdir(mode=0o700)
        final_app = output_root / app.name
        subprocess.run(["/usr/bin/ditto", str(app), str(final_app)], check=True)
        subprocess.run(
            [sys.executable, str(BUILD_DIR / "validate_bundle.py"), "--bundle", str(final_app), "--arch", args.arch],
            cwd=REPOSITORY, check=True,
        )
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(final_app)], check=True)
        verify_adhoc_signature(final_app)
        archive = output_root / f"Quota-Panel-macOS-{args.arch}.zip"
        subprocess.run(
            ["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(final_app), str(archive)],
            check=True,
        )
        print(f"Aplicativo: {final_app}")
        print(f"Arquivo ZIP: {archive}")
        print("Este artefato é experimental; teste em macOS antes de distribuir.")
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        return fail(f"o build não foi concluído: {error}")
    finally:
        if workspace is not None:
            shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
