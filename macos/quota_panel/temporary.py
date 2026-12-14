# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-run temporary storage and cleanup for isolated UI tests."""

from __future__ import annotations

import os
import secrets
import shutil
import stat
import tempfile
from pathlib import Path


class TemporaryCleanupRefused(RuntimeError):
    """Ownership could not be confirmed; do not automatically retry removal."""


class TemporarySession:
    MARKER = ".quota-panel-temporary-session"

    def __init__(self, parent=None):
        self._root = Path(tempfile.mkdtemp(prefix="quota-panel-test-", dir=parent))
        self._token = secrets.token_hex(24)
        self._cleaned = False
        marker = self._root / self.MARKER
        descriptor = None
        try:
            descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.write(descriptor, self._token.encode("ascii"))
            os.fsync(descriptor)
        except BaseException:
            if descriptor is not None:
                os.close(descriptor)
            shutil.rmtree(self._root, ignore_errors=True)
            raise
        else:
            os.close(descriptor)
        self.config_path = self._root / "support" / "config.json"

    @property
    def root(self) -> Path:
        return self._root

    def cleanup(self):
        if self._cleaned:
            return
        try:
            root_info = self._root.lstat()
        except FileNotFoundError:
            self._cleaned = True
            return
        if not stat.S_ISDIR(root_info.st_mode):
            raise TemporaryCleanupRefused("O diretório temporário foi substituído; a limpeza foi interrompida por segurança.")
        if root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) & 0o077:
            raise TemporaryCleanupRefused("O diretório temporário não tem propriedade ou permissões privadas esperadas.")

        marker = self._root / self.MARKER
        descriptor = None
        try:
            descriptor = os.open(marker, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
            marker_info = os.fstat(descriptor)
            if not stat.S_ISREG(marker_info.st_mode) or marker_info.st_uid != os.getuid():
                raise TemporaryCleanupRefused("O marcador do diretório temporário não é um arquivo próprio.")
            if stat.S_IMODE(marker_info.st_mode) & 0o077:
                raise TemporaryCleanupRefused("As permissões do marcador temporário não são privadas.")
            token = os.read(descriptor, 128).decode("ascii")
        except (FileNotFoundError, OSError, UnicodeError) as error:
            raise TemporaryCleanupRefused("Não foi possível confirmar a propriedade do diretório temporário.") from error
        finally:
            if descriptor is not None:
                os.close(descriptor)
        try:
            root_after = self._root.lstat()
        except OSError as error:
            raise TemporaryCleanupRefused("O diretório temporário mudou durante a verificação.") from error
        if (root_after.st_dev, root_after.st_ino) != (root_info.st_dev, root_info.st_ino):
            raise TemporaryCleanupRefused("O diretório temporário foi substituído durante a verificação.")
        if token != self._token:
            raise TemporaryCleanupRefused("A identificação do diretório temporário não confere; a limpeza foi interrompida.")

        shutil.rmtree(self._root)
        self._cleaned = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        self.cleanup()
