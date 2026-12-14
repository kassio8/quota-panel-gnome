# SPDX-License-Identifier: GPL-2.0-or-later
import importlib
import contextlib
import io
import os
import signal
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
from quota_panel.config import Settings, SettingsStore, save_settings
from quota_panel.presentation import reset_label
from quota_panel.instance_lock import InstanceLock
from quota_panel.temporary import TemporarySession
from quota_panel.temporary_runner import run_temporary
import quota_panel.app as app_module


class FakeMenu:
    """rumps 0.4.0 drops implicit duplicate title keys; explicit keys work."""
    def __init__(self):
        self.items = {}
        self.separator_count = 0

    def clear(self):
        self.items.clear()

    def __setitem__(self, key, item):
        self.items.setdefault(key, item)

    def add(self, item):
        if item is None:
            self.separator_count += 1
            key = f"separator-{self.separator_count}"
        else:
            key = item.title
        self[key] = item


class FakeEvent:
    def __init__(self):
        self.callbacks = set()

    def register(self, callback):
        self.callbacks.add(callback)

    def unregister(self, callback):
        self.callbacks.remove(callback)

    def emit(self):
        for callback in tuple(self.callbacks):
            callback()


class FakeMenuItem:
    def __init__(self, title, callback=None):
        self.title = title
        self.callback = callback

    def set_callback(self, callback):
        self.callback = callback


class FakeRumps(types.ModuleType):
    def __init__(self):
        super().__init__("rumps")
        self.timers = []
        self.events = types.SimpleNamespace(before_start=FakeEvent(), before_quit=FakeEvent())
        self.run_body = lambda _app: 0
        self.support_paths = []
        owner = self

        class App:
            def __init__(self, name, **_kwargs):
                owner.support_paths.append(Path(name))
                self.menu = FakeMenu()
                self.title = ""

            def run(self, **_options):
                owner.events.before_start.emit()
                return owner.run_body(self)

        class Timer:
            def __init__(self, callback, interval):
                self.callback = callback
                self._interval = interval
                self.started = False
                self.stopped = False
                self.starts = 0
                owner.timers.append(self)

            @property
            def interval(self):
                return self._interval

            @interval.setter
            def interval(self, value):
                # Before the original interval elapses, the real active setter
                # ignores the change. Stop/set/start is required.
                if not self.started:
                    self._interval = value

            def start(self):
                if not self.started:
                    self.started = True
                    self.stopped = False
                    self.starts += 1

            def stop(self):
                self.started = False
                self.stopped = True

            def fire(self):
                if self.started:
                    self.callback(self)

        self.App = App
        self.Timer = Timer
        self.MenuItem = FakeMenuItem
        self.quit_application = lambda: self.events.before_quit.emit()


@contextlib.contextmanager
def fake_runtime():
    fake = FakeRumps()
    mach_signals = types.SimpleNamespace(signal=lambda *_args: None)
    try:
        with mock.patch.dict(sys.modules, {
            "rumps": fake, "PyObjCTools": types.SimpleNamespace(MachSignals=mach_signals),
        }):
            module = importlib.reload(app_module)
            yield module, fake, mach_signals
    finally:
        importlib.reload(app_module)


class AppLifecycleTests(unittest.TestCase):
    def test_duplicate_instance_is_successful_noop_for_launchagent_keepalive(self):
        module = app_module

        class FakeLock:
            released = False

            def acquire_for_startup(self, **_kwargs):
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

            def acquire_for_startup(self, **_kwargs):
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


    def test_render_preserves_duplicate_bucket_and_window_titles_in_order(self):
        with tempfile.TemporaryDirectory() as directory, fake_runtime() as (module, fake, _):
            app = module.QuotaPanel(settings_path=Path(directory) / "config.json", simulated=True)
            try:
                window = {"durationMinutes": 300, "usedPercent": 37, "resetsAt": 1795647532}
                bucket = {"id": "codex", "name": "Codex", "windows": [window, window]}
                other = {"id": "other", "name": "Codex", "windows": [window]}
                unnamed = {"id": "extra", "windows": [window]}
                empty = {"id": "empty", "name": "Empty", "windows": []}
                for buckets in ([bucket], [bucket, other, unnamed, empty], [bucket, other]):
                    quota = {"status": "ok", "simulation": True, "buckets": buckets}
                    app._render(quota)
                    values = list(app.menu.items.values())
                    titles = [item.title for item in values if item is not None]
                    expected = ["DADOS SIMULADOS"]
                    for entry in buckets:
                        if entry["windows"]:
                            expected.append(entry.get("name", entry["id"]))
                            for _ in entry["windows"]:
                                expected.extend(["5 h · 37% usado", reset_label(1795647532)])
                    expected.extend(["Atualizar agora", "Configurações…", "Simular carregamento", "Simular falha", "Sair"])
                    self.assertEqual(titles, expected)
                    actions = {item.title: item.callback.__name__ for item in values
                               if item is not None and item.callback}
                    self.assertEqual(actions, {"Atualizar agora": "_refresh", "Configurações…": "_open_config",
                                               "Simular carregamento": "_simulate_loading", "Simular falha": "_simulate_failure",
                                               "Sair": "_quit"})
                    identities = tuple(id(item) for item in values if item is not None)
                    app._render(quota)
                    self.assertEqual(tuple(id(item) for item in app.menu.items.values() if item is not None), identities)
            finally:
                app.shutdown()

    def test_restarting_timer_applies_new_interval_without_extra_refresh(self):
        with tempfile.TemporaryDirectory() as directory, fake_runtime() as (module, fake, _):
            path = Path(directory) / "config.json"
            save_settings(Settings(900, ""), path)
            app = module.QuotaPanel(settings_path=path, simulated=True)
            try:
                app._worker.join(2)
                app._poll()
                timer = app._query_timer
                # The first tick is immediate in rumps 0.4.0.
                timer.fire()
                for interval in (30, 900, 900, 30):
                    starts = timer.starts
                    old_interval = timer.interval
                    save_settings(Settings(interval, ""), path)
                    app._settings_saved()
                    self.assertEqual(timer.interval, interval)
                    self.assertEqual(timer.starts, starts + (old_interval != interval))
                    worker = app._worker
                    worker.join(2)
                    app._poll()
                    if old_interval != interval:
                        timer.fire()
                        self.assertIs(app._worker, worker)
                    self.assertEqual(len(fake.timers), 2)
                app._refresh()
                self.assertIsNot(app._worker, worker)
            finally:
                app.shutdown()

    def test_temporary_settings_path_always_uses_simulator_and_private_support(self):
        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            session = TemporarySession(parent=parent)
            app = None
            try:
                with mock.patch("quota_panel.execution.find_codex", side_effect=AssertionError("real locator called")) as locator, \
                     mock.patch("quota_panel.execution.query_quota", side_effect=AssertionError("real query called")) as reader:
                    app = module.QuotaPanel(settings_path=session.config_path)
                    app._worker.join(2)
                    result = app._results.get_nowait()
                self.assertTrue(result["simulation"])
                self.assertEqual(result["status"], "ok")
                self.assertEqual(fake.support_paths, [session.config_path.parent])
                locator.assert_not_called()
                reader.assert_not_called()
            finally:
                if app is not None:
                    app.shutdown()
                session.cleanup()

    def test_native_exit_observes_cleanup_before_termination_returns(self):
        class NativeExit(BaseException):
            pass

        for route in ("menu", "native", "SIGINT", "SIGTERM", "Python SIGTERM"):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, mach):
                session = TemporarySession(parent=parent)
                handlers = {}
                mach.signal = lambda signum, handler: handlers.update({signum: handler})
                windows = mock.Mock()
                app_seen = []

                def terminate():
                    fake.events.before_quit.emit()
                    app = app_seen[0]
                    self.assertEqual(fake.support_paths, [session.config_path.parent])
                    # These assertions run BEFORE any Python finally can run.
                    self.assertFalse(session.root.exists())
                    self.assertFalse(app._worker.is_alive())
                    self.assertTrue(all(timer.stopped for timer in fake.timers))
                    windows.close.assert_called_once_with()
                    raise NativeExit()

                def run_body(app):
                    app_seen.append(app)
                    app._settings_windows = windows
                    if route == "menu":
                        app._quit()
                    elif route == "native":
                        terminate()
                    elif route in ("SIGINT", "SIGTERM"):
                        signum = getattr(signal, route)
                        handlers[signum](signum)
                        app._poll()
                    else:
                        signal.raise_signal(signal.SIGTERM)
                        app._poll()
                    # Deferred termination must not block the UI.
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        for timer in list(fake.timers):
                            timer.fire()
                        time.sleep(0.01)
                    self.fail("native termination was not reached")

                fake.quit_application = terminate
                fake.run_body = run_body
                with self.assertRaises(NativeExit):
                    run_temporary(session_factory=lambda: session)
                self.assertFalse(session.root.exists())


    def test_normal_native_exit_releases_real_instance_lock_after_worker(self):
        class NativeExit(BaseException):
            pass

        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            home = Path(parent)
            lock = InstanceLock(home)
            app_seen = []
            query_entered = threading.Event()
            worker_finished = threading.Event()
            release_query = threading.Event()

            def query(_settings, *, cancel_event, **_kwargs):
                query_entered.set()
                if cancel_event.wait(3):
                    # The owned worker takes longer than shutdown's initial wait.
                    release_query.wait(3)
                worker_finished.set()
                return {"status": "unavailable", "buckets": []}

            def terminate():
                fake.events.before_quit.emit()
                self.assertTrue(worker_finished.is_set())
                self.assertFalse(app_seen[0]._worker.is_alive())
                contender = InstanceLock(home)
                self.assertTrue(contender.acquire())
                contender.release()
                raise NativeExit()

            def run_body(app):
                app_seen.append(app)
                self.assertTrue(query_entered.wait(2))
                app._quit()
                self.assertFalse(worker_finished.is_set())
                contender = InstanceLock(home)
                self.assertFalse(contender.acquire())
                self.assertTrue(all(timer.stopped for timer in fake.timers[:2]))
                app._quit()  # repeated request cannot create another completion timer
                self.assertEqual(len(fake.timers), 3)
                release_query.set()
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    fake.timers[-1].fire()
                    time.sleep(0.01)
                self.fail("native termination not reached")

            fake.run_body = run_body
            fake.quit_application = terminate
            try:
                with mock.patch.object(module, "InstanceLock", return_value=lock), \
                     mock.patch.object(module, "SettingsStore", side_effect=lambda _path: SettingsStore(home / "settings.json")), \
                     mock.patch.object(module, "query_app_quota", side_effect=query), \
                     mock.patch.dict(sys.modules, {"AppKit": None}):
                    with self.assertRaises(NativeExit):
                        module.main()
                self.assertFalse(lock.acquired)
            finally:
                release_query.set()


    def test_cleanup_success_is_idempotent_and_retries_transient_oserror(self):
        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            session = TemporarySession(parent=parent)
            app = module.QuotaPanel(settings_path=session.config_path, simulated=True)
            cleanup = mock.Mock(side_effect=[OSError("transient"), None])

            def cleanup_session():
                cleanup()
                session.cleanup()
            app._exit_cleanup = cleanup_session
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertFalse(app.finish_shutdown())
                self.assertTrue(session.root.exists())
                self.assertTrue(app.finish_shutdown())
                self.assertFalse(session.root.exists())
                self.assertTrue(app.finish_shutdown())
            self.assertEqual(cleanup.call_count, 2)
            self.assertTrue(app._worker_finished)
            self.assertEqual(app._cleanup_status, "complete")
            self.assertFalse(app._native_quit_requested)
            self.assertIn("transient", errors.getvalue())
            session.cleanup()

    def test_native_quit_after_permanent_cleanup_failure_does_not_claim_success(self):
        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            session = TemporarySession(parent=parent)
            app = module.QuotaPanel(settings_path=session.config_path, simulated=True)
            cleanup = mock.Mock(side_effect=OSError("permanent"))
            app._exit_cleanup = cleanup
            observed = []

            def native_quit():
                observed.append((app._worker_finished, app._cleanup_status, app._native_quit_requested))
                fake.events.before_quit.emit()

            fake.quit_application = native_quit
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                fake.events.before_quit.register(app._before_native_quit)
                app._quit()
                app._quit()
                self.assertFalse(app.finish_shutdown())
                self.assertFalse(app.finish_shutdown())
            self.assertEqual(cleanup.call_count, 2)
            self.assertEqual(observed, [(True, "failed", True)])
            self.assertTrue(session.root.exists())
            self.assertIn("permanent", errors.getvalue())
            session.cleanup()

    def test_invalid_session_marker_refuses_cleanup_without_retry_or_removal(self):
        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            session = TemporarySession(parent=parent)
            marker = session.root / session.MARKER
            marker.write_text("invalid token", encoding="ascii")
            app = module.QuotaPanel(settings_path=session.config_path, simulated=True)
            cleanup = mock.Mock(wraps=session.cleanup)
            app._exit_cleanup = cleanup
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertFalse(app.finish_shutdown())
                self.assertFalse(app.finish_shutdown())
            self.assertEqual(cleanup.call_count, 1)
            self.assertEqual(app._cleanup_status, "refused")
            self.assertTrue(session.root.exists())
            self.assertEqual(marker.read_text(), "invalid token")
            self.assertIn("não confere", errors.getvalue())

    def test_temporary_runner_keeps_retry_budget_after_native_loop_returns(self):
        for route in ("success", "transient", "permanent", "refused"):
            with self.subTest(route=route), tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
                session = TemporarySession(parent=parent)
                original_cleanup = session.cleanup
                if route == "refused":
                    (session.root / session.MARKER).write_text("invalid token", encoding="ascii")
                calls = []
                app_seen = []

                def cleanup():
                    calls.append(route)
                    if route == "permanent" or (route == "transient" and len(calls) == 1):
                        raise OSError("simulated I/O failure")
                    original_cleanup()

                def run_body(app):
                    app_seen.append(app)
                    app._quit()
                    app._quit()
                    return 0

                fake.run_body = run_body
                with mock.patch.object(session, "cleanup", side_effect=cleanup), \
                     contextlib.redirect_stderr(io.StringIO()) as errors:
                    result = run_temporary(session_factory=lambda: session)
                expected_complete = route in ("success", "transient")
                self.assertEqual(result, 0 if expected_complete else 1)
                self.assertEqual(len(calls), 2 if route in ("transient", "permanent") else 1)
                self.assertEqual(session.root.exists(), not expected_complete)
                self.assertTrue(app_seen[0]._worker_finished)
                self.assertTrue(app_seen[0]._native_quit_requested)
                if not expected_complete:
                    self.assertIn("não foi integralmente removida", errors.getvalue())

    def test_uncertain_instance_lock_release_is_not_retried_as_success(self):
        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            settings = SettingsStore(Path(parent) / "private" / "config.json")
            with mock.patch.object(module, "SettingsStore", return_value=settings):
                app = module.QuotaPanel(simulated=True)
            cleanup = mock.Mock(side_effect=[OSError("uncertain descriptor close"), None])
            app._exit_cleanup = cleanup
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(app.finish_shutdown())
                self.assertFalse(app.finish_shutdown())
            cleanup.assert_called_once_with()
            self.assertTrue(app._worker_finished)
            self.assertEqual(app._cleanup_status, "failed")

    def test_native_finalizer_checks_worker_with_timed_joins_and_keeps_cleanup_last(self):
        with tempfile.TemporaryDirectory() as parent, fake_runtime() as (module, fake, _):
            app = module.QuotaPanel(settings_path=Path(parent) / "private" / "config.json", simulated=True)
            app._worker.join(timeout=2)
            app.shutdown()
            worker = mock.Mock(spec=threading.Thread)
            remaining = iter((True, True, False, False))
            worker.is_alive.side_effect = lambda: next(remaining, False)
            app._worker = worker
            cleanup = mock.Mock()
            app._exit_cleanup = cleanup
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertTrue(app.finish_shutdown())
            self.assertGreaterEqual(worker.join.call_count, 1)
            self.assertTrue(all(call.kwargs.get("timeout", 0) > 0 for call in worker.join.call_args_list))
            cleanup.assert_called_once_with()

    @unittest.skipUnless(sys.platform == "darwin" and os.getenv("QUOTA_PANEL_NATIVE_MENU_TEST") == "1",
                         "verificação AppKit opcional em um Mac real")
    def test_native_menu_preserves_duplicate_visual_rows(self):
        # This checks actual NSMenu objects without creating a status item,
        # opening a window, starting a timer or reading personal preferences.
        import rumps
        from AppKit import NSApplication, NSMenu, NSMenuItem
        from rumps.rumps import Menu
        self.assertEqual(rumps.__version__, "0.4.0")
        NSApplication.sharedApplication()
        module = importlib.reload(app_module)
        app = object.__new__(module.QuotaPanel)
        app._menu = Menu()
        self.assertIsInstance(app.menu._menu, NSMenu)
        app._menu_rows = {}
        app._simulated = True
        window = {"durationMinutes": 300, "usedPercent": 37, "resetsAt": 1795647532}
        buckets = [{"id": "codex", "name": "Codex", "windows": [window, window]},
                   {"id": "other", "name": "Codex", "windows": [window]}]
        for entries in (buckets[:1], buckets, buckets[:1], buckets):
            app._render({"status": "ok", "simulation": True, "buckets": entries})
            native = app.menu._menu.itemArray()
            self.assertTrue(all(isinstance(item, NSMenuItem) for item in native))
            titles = [str(item.title()) for item in native if not item.isSeparatorItem()]
            expected = ["DADOS SIMULADOS"]
            for bucket in entries:
                expected.append(bucket["name"])
                for _ in bucket["windows"]:
                    expected.extend(["5 h · 37% usado", reset_label(1795647532)])
            expected.extend(["Atualizar agora", "Configurações…", "Simular carregamento", "Simular falha", "Sair"])
            self.assertEqual(titles, expected)
            self.assertEqual(len(native), len(expected) + 1)
        app.menu.clear()


if __name__ == "__main__":
    unittest.main()
