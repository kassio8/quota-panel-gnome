# SPDX-License-Identifier: GPL-2.0-or-later
import json
import signal
import threading
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.app import stop_ui_resources
from quota_panel.config import Settings, SettingsStore, save_settings
from quota_panel.execution import query_app_quota
from quota_panel.presentation import menu_items, summary_label
from quota_panel.simulation import SimulatedQuota
from quota_panel.temporary import TemporarySession
from quota_panel.temporary_runner import run_temporary


class FakeTimer:
    def __init__(self):
        self.stopped = 0

    def stop(self):
        self.stopped += 1


class FakeWindowManager:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


class TemporaryModeTests(unittest.TestCase):
    def test_simulated_results_refresh_and_share_presentation(self):
        simulator = SimulatedQuota()
        first = query_app_quota(Settings(), simulator=simulator)
        second = query_app_quota(Settings(), simulator=simulator)
        self.assertTrue(first["simulation"])
        self.assertEqual([window["durationMinutes"] for window in first["buckets"][0]["windows"]], [300, 10080])
        self.assertNotEqual(first["buckets"][0]["windows"][0]["usedPercent"],
                            second["buckets"][0]["windows"][0]["usedPercent"])
        self.assertTrue(summary_label(first).startswith("SIM · "))
        texts = [item["text"] for item in menu_items(first)]
        self.assertIn("DADOS SIMULADOS", texts)
        self.assertIn("Simular falha", texts)
        self.assertIn("Simular carregamento", texts)
        error = query_app_quota(Settings(), simulator=simulator, simulation_state="error")
        self.assertEqual(error["status"], "error")
        self.assertTrue(error["simulation"])
        loading = {"status": "loading", "message": "Carregando dados simulados…", "buckets": [], "simulation": True}
        self.assertIn("Carregando dados simulados…", [item["text"] for item in menu_items(loading)])

    def test_simulated_loading_can_be_cancelled_during_shutdown(self):
        simulator = SimulatedQuota()
        result = []
        worker = threading.Thread(target=lambda: result.append(simulator.query(delay=10)), daemon=True)
        worker.start()
        simulator.cancel()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result[0]["status"], "unavailable")

    def test_simulation_never_calls_real_codex_locator_or_reader(self):
        with mock.patch("quota_panel.execution.find_codex", side_effect=AssertionError("Codex locator called")) as locator:
            with mock.patch("quota_panel.execution.query_quota", side_effect=AssertionError("Codex reader called")) as reader:
                result = query_app_quota(Settings(), simulator=SimulatedQuota(), temporary=True)
        self.assertTrue(result["simulation"])
        locator.assert_not_called()
        reader.assert_not_called()

    def test_normal_execution_keeps_real_query_path(self):
        with mock.patch("quota_panel.execution.find_codex", return_value="/fake/codex") as locator:
            with mock.patch("quota_panel.execution.query_quota", return_value={"status": "ok"}) as reader:
                result = query_app_quota(Settings())
        self.assertEqual(result, {"status": "ok"})
        locator.assert_called_once()
        reader.assert_called_once_with("/fake/codex", cancel_event=None)

    def test_temporary_session_config_is_independent_and_cleaned(self):
        with tempfile.TemporaryDirectory() as parent:
            permanent = Path(parent) / "permanent-config.json"
            permanent.write_text('{"intervalSeconds": 240, "codexPath": ""}\n')
            session = TemporarySession(parent=parent)
            config = session.config_path
            self.assertNotEqual(config, permanent)
            self.assertTrue(session.root.is_dir())
            store = SettingsStore(config)
            self.assertEqual(store.get(), Settings())
            save_settings(Settings(120, ""), config)
            self.assertEqual(store.get().interval_seconds, 120)
            config.write_text(json.dumps({"intervalSeconds": 180, "codexPath": ""}))
            self.assertEqual(store.get().interval_seconds, 180)
            self.assertEqual(permanent.read_text(), '{"intervalSeconds": 240, "codexPath": ""}\n')
            session.cleanup()
            session.cleanup()
            self.assertFalse(config.parent.parent.exists())
            self.assertTrue(permanent.exists())

    def test_sessions_are_unique(self):
        with tempfile.TemporaryDirectory() as parent:
            first = TemporarySession(parent=parent)
            second = TemporarySession(parent=parent)
            self.assertNotEqual(first.root, second.root)
            self.assertNotEqual(first.config_path, second.config_path)
            first.cleanup()
            self.assertTrue(second.root.is_dir())
            second.cleanup()

    def test_cleanup_refuses_symlink_replacement_and_preserves_external_files(self):
        with tempfile.TemporaryDirectory() as parent:
            external = Path(parent) / "external"
            external.mkdir()
            sentinel = external / "keep.txt"
            sentinel.write_text("keep")
            session = TemporarySession(parent=parent)
            root = session.root
            moved = Path(parent) / "moved-session"
            root.rename(moved)
            root.symlink_to(external, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                session.cleanup()
            self.assertEqual(sentinel.read_text(), "keep")
            root.unlink()
            moved.rename(root)
            session.cleanup()
            self.assertTrue(sentinel.exists())

    def test_cleanup_refuses_a_changed_ownership_marker(self):
        with tempfile.TemporaryDirectory() as parent:
            session = TemporarySession(parent=parent)
            (session.root / session.MARKER).write_text("not-the-session-token")
            with self.assertRaisesRegex(RuntimeError, "não confere"):
                session.cleanup()
            self.assertTrue(session.root.is_dir())

    def test_temporary_runner_cleans_after_startup_failure(self):
        with tempfile.TemporaryDirectory() as parent:
            created = []

            def session_factory():
                session = TemporarySession(parent=parent)
                created.append(session)
                return session

            def fail_start(**_kwargs):
                raise RuntimeError("simulated startup failure")

            with self.assertRaisesRegex(RuntimeError, "startup failure"):
                run_temporary(app_factory=fail_start, session_factory=session_factory)
            self.assertFalse(created[0].root.exists())
            self.assertEqual(list(Path(parent).iterdir()), [])

    def test_temporary_runner_cleans_after_shutdown_failure(self):
        with tempfile.TemporaryDirectory() as parent:
            created = []

            def session_factory():
                session = TemporarySession(parent=parent)
                created.append(session)
                return session

            class FakeApp:
                def __init__(self, **kwargs):
                    self.kwargs = kwargs

                def run(self):
                    self.assert_temporary_mode()
                    return 0

                def assert_temporary_mode(self):
                    self_owner = created[0]
                    self_path = self.kwargs["settings_path"]
                    if self_path != self_owner.config_path or not self.kwargs["simulated"]:
                        raise AssertionError("temporary mode was not enabled explicitly")

                def shutdown(self):
                    raise RuntimeError("simulated shutdown failure")

            with mock.patch("quota_panel.temporary_runner.sys.stderr") as stderr:
                self.assertEqual(run_temporary(app_factory=FakeApp, session_factory=session_factory), 0)
            self.assertFalse(created[0].root.exists())
            stderr.write.assert_called()

    def test_temporary_runner_reports_cleanup_failure_without_touching_external_data(self):
        with tempfile.TemporaryDirectory() as parent:
            sentinel = Path(parent) / "keep.txt"
            sentinel.write_text("keep")

            class BrokenCleanupSession:
                config_path = Path(parent) / "isolated" / "config.json"
                def cleanup(self):
                    raise RuntimeError("simulated cleanup failure")

            class FakeApp:
                def __init__(self, **_kwargs):
                    pass
                def run(self):
                    return 0
                def shutdown(self):
                    pass

            with mock.patch("quota_panel.temporary_runner.sys.stderr") as stderr:
                self.assertEqual(run_temporary(app_factory=FakeApp, session_factory=BrokenCleanupSession), 0)
            self.assertEqual(sentinel.read_text(), "keep")
            stderr.write.assert_called()

    def test_temporary_runner_never_registers_launchagent(self):
        with tempfile.TemporaryDirectory() as parent:
            def session_factory():
                return TemporarySession(parent=parent)

            class FakeApp:
                def __init__(self, **_kwargs):
                    pass
                def run(self):
                    return 0
                def shutdown(self):
                    pass

            with mock.patch("quota_panel.launchagent.write_plist", side_effect=AssertionError("must not write plist")) as write_plist:
                run_temporary(app_factory=FakeApp, session_factory=session_factory)
            write_plist.assert_not_called()
            self.assertEqual(list(Path(parent).iterdir()), [])

    def test_cli_requires_explicit_temporary_flag_and_preserves_normal_entry(self):
        from quota_panel import __main__ as entrypoint

        with mock.patch("sys.argv", ["quota-panel", "--temporary"]):
            with mock.patch("quota_panel.__main__.run_temporary", return_value=17) as temporary:
                self.assertEqual(entrypoint.run(), 17)
                temporary.assert_called_once_with()
        with mock.patch("sys.argv", ["quota-panel"]):
            with mock.patch("quota_panel.app.main", return_value=0) as normal:
                self.assertEqual(entrypoint.run(), 0)
                normal.assert_called_once_with()

    def test_temporary_mode_does_not_use_install_saved_codex_path(self):
        with mock.patch("quota_panel.execution.find_codex", return_value="/fake/codex") as locator:
            with mock.patch("quota_panel.execution.query_quota", return_value={"status": "ok"}):
                query_app_quota(Settings(), temporary=True)
        locator.assert_called_once_with("", saved_path_file=None)

    def test_runner_handles_termination_signal_and_restores_handlers(self):
        with tempfile.TemporaryDirectory() as parent:
            created = []

            def session_factory():
                session = TemporarySession(parent=parent)
                created.append(session)
                return session

            class FakeApp:
                def __init__(self, **_kwargs):
                    pass
                def run(self):
                    raise SystemExit(143)
                def shutdown(self):
                    pass

            signal_api = types.SimpleNamespace(SIGINT=signal.SIGINT, SIGTERM=signal.SIGTERM)
            signal_api.signal = mock.Mock(return_value="old-handler")
            with self.assertRaisesRegex(SystemExit, "143"):
                run_temporary(app_factory=FakeApp, session_factory=session_factory, signal_api=signal_api)
            self.assertFalse(created[0].root.exists())
            self.assertEqual(signal_api.signal.call_count, 4)

    def test_shutdown_stops_only_its_timers_and_settings_window(self):
        first, second = FakeTimer(), FakeTimer()
        windows = FakeWindowManager()
        stop_ui_resources((first, second), windows)
        self.assertEqual((first.stopped, second.stopped, windows.closed), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
