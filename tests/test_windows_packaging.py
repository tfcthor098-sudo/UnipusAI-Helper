import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from unipus_helper import paths
from unipus_helper.environment_checker import EnvironmentChecker


class WindowsPackagingTests(unittest.TestCase):
    def test_frozen_paths_separate_installation_from_bundled_resources(self):
        original_paths = (
            paths.IS_FROZEN,
            paths.PROJECT_ROOT,
            paths.RESOURCE_ROOT,
            paths.QML_DIR,
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            executable = root / "dist" / "UnipusAI-Helper.exe"
            bundle = root / "dist" / "_internal"
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(executable)), \
                    patch.object(sys, "_MEIPASS", str(bundle), create=True):
                frozen_paths = importlib.reload(paths)
                self.assertEqual(frozen_paths.PROJECT_ROOT, executable.parent)
                self.assertEqual(frozen_paths.RESOURCE_ROOT, bundle)
                self.assertEqual(frozen_paths.QML_DIR, bundle / "unipus_helper" / "qml")

        paths.IS_FROZEN, paths.PROJECT_ROOT, paths.RESOURCE_ROOT, paths.QML_DIR = original_paths

    def test_build_spec_collects_runtime_dependencies_and_creates_onedir_gui(self):
        root = Path(__file__).resolve().parents[1]
        spec = (root / "UnipusAI-Helper.spec").read_text(encoding="utf-8")
        build_script = (root / "build_windows.ps1").read_text(encoding="utf-8")
        smoke_test = (root / "scripts" / "smoke_test_frozen.py").read_text(encoding="utf-8")

        self.assertIn('"tiktoken_ext.openai_public"', spec)
        self.assertIn('collect_data_files("whisper")', spec)
        self.assertIn('collect_submodules("whisper")', spec)
        self.assertIn('collect_submodules("selenium.webdriver.chrome")', spec)
        self.assertIn('copy_metadata("openai-whisper")', spec)
        self.assertIn("PySide6.QtWidgets import QApplication", (root / "unipus_helper" / "native_ui.py").read_text(encoding="utf-8"))
        self.assertIn("console=False", spec)
        self.assertIn("COLLECT(", spec)
        self.assertIn("download.pytorch.org/whl/cpu", build_script)
        self.assertIn("--smoke-test", build_script)
        self.assertIn("$SmokeResult.selenium_chrome", build_script)
        self.assertIn("$SmokeResult.low_score_redo", build_script)
        self.assertIn('Join-Path $DistributionDirectory "logs"', build_script)
        self.assertIn("QQmlComponent.Status.Ready", smoke_test)
        self.assertIn("import torch", smoke_test)
        self.assertIn("import whisper", smoke_test)
        self.assertIn("from selenium.webdriver.chrome.options import Options", smoke_test)
        self.assertIn('findChild(QQuickItem, "selectLowScore")', smoke_test)
        self.assertIn('report["low_score_redo"]', smoke_test)
        self.assertIn('report["single_instance"]', smoke_test)
        self.assertIn("QTimer", (root / "unipus_helper" / "startup_splash.py").read_text(encoding="utf-8"))
        self.assertIn('startup_splash.py', spec)
        self.assertIn("$SmokeResult.single_instance", build_script)
        self.assertIn("$SmokeResult.startup_entry", build_script)

        self.assertIn("show_environment_help", (root / "unipus_helper" / "native_ui.py").read_text(encoding="utf-8"))
        self.assertIn("CREATE_NO_WINDOW", (root / "unipus_helper" / "environment_checker.py").read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt", "Windows console creation flags")
    def test_frozen_ffmpeg_probe_does_not_open_a_console(self):
        with patch.object(sys, "frozen", True, create=True), patch("subprocess.run") as run:
            run.return_value.stdout = "ffmpeg version 8.0\n"
            self.assertEqual(EnvironmentChecker()._get_ffmpeg_version("ffmpeg.exe"), "8.0")

        self.assertEqual(run.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    unittest.main()
