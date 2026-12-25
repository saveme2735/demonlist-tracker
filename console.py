"""Search levels and players in a local SQLite database or Global Demonlist JSON export."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

# Встроенный Python в Windows может не добавлять папку скрипта в путь импорта.
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import demonlist as dl
from menus import HELP, level_query

DEFAULT_FILE = dl.DATA_DIR / dl.LEVELS_FILE


def normalize(text):
    return " ".join(text.casefold().replace("-", " ").split())


def load_levels(path):
    with path.open(encoding="utf-8-sig") as file:
        levels = json.load(file)
    if not isinstance(levels, list):
        raise ValueError("Expected an array of levels in levels.json.")
    required = {"id", "name", "position", "level_url", "verification_url",
                "verifier", "completions", "partial_progress"}
    for i, level in enumerate(levels, 1):
        if not isinstance(level, dict) or not required.issubset(level):
            raise ValueError(f"Level {i} does not match the expected export format.")
    return sorted(levels, key=lambda item: item["position"])


def open_progress(path):
    # Не создаём базу и не удерживаем соединение, пока пользователь вводит команду.
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def load_source(path):
    if path.is_file():
        levels = load_levels(path)
        print(f"Global Demonlist   ·   Levels in file — {len(levels)}\n{path}")
        return levels, None
    if path != DEFAULT_FILE:
        sys.exit(f"File not found — {path}")

    catalog = path.parent / dl.CATALOG_FILE
    cache = path.parent / dl.CACHE_FILE
    if not (catalog.is_file() and cache.is_file()):
        sys.exit(f"Export not ready — {path}\nRun download.cmd to download the data.")
    with catalog.open(encoding="utf-8-sig") as file:
        levels = json.load(file)
    with open_progress(cache) as db:
        ready = {row[0] for row in db.execute("SELECT level_id FROM records")}
    for item in levels:
        item["position"] = item["placement"]
    count = sum(item["id"] in ready for item in levels)
    print(f"Global Demonlist   ·   Download incomplete. Records are available for {count} of {len(levels)} levels.")
    print("Run download.cmd to resume. Your next search will include newly downloaded records.")
    return levels, cache


def read_progress_level(cache, item):
    uid = item["verifier"]["user_id"]
    with open_progress(cache) as db:
        row = db.execute("SELECT rows_json FROM records WHERE level_id=?", (item["id"],)).fetchone()
        if row is None:
            return None
        profile = db.execute("SELECT country FROM profiles WHERE id=?", (uid,)).fetchone()
    return dl.format_level(item, json.loads(row[0]), {uid: profile[0] if profile else None})


def search(levels, query):
    if query.startswith("#") and query[1:].isdecimal() and len(query) <= 10:
        return [x for x in levels if x["position"] == int(query[1:])]
    key = normalize(query)
    exact = [x for x in levels if x["name"].strip().casefold() == query.casefold()]
    return exact or [x for x in levels if key and key in normalize(x["name"])]


def country_code(row):
    return (row.get("flag_url") or "").rsplit("/", 1)[-1].split(".")[0]


def describe(level):
    verifier = level["verifier"]
    print(f"\n#{level['position']}  {level['name']}   ·   ID {level['id']}")
    print(level["level_url"])
    print(f"Verifier — {verifier['nickname']}   {verifier['profile_url']}")
    print("Verification video —", level["verification_url"] or "Unavailable")
    full = level["completions"]
    print(f"Victors — {len(full)}   ·   Partial records — {len(level['partial_progress'])}")
    if full:
        print("First listed victor —", full[0]["nickname"], full[0]["video_url"] or "Unavailable")


PAGE = 15


def show(rows, offset):
    if not rows:
        print("No matching records.")
        return
    end = min(offset + PAGE, len(rows))
    for i, row in enumerate(rows[offset:end], offset + 1):
        print(f"{i:>5}  {row['nickname']:<24} {row['progress']:>3}%   {row['country'] or 'Unknown'}")
    print(f"Rows {offset+1}–{end} of {len(rows)}. Enter a row number for the profile and video.")
    if end < len(rows):
        print("Type 'next' for the next page.")


def details(row):
    print(f"{row['nickname']}   ·   {row['progress']}%   ·   {row['country'] or 'Country unknown'}")
    print("Profile —", row["profile_url"])
    print("Flag —", row["flag_url"] or "Unavailable")
    print("Video —", row.get("youtube_url") or row.get("video_url") or "Unavailable")


def commands(level):
    describe(level)
    print(HELP)
    rows, offset = [], 0
    while True:
        line = input(f"\n{level['name']} > ").strip().split(maxsplit=1)
        if not line:
            continue
        cmd = line[0].casefold()
        arg = line[1] if len(line) == 2 else ""
        if cmd in ("exit", "quit", "q"):
            return None
        if cmd in ("level", "search"):
            return arg
        if cmd in ("back", "0"):
            return ""
        if cmd == "info":
            describe(level)
        elif cmd in ("victors", "list", "progress", "player", "country"):
            if cmd in ("player", "country") and not arg:
                print("Enter a player name or country after the command.")
                continue
            rows = level["partial_progress"] if cmd == "progress" else level["completions"]
            if cmd == "player":
                rows = [p for p in rows if arg.casefold() in p["nickname"].casefold()]
            elif cmd == "country":
                rows = [p for p in rows if normalize(arg) in
                        (normalize(p["country"] or "Unknown"), normalize(country_code(p)))]
            offset = 0
            show(rows, offset)
            if len(rows) == 1:
                details(rows[0])
        elif cmd == "countries":
            counts = Counter(p["country"] or "Unknown" for p in level["completions"])
            print("Total victors —", sum(counts.values()))
            for country, n in counts.most_common():
                print(f"{country:<28} {n:>5}")
        elif cmd in ("next", "prev", "previous"):
            new = offset + (PAGE if cmd == "next" else -PAGE)
            if 0 <= new < len(rows):
                offset = new
                show(rows, offset)
            else:
                print("Page unavailable.")
        elif cmd.isdecimal() and len(cmd) < 10 and 1 <= int(cmd) <= len(rows):
            details(rows[int(cmd) - 1])
        else:
            print(HELP)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path,
                        help="Path to demonlist.sqlite3 or levels.json")
    selected = parser.parse_args().file
    from sources import DB_NAME
    database = DEFAULT_FILE.parent / DB_NAME
    path = (selected or (database if database.is_file() else DEFAULT_FILE)).resolve()
    if path.suffix in (".sqlite3", ".sqlite", ".db"):
        from browse import run
        return run(path)
    version = path.stat().st_mtime_ns if path.is_file() else None
    levels, cache = load_source(path)
    if not levels:
        sys.exit("The file contains no levels.")
    pending = ""
    while pending is not None:
        query, pending = pending, ""
        if not query:
            text = input("\nLevel name or #rank ('exit' to quit) > ").strip()
            if text.casefold() in ("exit", "quit", "q"):
                return
            query = level_query(text)
            if not query:
                continue
        # download.cmd заменяет JSON целиком после каждой успешной выгрузки.
        current = path.stat().st_mtime_ns if path.is_file() else None
        if current != version:
            levels, cache = load_source(path)
            version = current
        hits = search(levels, query)
        if not hits:
            print("Level not found. Try part of the name.")
            continue
        if len(hits) > 1:
            for item in hits[:20]:
                print(f"#{item['position']}  {item['name']}")
            if len(hits) > 20:
                print(f"Showing the first 20 of {len(hits)}.")
            print("Refine the name or enter a rank prefixed with #.")
            continue
        level = hits[0]
        if cache is not None:
            level = read_progress_level(cache, level)
            if level is None:
                print(f"#{hits[0]['position']} {hits[0]['name']} — Records have not been downloaded yet.")
                continue
        pending = commands(level)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Could not read the database — {error}")
