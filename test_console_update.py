"""Exercise the update command with a private console and a local stand-in for sync.cmd."""
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from console_test_support import EXE


class ConsoleUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="тест обновления ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.exe = self.root / "build" / EXE.name
        self.exe.parent.mkdir()
        shutil.copyfile(EXE, self.exe)
        self.data = self.root / "data"
        self.data.mkdir()
        self.database = self.data / "demonlist.sqlite3"
        self.fixture(self.data / "fresh.sqlite3", "AfterSync")

    def fixture(self, path, name):
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            db.execute("INSERT INTO levels VALUES(1,1,?,1,NULL,'now')", (name,))
            db.execute("INSERT INTO players(nickname,first_seen) VALUES('Tester','now')")

    def console(self, commands, *, fail=False, file=None):
        script = (
            '@echo off\n'
            'echo %*>>calls.txt\n'
            'if not "%~1"=="--refresh" if not "%~1"=="--partial" exit /b 2\n'
        )
        script += 'exit /b 7\n' if fail else 'copy /y data\\fresh.sqlite3 data\\demonlist.sqlite3 >nul\n'
        (self.root / "sync.cmd").write_text(script, encoding="ascii")
        result = subprocess.run(
            [self.exe, file] if file else [self.exe], cwd=self.exe.parent,
            input=commands + "exit\n", encoding="utf-8", capture_output=True, timeout=12,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout + result.stderr

    def test_refresh_from_level_reopens_database(self):
        self.fixture(self.database, "BeforeSync")
        output = self.console("#1\nupdate\n#1\n")
        self.assertIn("BeforeSync", output)
        self.assertIn("AfterSync", output)
        self.assertIn("Update complete.", output)
        self.assertEqual((self.root / "calls.txt").read_text().splitlines(), ["--refresh"])

    def test_initial_download_home_and_profile(self):
        output = self.console("update\nupdate\n@1\nupdate\n#1\n")
        self.assertIn("Tester", output)
        self.assertIn("AfterSync", output)
        self.assertEqual((self.root / "calls.txt").read_text().splitlines(), ["--refresh"] * 3)

    def test_partial_update_from_the_level_card(self):
        self.fixture(self.database, "BeforeSync")
        output = self.console("#1\nupdate partial\n#1\n")
        self.assertIn("BeforeSync", output)
        self.assertIn("AfterSync", output)
        self.assertEqual((self.root / "calls.txt").read_text().splitlines(), ["--partial"])

    def test_failed_update_returns_to_search(self):
        self.fixture(self.database, "BeforeSync")
        output = self.console("update\n#1\n", fail=True)
        self.assertIn("Update incomplete.", output)
        self.assertNotIn("Update complete.", output)
        self.assertIn("BeforeSync", output)

    def test_custom_file_does_not_refresh_project(self):
        output = self.console("update\n#1\n", file=self.data / "fresh.sqlite3")
        self.assertIn("Updates apply only to project data", output)
        self.assertFalse((self.root / "calls.txt").exists())
