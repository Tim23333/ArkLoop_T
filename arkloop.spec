# -*- mode: python ; coding: utf-8 -*-
import os, maa
from PyInstaller.utils.hooks import (
    collect_submodules, collect_data_files, copy_metadata, collect_delvewheel_libs_directory,
)

maa_pkg_dir = os.path.dirname(maa.__file__)
# Bundle the maa package directory wholesale.  PyInstaller picks up the .py
# files into PYZ on its own, but the top-level DLLs (MaaFramework.dll,
# MaaAdbControlUnit.dll, DirectML.dll, ...) and bin/agent subdirs need to be
# copied as datas — there's no built-in hook for maa.
maa_datas = [(maa_pkg_dir, 'maa')]
maa_hiddenimports = collect_submodules('maa')

hiddenimports = []
hiddenimports += collect_submodules('webview')
hiddenimports += collect_submodules('clr_loader')
hiddenimports += ['pythonnet']
hiddenimports += maa_hiddenimports
# websocket-client (the `websocket` module) loads many submodules lazily
# (websocket._app, websocket._core, websocket._abnf, ...); collect them so the
# WS time source works in the frozen bundle.
hiddenimports += collect_submodules('websocket')
# NumPy 2.x 需要显式收集 _core 子模块，否则打包后会报
# No module named 'numpy._core._exceptions' 等 C-ext 导入错误。
hiddenimports += collect_submodules('numpy._core')
hiddenimports += collect_submodules('numpy.lib')
# Torch lives in dependencies/gpu instead of the PyInstaller graph. Its
# top-level import dynamically loads these standard-library helpers.
hiddenimports += [
    'collections.abc',
    'heapq',
    'linecache',
    'locale',
    'pickletools',
    'posixpath',
    'timeit',
    'traceback',
    'warnings',
    'weakref',
]

datas = [
    ('docs/ArkLoop-MCP.md', 'docs'),
    ('ui/package.json',     'ui'),
    ('ui/dist',             'ui/dist'),
    ('resource',            'resource'),
    ('hook',                'hook'),
    ('config.example.json', '.'),
    ('src/maa/nodes',                  'src/maa/nodes'),    # MAA pipeline + OCR model weights
    ('src/maa/prts_plus_override.json', 'src/maa'),         # project-specific ROI overrides
] + maa_datas + collect_data_files('pyopencl', includes=['cl/**']) + copy_metadata('pyopencl') + copy_metadata('pytools')
datas, binaries = collect_delvewheel_libs_directory('pyopencl', datas=datas)
runtime_hooks = []

import runpy
windows_version = runpy.run_path("tools/windows_version.py")["windows_version"]

a = Analysis(
    ['scripts/arkloop_webview.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=runtime_hooks,
    # Optional CUDA Torch is installed next to the app by the dependency
    # installer.  Never collect it from the build virtual environment.
    excludes=['torch'],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='ArkLoop',
    version=windows_version('ArkLoop'),
    icon='icon.ico',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
# Keep stdio separate from the windowed desktop and isolate the UAC helper.
# Each executable has its own Python graph but shares the onedir runtime.
def companion(script, name, *, console=False, datas=None, hiddenimports=None):
    graph = Analysis(
        [script], pathex=['.'], datas=datas or [], hiddenimports=hiddenimports or [],
        excludes=['torch', 'webview', 'numpy', 'maa', 'cv2', 'ark_emulator'],
    )
    binary = EXE(
        PYZ(graph.pure), graph.scripts, [], exclude_binaries=True,
        name=name, version=windows_version(name), icon='icon.ico', console=console, upx=False,
    )
    return binary, graph.binaries, graph.datas


mcp = companion(
    'scripts/arkloop_mcp.py', 'ArkLoopMCP', console=True,
    datas=copy_metadata('mcp') + collect_data_files('jsonschema_specifications')
          + [('tools/forecast_worker.py', 'tools')],
    hiddenimports=['anyio._backends._asyncio'],
)
helper = companion('scripts/pc_message_helper.py', 'ArkLoopInputHelper')

coll = COLLECT(
    exe, a.binaries, a.datas, *mcp, *helper,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='ArkLoop',
)

# Copy user-facing helper files to the package root (next to ArkLoop.exe).
# datas with dest '.' land in _internal/ in PyInstaller 6.x, so these must
# be copied separately after COLLECT.
import shutil as _shutil
_dist_root = os.path.join(DISTPATH, 'ArkLoop')
_shutil.copy('docs/ArkLoop-MCP.md', _dist_root)
# Only ship runtime instructions here. The repository AGENTS.md is for developers.
for _name in ('README.md', 'AGENTS.md'):
    _shutil.copy('docs/package-entry.md', os.path.join(_dist_root, _name))
for _f in ['list_mumu_windows.cmd', 'HOWTOUSE.md', 'PRTS+键鼠方案示例.json']:
    if os.path.isfile(_f):
        _shutil.copy(_f, os.path.join(_dist_root, _f))

# Copy sample timeline to timelines/ so it's available on first launch.
import pathlib as _pathlib
_tl_dir = _pathlib.Path(_dist_root) / 'timelines'
_tl_dir.mkdir(exist_ok=True)
if os.path.isfile('sample1-7.json'):
    _shutil.copy('sample1-7.json', _tl_dir / 'sample1-7.json')
