from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


root = Path(SPECPATH)
dist_name = os.environ.get("UNIPUS_DIST_NAME", "UnipusAI-Helper")
datas = [(str(root / "unipus_helper" / "qml"), "unipus_helper/qml")]
datas += collect_data_files("whisper")
datas += copy_metadata("openai-whisper")
datas += copy_metadata("torch")
datas += copy_metadata("tiktoken")
hiddenimports = ["PySide6.QtQuick", "PySide6.QtSvg", "tiktoken_ext.openai_public",
                 "UnipusAI_Helper", "scripts.smoke_test_frozen"]
hiddenimports += collect_submodules("whisper")
hiddenimports += collect_submodules("selenium.webdriver.chrome")


analysis = Analysis(
    [str(root / "unipus_helper" / "startup_splash.py")],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(analysis.pure)

executable = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name=dist_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

collection = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name=dist_name,
)
