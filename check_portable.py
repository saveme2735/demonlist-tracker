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
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

def fetch(conn, path, headers):
    url = urlsplit(path)
    query = parse_qs(url.query)
    partial = (Path(__file__).with_name("data") / "demonlist.sqlite3").exists()
    count = 102 if partial else 101
    level = dict(id=1, name="Straße", level_id=1234, position=1)
    global_level = dict(id=1, name="Straße", placement=1, ingame_id=1234,
                        verifier=dict(user_id=1, username="Tester"), verification_url="abcdefghijk")
    if url.path == "/level/classic/record/list":
        offset = int(query["offset"][0])
        assert not partial or offset >= 100, "A partial update repeated a Global page"
        rows = [dict(id=i, percent=100,
                     user=dict(id=2 if i < 101 else 3, username="Runner" if i < 101 else "NewGlobal",
                               country="Unknown")) for i in range(offset, min(offset + 50, count))]
        result = dict(message="success", data=dict(records=rows, total_count=count, completed_count=count))
    elif url.path.endswith("/aredl/levels/1/records"):
        page = int(query["page"][0])
        assert not partial or page >= 2, "A partial update repeated an AREDL page"
        start = (page - 1) * 100
        rows = [dict(id=i, submitted_by=dict(id="5", username="AredlRunner", country=840))
                for i in range(start, min(start + 100, count))]
        result = dict(count=count, page=page, pages=2, data=rows)
    elif conn.host == "api.demonlist.org":
        data = {
            "/level/classic/list": dict(levels=[global_level] if "offset=0" in path else []),
            "/user/get": dict(country="Unknown"),
            "/level/classic/time_machine/date/list": dict(dates=[]),
        }[url.path]
        result = dict(message="success", data=data)
    else:
        records = [dict(id=i, player=dict(id=i, name=f"PointerRunner{i}"),
                        progress=100, status="approved", demon=dict(id=1))
                   for i in range(100, 102 if partial else 101)]
        result = {
            "/v2/api/aredl/levels": [level],
            "/v2/api/aredl/levels/1": dict(level, verifications=[]),
            "/api/v2/demons/listed/": [level],
            "/api/v2/demons/1/": dict(data=dict(level, records=records, verifier=None)),
            "/api/v1/records/": records,
        }[url.path]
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
        assert "--partial" in batch("sync.cmd --help")
        assert "--positions" in batch("download.cmd --help")
        with (root / "api_http.py").open("a", encoding="utf-8") as file:
            file.write(FIXTURE)
        output = batch("console.cmd", "update\nSTRASSE\nvictors\nupdate partial\nexit\n")
        assert output.count("Update complete.") == 2 and "Tester" in output, output
        assert "1 new records, 0 full level scans" in output, output
        assert "Database ready" in batch("sync.cmd --offline")
        output = batch("console.cmd", "STRASSE\nvictors\nexit\n")
        assert "Straße" in output and "Tester" in output, output
        output = batch("console.cmd", "player NewGlobal\nback\nplayer PointerRunner101\nexit\n")
        assert "NewGlobal  ·  Country" in output and "PointerRunner101  ·  Country" in output, output
        result = run([root / "runtime/python.exe", "-X", "utf8", "-c",
                      "import sqlite3; db=sqlite3.connect('data/demonlist.sqlite3'); "
                      "print(db.execute(\"SELECT count(*) FROM confirmations WHERE source='aredl'\").fetchone()[0])"])
        assert result.strip() == "102", result
        print("Portable startup, WinHTTP loading, first sync, refresh, offline import and search passed.")


if __name__ == "__main__":
    check()
