# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec — headless ``opcua-wb-export`` bundle (one folder, console).

Build from the repository root:

    uv run --with pyinstaller==6.22.3 pyinstaller --noconfirm --clean \
        --distpath dist/pyinstaller --workpath build/pyinstaller \
        packaging/opcua-wb-export.spec

Qt is excluded entirely: ``opcua_workbench.cli_export`` is a thin front end over
``WorkbenchService`` and the exporters, not a second implementation, and it
never imports PySide6. That is the point of having this bundle — an address
space can be downloaded and exported on a machine with no display server.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
NAME = "opcua-wb-export"

datas = collect_data_files("asyncua")
# importlib.metadata reads this at run time to report the application version;
# without it a frozen build would fall back to "0.0.0+unknown".
datas += copy_metadata("opcua-workbench")
hiddenimports = collect_submodules("asyncua")

EXCLUDES = ["tkinter", "PySide6"]

a = Analysis(
    [str(ROOT / "packaging" / "launchers" / "opcua_wb_export_main.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=NAME,
)
