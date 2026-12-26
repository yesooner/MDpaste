"""Run only the configuration routines, never the application or user's home."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows launchers required")
class PortableConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = cls.enterClassContext(tempfile.TemporaryDirectory(prefix="mdpaste-launcher-"))
        cls.launcher = ROOT / "MdPaste-portable-launcher.exe"
        if os.environ.get("MDPASTE_TEST_EMBEDDED_ONLY") != "1":
            cls.launcher = Path(cls.work) / cls.launcher.name
            compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            subprocess.run([
                compiler, "/nologo", "/target:winexe", "/out:" + str(cls.launcher),
                "/reference:System.Web.Extensions.dll", "/reference:System.Windows.Forms.dll",
                ROOT / "tools/MdPastePortableLauncher.cs",
            ], check=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
        if not cls.launcher.is_file():
            raise AssertionError("Portable launcher not found")

    def configure(self, home, native, success):
        # Use a separate process for the launcher's process-wide environment.
        routine = (
            "$asm = [Reflection.Assembly]::LoadFile($env:MDPASTE_TEST_LAUNCHER)\n"
            "$method = $asm.GetType('MdPastePortableLauncher').GetMethod("
            "'ConfigurePortableHome', [Reflection.BindingFlags]'Static,NonPublic')\n"
            "$method.Invoke($null, @($env:MDPASTE_TEST_DIR))"
        ) if native else "& $env:MDPASTE_TEST_SCRIPT -HomeDir $env:MDPASTE_TEST_DIR"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", "$ErrorActionPreference = 'Stop'\n" + routine],
            env=dict(os.environ, MDPASTE_TEST_LAUNCHER=str(self.launcher), MDPASTE_TEST_DIR=str(home),
                     MDPASTE_TEST_SCRIPT=str(ROOT / "portable-config.ps1")),
            capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr[:600])

    def test_migration_and_bad_files_with_both_launchers(self):
        for native in (True, False):
            with self.subTest(native=native):
                folder = Path(self.work) / ("原生 启动" if native else "兼容 启动")
                config = folder / "portable-data/Roaming/PasteMD/config.json"
                config.parent.mkdir(parents=True)
                pandoc = folder / "_internal/pandoc/pandoc.exe"
                pandoc.parent.mkdir(parents=True)
                pandoc.touch()
                marker = config.with_name(".portable-home")
                for original in (b"[]", b'{"broken":', b"\xff\xfe"):
                    config.write_bytes(original)
                    self.configure(folder, native, False)
                    self.assertEqual(config.read_bytes(), original)
                    self.assertFalse(marker.exists())
                for encoding in ("utf-8-sig", "utf-8"):
                    config.write_bytes('{"hotkey":"中文","fix_single_dollar_block":false}'.encode(encoding))
                    self.configure(folder, native, True)
                    raw = config.read_bytes()
                    self.assertEqual(raw.startswith(b"\xef\xbb\xbf"), encoding == "utf-8-sig")
                    settings = json.loads(raw)
                    self.assertEqual(settings["hotkey"], "中文")
                    self.assertIs(settings["fix_single_dollar_block"], False)
                    self.assertEqual(Path(settings["pandoc_path"]), pandoc)
                    self.assertEqual(Path(marker.read_text(encoding="utf-8")), folder)
                    self.assertFalse(list(config.parent.glob("*.pending*")))
