import csv
import io
import json
import shutil
import sqlite3
import subprocess
import threading
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from console_test_support import EXE, run_console
import demonlist as dl


def level(lid, position):
    return {"id": lid, "placement": position, "name": "=test;тест",
            "verifier": {"user_id": 8, "username": "Verifier"},
            "verification_url": "abcdefghijk"}


def row(rid, percent=100):
    return {"id": rid, "percent": percent,
            "user": {"id": rid, "country": "Unknown", "username": "Player"}}


def page(rows, total, completed):
    return {"records": rows, "total_count": total, "completed_count": completed}


class ExportTests(unittest.TestCase):
    def test_global_points_in_export_and_sqlite(self):
        from database import Importer, connect
        from sync import import_global

        item = dict(level(1, 1), ingame_id=1234, points="1000.00", list_percent=66)
        records = [row(10, 100), row(11, 66), row(12, 68), row(13, 99)]
        with tempfile.TemporaryDirectory() as directory, closing(connect(":memory:")) as db:
            folder = Path(directory)
            (folder / "catalog.json").write_text(json.dumps([item]), encoding="utf-8")
            api = Mock()
            api.get.side_effect = [page(records, 4, 1), {"country": "Unknown"}]
            dl.download(api, db, [item], folder)
            self.assertEqual(api.get.call_count, 2)
            exported, = json.loads((folder / "levels.json").read_text(encoding="utf-8"))
            self.assertEqual(exported["completion_points"], "1000.00")
            self.assertEqual(exported["list_percent"], 66)
            self.assertEqual(exported["progress_points"], "250.00")
            self.assertEqual([r["points"] for r in exported["partial_progress"]],
                             ["250.00", "265.15", "500.00"])
            with (folder / "levels.csv").open(encoding="utf-8-sig", newline="") as f:
                summary, = csv.DictReader(f, delimiter=";")
            self.assertEqual(summary["Completion Points"], "1000.00")
            self.assertEqual(summary["List Percent (%)"], "66")
            self.assertEqual(summary["Progress Points"], "250.00")
            with (folder / "records.csv").open(encoding="utf-8-sig", newline="") as f:
                scores = [r["Global Points"] for r in csv.DictReader(f, delimiter=";")]
            self.assertEqual(scores, ["1000.00", "1000.00", "250.00", "265.15", "500.00"])
            import_global(Importer(db), folder)
            self.assertEqual(tuple(db.execute("SELECT * FROM global_level_points").fetchone()),
                             (1234, 1000, 66, 250))
            values = db.execute("SELECT points FROM global_record_points ORDER BY confirmation_id")
            self.assertEqual([f"{r[0]:.2f}" for r in values], scores)

    def test_global_points_without_partial_score(self):
        item = dict(level(1, 1), points="0.07", list_percent=100)
        result = dl.format_level(item, [row(1)], {8: None})
        self.assertEqual(result["completions"][0]["points"], "0.07")
        self.assertIsNone(result["progress_points"])
        self.assertIsNone(dl.global_points("1000.00", 66, 65))
        self.assertIsNone(dl.global_points(None, 66, 100))
        self.assertEqual(dl.global_points("1.30", 60, 60), "0.33")

    def test_json_level_command_from_home_and_details(self):
        levels = [dl.format_level(dict(level(i, i), name=name), [], {8: None})
                  for i, name in enumerate(("The Golden", "Acu"), 1)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "levels.json"
            path.write_text(json.dumps(levels), encoding="utf-8")
            output = run_console(path, "level The Golden", "level acu")
        self.assertIn("The Golden >", output)
        self.assertIn("Acu >", output)
        self.assertNotIn("Level not found", output)

    def test_console_reads_download_and_switches_to_json(self):
        # The executable locates data/ relative to its build/ directory.
        api = Mock()
        levels = [level(10, 1), level(12, 2)]
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder).resolve() / "data"
            path = data / "levels.json"
            exe = data.parent / "build" / EXE.name
            exe.parent.mkdir()
            shutil.copyfile(EXE, exe)
            with patch.object(dl, "DATA_DIR", data), \
                    patch.object(dl, "API", return_value=api), patch.object(dl, "get_levels", return_value=levels), \
                    patch("sys.argv", ["program"]), redirect_stdout(io.StringIO()):
                api.get.side_effect = [page([row(9)], 1, 1), KeyboardInterrupt()]
                with self.assertRaises(KeyboardInterrupt):
                    dl.main()
                original_cache = (data / dl.CACHE_FILE).read_bytes()

                with subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, encoding="utf-8") as process:
                    watchdog = threading.Timer(20, process.kill)
                    watchdog.start()
                    try:
                        process.stdin.write("#2\n#1\nvictors\nlevel\n")
                        process.stdin.flush()
                        output = ""
                        while not output.endswith("Level name or #rank ('exit' to quit) > ") or "Rows 1" not in output:
                            char = process.stdout.read(1)
                            self.assertTrue(char, output)
                            output += char
                        self.assertEqual(original_cache, (data / dl.CACHE_FILE).read_bytes())
                        api.get.side_effect = [page([], 0, 0), {"country": "Russia"}]
                        dl.main()
                        rest, error = process.communicate("#2\nexit\n", timeout=10)
                        self.assertEqual(process.returncode, 0, error)
                        output += rest
                    finally:
                        watchdog.cancel()
                        if process.poll() is None:
                            process.kill()
                self.assertIn("Records have not been downloaded yet", output)
                self.assertIn("Player", output)
                self.assertIn("Victors — 0", output)
                self.assertIn(str(path), output)
                self.assertFalse((data / dl.CACHE_FILE).exists())

    def test_rank_gap_and_list_pagination(self):
        api = Mock()
        api.get.side_effect = [{"levels": [level(5, 1)]}, {"levels": [level(6, 3)]},
                               {"levels": []}]
        self.assertEqual([x["placement"] for x in dl.get_levels(api)], [1, 3])
        self.assertEqual([c.kwargs["offset"] for c in api.get.call_args_list], [0, 1, 2])

    def test_no_missing_last_page(self):
        api = Mock()
        records = [row(i) for i in range(1, 51)] + [row(51, 77)]
        api.get.side_effect = [page(records[:50], 51, 50), page(records[50:], 51, 50)]
        result = dl.format_level(level(1, 1), dl.get_records(api, 1), {8: "United-States"})
        self.assertEqual(api.get.call_args.kwargs["offset"], 50)
        self.assertEqual(len(result["completions"]), 50)
        self.assertEqual(result["partial_progress"][0]["progress"], 77)
        self.assertIsNone(result["partial_progress"][0]["country"])
        self.assertIsNone(result["first_listed_100_url"])
        self.assertTrue(result["verifier"]["flag_url"].endswith("/us.svg"))

    def test_duplicate_and_missing_records_are_retried(self):
        api = Mock()
        api.get.side_effect = [page([row(1), row(1)], 2, 2), page([], 2, 2),
                               page([row(1), row(2)], 2, 2)]
        self.assertEqual(len(dl.get_records(api, 2)), 2)
        self.assertEqual(api.get.call_count, 3)
        api.get.side_effect = None
        api.get.return_value = page([row(4)], 1, 0)
        with self.assertRaises(RuntimeError):
            dl.get_records(api, 2)

    def test_resume_and_export(self):
        api = Mock()
        levels = [level(10, 1), level(12, 2)]
        with tempfile.TemporaryDirectory() as path:
            output = Path(path)
            cache = output / "cache.db"
            api.get.side_effect = [page([row(9)], 1, 1), KeyboardInterrupt()]
            with closing(sqlite3.connect(cache)) as db, self.assertRaises(KeyboardInterrupt):
                dl.download(api, db, levels, output)
            self.assertFalse((output / "levels.json").exists())
            api.reset_mock()
            api.get.side_effect = [page([], 0, 0), {"country": "Russia"}]
            with closing(sqlite3.connect(cache)) as db:
                dl.download(api, db, levels, output)
            self.assertEqual(api.get.call_count, 2)
            self.assertEqual(api.get.call_args_list[0].kwargs["level_id"], 12)
            data = json.loads((output / "levels.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data[0]["completions"]), 1)
            self.assertEqual(data[1]["completions"], [])
            self.assertEqual(data[0]["verifier"]["country"], "Russia")
            with (output / "records.csv").open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f, delimiter=";"))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["Level"], "'=test;тест")
            self.assertEqual([r["Type"] for r in rows], ["Verification", "Completion", "Verification"])

    def test_links(self):
        youtube = "https://www.youtube.com/watch?v="
        for raw, expected in [
            ("abcdefghijk", youtube + "abcdefghijk"),
            ("abcdefghijk?t=32", youtube + "abcdefghijk&t=32"),
            (youtube + "abcdefghijk?t=32", youtube + "abcdefghijk&t=32"),
            ("https://youtu.be/abcdefghijk&t=32", "https://youtu.be/abcdefghijk?t=32"),
            ("https://youtu.beabcdefghijk", "https://youtu.be/abcdefghijk"),
            (youtube + "https://www.youtube.com/live/abcdefghijk",
             "https://www.youtube.com/live/abcdefghijk"),
        ]:
            self.assertEqual(dl.video_links(raw), (expected, expected))
        twitch = "https://www.twitch.tv/videos/123456"
        self.assertEqual(dl.video_links(youtube + twitch), (twitch, None))
        for raw in (None, "", "https://www.", "https://youtu.be/"):
            self.assertEqual(dl.video_links(raw), (None, None))

    @patch("demonlist.time.sleep")
    def test_rate_limit(self, sleep):
        api = dl.API()
        api.conn = Mock()
        limited = Mock(status=429)
        limited.getheader.side_effect = lambda k, d=None: {"Retry-After": "9"}.get(k, d)
        ok = Mock(status=200)
        ok.read.return_value = b'{"message":"success","data":{"levels":[]}}'
        api.conn.getresponse.side_effect = [limited, ok]
        self.assertEqual(api.get("/level/classic/list"), {"levels": []})
        sleep.assert_any_call(10)


if __name__ == "__main__":
    unittest.main()
