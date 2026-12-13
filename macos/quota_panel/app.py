# SPDX-License-Identifier: GPL-2.0-or-later
"""Minimal rumps application; imports macOS-only modules at runtime."""

import queue
import signal
import sys
import threading

from .config import SettingsStore
from .execution import query_app_quota
from .instance_lock import InstanceLock, InstanceLockError
from .presentation import menu_items, summary_label
from .settings_window import SettingsWindowController, SettingsWindowManager, show_configuration_error
from .simulation import SimulatedQuota


def stop_ui_resources(timers, settings_windows):
    """Stop only this app's timers and close its own settings window."""
    for timer in timers:
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
    if settings_windows is not None:
        try:
            settings_windows.close()
        except Exception:
            pass


try:
    import rumps
except ImportError:  # Linux test/import path.
    rumps = None


if rumps is not None:
    class QuotaPanel(rumps.App):
        def __init__(self, *, settings_path=None, simulated=False):
            super().__init__("Quota Panel", title="—", quit_button=None)
            self._temporary_mode = settings_path is not None
            self._simulated = simulated or self._temporary_mode
            self._state_lock = threading.Lock()
            self._stopping = False
            self._cancel_query = threading.Event()
            self._store = SettingsStore(settings_path)
            self._simulator = SimulatedQuota() if simulated else None
            self._simulation_requests = queue.Queue(maxsize=1)
            self._settings_windows = SettingsWindowManager(
                lambda on_close: SettingsWindowController(
                    self._store, self._settings_saved, on_close
                )
            )
            self._results = queue.Queue(maxsize=1)
            self._busy = False
            self._worker = None
            self._render({
                "status": "loading" if simulated else "unavailable",
                "message": "Carregando dados simulados…" if simulated else "Consultando cota…",
                "buckets": [], "simulation": simulated,
            })
            self._poll_timer = rumps.Timer(self._poll, 0.1)
            self._query_timer = rumps.Timer(self._refresh, self._store.get().interval_seconds)
            try:
                self._poll_timer.start()
                self._query_timer.start()
                self._refresh()
            except Exception:
                self.shutdown()
                raise

        def _refresh(self, _timer=None):
            if self._stopping:
                return
            settings = self._store.get()
            self._query_timer.interval = settings.interval_seconds
            with self._state_lock:
                if self._stopping or self._busy:
                    return
                self._busy = True
            if self._simulated:
                self._render({
                    "status": "loading", "message": "Carregando dados simulados…",
                    "buckets": [], "simulation": True,
                })
            try:
                worker = threading.Thread(
                    # Keep the process alive until query_quota's finally block
                    # has reaped its private child process group. shutdown()
                    # waits only briefly so this never blocks the menu UI.
                    target=self._query, args=(settings,), daemon=False,
                    name="quota-panel-query",
                )
                self._worker = worker
                worker.start()
            except Exception:
                with self._state_lock:
                    self._busy = False
                self._render({
                    "status": "error",
                    "message": "Falha simulada ao iniciar a consulta." if self._simulated
                               else "Não foi possível iniciar a consulta do Codex",
                    "buckets": [], "simulation": self._simulated,
                })

        def _query(self, settings):
            try:
                if self._simulated:
                    try:
                        state, delay = self._simulation_requests.get_nowait()
                    except queue.Empty:
                        state, delay = "ok", 0.25
                    result = query_app_quota(
                        settings, simulator=self._simulator,
                        simulation_state=state, delay=delay,
                        temporary=self._temporary_mode,
                    )
                else:
                    result = query_app_quota(
                        settings, temporary=self._temporary_mode,
                        cancel_event=self._cancel_query,
                    )
            except Exception:
                result = {
                    "status": "error",
                    "message": "Falha simulada durante a consulta." if self._simulated
                               else "Não foi possível ler a cota do Codex",
                    "buckets": [], "simulation": self._simulated,
                }
            with self._state_lock:
                if not self._stopping:
                    try:
                        self._results.put_nowait(result)
                    except queue.Full:
                        pass

        def _poll(self, _timer=None):
            with self._state_lock:
                if self._stopping:
                    return
                try:
                    quota = self._results.get_nowait()
                except queue.Empty:
                    return
                self._busy = False
            self._render(quota)

        def _render(self, quota):
            try:
                title = summary_label(quota)
                items = menu_items(quota)
            except Exception:
                title = "SIM · —" if self._simulated else "—"
                items = [
                    {"text": "Informações temporariamente indisponíveis", "type": "line"},
                    {"text": "", "type": "separator"},
                    {"text": "Atualizar agora", "type": "action"},
                    {"text": "Configurações…", "type": "action"},
                    {"text": "Sair", "type": "action"},
                ]
            self.title = title
            try:
                self.menu.clear()
                callbacks = {
                    "Atualizar agora": self._refresh,
                    "Configurações…": self._open_config,
                    "Sair": self._quit,
                    "Simular falha": self._simulate_failure,
                    "Simular carregamento": self._simulate_loading,
                }
                for item in items:
                    if item["type"] == "separator":
                        self.menu.add(None)
                    elif item["type"] == "action":
                        self.menu.add(rumps.MenuItem(item["text"], callbacks[item["text"]]))
                    else:
                        self.menu.add(rumps.MenuItem(item["text"]))
            except Exception:
                # Preserve app lifetime and title if an individual menu item fails.
                try:
                    self.menu.clear()
                    self.menu.add(rumps.MenuItem("Sair", self._quit))
                except Exception:
                    pass

        def _open_config(self, _sender=None):
            try:
                self._settings_windows.show()
            except Exception as error:
                try:
                    show_configuration_error(str(error))
                except Exception:
                    pass

        def _settings_saved(self):
            self._store.invalidate()
            settings = self._store.get()
            self._query_timer.interval = settings.interval_seconds
            self._refresh()

        def _simulate_failure(self, _sender=None):
            self._queue_simulation("error", 0)

        def _simulate_loading(self, _sender=None):
            self._queue_simulation("ok", 3)

        def _queue_simulation(self, state, delay):
            if not self._simulated:
                return
            with self._state_lock:
                if self._stopping or self._busy:
                    return
                try:
                    self._simulation_requests.put_nowait((state, delay))
                except queue.Full:
                    return
            self._refresh()

        def _quit(self, _sender=None):
            try:
                self.shutdown()
            finally:
                rumps.quit_application()

        def shutdown(self):
            with self._state_lock:
                if self._stopping:
                    return
                self._stopping = True
                self._cancel_query.set()
            stop_ui_resources(
                (getattr(self, "_poll_timer", None), getattr(self, "_query_timer", None)),
                getattr(self, "_settings_windows", None),
            )
            if self._simulator is not None:
                self._simulator.cancel()
            worker = getattr(self, "_worker", None)
            if worker is not None and worker is not threading.current_thread():
                worker.join(timeout=1)


else:
    class QuotaPanel:
        def __init__(self):
            raise RuntimeError("rumps is required on macOS")


def main():
    lock = InstanceLock()
    try:
        acquired = lock.acquire(timeout=2)
    except InstanceLockError as error:
        print(f"Quota Panel: não foi possível iniciar com segurança: {error}", file=sys.stderr)
        return 1
    if not acquired:
        print("Quota Panel já está em execução; esta instância foi encerrada.", file=sys.stderr)
        # The installed LaunchAgent uses KeepAlive.SuccessfulExit=False. Treat
        # a deliberate duplicate as a successful no-op so launchd will not
        # repeatedly restart a second copy while another distribution is open.
        return 0

    app = None
    previous_handlers = {}
    try:
        try:
            import rumps as _rumps
        except ImportError:
            raise RuntimeError("rumps é necessário no macOS")

        def request_shutdown(_signum, _frame):
            if app is not None:
                app.shutdown()
                _rumps.quit_application()
            else:
                raise SystemExit(0)

        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, request_shutdown)
        app = QuotaPanel()
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().setActivationPolicy_(1)
        except ImportError:
            pass
        return app.run() or 0
    finally:
        try:
            if app is not None:
                try:
                    app.shutdown()
                finally:
                    # The menu loop has returned, so waiting here does not
                    # freeze the UI. Keep the singleton lock until the query's
                    # finally block has closed pipes and reaped its child group.
                    worker = getattr(app, "_worker", None)
                    if worker is not None and worker is not threading.current_thread():
                        worker.join()
        finally:
            for signum, handler in previous_handlers.items():
                try:
                    signal.signal(signum, handler)
                except (OSError, ValueError):
                    pass
            lock.release()
