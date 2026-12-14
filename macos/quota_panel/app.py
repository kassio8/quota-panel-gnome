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
from .temporary import TemporaryCleanupRefused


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


def wait_for_query_worker(worker):
    """Keep ownership until the worker finishes; never silently block in join()."""
    if worker is None:
        return True
    if worker is threading.current_thread():
        return False
    warned = False
    while worker.is_alive():
        worker.join(timeout=1)
        if worker.is_alive() and not warned:
            print("Quota Panel: ainda aguardando a finalização da consulta; recursos preservados.", file=sys.stderr)
            warned = True
    return True


try:
    import rumps
except ImportError:  # Linux test/import path.
    rumps = None


if rumps is not None:
    class QuotaPanel(rumps.App):
        def __init__(self, *, settings_path=None, simulated=False):
            self._temporary_mode = settings_path is not None
            self._simulated = simulated or self._temporary_mode
            self._state_lock = threading.Lock()
            self._stopping = False
            self._shutdown_requested = False
            self._shutdown_timer = None
            self._worker_finished = False
            self._cleanup_status = "pending"
            self._cleanup_attempts = 0
            self._cleanup_retryable = False
            self._native_quit_requested = False
            self._exit_cleanup = None
            self._menu_rows = {}
            self._cancel_query = threading.Event()
            self._store = SettingsStore(settings_path)
            # rumps 0.4.0 creates its application_support directory in App.__init__.
            # An absolute name directs that operation to our existing storage,
            # including the private session in temporary mode.
            super().__init__(str(self._store.path.parent.absolute()), title="—", quit_button=None)
            self._name = "Quota Panel"
            self._simulator = SimulatedQuota() if self._simulated else None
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
                "status": "loading" if self._simulated else "unavailable",
                "message": "Carregando dados simulados…" if self._simulated else "Consultando cota…",
                "buckets": [], "simulation": self._simulated,
            })
            self._poll_timer = rumps.Timer(self._poll, 0.1)
            self._query_timer = rumps.Timer(self._scheduled_refresh, self._store.get().interval_seconds)
            self._skip_query_tick = True
            try:
                self._poll_timer.start()
                self._query_timer.start()
                self._refresh()
            except BaseException:
                self.finish_shutdown()
                raise

        def _apply_interval(self, interval):
            if self._query_timer.interval != interval:
                # An active rumps 0.4.0 timer can ignore the interval setter.
                # Its first fire date on start is now, not now + interval.
                self._query_timer.stop()
                self._query_timer.interval = interval
                self._skip_query_tick = True
                self._query_timer.start()

        def _scheduled_refresh(self, _timer=None):
            if self._skip_query_tick:
                self._skip_query_tick = False
                return
            self._refresh()

        def _refresh(self, _timer=None):
            if self._stopping or self._shutdown_requested:
                return
            settings = self._store.get()
            self._apply_interval(settings.interval_seconds)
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
                self._worker = None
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
            if self._shutdown_requested:
                self._quit()
                return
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
                for index, item in enumerate(items):
                    key = f"row-{index}"
                    if item["type"] == "separator":
                        self.menu[key] = None
                        continue
                    callback = callbacks[item["text"]] if item["type"] == "action" else None
                    # Reuse native items: rumps retains every MenuItem in its
                    # class-level callback map, even after Menu.clear().
                    row = self._menu_rows.get(key)
                    if row is None:
                        row = rumps.MenuItem(item["text"], callback)
                        self._menu_rows[key] = row
                    else:
                        row.title = item["text"]
                        if row.callback != callback:
                            row.set_callback(callback)
                    self.menu[key] = row
            except Exception:
                # Preserve app lifetime and title if an individual menu item fails.
                try:
                    self.menu.clear()
                    self.menu["quit"] = rumps.MenuItem("Sair", self._quit)
                except Exception:
                    pass

        def _open_config(self, _sender=None):
            if self._stopping or self._shutdown_requested:
                return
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
            if not self._stopping and not self._shutdown_requested:
                self._apply_interval(settings.interval_seconds)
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

        def request_shutdown(self, *_args):
            # Signal handlers must not acquire locks or call AppKit while
            # interrupting another callback. The polling timer handles exit.
            self._shutdown_requested = True

        def run(self, **options):
            def install_interrupt_handler():
                # rumps calls installMachInterrupt before before_start and
                # replaces SIGINT with PyObjC's native handler. Replace that
                # handler on the same Mach signal API, ahead of the event loop.
                from PyObjCTools import MachSignals
                MachSignals.signal(signal.SIGINT, self.request_shutdown)
                MachSignals.signal(signal.SIGTERM, self.request_shutdown)

            rumps.events.before_start.register(install_interrupt_handler)
            rumps.events.before_quit.register(self._before_native_quit)
            try:
                return super().run(**options)
            finally:
                try:
                    self._finish_exit()
                finally:
                    rumps.events.before_start.unregister(install_interrupt_handler)
                    rumps.events.before_quit.unregister(self._before_native_quit)

        def _quit(self, _sender=None):
            if self._native_quit_requested or self._shutdown_timer is not None:
                return
            self.shutdown()
            if self._worker is not None and self._worker.is_alive():
                # Do not terminate Cocoa or freeze the menu while the worker
                # is still reaping its child. Only this completion timer lives.
                self._shutdown_timer = rumps.Timer(self._complete_quit, 0.1)
                self._shutdown_timer.start()
            else:
                self._complete_quit()

        def _complete_quit(self, _timer=None):
            if self._native_quit_requested or (self._worker is not None and self._worker.is_alive()):
                return
            # The cooperative path never waits for a live worker in Cocoa.
            # If cleanup is refused or fails twice, report the residue and
            # still allow exit, since the worker itself has already finished.
            self._finish_exit()
            if not self._worker_finished:
                return
            self._native_quit_requested = True
            rumps.quit_application()

        def _before_native_quit(self):
            # rumps emits before_quit from applicationWillTerminate, a
            # notification that cannot veto or defer native termination.
            self._native_quit_requested = True
            self._finish_exit()

        def _finish_exit(self):
            complete = self.finish_shutdown()
            if not complete and self._cleanup_retryable:
                complete = self.finish_shutdown()
            return complete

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

        def finish_shutdown(self):
            """Complete ownership cleanup, with at most two attempts on I/O errors."""
            self.shutdown()
            if not self._worker_finished:
                # Called from before_quit or after the event loop has returned.
                # The menu path has already checked for a finished worker.
                if not wait_for_query_worker(getattr(self, "_worker", None)):
                    return False
                self._worker_finished = True
            if self._shutdown_timer is not None:
                self._shutdown_timer.stop()
            if self._cleanup_status == "complete":
                return True
            if (self._cleanup_status in ("running", "refused")
                    or self._cleanup_attempts >= 2
                    or (self._cleanup_status == "failed" and not self._cleanup_retryable)):
                return False
            self._cleanup_attempts += 1
            self._cleanup_status = "running"
            self._cleanup_retryable = False
            try:
                if self._exit_cleanup is not None:
                    self._exit_cleanup()
            except TemporaryCleanupRefused as error:
                self._cleanup_status = "refused"
                print(f"Quota Panel: limpeza recusada por segurança: {error}", file=sys.stderr)
            except Exception as error:
                self._cleanup_status = "failed"
                # Only TemporarySession.cleanup can safely retry an I/O
                # error by revalidating its ownership marker. Repeating a
                # failed descriptor close cannot establish that the first
                # close succeeded and may risk a reused descriptor.
                self._cleanup_retryable = (self._temporary_mode and isinstance(error, OSError)
                                           and self._cleanup_attempts < 2)
                print(f"Quota Panel: limpeza incompleta: {error}", file=sys.stderr)
            else:
                self._cleanup_status = "complete"
            return self._cleanup_status == "complete"


else:
    class QuotaPanel:
        def __init__(self):
            raise RuntimeError("rumps is required on macOS")


def main():
    lock = InstanceLock()
    try:
        acquired = lock.acquire_for_startup(timeout=2)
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
    result = 0
    cleanup_complete = False
    try:
        try:
            import rumps as _rumps
        except ImportError:
            raise RuntimeError("rumps é necessário no macOS")

        def request_shutdown(_signum, _frame):
            if app is not None:
                app.request_shutdown()
            else:
                raise SystemExit(0)

        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, request_shutdown)
        app = QuotaPanel()
        app._exit_cleanup = lock.release
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().setActivationPolicy_(1)
        except ImportError:
            pass
        result = app.run() or 0
    finally:
        try:
            if app is not None and hasattr(app, "_finish_exit"):
                cleanup_complete = app._finish_exit()
            else:
                # Startup failed or a non-native test double returned. The
                # caller still owns the lock, and may release it only once
                # the worker has finished.
                try:
                    if app is not None:
                        app.shutdown()
                finally:
                    if wait_for_query_worker(getattr(app, "_worker", None)):
                        lock.release()
                        cleanup_complete = True
        finally:
            for signum, handler in previous_handlers.items():
                try:
                    signal.signal(signum, handler)
                except (OSError, ValueError):
                    pass
    return result or (0 if cleanup_complete else 1)
