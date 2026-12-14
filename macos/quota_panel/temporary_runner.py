# SPDX-License-Identifier: GPL-2.0-or-later
"""Entry point for the explicit, simulated temporary test session."""

from __future__ import annotations

import signal
import sys

from .temporary import TemporarySession


def run_temporary(*, app_factory=None, session_factory=TemporarySession, signal_api=signal):
    if app_factory is None:
        from .app import QuotaPanel
        app_factory = QuotaPanel

    session = session_factory()
    app = None
    previous_handlers = {}
    result = 0
    cleanup_complete = False

    def exit_on_signal(signum, _frame):
        if app is not None and hasattr(app, "request_shutdown"):
            app.request_shutdown()
        else:
            raise SystemExit(128 + signum)

    try:
        for signum in (signal_api.SIGINT, signal_api.SIGTERM):
            previous_handlers[signum] = signal_api.signal(signum, exit_on_signal)
        app = app_factory(settings_path=session.config_path, simulated=True)
        app._exit_cleanup = session.cleanup
        result = app.run()
    finally:
        cleanup_error = None
        try:
            if app is not None and hasattr(app, "_finish_exit"):
                # The app owns the retry budget. Never bypass its refusal or
                # retry cap with another direct session.cleanup() call.
                try:
                    cleanup_complete = app._finish_exit()
                except Exception as error:
                    cleanup_error = error
            else:
                # No app owns the session (e.g. initialization failed).
                if app is not None:
                    try:
                        app.shutdown()
                    except Exception as error:
                        cleanup_error = error
                try:
                    session.cleanup()
                    cleanup_complete = True
                except Exception as error:
                    cleanup_error = cleanup_error or error
        finally:
            for signum, handler in previous_handlers.items():
                try:
                    signal_api.signal(signum, handler)
                except (OSError, ValueError):
                    pass
        if cleanup_error is not None:
            print(f"Quota Panel: falha ao encerrar a sessão temporária: {cleanup_error}", file=sys.stderr)
        elif not cleanup_complete:
            print("Quota Panel: sessão temporária não foi integralmente removida.", file=sys.stderr)
    return result if cleanup_complete or result else 1
