from pathlib import Path
import sys

PACKAGE_ROOT = Path(__file__).resolve().parent
IS_FROZEN = getattr(sys, "frozen", False)
PROJECT_ROOT = Path(sys.executable).resolve().parent if IS_FROZEN else PACKAGE_ROOT.parent
RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", PACKAGE_ROOT.parent))
QML_DIR = RESOURCE_ROOT / "unipus_helper" / "qml" if IS_FROZEN else PACKAGE_ROOT / "qml"
