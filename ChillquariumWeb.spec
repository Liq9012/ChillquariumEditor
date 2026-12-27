# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：网页版单文件 exe（pywebview 内嵌窗口）。"""
from importlib.metadata import distribution
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [
    ("web/static/" + name, "web/static")
    for name in ("app.js", "index.html", "style.css")
] + [
    ("web/static/img/" + name, "web/static/img")
    for name in ("greatwave.webp", "clownfish.png")
]
# 依赖自带的许可随二进制分发。
datas += [("LICENSE", "notices/editor"), ("THIRD_PARTY.md", "notices")]
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.exists():
    datas.append((str(python_license), "notices/python"))
for name in ("Pillow", "bottle", "cffi", "pycparser", "typing_extensions"):
    dist = distribution(name)
    for item in dist.files or []:
        if item.name.lower().startswith(("license", "copyright")):
            datas.append((str(dist.locate_file(item)), "notices/" + name))
binaries = []
hiddenimports = [
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.win32",
    "bottle",
]

for pkg in ("webview", "clr_loader", "pythonnet"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

hiddenimports += collect_submodules("pythonnet")

a = Analysis(
    ["web/launcher.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "numpy", "pandas", "matplotlib", "scipy", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Chillquarium存档修改器",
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
    icon=["assets/app.ico"],
)
