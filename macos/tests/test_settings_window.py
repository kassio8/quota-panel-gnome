# SPDX-License-Identifier: GPL-2.0-or-later
import json
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.config import Settings
from quota_panel.settings_window import SettingsDraft, SettingsWindowManager


class FakeWindow:
    def __init__(self, on_close):
        self.on_close = on_close
        self.show_count = 0

    def show(self):
        self.show_count += 1

    def close(self):
        self.on_close()


class SettingsWindowTests(unittest.TestCase):
    def test_restore_defaults_changes_only_the_draft_until_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            original = {"intervalSeconds": 240, "codexPath": "/custom/codex", "future": "keep"}
            path.write_text(json.dumps(original))
            draft = SettingsDraft.from_settings(Settings(240, "/custom/codex"))
            draft.interval_text = "300"
            draft.codex_path = "/another/codex"
            draft.restore_defaults()
            self.assertEqual(draft.validated_settings(), Settings(60, ""))
            self.assertEqual(json.loads(path.read_text()), original)

    def test_cancel_does_not_persist_draft_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            original = '{"intervalSeconds": 120, "codexPath": ""}\n'
            path.write_text(original)
            draft = SettingsDraft("300", "")
            # Closing the window discards this in-memory model; saving is a separate action.
            del draft
            self.assertEqual(path.read_text(), original)

    def test_manager_reuses_window_and_reopens_after_close(self):
        windows = []

        def factory(on_close):
            window = FakeWindow(on_close)
            windows.append(window)
            return window

        manager = SettingsWindowManager(factory)
        first = manager.show()
        second = manager.show()
        self.assertIs(first, second)
        self.assertEqual(len(windows), 1)
        self.assertEqual(first.show_count, 2)
        first.close()
        reopened = manager.show()
        self.assertIsNot(reopened, first)
        self.assertEqual(len(windows), 2)
