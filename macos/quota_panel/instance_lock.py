# SPDX-License-Identifier: GPL-2.0-or-later
"""Process-owned singleton lock for the normal installed app."""

from __future__ import annotations

import fcntl
import os
import stat
import time
from pathlib import Path

from .config import config_dir


class InstanceLockError(RuntimeError):
    pass


class InstanceLock:
    """An advisory lock whose lifetime is the open file descriptor, not a PID."""

    def __init__(self, home=None):
        self.home = Path(home) if home is not None else Path.home()
        self.path = config_dir(self.home) / ".instance.lock"
        self._fd = None

    def _prepare_parent(self):
        relative = self.path.parent.relative_to(self.home)
        if self.home.is_symlink() or not self.home.is_dir():
            raise InstanceLockError("A pasta pessoal não é um diretório seguro.")
        current = self.home
        for name in relative.parts:
            current = current / name
            try:
                info = current.lstat()
            except FileNotFoundError:
                try:
                    current.mkdir(mode=0o700)
                except FileExistsError:
                    pass
                info = current.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                raise InstanceLockError("A pasta do Quota Panel é simbólica ou pertence a outro usuário.")

    def acquire(self, *, timeout=0):
        if self._fd is not None:
            return True
        self._prepare_parent()
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self.path, flags, 0o600)
        except OSError as error:
            raise InstanceLockError(f"Não foi possível abrir o bloqueio de instância: {error}") from error
        try:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1):
                raise InstanceLockError("O arquivo de bloqueio de instância é inválido.")
            os.fchmod(descriptor, 0o600)
            deadline = time.monotonic() + max(0, timeout)
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._fd = descriptor
                    return True
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return False
                    time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        finally:
            if self._fd is None:
                os.close(descriptor)

    def release(self):
        descriptor, self._fd = self._fd, None
        if descriptor is not None:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    @property
    def acquired(self):
        return self._fd is not None
