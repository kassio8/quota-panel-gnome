# SPDX-License-Identifier: GPL-2.0-or-later
"""Select the real or synthetic quota source without changing either protocol."""

from .config import saved_codex_path_file
from .locator import find_codex
from .quota_core import query_quota


def query_app_quota(settings, *, simulator=None, simulation_state="ok", delay=0,
                    temporary=False, cancel_event=None):
    if simulator is not None:
        return simulator.query(state=simulation_state, delay=delay)
    saved_path = None if temporary else saved_codex_path_file()
    binary = find_codex(settings.codex_path, saved_path_file=saved_path)
    return query_quota(binary, cancel_event=cancel_event)
