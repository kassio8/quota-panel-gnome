#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Case-sensitive event gate for the experimental macOS packaging jobs."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


MARKER = "[macos-package]"
TARGET_REF = "refs/heads/macos"


def should_package(event_name: str, ref: str, payload: object) -> bool:
    if ref != TARGET_REF:
        return False
    if event_name == "workflow_dispatch":
        return True
    if event_name != "push" or not isinstance(payload, dict):
        return False
    head_commit = payload.get("head_commit")
    if not isinstance(head_commit, dict):
        return False
    message = head_commit.get("message")
    return isinstance(message, str) and MARKER in message


def main() -> int:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not event_path or not output_path:
        print("Evento e saída do GitHub Actions não foram informados.", file=sys.stderr)
        return 1
    try:
        payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        print(f"Não foi possível ler o evento do Actions: {error}", file=sys.stderr)
        return 1
    allowed = should_package(
        os.environ.get("GITHUB_EVENT_NAME", ""),
        os.environ.get("GITHUB_REF", ""),
        payload,
    )
    try:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write(f"package={'true' if allowed else 'false'}\n")
    except OSError as error:
        print(f"Não foi possível registrar a decisão do workflow: {error}", file=sys.stderr)
        return 1
    print("Empacotamento autorizado." if allowed else "Empacotamento ignorado para este evento.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
