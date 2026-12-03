# -*- mode: python ; coding: utf-8 -*-
import os
import re
from pathlib import Path

root = Path(SPECPATH).parent
entry = root / "lan_remote.py"
version = re.search(r'^APP_VERSION = "([^"]+)"$', entry.read_text(encoding="utf-8"), re.M)[1]

analysis = Analysis(
    [str(entry)],
    pathex=[str(root)],
    datas=[
        (str(root / "web" / "index.html"), "web"),
        (str(root / "assets" / "lan-remote-icon.png"), "assets"),
    ],
    hiddenimports=["webview.platforms.cocoa"],
    excludes=["tkinter", "PIL.ImageTk", "windows_abi", "dxcam", "simplejpeg", "numpy"],
)
exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="LAN Remote",
    console=False,
    upx=False,
    codesign_identity=os.environ.get("MACOS_CODESIGN_IDENTITY") or None,
)
bundle_contents = COLLECT(exe, analysis.binaries, analysis.datas, name="LAN Remote", upx=False)
app = BUNDLE(
    bundle_contents,
    name="LAN Remote.app",
    icon=str(root / "assets" / "lan-remote-icon.png"),
    bundle_identifier="com.empk1019.lan-remote",
    version=version,
    info_plist={
        "CFBundleVersion": version,
        "CFBundleDisplayName": "LAN Remote",
        "CFBundleDevelopmentRegion": "zh_CN",
        "LSApplicationCategoryType": "public.app-category.utilities",
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSLocalNetworkUsageDescription": "发现同一局域网内的电脑，并连接到您选定的设备。",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    },
)
