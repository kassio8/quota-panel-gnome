#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
set -eu

if [ "$(uname)" != Darwin ]; then
    echo "Este instalador só pode ser executado no macOS." >&2
    exit 1
fi

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || {
    echo "Não foi possível localizar os arquivos do Quota Panel." >&2
    exit 1
}
if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 não foi encontrado. Nenhuma alteração foi feita." >&2
    exit 1
fi

PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m quota_panel.installation install --source "$ROOT"
