# SPDX-License-Identifier: GPL-2.0-or-later
import argparse
import importlib
import sys
from pathlib import Path

from .temporary_runner import run_temporary


def run():
    parser = argparse.ArgumentParser(description="Quota Panel para macOS")
    parser.add_argument(
        "--temporary", action="store_true",
        help="inicia uma sessão temporária isolada com cotas simuladas",
    )
    parser.add_argument(
        "--smoke-test", action="store_true", help=argparse.SUPPRESS,
    )
    args = parser.parse_args()
    if args.smoke_test:
        return smoke_test_bundle()
    if args.temporary:
        return run_temporary()
    from .app import main
    return main()


def smoke_test_bundle():
    """Import the frozen runtime without opening UI or touching user data."""
    if not getattr(sys, "frozen", False):
        return 2
    executable = Path(sys.executable).resolve()
    bundle = executable.parents[2]
    resource_root = Path(getattr(sys, "_MEIPASS", "")).resolve()
    if not resource_root.exists() or not resource_root.is_relative_to(bundle):
        return 2
    from .config import config_path
    settings = config_path().resolve()
    if settings.is_relative_to(bundle):
        return 2
    for module_name in (
        "rumps", "AppKit", "Foundation", "quota_panel.app",
        "quota_panel.settings_window", "quota_panel.temporary",
    ):
        importlib.import_module(module_name)
    return 0


if __name__ == "__main__":
    sys.exit(run())
