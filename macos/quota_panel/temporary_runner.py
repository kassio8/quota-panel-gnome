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

    def exit_on_signal(signum, _frame):
        raise SystemExit(128 + signum)

    try:
        for signum in (signal_api.SIGINT, signal_api.SIGTERM):
            previous_handlers[signum] = signal_api.signal(signum, exit_on_signal)
        app = app_factory(settings_path=session.config_path, simulated=True)
        return app.run()
    finally:
        cleanup_error = None
        if app is not None:
            try:
                app.shutdown()
            except Exception as error:
                cleanup_error = error
        try:
            session.cleanup()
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
