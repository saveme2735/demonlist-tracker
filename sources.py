"""Download public AREDL and Pointercrate data and Global ranking history."""
import argparse
import gzip
import http.client
import io
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path

import api_http
from update_cache import Countries, tail_records

ROOT = Path(__file__).resolve().parent / "data"
DB_NAME = "demonlist.sqlite3"
SITES = ("aredl", "pointercrate")
HEADERS = {"Accept": "application/json", "Accept-Encoding": "gzip",
           "User-Agent": "DemonlistTracker/1.0 (+https://github.com/saveme2735/demonlist-tracker)"}


class MissingResource(RuntimeError):
    pass


class Client:
    """Лимит общий для потоков одного сайта. Соединение у каждого потока своё."""
    def __init__(self, host, interval, stop=None):
        self.host = host
        self.interval = interval
        self.base_interval = interval
        self.lock = threading.Lock()
        self.local = threading.local()
        self.next_call = 0
        self.stop = stop or threading.Event()

    def get(self, path):
        for attempt in range(6):
            while not self.stop.is_set():
                with self.lock:
                    now = time.monotonic()
                    wait = self.next_call - now
                    if wait <= 0:
                        self.next_call = now + self.interval
                        break
                self.stop.wait(wait)
            else:
                raise RuntimeError("Download interrupted")
            if not hasattr(self.local, "conn"):
                self.local.conn = api_http.connect(self.host, timeout=40)
            conn = self.local.conn
            delay = 2 ** attempt
            try:
                resp = api_http.fetch(conn, path, HEADERS)
                raw = resp.read()
                if resp.status == 429:
                    wait = resp.getheader("Retry-After", "")
                    delay = max(delay, api_http.retry_after(wait, 60))
                    with self.lock:
                        self.next_call = max(self.next_call, time.monotonic() + delay)
                        self.interval = min(2, self.interval * 1.3)
                    print(f"{self.host} — rate limit reached. Retrying in {delay} seconds.", flush=True)
                if resp.status in (408, 429) or resp.status >= 500:
                    raise OSError(f"HTTP {resp.status}")
                if resp.status == 404:
                    raise MissingResource(f"HTTP 404 — {self.host}{path}")
                if resp.status != 200:
                    if resp.status in (401, 403):
                        self.stop.set()
                    raise RuntimeError(f"HTTP {resp.status} — {self.host}{path}")
                if resp.getheader("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                result = json.loads(raw)
                with self.lock:
                    self.interval = max(self.base_interval, self.interval * 0.99)
                return result
            except (OSError, http.client.HTTPException, ValueError, EOFError) as exc:
                conn.close()
                if attempt == 5:
                    raise RuntimeError(f"{self.host}{path} — {exc}") from exc
                self.stop.wait(delay)


def pointer_list(client):
    after = 0
    levels = []
    while True:
        page = client.get(f"/api/v2/demons/listed/?limit=100&after={after}")
        if not isinstance(page, list):
            raise ValueError("Invalid Pointercrate list format")
        if not page:
            break
        if page[0]["position"] <= after:
            raise ValueError("Pointercrate returned a repeated page")
        levels.extend(page)
        after = page[-1]["position"]
        if len(page) < 100:
            break
    return levels


def aredl_records(client, path):
    # Порядок и состав страниц могут измениться во время скачивания.
    for _ in range(3):
        rows = []
        page = 1
        while True:
            result = client.get(f"{path}/records?per_page=100&page={page}")
            if page == 1:
                count = result["count"]
            if result["page"] != page or result["count"] != count:
                break
            rows.extend(result["data"])
            if page >= result["pages"] or not result["data"]:
                if len(rows) == count == len({r["id"] for r in rows}):
                    return rows
                break
            page += 1
    raise ValueError(f"AREDL record count mismatch — {path}")


def save(path, obj):
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    with temp.open("wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, compresslevel=3, mtime=0
    ) as compressed, io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as file:
        # Refresh the file's mtime for resume checkpoints without changing the import fingerprint.
        json.dump(obj, file, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    temp.replace(path)


def read(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


def detail_file(folder, key):
    if not re.fullmatch(r"[a-f0-9-]+", str(key)):
        raise ValueError("Invalid source ID")
    return folder / f"{key}.json.gz"


def fetch_level(client, site, folder, level, generation, *, partial=False):
    key = level["id"]
    target = detail_file(folder, key)
    if not partial and target.exists() and target.stat().st_mtime_ns >= generation:
        return
    if site == "aredl":
        path = f"/v2/api/aredl/levels/{key}"
        if partial and target.is_file():
            detail = read(target)

            def fetch(page):
                payload = client.get(f"{path}/records?per_page=100&page={page + 1}")
                if payload["page"] != page + 1:
                    raise ValueError(f"Unexpected AREDL page — {path}")
                return payload["count"], payload["data"]

            current = detail["records"]
            additions = tail_records({row["id"] for row in current}, 100, fetch)
            if additions == []:
                return
            detail["records"] = aredl_records(client, path) if additions is None else current + additions
        else:
            detail = client.get(path)
            if not isinstance(detail.get("verifications"), list):
                raise ValueError("AREDL verification list is missing")
            detail["records"] = aredl_records(client, path)
    else:
        detail = client.get(f"/api/v2/demons/{key}/")["data"]
    if (detail["id"] != key or detail["level_id"] != level["level_id"]
            or not isinstance(detail["records"], list)):
        raise ValueError(f"Unexpected level details for {site} {key}")
    save(target, detail)


def verifier_flags(client, folder, site, items, generation):
    """Дозапрашиваем только профили, для которых карточки не содержат поля страны."""
    flags_file = folder / "verifier-flags.json.gz"
    if generation is not None and flags_file.exists() and flags_file.stat().st_mtime_ns >= generation:
        return
    aredl = site == "aredl"
    known, verifiers = set(), set()
    for item in items:
        path = detail_file(folder, item["id"])
        if not path.exists():
            continue
        detail = read(path)
        if aredl:
            verifiers.update(v["submitted_by"]["id"] for v in detail["verifications"])
            known.update(r["submitted_by"]["id"] for r in detail["records"]
                         if "country" in r["submitted_by"])
        else:
            if detail.get("verifier"):
                verifiers.add(detail["verifier"]["id"])
            known.update(r["player"]["id"] for r in detail["records"] if "nationality" in r)
    flags = {}
    cache = Countries(folder / ".countries.json")
    missing = sorted(verifiers - known)
    print(f"{site}  ·  Verifier profiles to check for country flags — {len(missing)}", flush=True)
    def country(uid):
        try:
            if aredl:
                return client.get(f"/v2/api/users/{uid}").get("country")
            person = client.get(f"/api/v1/players/{uid}/")["data"]
            return (person.get("nationality") or {}).get("country_code")
        except MissingResource:
            return ""

    try:
        for uid in missing:
            if not re.fullmatch(r"[a-f0-9-]+", str(uid)):
                raise ValueError("Invalid verifier ID")
            code = cache.get(uid, lambda: country(uid))
            if code != "":
                flags[str(uid)] = code
    finally:
        cache.save()
    save(flags_file, flags)


def pointer_new_levels(client, root, items):
    db = root / DB_NAME
    if not db.is_file():
        return {item["id"] for item in items}
    allowed = {item["id"] for item in items}
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        known = {int(row[0]) for row in conn.execute(
            "SELECT remote_id FROM confirmations WHERE source='pointercrate'") if row[0].isdigit()}
    if not known:
        return allowed
    # Revisit recent IDs because submission order and approval order can differ.
    after = max(0, max(known) - 1000)
    changed = set()
    while True:
        rows = client.get(f"/api/v1/records/?after={after}&limit=100")
        if not isinstance(rows, list):
            raise ValueError("Invalid Pointercrate records page")
        for row in rows:
            if row["id"] <= after:
                raise ValueError("Pointercrate returned a repeated records page")
            after = row["id"]
            demon = row["demon"]["id"]
            if demon in allowed and after not in known:
                changed.add(demon)
        if len(rows) < 100:
            return changed


def collect(site, allowed, root, refresh=False, stop=None, *, partial=False):
    folder = root / "sources" / site
    folder.mkdir(parents=True, exist_ok=True)
    index = folder / "index.json.gz"
    aredl = site == "aredl"
    client = Client("api.aredl.net" if aredl else "pointercrate.com", .38 if aredl else .26, stop)
    if refresh or partial or not index.exists():
        catalog = client.get("/v2/api/aredl/levels") if aredl else pointer_list(client)
        if not isinstance(catalog, list) or not catalog or not any(x["level_id"] in allowed for x in catalog):
            raise ValueError(f"Empty or invalid catalog for {site}")
        if not partial:
            save(index, catalog)
    else:
        catalog = read(index)
    items = [i for i in catalog if i["level_id"] in allowed]
    selected = items
    if partial and not aredl:
        changed = pointer_new_levels(client, root, items)
        selected = [i for i in items if i["id"] in changed or not detail_file(folder, i["id"]).is_file()]
    generation = None if partial else index.stat().st_mtime_ns
    print(f"{site} — checking {len(selected)}/{len(items)} levels.", flush=True)
    errors = []
    pool = ThreadPoolExecutor(max_workers=4 if aredl else 2)
    try:
        tasks = {pool.submit(fetch_level, client, site, folder, i, generation, partial=partial): i
                 for i in selected}
        for n, task in enumerate(as_completed(tasks), 1):
            try:
                task.result()
            except Exception as exc:
                if client.stop.is_set():
                    raise
                errors.append(tasks[task]["id"])
                print(f"{site} {tasks[task]['name']} — {exc}", flush=True)
                if len(errors) >= 15:
                    raise RuntimeError(f"Too many errors from {site}") from exc
            if n % 50 == 0 or n == len(selected):
                print(f"{site} — {n}/{len(selected)}, errors {len(errors)}", flush=True)
    except BaseException:
        client.stop.set()
        raise
    finally:
        pool.shutdown(wait=True)
    if errors:
        raise RuntimeError(f"{site} — retry the download for {len(errors)} levels.")
    verifier_flags(client, folder, site, items, generation)
    if partial:
        save(index, catalog)


def allowed_ids(root, catalog=None):
    if catalog is None:
        catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8-sig"))
    ids = {i["ingame_id"] for i in catalog}
    db = root / DB_NAME
    if db.exists():
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            ids.update(r[0] for r in conn.execute("SELECT gd_id FROM levels"))
    return ids


def collect_history(root):
    """В архиве Global есть внутренний ID и историческая позиция, но нет GD ID."""
    from demonlist import API
    folder = root / "sources" / "history"
    folder.mkdir(parents=True, exist_ok=True)
    with closing(API()) as api:
        dates = sorted(set(api.get("/level/classic/time_machine/date/list")["dates"]))
        for n, date in enumerate(dates, 1):
            filename = re.sub(r"[^0-9]", "", date)
            path = folder / f"{filename}.json.gz"
            if path.exists():
                continue
            levels = api.get("/level/classic/time_machine/get", date=date)["levels"]
            save(path, {"date": date, "levels": levels})
            if n % 50 == 0 or n == len(dates):
                print(f"Global archive — {n}/{len(dates)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", choices=(*SITES, "history"))
    parser.add_argument("--refresh", action="store_true", help="Refresh previously downloaded level data")
    args = parser.parse_args()
    if args.site == "history":
        collect_history(ROOT)
    else:
        collect_all(ROOT, (args.site,) if args.site else SITES, args.refresh)


def collect_all(root, sites=SITES, refresh=False, *, stops=None, catalog=None, partial=False):
    allowed = allowed_ids(root, catalog)
    if stops is None:
        stops = {site: threading.Event() for site in sites}
    with ThreadPoolExecutor(max_workers=len(sites)) as pool:
        jobs = [pool.submit(collect, site, allowed, root, refresh, stops[site], partial=partial) for site in sites]
        try:
            for job in as_completed(jobs):
                job.result()
        except KeyboardInterrupt:
            for stop in stops.values():
                stop.set()
            raise


if __name__ == "__main__":
    main()
