"""Merge Global Demonlist, Pointercrate and AREDL records into SQLite."""
import argparse
import hashlib
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from time import monotonic

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import demonlist
import sources
from adapters import GLOBAL, PC, AREDL, LABEL, ISO, global_entries, pointer_entries, aredl_entries, video_key
from database import Importer, connect, encode


def changed(store, root, *files):
    signature = hashlib.sha256()
    for path in files:
        with path.open("rb") as handle:
            for data in iter(lambda: handle.read(1024 * 1024), b""):
                signature.update(data)
    name = files[0].relative_to(root).as_posix()
    return changed_fingerprint(store, name, signature.hexdigest())


def changed_fingerprint(store, name, signature):
    cursor = store.db.execute("""INSERT INTO imports VALUES(?,?,?)
        ON CONFLICT(file) DO UPDATE SET fingerprint=excluded.fingerprint,observed_at=excluded.observed_at
        WHERE fingerprint<>excluded.fingerprint""", (name, signature, store.now))
    store.changes += cursor.rowcount
    return bool(cursor.rowcount)


def import_global(store, root):
    file = root / demonlist.LEVELS_FILE
    index = root / demonlist.CATALOG_FILE
    if not changed(store, root, file, index):
        return
    catalog = {l["id"]: l for l in json.loads(index.read_text(encoding="utf-8-sig"))}
    with file.open(encoding="utf-8-sig") as handle:
        levels = json.load(handle)
    if (not levels or len(levels) != len(catalog) or {l["id"] for l in levels} != set(catalog)
            or len({l["ingame_id"] for l in catalog.values()}) != len(levels)):
        raise ValueError("The Global export does not match the catalog. Run download.cmd to completion.")
    positions = {}
    print(f"Global levels to import — {len(levels)}", flush=True)
    for level in levels:
        item = catalog[level["id"]]
        gd = item["ingame_id"]
        if level["position"] != item["placement"] or level["name"] != item["name"]:
            raise ValueError(f"Global snapshots differ for GD ID {gd}. Run download.cmd to completion.")
        positions[gd] = level["position"]
        store.level(gd, level["id"], level["name"], level["position"])
        store.source_level(GLOBAL, level["id"], gd, item)
        records = [[{k: v for k, v in row.items() if k != "points"} for row in rows]
                   for rows in ([level["verifier"]], level["completions"], level["partial_progress"])]
        digest = hashlib.sha256(encode(records).encode("utf-8")).hexdigest()
        if changed_fingerprint(store, f"global:{gd}", digest):
            store.add(global_entries(level, gd))
    # Переводим в архив только на основании целой выгрузки. Подтверждения не удаляем.
    store.positions("position", positions)


def import_history(store, root):
    folder = root / "sources" / "history"
    for path in sorted(folder.glob("*.json.gz")):
        if changed(store, root, path):
            snapshot = sources.read(path)
            store.db.executemany("""INSERT OR IGNORE INTO global_history VALUES(?,?,?,?,?)""",
                                 ((snapshot["date"], l["id"], l["placement"], l["name"], encode(l))
                                  for l in snapshot["levels"]))


def import_external(store, root, site):
    folder = root / "sources" / site
    index = folder / "index.json.gz"
    if not index.is_file():
        print(f"{LABEL[site]} — no local export available yet.")
        return
    catalog = sources.read(index)
    if not catalog:
        raise ValueError(f"Empty catalog for {LABEL[site]}")
    items = [l for l in catalog if l["level_id"] in store.levels]
    if site == PC:
        positions = [l["position"] for l in catalog]
        if sorted(positions) != list(range(1, len(catalog) + 1)):
            raise ValueError("The Pointercrate ranking has missing or duplicate positions.")
        store.positions("pointer_position", {l["level_id"]: l["position"] for l in items
                                             if 1 <= l["position"] <= 150})
    changed(store, root, index)
    loaded = 0
    for item in items:
        path = sources.detail_file(folder, item["id"])
        if not path.exists():
            continue
        loaded += 1
        if not changed(store, root, path):
            continue
        level = sources.read(path)
        if level["level_id"] != item["level_id"] or level["id"] != item["id"]:
            raise ValueError(f"Level details do not match the {LABEL[site]} list — {path.name}")
        meta = {k: v for k, v in level.items() if k not in ("records", "verifications")}
        store.source_level(site, level["id"], level["level_id"], meta)
        store.add(pointer_entries(level) if site == PC else aredl_entries(level))
    flags = folder / "verifier-flags.json.gz"
    if flags.exists() and changed(store, root, flags):
        for uid, code in sources.read(flags).items():
            oid = store.origin.get((site, uid))
            if oid is not None:
                store.profiles[oid]["country"] = ISO.get(code) if site == AREDL else code
    print(f"{LABEL[site]} — read {loaded}/{len(items)} levels.", flush=True)


def report(db):
    for r in db.execute("""SELECT source, count(*) AS n, count(DISTINCT gd_id) AS levels
                           FROM confirmations GROUP BY source"""):
        print(f"{LABEL[r['source']]} — {r['levels']} levels with records, {r['n']} confirmations.")
    players = db.execute("SELECT count(*) FROM players WHERE redirect_to IS NULL").fetchone()[0]
    plays = db.execute("SELECT count(*) FROM achievements").fetchone()[0]
    print(f"Players — {players}. Achievements including partial progress — {plays}.", flush=True)
    print("Conflicting matches to review —", db.execute("SELECT count(*) FROM conflicts").fetchone()[0])


def build(root, exclude=None, restore=None):
    file = root / sources.DB_NAME
    with closing(connect(file)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        store = Importer(db)
        migrate = db.execute("PRAGMA user_version").fetchone()[0] < 1
        if migrate:
            store.changes += 1
            db.execute("PRAGMA user_version=1")
        import_global(store, root)
        import_history(store, root)
        for site in (PC, AREDL):
            import_external(store, root, site)
        if exclude or restore:
            store.exclude(video_key(exclude or restore), bool(exclude))
        if store.changes:
            print("Merging players and records…", flush=True)
            store.resolve(full=migrate)
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Data integrity check failed. Changes rolled back.")
        else:
            print("No new data.")
        report(db)
    print(f"Database ready — {file}", flush=True)


def download_sources(root, refresh, have_global, *, partial=False):
    if partial and not have_global:
        print("No saved Global export. Starting the first full download.", flush=True)
        partial = False
    stops = {site: Event() for site in sources.SITES}
    download_global = partial or refresh or not have_global or (root / demonlist.CACHE_FILE).exists()
    external = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        def start_external(catalog=None):
            nonlocal external
            external = pool.submit(sources.collect_all, root, refresh=refresh, stops=stops,
                                   catalog=catalog, partial=partial)

        # AREDL and Pointercrate only need the current Global catalog and existing GD IDs.
        # Start them while Global is still fetching records for individual levels.
        started = monotonic()
        try:
            if download_global:
                demonlist.main(["--fresh"] if refresh and have_global else [],
                               on_catalog=start_external, partial=partial)
                print(f"Global download and export — {monotonic() - started:.0f}s.", flush=True)
            else:
                start_external()
        except BaseException:
            for stop in stops.values():
                stop.set()
            raise

        try:
            external.result()
            print(f"List downloads and export — {monotonic() - started:.0f}s.", flush=True)
            archive = monotonic()
            sources.collect_history(root)
            print(f"Global archive — {monotonic() - archive:.0f}s.", flush=True)
        except KeyboardInterrupt:
            for stop in stops.values():
                stop.set()
            raise
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            print(f"Download incomplete — {exc}. Importing available levels.", file=sys.stderr)
            build(root)
            command = "sync.cmd --partial" if partial else "sync.cmd without arguments"
            sys.exit(f"Run {command} to resume.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--offline", action="store_true", help="Use local files only")
    options.add_argument("--refresh", action="store_true", help="Download fresh data from all sites")
    options.add_argument("--partial", action="store_true", help="Download newly listed records using saved pages")
    options.add_argument("--exclude-video", metavar="URL", help="Ignore a video when matching accounts")
    options.add_argument("--restore-video", metavar="URL", help="Use a previously excluded video for matching again")
    args = parser.parse_args()
    root = demonlist.DATA_DIR
    offline = args.offline or args.exclude_video or args.restore_video
    have_global = (root / demonlist.LEVELS_FILE).is_file() and (root / demonlist.CATALOG_FILE).is_file()
    if offline:
        if not have_global:
            raise ValueError("Run download.cmd first to download Global data.")
    else:
        download_sources(root, args.refresh, have_global, partial=args.partial)
    started = monotonic()
    build(root, args.exclude_video, args.restore_video)
    print(f"SQLite import — {monotonic() - started:.0f}s.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Stopped. Run sync.cmd again to resume.")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        sys.exit(f"Sync failed — {exc}")
