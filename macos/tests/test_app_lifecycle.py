# SPDX-License-Identifier: GPL-2.0-or-later
import importlib
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.config import Settings, save_settings
import quota_panel.app as app_module


class FakeMenu:
    def __init__(self):
        self.items = []

    def clear(self):
        self.items.clear()

    def add(self, item):
        self.items.append(item)


class FakeRumps(types.ModuleType):
    def __init__(self):
        super().__init__("rumps")
        self.timers = []

        class App:
            def __init__(self, *_args, **_kwargs):
                self.menu = FakeMenu()
                self.title = ""

        class Timer:
            def __init__(self, callback, interval):
                self.callback = callback
                self.interval = interval
                self.started = False
                self.stopped = False
                self.owner.timers.append(self)

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

        Timer.owner = self
        self.App = App
        self.Timer = Timer
        self.MenuItem = lambda text, callback=None: (text, callback)
        self.quit_application = lambda: None


class AppLifecycleTests(unittest.TestCase):
    def test_duplicate_instance_is_successful_noop_for_launchagent_keepalive(self):
        module = app_module

        class FakeLock:
            released = False

            def acquire(self, **_kwargs):
                return False

            def release(self):
                self.released = True

        lock = FakeLock()
        with mock.patch.object(module, "InstanceLock", return_value=lock):
            self.assertEqual(module.main(), 0)
        self.assertFalse(lock.released)

    def test_normal_entry_holds_instance_lock_until_query_cleanup_finishes(self):
        fake_rumps = FakeRumps()
        previous_rumps = sys.modules.get("rumps")
        had_rumps = "rumps" in sys.modules
        sys.modules["rumps"] = fake_rumps
        module = importlib.reload(app_module)
        release_worker = threading.Event()
        worker_finished = threading.Event()
        delayed_release = threading.Timer(0.05, release_worker.set)

        class FakeLock:
            released = False

            def acquire(self, **_kwargs):
                return True

            def release(self):
                self.released = True
                if not worker_finished.is_set():
                    raise AssertionError("singleton lock released before query cleanup completed")

        lock = FakeLock()

        class FakeApp:
            def __init__(self):
                self._worker = threading.Thread(
                    target=lambda: (release_worker.wait(2), worker_finished.set()), daemon=False
                )

            def run(self):
                self._worker.start()
                return 0

            def shutdown(self):
                pass

        try:
            with mock.patch.dict(sys.modules, {"AppKit": None}):
                with mock.patch.object(module, "InstanceLock", return_value=lock):
                    with mock.patch.object(module, "QuotaPanel", FakeApp):
                        delayed_release.start()
                        self.assertEqual(module.main(), 0)
            self.assertTrue(lock.released)
            self.assertTrue(worker_finished.is_set())
        finally:
            release_worker.set()
            if delayed_release.ident is not None:
                delayed_release.join(timeout=1)
            if had_rumps:
                sys.modules["rumps"] = previous_rumps
            else:
                sys.modules.pop("rumps", None)
            importlib.reload(app_module)

    def test_worker_is_non_daemon_single_flight_and_shutdown_discards_late_result(self):
        fake_rumps = FakeRumps()
        previous_rumps = sys.modules.get("rumps")
        had_rumps = "rumps" in sys.modules
        sys.modules["rumps"] = fake_rumps
        module = importlib.reload(app_module)
        app = None
        release_query = threading.Event()
        query_entered = threading.Event()
        delayed_release = None
        try:
            with tempfile.TemporaryDirectory() as directory:
                config_path = Path(directory) / "private" / "config.json"

                def simulated_query(*_args, **_kwargs):
                    query_entered.set()
                    release_query.wait(3)
                    return {"status": "ok", "simulation": True, "buckets": []}

                with mock.patch.object(module, "query_app_quota", side_effect=simulated_query):
                    app = module.QuotaPanel(settings_path=config_path, simulated=True)
                    self.assertTrue(query_entered.wait(2))
                    first_worker = app._worker
                    self.assertFalse(first_worker.daemon)

                    save_settings(Settings(120, ""), config_path)
                    app._settings_saved()
                    self.assertEqual(app._query_timer.interval, 120)
                    app._refresh()  # manual refresh while busy must not start another worker
                    self.assertIs(app._worker, first_worker)
                    self.assertEqual(len(fake_rumps.timers), 2)

                    # Let the query return after shutdown has marked the app as stopping.
                    delayed_release = threading.Timer(0.05, release_query.set)
                    delayed_release.start()
                    started = time.monotonic()
                    app.shutdown()
                    self.assertLess(time.monotonic() - started, 1.5)
                    self.assertFalse(first_worker.is_alive())
                    self.assertTrue(all(timer.stopped for timer in fake_rumps.timers))
                    self.assertTrue(app._results.empty())
        finally:
            release_query.set()
            if delayed_release is not None:
                delayed_release.join(timeout=1)
            if app is not None:
                app.shutdown()
            if had_rumps:
                sys.modules["rumps"] = previous_rumps
            else:
                sys.modules.pop("rumps", None)
            importlib.reload(app_module)

    def test_configuration_action_uses_settings_manager_without_external_launcher(self):
        fake_rumps = FakeRumps()
        previous_rumps = sys.modules.get("rumps")
        had_rumps = "rumps" in sys.modules
        sys.modules["rumps"] = fake_rumps
        module = importlib.reload(app_module)
        app = None
        try:
            with tempfile.TemporaryDirectory() as directory:
                app = module.QuotaPanel(
                    settings_path=Path(directory) / "config.json", simulated=True
                )
                manager = mock.Mock()
                app._settings_windows = manager
                with mock.patch("subprocess.Popen") as popen, mock.patch("subprocess.run") as run:
                    app._open_config()
                manager.show.assert_called_once_with()
                popen.assert_not_called()
                run.assert_not_called()
        finally:
            if app is not None:
                app.shutdown()
            if had_rumps:
                sys.modules["rumps"] = previous_rumps
            else:
                sys.modules.pop("rumps", None)
            importlib.reload(app_module)


if __name__ == "__main__":
    unittest.main()
