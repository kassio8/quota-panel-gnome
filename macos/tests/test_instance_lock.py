# SPDX-License-Identifier: GPL-2.0-or-later
import os
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.instance_lock import InstanceLock, InstanceLockError
from quota_panel.temporary import TemporarySession


class InstanceLockTests(unittest.TestCase):
    def test_flock_prevents_duplicate_normal_instances_and_releases_on_close(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home with spaces"
            home.mkdir()
            first = InstanceLock(home)
            second = InstanceLock(home)
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            lock_path = first.path
            first.release()
            self.assertTrue(second.acquire())
            second.release()
            self.assertTrue(lock_path.exists())  # no stale-PID cleanup or unlink race

    def test_temporary_sessions_do_not_share_or_use_the_normal_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            home.mkdir()
            normal = InstanceLock(home)
            self.assertTrue(normal.acquire())
            first = TemporarySession(parent=directory)
            second = TemporarySession(parent=directory)
            self.assertNotEqual(first.root, second.root)
            self.assertTrue(first.root.exists())
            self.assertTrue(second.root.exists())
            first.cleanup()
            second.cleanup()
            normal.release()

    def test_symlinked_lock_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            lock = InstanceLock(home)
            lock.path.parent.mkdir(parents=True)
            external = Path(directory) / "external"
            external.write_text("preserve")
            lock.path.symlink_to(external)
            with self.assertRaises(InstanceLockError):
                lock.acquire()
            self.assertEqual(external.read_text(), "preserve")

    def test_hardlinked_lock_file_does_not_change_external_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            lock = InstanceLock(home)
            lock.path.parent.mkdir(parents=True)
            external = Path(directory) / "external"
            external.write_text("preserve")
            external.chmod(0o644)
            os.link(external, lock.path)
            with self.assertRaises(InstanceLockError):
                lock.acquire()
            self.assertEqual(external.stat().st_mode & 0o777, 0o644)


    def test_installation_timeout_is_failure_not_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            installer = InstanceLock(home, installation=True)
            startup = InstanceLock(home)
            self.assertTrue(installer.acquire())
            try:
                with self.assertRaisesRegex(InstanceLockError, "Instalação ou remoção em andamento"):
                    startup.acquire_for_startup(installation_timeout=0)
                self.assertFalse(startup.acquired)
            finally:
                installer.release()
            self.assertTrue(startup.acquire_for_startup(installation_timeout=0))
            try:
                duplicate = InstanceLock(home)
                self.assertFalse(duplicate.acquire_for_startup(installation_timeout=0, timeout=0))
            finally:
                startup.release()


if __name__ == "__main__":
    unittest.main()
