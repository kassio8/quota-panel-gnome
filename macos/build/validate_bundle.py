#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Structural and Mach-O checks for a native experimental app bundle."""

from __future__ import annotations

import argparse
import os
import plistlib
import subprocess
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from quota_panel import __version__


def fail(message: str) -> int:
    print(f"Validação do bundle falhou: {message}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--arch", choices=("arm64", "x86_64"), required=True)
    args = parser.parse_args()
    bundle = args.bundle.absolute()
    if sys.platform != "darwin":
        return fail("as verificações Mach-O exigem macOS.")
    try:
        bundle.lstat()
    except OSError as error:
        return fail(f"bundle indisponível: {error}")
    if not bundle.is_dir() or bundle.is_symlink():
        return fail("o caminho do aplicativo precisa ser um diretório próprio, não um link simbólico.")

    plist_path = bundle / "Contents" / "Info.plist"
    executable = bundle / "Contents" / "MacOS" / "Quota Panel"
    try:
        with plist_path.open("rb") as handle:
            plist = plistlib.load(handle)
    except (OSError, ValueError, plistlib.InvalidFileException) as error:
        return fail(f"Info.plist inválido: {error}")
    expected_metadata = {
        "CFBundleIdentifier": "io.github.kassio8.quota-panel",
        "CFBundleName": "Quota Panel",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSUIElement": True,
    }
    for key, value in expected_metadata.items():
        if plist.get(key) != value:
            return fail(f"Info.plist contém {key} inesperado.")
    if not executable.is_file() or executable.is_symlink() or not os.access(executable, os.X_OK):
        return fail("executável principal ausente ou sem permissão de execução.")

    resources = bundle / "Contents" / "Resources"
    for required_notice in ("LICENSE", "THIRD-PARTY-NOTICES.txt"):
        notice = resources / required_notice
        if not notice.is_file() or notice.is_symlink():
            return fail(f"aviso de licença ausente ou inseguro: {required_notice}")

    forbidden = {
        ".git", ".codex", ".env", ".env.local", "auth.json",
        "codex-path.txt", "config.json", "token.json",
    }
    for path in bundle.rglob("*"):
        if path.name in forbidden:
            return fail(f"arquivo pessoal ou de configuração detectado no bundle: {path.name}")

    macho_count = 0
    system_prefixes = ("/System/Library/", "/usr/lib/")
    bundled_prefixes = ("@rpath/", "@loader_path/", "@executable_path/")
    for path in bundle.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        description = subprocess.run(
            ["/usr/bin/file", "-b", str(path)], check=True,
            capture_output=True, text=True,
        ).stdout
        if "Mach-O" not in description:
            continue
        macho_count += 1
        arches = subprocess.run(
            ["/usr/bin/lipo", "-archs", str(path)], check=True,
            capture_output=True, text=True,
        ).stdout.split()
        if set(arches) != {args.arch}:
            return fail(f"arquitetura inesperada em {path.relative_to(bundle)}: {' '.join(arches)}")
        links = subprocess.run(
            ["/usr/bin/otool", "-L", str(path)], check=True,
            capture_output=True, text=True,
        ).stdout.splitlines()[1:]
        for line in links:
            dependency = line.strip().split(" ", 1)[0]
            if dependency.startswith(system_prefixes + bundled_prefixes):
                continue
            return fail(f"dependência externa não prevista em {path.relative_to(bundle)}: {dependency}")
    if not macho_count:
        return fail("nenhum executável Mach-O foi encontrado.")

    print(f"Bundle validado: {bundle.name} · {args.arch} · versão {__version__}")
    print(f"Binários Mach-O verificados: {macho_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
