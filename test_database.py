import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from console_test_support import run_console
import sources
import sync
from update_cache import tail_records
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

    def console(self, *commands):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "дубликат базы.sqlite3"
            with closing(sqlite3.connect(path)) as copy:
                self.db.backup(copy)
            original = path.read_bytes()
            output = run_console(path, *commands)
            self.assertEqual(path.read_bytes(), original)
            return output

    def test_opening_player_and_showing_info_skip_hardest(self):
        self.add(record(GLOBAL, 1, 1, A))
        output = self.console("@1", "info")
        self.assertEqual(output.count("Unique levels completed"), 2)
        self.assertNotIn("Hardest level on Global", output)
        self.assertNotIn("Rank by hardest level", output)

    def test_hardest_compares_other_players_once_by_global_rank(self):
        with self.db:
            store = Importer(self.db)
            store.level(9012, 3, "Harder", 2)
            store.level(3456, 4, "Easier", 10)
        self.add(record(GLOBAL, 1, 1, A, gd=5678),
                 record(GLOBAL, 2, 1, None, percent=99),
                 record(GLOBAL, 3, 2, B, gd=5678, verification=True),
                 record(PC, 4, 12, B, gd=5678),
                 record(GLOBAL, 5, 2, C, gd=5678),
                 record(GLOBAL, 6, 3, None, gd=3456),
                 record(GLOBAL, 7, 4, None, gd=3456, verification=True),
                 record(GLOBAL, 8, 5, None, gd=5678),
                 record(GLOBAL, 9, 5, None, gd=9012),
                 record(GLOBAL, 10, 6, None, gd=3456, percent=95),
                 record(GLOBAL, 11, 7, None, gd=1234))
        with self.db:
            self.db.execute("UPDATE levels SET position=NULL WHERE gd_id=1234")
        output = self.console("@1", "hardest")
        self.assertEqual(output.count("Hardest level on Global — #3 Same  ·  GD ID 5678"), 1)
        self.assertEqual(output.count("Other players with the same hardest level — 1"), 1)
        self.assertEqual(output.count("Players whose hardest level is easier — 2"), 1)
        self.assertEqual(output.count("Players whose hardest level is harder — 1"), 1)
        self.assertEqual(output.count("Rank by hardest level — #2 of 5 players  ·  Top 40.00%"), 1)
        info = self.console("id 5678", "info")
        self.assertEqual(info.count("Confirmations — Global 4  ·  Pointercrate 1"), 2)
        self.assertNotIn("Rank by hardest level", info)
        output = self.console("id 5678", "hardest")
        self.assertEqual(output.count("Players with this level as their hardest — 2"), 1)
        self.assertEqual(output.count("Players whose hardest level is easier — 2"), 1)
        self.assertEqual(output.count("Players whose hardest level is harder — 1"), 1)
        self.assertEqual(output.count("Rank by hardest level — #2 of 5 players  ·  Top 40.00%"), 1)
        with self.db:
            self.db.execute("UPDATE levels SET position=4 WHERE gd_id=9012")
        updated = self.console("@1", "hardest")
        self.assertIn("Other players with the same hardest level — 2", updated)
        self.assertIn("#1 of 5 players  ·  Top 20.00%", updated)

    def test_level_without_hardest_has_no_player_rank(self):
        self.add(record(GLOBAL, 1, 1, A), record(GLOBAL, 2, 1, B, gd=5678))
        log = self.console("#3", "hardest")
        self.assertIn("Players with this level as their hardest — 0", log)
        self.assertIn("Players whose hardest level is harder — 1", log)
        self.assertNotIn("Top ", log)
        with self.db:
            self.db.execute("UPDATE levels SET position=NULL")
        log = self.console("id 1234", "hardest")
        self.assertIn("no current Global rank", log)

    def test_hardest_filters_by_country_in_player_and_level_cards(self):
        with self.db:
            Importer(self.db).level(9012, 3, "Easier", 8)
        self.add(record(GLOBAL, 1, 1, None, gd=5678, country="PL"),
                 record(GLOBAL, 2, 2, None, gd=5678, country="PL", verification=True),
                 record(GLOBAL, 3, 3, None, country="PL"),
                 record(GLOBAL, 4, 4, None, gd=9012, country="PL"),
                 record(GLOBAL, 5, 5, None, gd=5678, country="US"),
                 record(GLOBAL, 6, 6, None, gd=9012, country="US"),
                 record(GLOBAL, 7, 7, None, percent=80, country="PL"))
        profile = self.console("@1", "hardest country")
        self.assertIn("Country — Poland (PL)", profile)
        self.assertIn("Other players with the same hardest level — 1", profile)
        self.assertIn("Players whose hardest level is easier — 1", profile)
        self.assertIn("Players whose hardest level is harder — 1", profile)
        self.assertIn("Rank by hardest level — #2 of 4 players  ·  Top 50.00%", profile)
        level = self.console("#3", "hardest country United States")
        self.assertIn("Country — United-States (US)", level)
        self.assertIn("Players with this level as their hardest — 1", level)
        self.assertIn("Rank by hardest level — #1 of 2 players  ·  Top 50.00%", level)
        cross_country = self.console("@1", "hardest country us")
        self.assertIn("Other players with the same hardest level — 1", cross_country)
        self.assertIn("Projected rank by hardest level — #1 of 3 players  ·  Top 33.33%", cross_country)
        empty = self.console("#3", "hardest country JP", "hardest country")
        self.assertIn("No players in this country have a completed level", empty)
        self.assertIn("Use 'hardest' or 'hardest country US'.", empty)

    def test_hardest_requires_ranked_completion(self):
        self.add(record(GLOBAL, 1, 1, None, percent=98),
                 record(GLOBAL, 2, 1, A, gd=5678))
        with self.db:
            self.db.execute("UPDATE levels SET position=NULL WHERE gd_id=5678")
        log = self.console("@1", "hardest")
        self.assertIn("no completed levels currently ranked on Global", log)
        self.assertNotIn("easier", log)

    def test_completion_points_rank_players_by_world_and_country(self):
        with self.db:
            store = Importer(self.db)
            store.level(9012, 3, "Archived", None)
            store.level(3456, 4, "No score", 8)
        self.add(record(GLOBAL, 1, 1, A, name="Alpha", country="US"),
                 record(PC, 2, 21, A, name="Alpha", country="US"),
                 record(GLOBAL, 3, 1, B, name="Alpha", country="US"),
                 record(GLOBAL, 4, 1, None, gd=5678, name="Alpha", country="US"),
                 record(GLOBAL, 5, 1, None, gd=9012, name="Alpha", country="US"),
                 record(GLOBAL, 6, 1, None, gd=3456, name="Alpha", country="US"),
                 record(AREDL, 7, 2, None, name="Bravo", country="GB", verification=True),
                 record(AREDL, 8, 2, None, gd=5678, name="Bravo", country="GB"),
                 record(GLOBAL, 9, 3, None, name="Charlie", country="US"),
                 record(GLOBAL, 10, 4, None, name="Delta", country="US", percent=90),
                 record(GLOBAL, 11, 5, None, gd=5678, name="Echo", country=None))
        with self.db:
            store = Importer(self.db)
            for key, gd, points in ((1, 1234, 100.50), (2, 5678, 40.25), (3, 9012, 999)):
                store.source_level(GLOBAL, key, gd, {"points": points})
        alpha = self.console("player Alpha")
        self.assertIn("Completion points — 140.75  ·  World rank — #1 of 4  ·  Country rank — #1 of 2", alpha)
        charlie = self.console("player Charlie")
        self.assertIn("Completion points — 100.50  ·  World rank — #3 of 4  ·  Country rank — #2 of 2", charlie)
        self.assertIn("Completion points — 0.00  ·  World rank — Unranked", self.console("player Delta"))
        self.assertIn("World rank — #4 of 4  ·  Country rank — Unavailable", self.console("player Echo"))

        worldwide = self.console("top")
        self.assertIn("Completion points leaderboard — Worldwide", worldwide)
        self.assertRegex(worldwide, r"#\s+1\s+140\.75\s+@\d+\s+Alpha")
        self.assertRegex(worldwide, r"#\s+1\s+140\.75\s+@\d+\s+Bravo")
        self.assertRegex(worldwide, r"#\s+3\s+100\.50\s+@\d+\s+Charlie")
        self.assertNotIn("Delta", worldwide)
        local = self.console("top country United States")
        self.assertIn("Completion points leaderboard — United-States", local)
        self.assertRegex(local, r"#\s+2\s+100\.50\s+@\d+\s+Charlie")
        self.assertNotIn("Bravo", local)
        self.assertIn("No players with completion points.", self.console("top country JP"))

    def test_number_examples_and_back_to_main_search(self):
        self.add(record(GLOBAL, 1, 1, A))
        output = self.console("#1", "data 1", "victors", "profile 1", "data 1", "list",
                              "1", "data 1", "back", "#3", "back", "stats")
        self.assertNotIn("<row>", output)
        self.assertIn("after running 'victors'", output)
        self.assertIn("after running 'list'", output)
        self.assertIn("for the level on line 1", output)
        self.assertIn('"nickname": "global1"', output)
        self.assertEqual(output.count("Search >"), 4)
        self.assertIn("#3  Same  ·  GD ID 5678", output)

    def test_level_search_from_details_profile_and_home(self):
        self.add(record(GLOBAL, 1, 5, A, name="Zoink"))
        with self.db:
            self.db.execute("UPDATE levels SET name='The Golden' WHERE gd_id=1234")
            self.db.execute("UPDATE levels SET name='Cognition' WHERE gd_id=5678")
            Importer(self.db).level(9012, 3, "Acu", 4)
        inputs = ["The Golden", "player Zoink", "1", "level cognition",
                  "level", "LEVEL   acu", "level #1", "victors",
                  "profile 1", "level id 5678", "level The Golden", "exit"]
        log = self.console(*inputs)
        prompts = re.findall(r"^(Search|The Golden|Cognition|Acu|@1) >", log, re.MULTILINE)
        prompts = [name + " >" for name in prompts]
        self.assertEqual(prompts, ["Search >", "The Golden >", "The Golden >", "The Golden >",
                                   "Cognition >", "Search >", "Acu >", "The Golden >",
                                   "The Golden >", "@1 >", "Cognition >", "The Golden >"])
        self.assertNotIn("Level not found", log)

    def test_evidence_redirects_and_undo(self):
        self.add(record(GLOBAL, 1, 88, A), record(AREDL, 10, 6, A),
                 record(AREDL, 11, 6, B, 5678), record(PC, 12, 43, B, 5678))
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 2)
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 4)
        self.assertIn("@1 >", self.console("@3"))
        self.assertIn("@1 >", self.console("player aredl6"))
        self.assertEqual(self.value("SELECT count(*) FROM links"), 2)
        self.add(exclude=A)
        self.assertIn("@2 >", self.console("@3"))
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 3)
        self.add(restore=A)
        self.assertIn("@1 >", self.console("@3"))
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 2)

    def test_excluded_video_does_not_appear_as_evidence(self):
        self.add(record(GLOBAL, 1, 10, A), record(GLOBAL, 2, 10, B),
                 record(PC, 1, 20, A), record(PC, 2, 20, B))
        self.add(exclude=A)
        output = self.console("@1", "links")
        self.assertNotIn(A, output)
        self.assertIn(B, output)
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 4)

    def test_show_all_sources_without_internal_record_headers(self):
        self.add(record(GLOBAL, 1, 1, A, name="Cookie"),
                 record(AREDL, 2, 2, A, name="notTheGolden"),
                 record(PC, 3, 3, A, name="[BHO] Cookie"),
                 record(GLOBAL, 4, 1, B, name="Cookie", percent=91))
        output = self.console("#1", "victors", "data 1")
        self.assertNotRegex(output, r"(?m)^\s*Record \d+")
        self.assertEqual(output.count("Global  Cookie  100%  completion"), 2)
        self.assertIn("Profile — https://example.org/global/1", output)
        self.assertIn("Global  Cookie  91%  progress", output)
        self.assertIn("AREDL  notTheGolden  100%  completion", output)
        self.assertIn("Pointercrate  [BHO] Cookie  100%  completion", output)
        self.assertEqual(output.count("Video — https://youtu.be/" + A), 6)

    def test_native_unicode_filters_paging_and_raw_data(self):
        self.add(record(GLOBAL, 1, 1, A, name="Гроза", country="PL"),
                 record(AREDL, 1, 11, A, name="Straße", country="PL"),
                 record(PC, 4, 3, None, name="Almost", percent=94),
                 *(record(GLOBAL, i, i, None, name=f"P{i:02d}") for i in range(2, 20)))
        with self.db:
            self.db.execute("UPDATE levels SET name='Белая Ночь',pointer_position=7 WHERE gd_id=1234")
        output = self.console("белая-ночь", "victors", "next", "prev", "country PL", "countries",
                              "progress", "player STRASSE", "data 1", "profile 1", "list", "links",
                              "level", "player гроза", "completed", "stats")
        self.assertIn("Белая Ночь  ·  GD ID 1234  [Pointercrate #7]", output)
        self.assertEqual(output.count("Rows 1–15 of 19"), 2)
        self.assertIn("Rows 16–19 of 19", output)
        self.assertIn("Type '16' for results and videos or 'data 16'", output)
        self.assertIn("Total victors — 19", output)
        self.assertIn("94%  @3  Almost", output)
        self.assertIn("Video — Unavailable", output)
        self.assertIn('"nickname": "Straße"', output)
        self.assertIn("Гроза ↔ Straße", output)
        self.assertEqual(output.count("Unique levels completed — 1"), 2)

    def test_native_archive_history_and_unknown_commands(self):
        self.add(record(GLOBAL, 1, 1, A))
        with self.db:
            self.db.execute("INSERT INTO global_history VALUES('2026-01-01',1,15,'Same','{}')")
            self.db.execute("INSERT INTO global_history VALUES('2026-01-02',3,16,'Gone','{}')")
        output = self.console("help", "archive", "id 1234", "history", "data 0", "country", "next",
                              "level", "player Missing", "no such level")
        self.assertIn("Gone · Global ID 3 · GD ID unknown", output)
        self.assertIn("2026-01-01 #15", output)
        self.assertIn("Enter a row number", output)
        self.assertIn("Enter a player name", output)
        self.assertIn("Page unavailable", output)
        self.assertIn("Player not found", output)
        self.assertIn("Level not found", output)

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
        self.assertIn("@2 >", self.console("@3"))
        self.assertIn("@2 >", self.console("@4"))
        self.assertEqual(self.value("SELECT count(*) FROM players WHERE redirect_to IS NULL"), 2)
        self.assertEqual(self.value("SELECT videos FROM conflicts"), 1)
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 4)
        conflicts = self.console("conflicts", "@2", "conflicts")
        self.assertEqual(conflicts.count("Conflicting matches — 1"), 2)
        self.assertIn("youtube:" + A, conflicts)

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
        player = self.db.execute("SELECT * FROM players WHERE id=1").fetchone()
        self.assertEqual((player["initial_country"], player["country"], player["nickname"]),
                         ("PL", "UA", "aredl3"))
        self.assertEqual(self.value("SELECT count(*) FROM confirmations"), 3)
        self.assertEqual(self.value("SELECT count(*) FROM achievements"), 1)
        self.assertEqual(self.value("SELECT count(*) FROM events WHERE event='deleted'"), 1)
        output = self.console("@1", "list", "history")
        self.assertIn("[Banned]", output)
        self.assertIn("[Deleted]", output)
        self.assertIn("Initial country — Poland", output)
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
        output = self.console("same", "#1", "victors", "progress", "level id 5678")
        self.assertIn("Found 2 levels", output)
        self.assertIn("Rows 1–2 of 2", output)
        self.assertIn("No matching records.", output)
        self.assertIn("#3  Same  ·  GD ID 5678", output)
        self.assertIn("#1  Same  ·  GD ID 1234", output)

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
    def test_refresh_starts_external_sites_before_global_records_finish(self):
        external_started = Event()
        global_finished = Event()
        root = Path("test-data")

        def external(data, *, refresh, stops, catalog, partial):
            self.assertEqual(data, root)
            self.assertTrue(refresh)
            self.assertFalse(partial)
            self.assertEqual(catalog, [{"ingame_id": 1234}])
            external_started.set()
            self.assertTrue(global_finished.wait(2))

        def global_export(args, *, on_catalog, partial):
            self.assertEqual(args, ["--fresh"])
            self.assertFalse(partial)
            on_catalog([{"ingame_id": 1234}])
            try:
                self.assertTrue(external_started.wait(2))
            finally:
                global_finished.set()

        with patch.object(sources, "collect_all", side_effect=external), \
                patch.object(sync.demonlist, "main", side_effect=global_export), \
                patch.object(sources, "collect_history") as history:
            sync.download_sources(root, refresh=True, have_global=True)
        history.assert_called_once_with(root)

    def test_identical_source_data_keeps_same_fingerprint(self):
        with tempfile.TemporaryDirectory() as path:
            first = Path(path) / "one.json.gz"
            second = Path(path) / "two.json.gz"
            sources.save(first, {"name": "Š", "records": [1, 2]})
            sources.save(second, {"records": [1, 2], "name": "Š"})
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(sources.read(second), {"name": "Š", "records": [1, 2]})

    def test_tail_download_skips_earlier_pages(self):
        fetch = Mock(side_effect=[(7, [{"id": 3}, {"id": 4}]),
                                  (7, [{"id": 5}, {"id": 6}]), (7, [{"id": 7}])])
        self.assertEqual(tail_records({1, 2, 3}, 2, fetch), [{"id": n} for n in range(4, 8)])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [1, 2, 3])

    def test_tail_requires_full_scan_when_record_inserted_earlier(self):
        fetch = Mock(return_value=(5, [{"id": 2}, {"id": 3}]))
        self.assertIsNone(tail_records({1, 2, 3, 4}, 2, fetch))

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
