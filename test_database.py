import json
import io
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

import browse
import sources
from adapters import (GLOBAL, PC, AREDL, Entry, video_key, global_entries,
                      aredl_entries, pointer_entries)
from database import Importer, connect
from sync import import_global, import_external, import_history


def record(site, record_id, uid, video, gd=1234, percent=100, name=None, country="US",
           banned=False, deleted=False, verification=False):
    url = "https://youtu.be/" + video if video else None
    nick = name or f"{site}{uid}"
    return Entry(site, str(record_id), gd, str(uid), nick, f"https://example.org/{site}/{uid}",
                 country, percent, url, verification, dict(video=url, progress=percent,
                 banned=banned, deleted=deleted, nickname=nick, country=country), banned, deleted)


A, B, C = "abcdefghijk", "zyxwvutsrqp", "H_34pTra-R0"


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)

    def add(self, *entries, exclude=None, restore=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            store = Importer(self.db)
            store.level(1234, 1, "Same", 1)
            store.level(5678, 2, "Same", 3)
            store.add(entries)
            if exclude or restore:
                store.exclude(video_key(exclude or restore), bool(exclude))
            store.resolve()
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def value(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def test_evidence_redirects_and_undo(self):
        self.add(record(GLOBAL, 1, 88, A), record(AREDL, 10, 6, A),
                 record(AREDL, 11, 6, B, 5678), record(PC, 12, 43, B, 5678))
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 2)
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 4)
        self.assertEqual(browse.find_people(self.db, "@3"), [1])
        self.assertEqual(browse.find_people(self.db, "aredl6"), [1])
        self.assertEqual(self.value("SELECT count(*) FROM links"), 2)
        self.add(exclude=A)
        self.assertEqual(browse.find_people(self.db, "@3"), [2])
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 3)
        self.add(restore=A)
        self.assertEqual(browse.find_people(self.db, "@3"), [1])
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 2)

    def test_excluded_video_does_not_appear_as_evidence(self):
        self.add(record(GLOBAL, 1, 10, A), record(GLOBAL, 2, 10, B),
                 record(PC, 1, 20, A), record(PC, 2, 20, B))
        self.add(exclude=A)
        output = io.StringIO()
        with redirect_stdout(output):
            browse.links(self.db, 1)
        self.assertNotIn(A, output.getvalue())
        self.assertIn(B, output.getvalue())
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 4)

    def test_aredl_verifier_country_and_repeat(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            folder = root / "sources" / AREDL
            folder.mkdir(parents=True)
            item = dict(id="abc", level_id=1234)
            sources.save(folder / "index.json.gz", [item])
            verification = dict(id="v", submitted_by=dict(id="def", username="Verifier"))
            sources.save(folder / "abc.json.gz", dict(item, verifications=[verification], records=[]))
            client = Mock()
            client.get.return_value = {"country": 804}
            for _ in range(2):
                sources.verifier_flags(client, folder, AREDL, [item], 0)
                with self.db:
                    store = Importer(self.db)
                    store.level(1234, 1, "Test", 1)
                    import_external(store, root, AREDL)
                    store.resolve()
            client.get.assert_called_once_with("/v2/api/users/def")
            self.assertEqual(self.value("SELECT country FROM players"), "UA")
            self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 1)

    def test_weighted_conflict_and_transitive_collision(self):
        self.add(record(GLOBAL, 1, 10, A), record(GLOBAL, 2, 20, B),
                 record(PC, 1, 90, A), record(PC, 2, 90, B),
                 record(GLOBAL, 3, 20, C), record(PC, 3, 90, C),
                 record(AREDL, 4, 55, C))
        self.assertEqual(browse.find_people(self.db, "@3"), [2])
        self.assertEqual(browse.find_people(self.db, "@4"), [2])
        self.assertEqual(self.value("SELECT count(*) FROM players WHERE redirect_to IS NULL"), 2)
        self.assertEqual(self.value("SELECT videos FROM conflicts"), 1)
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 4)

    def test_flags_names_status_and_history(self):
        entries = [record(GLOBAL, 1, 1, A, country="PL"), record(PC, 1, 2, A, country="UA"),
                   record(AREDL, 1, 3, A, country="PL")]
        self.add(*entries)
        self.assertEqual(self.value("SELECT country FROM players WHERE id=1"), "PL")
        self.assertEqual(self.value("SELECT nickname FROM players WHERE id=1"), "pointercrate2")
        entries[2] = record(AREDL, 1, 3, A, country="DE")
        entries[1] = record(PC, 1, 2, A, country="UA", banned=True)
        entries[0] = record(GLOBAL, 1, 1, A, country="PL", deleted=True)
        self.add(*entries)
        player = browse.profile(self.db, 1)
        self.assertEqual((player["initial_country"], player["country"], player["nickname"]),
                         ("PL", "UA", "aredl3"))
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 3)
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 1)
        self.assertEqual(self.value("SELECT count(*) FROM events WHERE event='deleted'"), 1)
        n = self.value("SELECT count(*) FROM events")
        self.add(*entries)
        self.assertEqual(n, self.value("SELECT count(*) FROM events"))
        self.assertEqual(self.value("SELECT count(*) FROM links"), 3)

    def test_progress_repeats_and_missing_video(self):
        self.add(record(GLOBAL, 1, 5, A, percent=78), record(GLOBAL, 2, 5, B),
                 record(GLOBAL, 3, 5, C, verification=True),
                 record(PC, 7, 4, A, percent=94),
                 record(AREDL, 1, 2, None, name="global5"))
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 4)
        self.assertEqual(self.value("SELECT progress FROM results WHERE player_id=1"), 100)
        self.assertEqual(self.value("SELECT completed FROM player_stats WHERE player_id=1"), 1)
        self.assertEqual(self.value("SELECT verified FROM player_stats WHERE player_id=1"), 1)
        self.assertEqual(self.value("SELECT possible_matches FROM players WHERE id=1"), "[3]")
        self.assertEqual(len(browse.people(self.db, 1234)), 2)
        self.assertEqual(len(browse.people(self.db, 1234, True)), 0)
        self.assertEqual(len(browse.find_levels(self.db, "same")), 2)
        self.assertEqual(browse.find_levels(self.db, "id 5678")[0]["position"], 3)
        self.assertEqual(browse.find_levels(self.db, "#1")[0]["gd_id"], 1234)

    def test_external_filter_archive_and_duplicate_import(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            folder = root / "sources" / PC
            folder.mkdir(parents=True)
            index = [{"id": 90, "position": 1, "level_id": 1234},
                     {"id": 91, "position": 2, "level_id": 2222}]
            sources.save(folder / "index.json.gz", index)
            detail = dict(index[0], verifier=None, records=[
                dict(id=321, player=dict(id=1, name="Test"), progress=100,
                     video=None, status="approved"),
                dict(id=322, player=dict(id=2, name="Hidden"), progress=100,
                     video=None, status="submitted")])
            sources.save(folder / "90.json.gz", detail)
            for count in (2, 2, 1):
                catalog = [{"id": i, "placement": i, "ingame_id": i * 1234, "name": "Test"}
                           for i in range(1, count+1)]
                levels = [dict(id=x["id"], name="Test", position=x["placement"], completions=[],
                               partial_progress=[], verifier=dict(user_id=23, nickname="player",
                               profile_url="p", progress=100)) for x in catalog]
                (root / "levels.json").write_text(json.dumps(levels))
                (root / "catalog.json").write_text(json.dumps(catalog))
                with self.db:
                    store = Importer(self.db)
                    import_global(store, root)
                    import_external(store, root, PC)
                    store.resolve()
            self.assertEqual(self.value("SELECT count(*) FROM levels"), 2)
            self.assertIsNone(self.value("SELECT position FROM levels WHERE gd_id=2468"))
            self.assertEqual(self.value("SELECT pointer_position FROM levels WHERE gd_id=1234"), 1)
            self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 3)
            self.assertEqual(self.value("SELECT count(*) FROM levels WHERE gd_id=2222"), 0)

    def test_atomic_rollback(self):
        self.add(record(PC, 1, 1, A))
        with self.assertRaises(sqlite3.IntegrityError):
            self.add(record(PC, 2, 7, B, percent=101))
        self.assertEqual(self.value("SELECT count(*) FROM players"), 1)
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 1)


class AdapterTests(unittest.TestCase):
    def test_video_identities(self):
        for url in (A, "https://youtu.be/" + A + "?t=123",
                    "https://www.youtube.com/watch?v=" + A + "&t=30",
                    "https://youtube.com/live/" + A):
            self.assertEqual(video_key(url), "youtube:" + A)
        self.assertEqual(video_key("https://www.twitch.tv/videos/456?t=123"), "twitch:456")
        self.assertEqual(video_key("https://medal.tv/games/gd/clips/Ex-1/xyz?invite=abc"), "medal:Ex-1")
        self.assertIsNone(video_key("https://youtu.be/"))
        self.assertIsNone(video_key(None))

    def test_aredl_paging_and_verification(self):
        client = Mock()
        rows = [dict(id=i, video_url=A, submitted_by=dict(id=1, username="p", country=840),
                     mobile=True, hide_video=False) for i in (1, 2)]
        client.get.side_effect = [dict(page=1, count=2, pages=2, data=rows[:1]),
                                  dict(page=2, count=2, pages=2, data=rows[1:])]
        self.assertEqual(sources.aredl_records(client, "/level"), rows)
        level = dict(level_id=1234, verifications=[dict(rows[0], hide_video=True)], records=rows[1:])
        v, c = list(aredl_entries(level))
        self.assertEqual((v.verification, v.video, c.country), (True, None, "US"))
        self.assertTrue(c.raw["mobile"])
        self.assertFalse(c.verification)


if __name__ == "__main__":
    unittest.main()
