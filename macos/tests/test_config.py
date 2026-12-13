# SPDX-License-Identifier: GPL-2.0-or-later
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).parents[1]))

from quota_panel.config import (
    ConfigError,
    Settings,
    SettingsStore,
    load,
    parse_settings,
    read_config_data,
    read_config_snapshot,
    save_settings,
    settings_for_edit,
    validate_settings,
)


class ConfigTests(unittest.TestCase):
    def test_existing_settings_and_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            self.assertEqual(settings_for_edit(path), Settings())
            path.write_text(json.dumps({"intervalSeconds": 120, "codexPath": "/usr/bin/codex"}))
            self.assertEqual(settings_for_edit(path), Settings(120, "/usr/bin/codex"))

    def test_parse_bounds_and_boolean(self):
        self.assertEqual(parse_settings(None), Settings())
        self.assertEqual(parse_settings({"intervalSeconds": 1}).interval_seconds, 30)
        self.assertEqual(parse_settings({"intervalSeconds": 9999}).interval_seconds, 900)
        self.assertEqual(parse_settings({"intervalSeconds": True}).interval_seconds, 60)

    def test_invalid_json_is_not_treated_as_editable_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text("{")
            self.assertEqual(load(path), Settings())
            with self.assertRaises(ConfigError):
                settings_for_edit(path)
            with self.assertRaises(ConfigError):
                save_settings(Settings(90, ""), path)
            self.assertEqual(path.read_text(), "{")

    def test_validates_interval_and_codex_path(self):
        self.assertEqual(validate_settings(30, ""), Settings(30, ""))
        self.assertEqual(validate_settings(900, ""), Settings(900, ""))
        for interval in (29, 901, True, 60.5):
            with self.subTest(interval=interval), self.assertRaises(ConfigError):
                validate_settings(interval, "")
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "codex"
            executable.write_text("fixture")
            executable.chmod(0o755)
            self.assertEqual(validate_settings(60, str(executable)).codex_path, str(executable))
            with self.assertRaises(ConfigError):
                validate_settings(60, "relative/codex")
            non_executable = Path(directory) / "not-executable"
            non_executable.write_text("fixture")
            non_executable.chmod(0o644)
            with self.assertRaises(ConfigError):
                validate_settings(60, str(non_executable))

    def test_saves_and_preserves_unknown_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"futureOption": {"enabled": True}, "intervalSeconds": 60}))
            saved = save_settings(Settings(300, ""), path)
            data = read_config_data(path)
            self.assertEqual(saved, Settings(300, ""))
            self.assertEqual(data["futureOption"], {"enabled": True})
            self.assertEqual(data["intervalSeconds"], 300)
            self.assertEqual(data["codexPath"], "")

    def test_store_reloads_after_atomic_save_and_external_edit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            store = SettingsStore(path)
            self.assertEqual(store.get(), Settings())
            save_settings(Settings(120, ""), path)
            store.invalidate()
            self.assertEqual(store.get(), Settings(120, ""))
            path.write_text(json.dumps({"intervalSeconds": 180, "codexPath": ""}))
            self.assertEqual(store.get(), Settings(180, ""))

    def test_failed_replace_keeps_original_and_cleans_temporary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            original = '{"intervalSeconds": 60, "codexPath": ""}\n'
            path.write_text(original)
            with mock.patch("quota_panel.config.os.replace", side_effect=OSError("simulated failure")):
                with self.assertRaises(ConfigError):
                    save_settings(Settings(120, ""), path)
            self.assertEqual(path.read_text(), original)
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])
            self.assertEqual(list(Path(directory).glob(".*.tmp")), [])

    def test_rejects_oversized_and_symlinked_config_without_touching_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "config.json"
            path.write_text(" " * (1024 * 1024 + 1))
            with self.assertRaisesRegex(ConfigError, "1 MiB"):
                read_config_data(path)
            external = root / "external.json"
            external.write_text('{"intervalSeconds": 60}')
            path.unlink()
            path.symlink_to(external)
            with self.assertRaises(ConfigError):
                save_settings(Settings(120, ""), path)
            self.assertEqual(external.read_text(), '{"intervalSeconds": 60}')

    def test_external_edit_conflict_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"intervalSeconds": 60, "codexPath": ""}')
            revision = read_config_snapshot(path).revision
            path.write_text('{"intervalSeconds": 180, "codexPath": "", "external": true}')
            before = path.read_text()
            with self.assertRaisesRegex(ConfigError, "mudou desde a abertura"):
                save_settings(Settings(120, ""), path, expected_revision=revision)
            self.assertEqual(path.read_text(), before)

    def test_settings_are_written_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"intervalSeconds": 60}')
            path.chmod(0o644)
            save_settings(Settings(120, ""), path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
