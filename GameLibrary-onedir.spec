# -*- mode: python ; coding: utf-8 -*-
import os
import sys as _sys
from PyInstaller.utils.hooks import (collect_data_files, collect_dynamic_libs,
                                     collect_submodules)

# NOTE: build with reportlab==4.2.5. Bundles built with reportlab 5.x are
# blocked at launch by Windows Smart App Control (code-integrity policy)
# on this machine, while the 4.2.5 bundle starts fine.
#
# UI: gamelibrary_app.py (pywebview -> Edge WebView2 via WinForms/pythonnet),
# frontend sources in web/ (vanilla HTML/CSS/JS). The classic Tk window stays
# available with --classic, and the CLI (--scan ...) works as before.
#
# Closed-source hardening: the web UI is NOT shipped as loose files. Before
# Analysis this spec calls webbundle.ensure_bundles(ROOT) (same code as
# tools/pack_web.py) to inline web/index.html + app.css + app.js (+ logo and
# format icons as data URIs) into build/web_bundles/webbundle.bin,
# compressed with zlib and encrypted; only that bundle ships. Raw web/ files
# stay out of the build. Python is compiled with optimize=2 (no docstrings or
# asserts). assets/ (logo.ico, logo.png, assets_about.png) still ships for the
# classic Tk window and window icon.

# Paths are resolved from this spec file so the repo can live anywhere.
ROOT = os.path.abspath(SPECPATH)
PKG_VIEWER = os.path.join(os.path.dirname(ROOT), 'pkg-viewer')
if ROOT not in _sys.path:
    _sys.path.insert(0, ROOT)
import webbundle as _webbundle  # noqa: E402

# Build a fresh encrypted UI bundle before Analysis (so plain
# `python -m PyInstaller GameLibrary-onedir.spec` works without a separate step).
_WEB_BUNDLES = _webbundle.ensure_bundles(ROOT)

hiddenimports = []
hiddenimports += ['updater', 'webbundle']
hiddenimports += collect_submodules('PIL')
hiddenimports += collect_submodules('reportlab')
# pywebview bridge + pythonnet/CLR used to host the WebView2 control
hiddenimports += collect_submodules('webview')
hiddenimports += ['clr', 'pythonnet', 'clr_loader']

datas = [
    (os.path.join(ROOT, 'assets'), 'assets'),
    (str(_WEB_BUNDLES['main']), '.'),
]
# pywebview runtime pieces: JS bridge files, WinForms/WebView2 .NET assemblies
# and the native WebView2Loader (the installed pywebview PyInstaller hook also
# contributes these; listing them explicitly keeps the bundle self-contained).
datas += collect_data_files('webview', subdir='js')
datas += collect_data_files('webview', subdir='lib', include_py_files=False)
binaries = collect_dynamic_libs('webview') + collect_dynamic_libs('clr_loader')

a = Analysis(
    [os.path.join(ROOT, 'gamelibrary_app.py')],
    pathex=[ROOT, PKG_VIEWER],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=2,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='GameLibrary',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[os.path.join(ROOT, 'assets', 'logo.ico')],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='GameLibrary-1.0.0-Folder',
)
