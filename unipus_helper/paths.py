from pathlib import Path
import os
import sys

PACKAGE_ROOT = Path(__file__).resolve().parent
IS_FROZEN = getattr(sys, "frozen", False)
PROJECT_ROOT = Path(sys.executable).resolve().parent if IS_FROZEN else PACKAGE_ROOT.parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", PACKAGE_ROOT.parent))
QML_DIR = RESOURCE_ROOT / "unipus_helper" / "qml" if IS_FROZEN else PACKAGE_ROOT / "qml"

APP_DATA_NAME = "UnipusAI-Helper"


def app_data_dir(*parts: str) -> Path:
    """用户级数据目录（%LOCALAPPDATA%/UnipusAI-Helper/...），重新打包或替换程序文件夹都不会被清掉。

    没有 LOCALAPPDATA（非 Windows）时退回程序目录。只返回路径，不负责创建。
    """
    local_appdata = os.environ.get("LOCALAPPDATA")
    root = Path(local_appdata) / APP_DATA_NAME if local_appdata else PROJECT_ROOT
    return root.joinpath(*parts)
