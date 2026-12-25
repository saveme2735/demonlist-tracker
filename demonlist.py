"""Download the Global Demonlist Classic ranking using https://demonlist.org/api-docs."""

import argparse
import csv
import http.client
import json
import re
import sqlite3
import sys
import time
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import api_http
from update_cache import Countries, read_json, tail_records

SITE = "https://demonlist.org"
PAGE_SIZE = 50
DATA_DIR = Path(__file__).resolve().parent / "data"
LEVELS_FILE = "levels.json"
CACHE_FILE = ".demonlist-progress.sqlite3"
CATALOG_FILE = "catalog.json"

# Названия в API отличаются от имён SVG, включая отдельные флаги регионов.
FLAGS = dict(pair.split(":") for pair in """
Afghanistan:af Albania:al Algeria:dz Andorra:ad Argentina:ar Armenia:am Aruba:aw
Australia:au Austria:at Azerbaijan:az Bahamas:bs Bahrain:bh Bangladesh:bd Belarus:by
Belgium:be Bolivia:bo Bosnia-and-Herzegovina:ba Brazil:br Bulgaria:bg Cambodia:kh
Canada:ca Canary-Islands:ic Cape-Verde:cv Chile:cl China:cn Colombia:co Costa-Rica:cr
Croatia:hr Cuba:cu Cyprus:cy Czech-Republic:cz Denmark:dk Dominican-Republic:do
Ecuador:ec Egypt:eg El-Salvador:sv England:gb-eng Estonia:ee Ethiopia:et Finland:fi
France:fr Gabon:ga Gambia:gm Georgia:ge Germany:de Ghana:gh Gibraltar:gi Greece:gr
Greenland:gl Guam:gu Guatemala:gt Guernsey:gg Guyana:gy Haiti:ht Honduras:hn
Hong-Kong:hk Hungary:hu Iceland:is India:in Indonesia:id Iran:ir Iraq:iq Ireland:ie
Isle-of-Man:im Israel:il Italy:it Jamaica:jm Japan:jp Jordan:jo Kazakhstan:kz Kenya:ke
Kosovo:xk Kuwait:kw Kyrgyzstan:kg Laos:la Latvia:lv Lebanon:lb Libya:ly Liechtenstein:li
Lithuania:lt Luxembourg:lu Macedonia:mk Malaysia:my Maldives:mv Mali:ml Malta:mt
Mexico:mx Moldova:md Mongolia:mn Montenegro:me Morocco:ma Myanmar:mm Nepal:np
Netherlands:nl New-Zealand:nz Nicaragua:ni Nigeria:ng Norway:no Oman:om Pakistan:pk
Palestine:ps Panama:pa Paraguay:py Peru:pe Philippines:ph Poland:pl Portugal:pt
Puerto-Rico:pr Qatar:qa Republic-of-the-Congo:cg Romania:ro Russia:ru
Saint-Vincent-and-the-Grenadines:vc San-Marino:sm Saudi-Arabia:sa Scotland:gb-sct
Senegal:sn Serbia:rs Singapore:sg Slovakia:sk Slovenia:si Somalia:so South-Africa:za
South-Korea:kr Spain:es Sudan:sd Sweden:se Switzerland:ch Syria:sy Taiwan:tw
Tajikistan:tj Thailand:th Togo:tg Trinidad-and-Tobago:tt Tunisia:tn Turkey:tr
Turkmenistan:tm Ukraine:ua United-Arab-Emirates:ae United-Kingdom:gb United-States:us
Uruguay:uy Uzbekistan:uz Venezuela:ve Vietnam:vn Wales:gb-wls Yemen:ye Zambia:zm
""".split())


class API:
    """Один поток запросов с паузами и повтором при временных сбоях."""

    def __init__(self):
        self.conn = api_http.connect("api.demonlist.org", timeout=30)
        self.next_request = 0.0
        self.interval = 0.30

    def close(self):
        self.conn.close()

    def get(self, path, **params):
        url = path + ("?" + urlencode(params) if params else "")
        for attempt in range(6):
            time.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + self.interval
            delay = 2 ** attempt
            try:
                response = api_http.fetch(self.conn, url, headers={
                    "Accept": "application/json", "User-Agent": "DemonlistExport/1.0"
                })
                body = response.read()
                status = response.status
                reset = response.getheader("RateLimit-Reset", "")
                if response.getheader("RateLimit-Remaining") == "0" and reset.isdigit():
                    self.next_request = time.monotonic() + int(reset) + 1
                if status == 429:
                    wait = response.getheader("Retry-After") or reset
                    delay = max(delay, api_http.retry_after(wait, 61))
                    self.interval = min(2, self.interval * 1.3)
                if status in (408, 429) or status >= 500:
                    raise OSError(f"HTTP {status}")
                if status == 404 and path == "/user/get":
                    return {"country": None}
                if status != 200:
                    raise RuntimeError(f"{url} — HTTP {status}")
                result = json.loads(body)
                if result.get("message") != "success":
                    raise RuntimeError(f"{url} — {result.get('message')}")
                self.interval = max(0.30, self.interval * 0.99)
                return result["data"]
            except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
                self.close()
                if attempt == 5:
                    raise RuntimeError(f"Could not fetch {url} — {error}") from error
                print(f"{error}. Retrying in {delay} seconds.", file=sys.stderr)
                time.sleep(delay)


def get_levels(api):
    levels = []
    ids = set()
    while True:
        page = api.get("/level/classic/list", offset=len(levels), limit=500)["levels"]
        if not page:
            break
        for level in page:
            if level["id"] in ids:
                raise RuntimeError("The ranking changed during the download. Restart the script.")
            ids.add(level["id"])
            levels.append(level)
    if not levels:
        raise RuntimeError("The API returned an empty ranking.")
    return sorted(levels, key=lambda level: level["placement"])


def get_records(api, level_id):
    # При изменении списка между запросами страницы могут пересекаться.
    for _ in range(3):
        records = []
        total = None
        while total is None or len(records) < total:
            page = api.get("/level/classic/record/list", level_id=level_id,
                           limit=PAGE_SIZE, offset=len(records))
            if total is None:
                total = page["total_count"]
                completed = page["completed_count"]
            if (total, completed) != (page["total_count"], page["completed_count"]):
                break
            if not page["records"]:
                break
            records.extend(page["records"])
        if (len(records) == total == len({r["id"] for r in records})
                and sum(r["percent"] == 100 for r in records) == completed):
            return records
    raise RuntimeError(f"Record count for level ID {level_id} does not match the API.")


def video_links(value):
    """Возвращает ссылку на доказательство и отдельно ссылку на YouTube."""
    url = (value or "").strip()
    if not url:
        return None, None
    # В части старых записей ссылка целиком попала внутрь параметра v.
    url = re.sub(r"^https?://(?:www\.)?youtube\.com/watch\?v=(?=https?://)", "", url, flags=re.I)
    url = url.replace("&amp;", "&").split(maxsplit=1)[0]
    short = re.fullmatch(r"([\w-]{11})(?:[?&](.*))?", url, re.ASCII)
    if short:
        url = "https://www.youtube.com/watch?v=" + short[1]
        if short[2]:
            url += "&" + short[2]
    elif re.match(r"^(?:(?:www|m|music)\.)?youtu(?:be\.com|\.be)/", url, re.I):
        url = "https://" + url
    url = re.sub(r"^(https?://youtu\.be)([\w-]{11})(?=[?&#]|$)", r"\1/\2", url)
    url = re.sub(r"^(https?://youtu\.be/[\w-]{11})&", r"\1?", url)
    url = re.sub(r"([?&]v=[\w-]{11})\?", r"\1&", url)
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return None, None
    if parts.scheme not in ("https", "http") or "." not in host:
        return None, None
    if host in ("youtu.be", "www.youtu.be"):
        code = parts.path.strip("/").split("/")[0]
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com",
                  "music.youtube.com", "www.youtube-nocookie.com"):
        code = parse_qs(parts.query).get("v", [""])[0]
        match = re.match(r"^/(?:shorts|live|embed|v)/([\w-]+)", parts.path)
        if match:
            code = match[1]
    else:
        return url, None
    if not re.fullmatch(r"[\w-]{11}", code, re.ASCII):
        return None, None
    return url, url


def player(user_id, name, country, percent, video):
    country = None if country == "Unknown" else country
    flag = FLAGS.get(country)
    video_url, youtube_url = video_links(video)
    result = {
        "user_id": user_id,
        "nickname": name,
        "profile_url": f"{SITE}/profile/{user_id}",
        "country": country,
        "flag_url": f"{SITE}/img/flags/{flag}.svg" if flag else None,
        "progress": percent,
        "video_url": video_url,
        "youtube_url": youtube_url,
    }
    if video and video != video_url:
        result["source_video"] = video
    return result


def global_points(total, minimum, percent):
    """Global Demonlist scoring, https://demonlist.org/guidelines (Points for progresses)."""
    if total is None or total == "":
        return None
    points = Decimal(str(total))
    if percent != 100:
        if minimum is None or percent is None or not 0 < minimum <= percent < 100:
            return None
        # The minimum earns 1/4 of the full score. At 99% it reaches 1/2.
        quarter = points / 4
        points = (quarter if percent == minimum else
                  quarter + quarter * (percent - minimum) / (99 - minimum))
    return str(points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def format_level(level, records, countries):
    minimum = level.get("list_percent")
    total = level.get("points")
    full_points = global_points(total, minimum, 100)
    progress_points = global_points(total, minimum, minimum) if minimum != 100 else None
    verifier = level["verifier"]
    uid = verifier["user_id"]
    verification = player(uid, verifier["username"], countries[uid], 100,
                          level["verification_url"])
    verification["points"] = full_points
    completions, partial = [], []
    for row in records:
        user = row["user"]
        entry = player(user["id"], user["username"], user["country"],
                       row["percent"], row.get("video_url"))
        entry["record_id"] = row["id"]
        entry["points"] = (full_points if row["percent"] == 100 else
                           global_points(total, minimum, row["percent"]))
        (completions if row["percent"] == 100 else partial).append(entry)
    return {
        "id": level["id"],
        "name": level["name"],
        "position": level["placement"],
        "completion_points": full_points,
        "list_percent": minimum,
        "progress_points": progress_points,
        "level_url": f"{SITE}/classic/{level['placement']}",
        "verification_url": verification["video_url"],
        "verifier": verification,
        "first_listed_100_url": completions[0]["video_url"] if completions else None,
        "completions": completions,
        "partial_progress": partial,
    }


def csv_row(writer, values):
    # Защита от интерпретации ников и названий как формул Excel.
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value
    writer.writerow([safe(v) for v in values])


def export(output, levels):
    files = [output / name for name in (LEVELS_FILE, "levels.csv", "records.csv")]
    temp = [p.with_suffix(p.suffix + ".tmp") for p in files]
    full_count = partial_count = 0
    with temp[0].open("w", encoding="utf-8") as data, \
            temp[1].open("w", encoding="utf-8-sig", newline="") as summary, \
            temp[2].open("w", encoding="utf-8-sig", newline="") as details:
        ls = csv.writer(summary, delimiter=";")
        rs = csv.writer(details, delimiter=";")
        base = ["Position", "Level", "Global Level ID", "Level URL", "Verification Video"]
        ls.writerow(base + ["Verifier", "Profile URL", "First Listed Completion Video",
                            "Completions", "Partial Records", "Completion Points",
                            "List Percent (%)", "Progress Points"])
        rs.writerow(base + ["Type", "Nickname", "Profile URL", "Country", "Flag URL", "Progress (%)",
                            "YouTube", "Video", "Player ID", "Record ID", "Global Points"])
        data.write("[\n")
        for i, level in enumerate(levels):
            if i:
                data.write(",\n")
            json.dump(level, data, ensure_ascii=False, indent=2)
            common = [level[k] for k in ("position", "name", "id", "level_url", "verification_url")]
            verifier = level["verifier"]
            full, partial = level["completions"], level["partial_progress"]
            full_count += len(full)
            partial_count += len(partial)
            csv_row(ls, common + [verifier["nickname"], verifier["profile_url"],
                                  level["first_listed_100_url"], len(full), len(partial),
                                  level["completion_points"], level["list_percent"], level["progress_points"]])
            for kind, rows in (("Verification", [verifier]), ("Completion", full),
                               ("Progress", partial)):
                for row in rows:
                    csv_row(rs, common + [kind, row["nickname"], row["profile_url"],
                            row["country"], row["flag_url"], row["progress"], row["youtube_url"],
                            row["video_url"], row["user_id"], row.get("record_id"), row["points"]])
        data.write("\n]\n")
    for src, dest in zip(temp, files):
        src.replace(dest)
    print(f"Completions — {full_count}, partial records — {partial_count}.")


def download(api, db, levels, output):
    db.execute("CREATE TABLE IF NOT EXISTS records (level_id INTEGER PRIMARY KEY, rows_json TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS profiles (id INTEGER PRIMARY KEY, country TEXT)")
    countries = dict(db.execute("SELECT id, country FROM profiles"))

    def cached(level_id):
        row = db.execute("SELECT rows_json FROM records WHERE level_id=?", (level_id,)).fetchone()
        return json.loads(row[0]) if row else None

    for i, level in enumerate(levels, 1):
        lid = level["id"]
        rows = cached(lid)
        if rows is None:
            rows = get_records(api, lid)
            with db:
                db.execute("INSERT INTO records VALUES (?, ?)", (lid, json.dumps(rows, ensure_ascii=False)))
            print(f"[{i}/{len(levels)}] #{level['placement']} {level['name']}  ·  Records — {len(rows)}",
                  flush=True)
        for row in rows:
            user = row["user"]
            countries[user["id"]] = user["country"]

    # Список уровней не содержит стран верификаторов. Запрашиваем только недостающие.
    missing = sorted({level["verifier"]["user_id"] for level in levels} - countries.keys())
    if missing:
        print(f"Verifier profiles to check for country flags — {len(missing)}", flush=True)
    cache = Countries(output / ".global-countries.json")
    try:
        for i, uid in enumerate(missing, 1):
            countries[uid] = cache.get(uid, lambda: api.get("/user/get", id=uid)["country"])
            with db:
                db.execute("INSERT INTO profiles VALUES (?, ?)", (uid, countries[uid]))
            if i % 25 == 0:
                print(f"Profiles — {i}/{len(missing)}", flush=True)
    finally:
        cache.save()
    export(output, (format_level(level, cached(level["id"]), countries) for level in levels))


def update_level_metadata(snapshot, level):
    if (snapshot["position"], snapshot["name"], snapshot.get("list_percent"),
            snapshot.get("completion_points")) == (level["placement"], level["name"],
            level.get("list_percent"), global_points(level.get("points"), level.get("list_percent"), 100)):
        return snapshot
    pos, minimum, total = level["placement"], level.get("list_percent"), level.get("points")
    full_points = global_points(total, minimum, 100)
    snapshot.update(name=level["name"], position=pos, level_url=f"{SITE}/classic/{pos}",
                    completion_points=full_points, list_percent=minimum,
                    progress_points=global_points(total, minimum, minimum) if minimum != 100 else None)
    snapshot["verifier"]["points"] = full_points
    for row in snapshot["completions"]:
        row["points"] = full_points
    for row in snapshot["partial_progress"]:
        row["points"] = global_points(total, minimum, row["progress"])
    return snapshot


def download_partial(api, levels, output):
    file = output / LEVELS_FILE
    saved = {item["id"]: item for item in read_json(file, [])}
    previous = read_json(output / CATALOG_FILE, [])
    verifiers = {item["id"]: (item["verifier"], item["verification_url"]) for item in previous}
    print(f"Global partial refresh — checking the last page of {len(levels)} levels.", flush=True)
    cache = Countries(output / ".global-countries.json")
    additions = rescanned = 0
    try:
        for index, level in enumerate(levels, 1):
            if index % 50 == 0:
                print(f"Global partial refresh — {index - 1}/{len(levels)} checked.", flush=True)
            lid = level["id"]
            old = saved.get(lid)
            known = {row.get("record_id"): row for row in
                     old["completions"] + old["partial_progress"]} if old else {}

            def fetch(page):
                payload = api.get("/level/classic/record/list", level_id=lid,
                                  limit=PAGE_SIZE, offset=page * PAGE_SIZE)
                return payload["total_count"], payload["records"]

            records = tail_records(known, PAGE_SIZE, fetch) if old and None not in known else None
            complete = records is None
            if complete:
                records = get_records(api, lid)
                rescanned += 1
            additions += sum(row["id"] not in known for row in records)
            if not complete and not records and verifiers.get(lid) == (
                level["verifier"], level["verification_url"]
            ):
                saved[lid] = update_level_metadata(old, level)
                continue
            countries = {row["user"]["id"]: row["user"]["country"] for row in records}
            uid = level["verifier"]["user_id"]
            if uid not in countries:
                countries[uid] = cache.get(uid, lambda: api.get("/user/get", id=uid)["country"])
            snapshot = format_level(level, records, countries)
            if not complete:
                update_level_metadata(old, level)
                for key in ("completions", "partial_progress"):
                    snapshot[key][:0] = old[key]
                if old["completions"]:
                    snapshot["first_listed_100_url"] = old["completions"][0]["video_url"]
            saved[lid] = snapshot
    finally:
        cache.save()
    export(output, (saved[item["id"]] for item in levels))
    print(f"Global partial refresh — {additions} new records, {rescanned} full level scans.", flush=True)


def main(argv=None, *, on_catalog=None, partial=False):
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int, help="Download the first N levels")
    selection.add_argument("--positions", type=int, nargs="+", help="Select ranks, e.g. 1 8 173")
    parser.add_argument("--out", type=Path, help="Output folder")
    parser.add_argument("--fresh", action="store_true", help="Start over without resuming a previous download")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    subset = args.limit is not None or args.positions is not None
    output = args.out or (DATA_DIR.with_name("sample") if subset else DATA_DIR)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    cache = output / CACHE_FILE
    with closing(API()) as api:
        print("Fetching the Global Demonlist ranking…", flush=True)
        levels = get_levels(api)[:args.limit]
        if args.positions:
            selected = set(args.positions)
            levels = [level for level in levels if level["placement"] in selected]
            absent = selected - {level["placement"] for level in levels}
            if absent:
                parser.error(f"Ranks missing from the list — {sorted(absent)}")
        print(f"Levels to download — {len(levels)}. Output folder — {output}", flush=True)
        # Пока выгрузка не завершена, консоль связывает ID из SQLite с именами уровней.
        project_catalog = output == DATA_DIR and not subset
        if on_catalog is not None:
            on_catalog(levels)
        if partial:
            download_partial(api, levels, output)
        if project_catalog:
            catalog = output / CATALOG_FILE
            temp = catalog.with_suffix(".json.tmp")
            temp.write_text(json.dumps(levels, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(catalog)
        if partial:
            return
        if cache.exists() and args.fresh:
            cache.unlink()
        if cache.exists():
            print("Resuming from the last saved level.", flush=True)
        with closing(sqlite3.connect(cache)) as db:
            download(api, db, levels, output)
    cache.unlink()
    print(f"Saved levels.json, levels.csv and records.csv in {output}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped. Run the same command to resume.")
    except (RuntimeError, OSError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
        sys.exit(f"Error — {exc}\nRun the same command to resume.")
