# SPDX-License-Identifier: GPL-2.0-or-later
import os
import sys
import tempfile
import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.locator import child_environment, find_codex
from unittest import mock


class LocatorTests(unittest.TestCase):
    def test_path_and_explicit_config(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / "codex"; binary.write_text("#!/bin/sh\n"); binary.chmod(0o755)
            self.assertEqual(find_codex(environ={"PATH": d}), str(binary))
            self.assertEqual(find_codex(str(binary), environ={"PATH": ""}), str(binary))
            self.assertIsNone(find_codex(str(binary) + "-missing", environ={"PATH": d}))

    def test_child_environment_adds_binary_directory(self):
        env = child_environment("/opt/homebrew/bin/codex", environ={"PATH": "/usr/bin", "TOKEN": "x"})
        self.assertEqual(env["TOKEN"], "x")
        self.assertEqual(env["PATH"].split(os.pathsep)[:2], ["/opt/homebrew/bin", "/usr/bin"])

    def test_packaged_child_environment_removes_only_bundle_dyld_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "Quota Panel.app" / "Contents" / "Frameworks"
            bundle.mkdir(parents=True)
            external = Path(directory) / "codex-libs"
            external.mkdir()
            env = {
                "PATH": "/usr/bin", "TOKEN": "fixture-only",
                "DYLD_LIBRARY_PATH": os.pathsep.join((str(bundle), str(external))),
                "DYLD_FRAMEWORK_PATH": str(bundle),
                "DYLD_FALLBACK_LIBRARY_PATH": str(external),
            }
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(bundle), create=True):
                child = child_environment("/opt/homebrew/bin/codex", environ=env)
            self.assertEqual(child["DYLD_LIBRARY_PATH"], str(external))
            self.assertNotIn("DYLD_FRAMEWORK_PATH", child)
            self.assertEqual(child["DYLD_FALLBACK_LIBRARY_PATH"], str(external))
            self.assertEqual(child["TOKEN"], "fixture-only")

    def test_source_execution_preserves_dyld_environment(self):
        env = {"PATH": "/usr/bin", "DYLD_LIBRARY_PATH": "/custom/codex-libs"}
        with mock.patch.object(sys, "frozen", False, create=True):
            child = child_environment("/usr/local/bin/codex", environ=env)
        self.assertEqual(child["DYLD_LIBRARY_PATH"], "/custom/codex-libs")
