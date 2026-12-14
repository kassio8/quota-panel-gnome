# SPDX-License-Identifier: GPL-2.0-or-later
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.__main__ import smoke_test_bundle
from quota_panel import config as config_module


ROOT = Path(__file__).parents[1]
BUILD_SCRIPT = ROOT / "build" / "build_app.py"
GATE_SCRIPT = ROOT / "build" / "package_gate.py"


def load_builder():
    spec = importlib.util.spec_from_file_location("quota_panel_build_app", BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BundleBuildTests(unittest.TestCase):
    def test_package_gate_requires_manual_mac_branch_or_exact_head_commit_marker(self):
        spec = importlib.util.spec_from_file_location("quota_panel_package_gate", GATE_SCRIPT)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        push = lambda message: {"head_commit": {"message": message}}
        self.assertTrue(gate.should_package("workflow_dispatch", "refs/heads/macos", {}))
        self.assertFalse(gate.should_package("workflow_dispatch", "refs/heads/main", {}))
        self.assertTrue(gate.should_package("push", "refs/heads/macos", push("Build [macos-package]")))
        self.assertTrue(gate.should_package("push", "refs/heads/macos", push("Title\n\nbody [macos-package]")))
        self.assertFalse(gate.should_package("push", "refs/heads/macos", push("ordinary commit")))
        self.assertFalse(gate.should_package("push", "refs/heads/macos", push("[MACOS-PACKAGE]")))
        self.assertFalse(gate.should_package("push", "refs/heads/main", push("[macos-package]")))
        self.assertFalse(gate.should_package("pull_request", "refs/heads/macos", push("[macos-package]")))
        self.assertFalse(gate.should_package("push", "refs/heads/macos", {"commits": [push("[macos-package]")["head_commit"]]}))

    def test_bundle_smoke_mode_rejects_source_execution(self):
        with mock.patch.object(sys, "frozen", False, create=True):
            self.assertEqual(smoke_test_bundle(), 2)

    def test_bundle_smoke_imports_without_constructing_ui_or_writing_config(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp) / "Quota Panel.app"
            resources = bundle / "Contents" / "Frameworks"
            executable = bundle / "Contents" / "MacOS" / "Quota Panel"
            resources.mkdir(parents=True)
            executable.parent.mkdir()
            executable.touch()
            imports = []
            fake_import = lambda name: imports.append(name)
            permanent_config = Path(temp) / "persistent" / "config.json"
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(resources), create=True), \
                 mock.patch.object(sys, "executable", str(executable)), \
                 mock.patch.object(config_module, "config_path", return_value=permanent_config), \
                 mock.patch("quota_panel.__main__.importlib.import_module", side_effect=fake_import):
                self.assertEqual(smoke_test_bundle(), 0)
            self.assertFalse(permanent_config.parent.exists())
            self.assertEqual(
                imports,
                ["rumps", "AppKit", "Foundation", "quota_panel.app",
                 "quota_panel.settings_window", "quota_panel.temporary"],
            )

    def test_smoke_mode_rejects_resource_path_outside_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / "Quota Panel.app"
            (bundle / "Contents" / "MacOS").mkdir(parents=True)
            executable = bundle / "Contents" / "MacOS" / "Quota Panel"
            outside = root / "other"
            outside.mkdir()
            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(outside), create=True), \
                 mock.patch.object(sys, "executable", str(executable)):
                self.assertEqual(smoke_test_bundle(), 2)

    def test_build_script_refuses_linux_without_creating_output(self):
        builder = load_builder()
        with mock.patch.object(sys, "argv", [str(BUILD_SCRIPT), "--arch", "arm64"]), \
             mock.patch.object(builder.sys, "platform", "linux"):
            self.assertEqual(builder.main(), 1)

    def test_builder_requires_an_ad_hoc_signature(self):
        builder = load_builder()
        with mock.patch.object(
            builder.subprocess, "run",
            return_value=SimpleNamespace(stdout="Identifier=x\nSignature=adhoc\n", stderr=""),
        ) as run:
            builder.verify_adhoc_signature(Path("Quota Panel.app"))
        run.assert_called_once()
        with mock.patch.object(
            builder.subprocess, "run",
            return_value=SimpleNamespace(stdout="Identifier=x\nSignature=Developer ID Application\n", stderr=""),
        ):
            with self.assertRaises(RuntimeError):
                builder.verify_adhoc_signature(Path("Quota Panel.app"))

    def test_bundle_spec_has_stable_bundle_identity_and_menu_agent_metadata(self):
        spec = (ROOT / "build" / "QuotaPanel.spec").read_text(encoding="utf-8")
        self.assertIn('bundle_identifier="io.github.kassio8.quota-panel"', spec)
        self.assertIn('"LSUIElement": True', spec)
        self.assertIn('"NSPrincipalClass": "NSApplication"', spec)
        self.assertIn('version=__version__', spec)
        self.assertIn('target_arch=target_arch', spec)
        self.assertIn('str(REPOSITORY / "LICENSE")', spec)
        self.assertIn('THIRD-PARTY-NOTICES.txt', spec)
        validator = (ROOT / "build" / "validate_bundle.py").read_text(encoding="utf-8")
        self.assertIn('"LICENSE", "THIRD-PARTY-NOTICES.txt"', validator)
        for forbidden_name in (".codex", "auth.json", "config.json", ".env"):
            self.assertIn(forbidden_name, validator)

    def test_packaging_workflow_is_manual_native_and_branch_gated(self):
        workflow = (ROOT.parent / ".github" / "workflows" / "macos-package.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("push:\n    branches: [macos]", workflow)
        self.assertIn("package_gate.py", workflow)
        self.assertIn("needs: gate", workflow)
        self.assertIn("needs.gate.outputs.package == 'true'", workflow)
        self.assertIn("runner: macos-15", workflow)
        self.assertIn("runner: macos-15-intel", workflow)
        self.assertIn("python-version: '3.12'", workflow)
        self.assertIn("contents: read", workflow)
        self.assertIn("--smoke-test", workflow)
        self.assertIn("Signature=adhoc", workflow)
        self.assertIn('cd "$ARTIFACT_DIR"', workflow)
        self.assertIn('shasum -a 256 "$archive_name" > "$checksum_name"', workflow)
        self.assertIn('shasum -a 256 -c "$checksum_name"', workflow)
        self.assertIn("retention-days: 14", workflow)

    def test_native_menu_is_enabled_in_ci_only_with_graphical_dependencies(self):
        workflows = ROOT.parent / ".github" / "workflows"
        test_workflow = (workflows / "macos.yml").read_text()
        package_workflow = (workflows / "macos-package.yml").read_text()
        self.assertIn("runner: [macos-15, macos-15-intel]", test_workflow)
        self.assertIn("python: ['3.9', '3.11', '3.12']", test_workflow)
        self.assertIn("if: matrix.python != '3.9'\n        run: python -m pip install rumps==0.4.0", test_workflow)
        self.assertIn("QUOTA_PANEL_NATIVE_MENU_TEST: ${{ matrix.python != '3.9' && '1' || '0' }}\n        run: python -m unittest discover -s macos/tests -v", test_workflow)
        self.assertIn("QUOTA_PANEL_NATIVE_MENU_TEST: '1'\n        run: python -m unittest discover -s macos/tests -v", package_workflow)

    def test_build_requirements_are_pinned_for_runtime_and_freezer(self):
        requirements = (ROOT / "requirements-build.txt").read_text(encoding="utf-8")
        for line in (
            "rumps==0.4.0", "pyobjc-core==13.1",
            "pyobjc-framework-Cocoa==13.1", "pyinstaller==6.22.3",
            "pyinstaller-hooks-contrib==2026.11", "altgraph==0.17.5",
            "macholib==1.16.4", "packaging==26.4", "setuptools==84.2.1",
        ):
            self.assertIn(line, requirements)


if __name__ == "__main__":
    unittest.main()
