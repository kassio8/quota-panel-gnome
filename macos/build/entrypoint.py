# SPDX-License-Identifier: GPL-2.0-or-later
"""Stable PyInstaller entry point for the menu-bar application."""

from quota_panel.__main__ import run


if __name__ == "__main__":
    raise SystemExit(run())
