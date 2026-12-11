# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：生成 macOS .app。

要点：
  * 资源目录必须按 "app/resources" 打进包内，与 app/core/paths.py 里
    `bundle_root()/app/resources` 的查找方式对应，否则产品图会找不到。
  * LSUIElement=True 让应用以菜单栏常驻（Accessory）运行，不出现 Dock 图标，
    与代码里的 setActivationPolicy(1) 保持一致。
  * 排除未使用的 Qt 子模块（WebEngine/Pdf/Qml/Network 等），避免把整套 Qt
    拖进包里。

打包：python3 -m PyInstaller 2.4G-Battery-Check.spec --noconfirm --clean
产物：dist/2.4G Battery Check.app
"""

APP_NAME = "2.4G Battery Check"
BUNDLE_ID = "com.vgn.2gbatterychk"


def _read_version() -> str:
    """版本号只认 app/core/paths.py 里的 APP_VERSION，不再在这里另写一份。

    从源码里抠一行常量（而不是 import 模块）：spec 由 PyInstaller 在自己的
    进程里执行，sys.path 不一定能找到项目根，直接 import 有可能把打包搞崩；
    正则读文件没有这个风险，读不到就退回下面那个兜底值。
    """
    import os
    import re
    try:
        path = os.path.join(SPECPATH, "app", "core", "paths.py")   # noqa: F821
        with open(path, encoding="utf-8") as fh:
            hit = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', fh.read(), re.M)
        if hit:
            return hit.group(1)
    except OSError:
        pass
    return "1.0.15"


VERSION = _read_version()

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[("app/resources", "app/resources")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "unittest",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtWebChannel",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtSvg",          # 图标全部由 QPainter 绘制，不读 SVG
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,           # 不弹终端窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="build/app.icns",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)

app = BUNDLE(
    coll,
    name=f"{APP_NAME}.app",
    icon="build/app.icns",
    bundle_identifier=BUNDLE_ID,
    info_plist={
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "11.0",
        # 菜单栏常驻应用：不占 Dock、不参与 Cmd+Tab
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
        # HID 访问不需要额外权限声明；IIC 设备枚举走 IOKit 公共接口
        "NSHumanReadableCopyright": "macOS port of 2.4G Battery Check",
    },
)
