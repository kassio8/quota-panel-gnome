# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic quota results for isolated UI testing; never invokes the Codex CLI."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone


class SimulatedQuota:
    def __init__(self):
        self._refresh_count = 0
        self._cancelled = threading.Event()

    def query(self, *, state="ok", delay=0):
        if delay and self._cancelled.wait(delay):
            return {
                "status": "unavailable", "message": "Simulação encerrada.",
                "buckets": [], "simulation": True,
            }
        if self._cancelled.is_set():
            return {
                "status": "unavailable", "message": "Simulação encerrada.",
                "buckets": [], "simulation": True,
            }
        checked_at = int(time.time())
        if state == "error":
            return {
                "status": "error",
                "message": "Falha de consulta simulada para teste.",
                "buckets": [],
                "checkedAt": checked_at,
                "simulation": True,
            }
        if state != "ok":
            raise ValueError(f"Estado simulado desconhecido: {state}")

        cycle = self._refresh_count
        self._refresh_count += 1
        session_used = (37 + cycle * 7) % 101
        weekly_used = (64 + cycle * 5) % 101
        now = datetime.fromtimestamp(checked_at, tz=timezone.utc)
        five_hour_reset = int((now + timedelta(hours=2, minutes=18)).timestamp())
        weekly_reset = int((now + timedelta(days=3, hours=5)).timestamp())
        return {
            "status": "ok",
            "checkedAt": checked_at,
            "ordinaryUsageAllowed": True,
            "simulation": True,
            "buckets": [{
                "id": "codex",
                "name": "Codex (simulado)",
                "windows": [
                    {"durationMinutes": 300, "usedPercent": session_used,
                     "resetsAt": five_hour_reset},
                    {"durationMinutes": 10080, "usedPercent": weekly_used,
                     "resetsAt": weekly_reset},
                ],
            }],
        }

    def cancel(self):
        self._cancelled.set()
