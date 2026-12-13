# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import os
import sys


BUILD_DIR = Path(SPECPATH).resolve()
MACOS_DIR = BUILD_DIR.parent
REPOSITORY = MACOS_DIR.parent
sys.path.insert(0, str(MACOS_DIR))

from quota_panel import __version__


target_arch = os.environ.get("QUOTA_PANEL_TARGET_ARCH")
if target_arch not in ("arm64", "x86_64"):
    raise SystemExit("QUOTA_PANEL_TARGET_ARCH deve ser arm64 ou x86_64")

a = Analysis(
    [str(BUILD_DIR / "entrypoint.py")],
    pathex=[str(MACOS_DIR)],
    binaries=[],
    datas=[
        (str(REPOSITORY / "LICENSE"), "."),
        (str(BUILD_DIR / "THIRD-PARTY-NOTICES.txt"), "."),
    ],
    hiddenimports=["rumps", "AppKit", "Foundation", "objc"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Quota Panel",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=target_arch,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Quota Panel",
)
app = BUNDLE(
    coll,
    name="Quota Panel.app",
    bundle_identifier="io.github.kassio8.quota-panel",
    version=__version__,
    info_plist={
        "NSPrincipalClass": "NSApplication",
        "CFBundleName": "Quota Panel",
        "CFBundleDisplayName": "Quota Panel",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
    },
)
