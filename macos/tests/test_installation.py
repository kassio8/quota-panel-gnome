# SPDX-License-Identifier: GPL-2.0-or-later
import os
import plistlib
import threading
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel import LABEL
from quota_panel.installation import (
    InstallationError,
    InstallationManager,
    LaunchAgent,
    confirm_purge,
)
from quota_panel.launchagent import plist as make_plist
from quota_panel.temporary import TemporarySession


class FakeLaunchctl:
    def __init__(self):
        self.loaded = False
        self.fail_bootout = False
        self.fail_next_bootstrap = False
        self.fail_bootstrap_count = 0
        self.process_lines = ""
        self.commands = []

    def __call__(self, command, **_kwargs):
        self.commands.append(command)
        if command[:2] == ["launchctl", "print"]:
            if self.loaded:
                return SimpleNamespace(returncode=0, stdout="unstable diagnostic output", stderr="")
            return SimpleNamespace(returncode=113, stdout="", stderr="Could not find service")
        if command[0] == "ps":
            return SimpleNamespace(returncode=0, stdout=self.process_lines, stderr="")
        if command[1] == "bootout":
            if self.fail_bootout:
                return SimpleNamespace(returncode=5, stdout="", stderr="mock bootout failure")
            self.loaded = False
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command[1] == "bootstrap":
            if self.fail_next_bootstrap or self.fail_bootstrap_count:
                self.fail_next_bootstrap = False
                if self.fail_bootstrap_count:
                    self.fail_bootstrap_count -= 1
                return SimpleNamespace(returncode=5, stdout="", stderr="mock bootstrap failure")
            self.loaded = True
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if "pip" in command:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def fake_venv(path):
    python = Path(path) / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("mock python")


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / "Mac Home With Spaces"
        self.home.mkdir()
        self.source = Path(__file__).parents[1]
        self.runner = FakeLaunchctl()
        self.manager = InstallationManager(
            home=self.home, source=self.source, runner=self.runner,
            uid=os.getuid(), venv_builder=fake_venv,
        )
        self.platform = mock.patch("quota_panel.installation.sys.platform", "darwin")
        self.platform.start()
        self.addCleanup(self.platform.stop)

    def install(self):
        with mock.patch("quota_panel.installation.shutil.which", return_value=None):
            return self.manager.install()

    def test_first_install_stages_modules_then_registers_single_agent(self):
        release = self.install()
        self.assertTrue(self.runner.loaded)
        self.assertTrue((release / "quota_panel" / "settings_window.py").is_file())
        self.assertTrue((release / "quota_panel" / "temporary_runner.py").is_file())
        self.assertEqual(len(list(self.manager.versions_dir.iterdir())), 1)
        data = plistlib.loads(self.manager.plist_path.read_bytes())
        self.assertEqual(data["Label"], LABEL)
        self.assertIn("Library/Application Support/QuotaPanel/versions/", data["ProgramArguments"][0])
        self.assertIn("With Spaces", data["ProgramArguments"][0])
        self.assertEqual(sum(command[1] == "bootstrap" for command in self.runner.commands if command[0] == "launchctl"), 1)

    def test_reinstall_keeps_previous_release_and_existing_preferences(self):
        config = self.manager.app_dir / "config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"intervalSeconds": 120, "custom": true}')
        first = self.install()
        second = self.install()
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists())
        self.assertEqual(config.read_text(), '{"intervalSeconds": 120, "custom": true}')
        self.assertTrue(self.runner.loaded)

    def test_accepts_legacy_plist_written_by_committed_installer(self):
        # The installer at the branch's starting commit wrote this layout:
        # ~/Library/Application Support/QuotaPanel/venv/bin/python and
        # PYTHONPATH pointing at the QuotaPanel directory.
        legacy = make_plist(
            str(self.manager.app_dir / "venv" / "bin" / "python"),
            self.manager.logs_dir,
            self.manager.app_dir,
        )
        self.manager._validate_owned_plist(legacy)

    def test_venv_preparation_failure_preserves_previous_agent(self):
        old = self.install()
        old_plist = self.manager.plist_path.read_bytes()
        original_builder = self.manager.venv_builder

        def failing_builder(path):
            fake_venv(path)
            raise RuntimeError("mock venv failure")

        self.manager.venv_builder = failing_builder
        with self.assertRaises(InstallationError):
            self.install()
        self.assertTrue(self.runner.loaded)
        self.assertEqual(self.manager.plist_path.read_bytes(), old_plist)
        self.assertTrue(old.exists())
        self.manager.venv_builder = original_builder

    def test_copy_failure_happens_before_stopping_previous_agent(self):
        old = self.install()
        old_plist = self.manager.plist_path.read_bytes()
        with mock.patch.object(self.manager, "_copy_source", side_effect=OSError("mock copy failure")):
            with self.assertRaises(InstallationError):
                self.install()
        self.assertTrue(self.runner.loaded)
        self.assertEqual(self.manager.plist_path.read_bytes(), old_plist)
        self.assertEqual(list(self.manager.versions_dir.iterdir()), [old])

    def test_loaded_agent_without_recoverable_plist_is_not_stopped(self):
        self.runner.loaded = True
        with self.assertRaisesRegex(InstallationError, "sem plist recuperável"):
            self.install()
        self.assertTrue(self.runner.loaded)

    def test_dependency_preparation_failure_preserves_previous_install(self):
        old = self.install()
        old_plist = self.manager.plist_path.read_bytes()

        def failing_runner(command, **kwargs):
            if "pip" in command:
                return SimpleNamespace(returncode=1, stdout="", stderr="mock pip failure")
            return self.runner(command, **kwargs)

        self.manager.runner = failing_runner
        self.manager.agent.runner = failing_runner
        with self.assertRaisesRegex(InstallationError, "mock pip failure"):
            self.install()
        self.assertTrue(self.runner.loaded)
        self.assertEqual(self.manager.plist_path.read_bytes(), old_plist)
        self.assertTrue(old.exists())

    def test_bootstrap_failure_rolls_back_to_previous_agent(self):
        old = self.install()
        old_plist = self.manager.plist_path.read_bytes()
        self.runner.fail_next_bootstrap = True
        with self.assertRaisesRegex(InstallationError, "mock bootstrap failure"):
            self.install()
        self.assertTrue(self.runner.loaded)
        self.assertEqual(self.manager.plist_path.read_bytes(), old_plist)
        self.assertTrue(old.exists())
        self.assertEqual(len(list(self.manager.versions_dir.iterdir())), 1)

    def test_failed_agent_recovery_is_reported_and_keeps_previous_files(self):
        old = self.install()
        old_plist = self.manager.plist_path.read_bytes()
        self.runner.fail_bootstrap_count = 2

        with self.assertRaisesRegex(InstallationError, "recuperação não foi confirmada"):
            self.install()

        self.assertEqual(self.manager.plist_path.read_bytes(), old_plist)
        self.assertTrue(old.exists())
        self.assertFalse(self.runner.loaded)
        self.assertEqual(len(list(self.manager.versions_dir.iterdir())), 1)

    def test_bootout_failure_stops_before_replacing_plist_or_code(self):
        old = self.install()
        old_plist = self.manager.plist_path.read_bytes()
        self.runner.fail_bootout = True
        with self.assertRaisesRegex(InstallationError, "bootout failure"):
            self.install()
        self.assertTrue(self.runner.loaded)
        self.assertEqual(self.manager.plist_path.read_bytes(), old_plist)
        self.assertEqual(list(self.manager.versions_dir.iterdir()), [old])

    def test_launch_agent_absence_and_real_bootout_failure_are_distinct(self):
        absent = LaunchAgent(os.getuid(), runner=self.runner)
        self.assertFalse(absent.bootout_if_loaded())
        self.runner.loaded = True
        self.runner.fail_bootout = True
        with self.assertRaisesRegex(InstallationError, "bootout failure"):
            absent.bootout_if_loaded()

    def test_launchctl_print_uses_service_exit_status_not_diagnostic_format(self):
        runner = lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="unexpected output", stderr="")
        self.assertTrue(LaunchAgent(os.getuid(), runner=runner).loaded())

    def test_unknown_launchctl_error_is_not_treated_as_agent_absence(self):
        runner = lambda *_args, **_kwargs: SimpleNamespace(returncode=125, stdout="", stderr="domain unavailable")
        with self.assertRaisesRegex(InstallationError, "domain unavailable"):
            LaunchAgent(os.getuid(), runner=runner).loaded()

    def test_uninstall_preserves_preferences_logs_codex_and_temporary_session(self):
        release = self.install()
        config = self.manager.app_dir / "config.json"
        config.write_text("keep settings")
        log = self.manager.logs_dir / "stdout.log"
        log.write_text("keep logs")
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        codex_file = codex_home / "auth.json"
        codex_file.write_text("keep codex data")
        temp_session = TemporarySession(parent=self.temp.name)
        self.addCleanup(lambda: temp_session.cleanup() if temp_session.root.exists() else None)

        preserved = self.manager.uninstall()
        self.assertFalse(self.runner.loaded)
        self.assertFalse(self.manager.plist_path.exists())
        self.assertFalse(release.exists())
        self.assertTrue(config.exists())
        self.assertTrue(log.exists())
        self.assertEqual(codex_file.read_text(), "keep codex data")
        self.assertTrue(temp_session.root.exists())
        self.assertIn(str(self.manager.app_dir), preserved)
        repeated = self.manager.uninstall()
        self.assertIn(str(self.manager.app_dir), repeated)
        self.assertIn(str(config), repeated)

    def test_purge_cancel_is_side_effect_free_and_confirmation_is_exact(self):
        self.install()
        plist_before = self.manager.plist_path.read_bytes()
        self.assertFalse(confirm_purge(input_fn=lambda _prompt: "n", output_fn=lambda _message: None))
        with self.assertRaises(InstallationError):
            self.manager.uninstall(purge=True, confirmed=False)
        self.assertTrue(self.runner.loaded)
        self.assertEqual(self.manager.plist_path.read_bytes(), plist_before)

    def test_confirmed_purge_removes_only_known_config_and_logs(self):
        release = self.install()
        config = self.manager.app_dir / "config.json"
        config.write_text("quota settings")
        unknown_config = self.manager.app_dir / "user-notes.txt"
        unknown_config.write_text("preserve")
        known_log = self.manager.logs_dir / "stderr.log"
        known_log.write_text("log")
        unknown_log = self.manager.logs_dir / "other.log"
        unknown_log.write_text("preserve")
        codex_file = self.home / ".codex" / "history.jsonl"
        codex_file.parent.mkdir()
        codex_file.write_text("preserve")

        preserved = self.manager.uninstall(purge=True, confirmed=True)
        self.assertFalse(self.runner.loaded)
        self.assertFalse(config.exists())
        self.assertFalse(known_log.exists())
        self.assertTrue(unknown_config.exists())
        self.assertTrue(unknown_log.exists())
        self.assertTrue(codex_file.exists())
        self.assertFalse(release.exists())
        self.assertIn(str(unknown_config), preserved)
        self.assertIn(str(self.manager.logs_dir), preserved)

    def test_uninstall_refuses_foreign_or_symlink_plist(self):
        self.manager.plist_dir.mkdir(parents=True)
        target = self.home / "foreign.plist"
        target.write_bytes(plistlib.dumps({"Label": LABEL}))
        self.manager.plist_path.symlink_to(target)
        with self.assertRaisesRegex(InstallationError, "inseguro"):
            self.manager.uninstall()
        self.assertTrue(target.exists())
        self.assertFalse(self.manager.app_dir.exists())

    def test_uninstall_refuses_same_label_plist_with_foreign_program(self):
        self.manager.plist_dir.mkdir(parents=True)
        self.manager.logs_dir.mkdir(parents=True)
        foreign = {
            "Label": LABEL,
            "ProgramArguments": ["/usr/bin/true", "-m", "quota_panel"],
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "LimitLoadToSessionType": "Aqua",
            "EnvironmentVariables": {"PYTHONPATH": str(self.manager.app_dir)},
            "StandardOutPath": str(self.manager.logs_dir / "stdout.log"),
            "StandardErrorPath": str(self.manager.logs_dir / "stderr.log"),
        }
        self.manager.plist_path.write_bytes(plistlib.dumps(foreign))

        with self.assertRaisesRegex(InstallationError, "executável externo"):
            self.manager.uninstall()

        self.assertTrue(self.manager.plist_path.exists())
        self.assertFalse(any(command[1] == "bootout" for command in self.runner.commands
                             if command[0] == "launchctl"))

    def test_uninstall_preserves_installed_files_when_matching_process_remains(self):
        release = self.install()
        self.runner.process_lines = f"501 {release / 'venv' / 'bin' / 'python'} -m quota_panel\n"
        with mock.patch.object(
            self.manager, "_wait_for_installed_app_exit",
            side_effect=lambda: InstallationManager._wait_for_installed_app_exit(self.manager, timeout=0),
        ):
            with self.assertRaisesRegex(InstallationError, "ainda está ativo"):
                self.manager.uninstall()
        self.assertTrue(release.exists())
        self.assertTrue(self.manager.plist_path.exists())
        self.assertFalse(self.runner.loaded)

    def test_symlinked_install_parent_is_rejected_without_writing_outside_home(self):
        external = Path(self.temp.name) / "external-library"
        external.mkdir()
        (self.home / "Library").symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(InstallationError, "simbólico"):
            self.install()
        self.assertEqual(list(external.iterdir()), [])

    def test_installations_are_serialized_by_user_lock(self):
        lock_fd = self.manager._lock()
        entered = threading.Event()
        finished = threading.Event()
        errors = []

        def install_in_thread():
            entered.set()
            try:
                self.install()
            except Exception as error:
                errors.append(error)
            finally:
                finished.set()

        worker = threading.Thread(target=install_in_thread)
        worker.start()
        self.assertTrue(entered.wait(timeout=2))
        self.assertFalse(finished.is_set())
        fcntl = __import__("fcntl")
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

    def test_unknown_files_in_owned_release_are_preserved(self):
        release = self.install()
        unknown = release / "user-data.txt"
        unknown.write_text("preserve")
        preserved = self.manager.uninstall()
        self.assertTrue(unknown.exists())
        self.assertIn(str(release), preserved)
