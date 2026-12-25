"""Offline smoke test of the actual ZIP without system Python or build tools on PATH."""
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from package_windows import PACKAGE


# Replace only the HTTP boundary in the disposable copy. Exercise the real scripts,
# pagination, exports, SQLite import and reopening the database from console.cmd.
FIXTURE = '''
import json
from unittest.mock import Mock

def fetch(conn, path, headers):
    level = dict(id=1, name="Straße", level_id=1234, position=1)
    global_level = dict(id=1, name="Straße", placement=1, ingame_id=1234,
                        verifier=dict(user_id=1, username="Tester"), verification_url="abcdefghijk")
    if conn.host == "api.demonlist.org":
        data = {
            "/level/classic/list": dict(levels=[global_level] if "offset=0" in path else []),
            "/level/classic/record/list": dict(records=[], total_count=0, completed_count=0),
            "/user/get": dict(country="Unknown"),
            "/level/classic/time_machine/date/list": dict(dates=[]),
        }[path.split("?")[0]]
        result = dict(message="success", data=data)
    else:
        result = {
            "/v2/api/aredl/levels": [level],
            "/v2/api/aredl/levels/1": dict(level, verifications=[]),
            "/v2/api/aredl/levels/1/records": dict(count=0, page=1, pages=1, data=[]),
            "/api/v2/demons/listed/": [level],
            "/api/v2/demons/1/": dict(data=dict(level, records=[], verifier=None)),
        }[path.split("?")[0]]
    response = Mock(status=200)
    response.read.return_value = json.dumps(result).encode()
    response.getheader.side_effect = lambda k, default=None: default
    return response
'''


def check(package=PACKAGE):
    with tempfile.TemporaryDirectory(prefix="Проверка ZIP ") as folder:
        with zipfile.ZipFile(package) as archive:
            archive.extractall(folder)
        root = Path(folder) / "DemonlistTracker"
        system = Path(os.environ["SystemRoot"]) / "System32"
        env = dict(os.environ, PATH=str(system), PYTHONHOME="missing", PYTHONPATH="missing")

        def run(cmd, text=""):
            result = subprocess.run(cmd, cwd=root, env=env, input=text, encoding="utf-8",
                                    errors="replace", capture_output=True, timeout=20)
            if result.returncode:
                raise RuntimeError(f"{cmd}: {result.stdout} {result.stderr}")
            return result.stdout

        def batch(cmd, text=""):
            return run([system / "cmd.exe", "/d", "/c", *cmd.split()], text)

        if (root / "data").exists():
            raise ValueError("Unexpected data in portable package")
        run([root / "runtime/python.exe", "-X", "utf8", "-c",
             "import api_http, sync, sqlite3; assert api_http.native is not None"])
        assert "No local data" in batch("console.cmd", "exit\n")
        assert "--refresh" in batch("sync.cmd --help")
        assert "--positions" in batch("download.cmd --help")
        with (root / "api_http.py").open("a", encoding="utf-8") as file:
            file.write(FIXTURE)
        output = batch("console.cmd", "update\nSTRASSE\nvictors\nupdate\nexit\n")
        assert output.count("Update complete.") == 2 and "Tester" in output, output
        assert "Database ready" in batch("sync.cmd --offline")
        output = batch("console.cmd", "STRASSE\nvictors\nexit\n")
        assert "Straße" in output and "Tester" in output, output
        print("Portable startup, WinHTTP loading, first sync, refresh, offline import and search passed.")


if __name__ == "__main__":
    check()
