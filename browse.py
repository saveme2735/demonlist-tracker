"""Browse the merged database in read-only mode."""
import json
import sqlite3
from collections import Counter
from contextlib import closing

from adapters import LABEL, COUNTRIES
from menus import HOME, LEVEL, PERSON, level_query

PAGE = 15


def norm(value):
    return " ".join(value.casefold().replace("-", " ").split())


def location(level):
    rank = level["position"]
    prefix = f"#{rank}" if rank is not None else "Archived"
    pc = level["pointer_position"]
    tag = f"  [Pointercrate #{pc}]" if pc else ""
    return f"{prefix}  {level['name']}  ·  GD ID {level['gd_id']}{tag}"


def country(code):
    return COUNTRIES.get(code, code) or "Unknown"


def find_levels(db, query):
    text = query.strip()
    if text.startswith("#") and text[1:].isdecimal():
        return list(db.execute("SELECT * FROM levels WHERE position=?", (text[1:],)))
    if text.lower().startswith("id "):
        return list(db.execute("SELECT * FROM levels WHERE gd_id=?", (text[3:].strip(),)))
    if text.isdecimal():
        found = list(db.execute("SELECT * FROM levels WHERE gd_id=?", (text,)))
        if found:
            return found
    levels = list(db.execute("SELECT * FROM levels ORDER BY position IS NULL,position,gd_id"))
    exact = [x for x in levels if x["name"].strip().casefold() == text.casefold()]
    return exact or [x for x in levels if norm(text) in norm(x["name"])]


def aliases(profiles):
    return {name.casefold() for p in profiles for name in (p["name"], p.get("username")) if name}


def find_people(db, term):
    if term.startswith("@") and term[1:].isdecimal():
        return [r[0] for r in db.execute("SELECT coalesce(redirect_to,id) FROM players WHERE id=?", (term[1:],))]
    exact, partial = [], []
    for row in db.execute("SELECT id,profiles FROM players WHERE redirect_to IS NULL"):
        names = aliases(json.loads(row["profiles"]))
        if term.casefold() in names:
            exact.append(row["id"])
        elif any(term.casefold() in nick for nick in names):
            partial.append(row["id"])
    return exact or partial


def profile(db, pid):
    return db.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()


def describe_hardest(db, pid):
    level = db.execute("""
        SELECT l.* FROM achievements a JOIN levels l ON l.gd_id=a.gd_id
        WHERE a.player_id=? AND a.progress=100 AND l.position IS NOT NULL
        ORDER BY l.position, l.gd_id LIMIT 1
    """, (pid,)).fetchone()
    if level is None:
        print("Hardest level — no completed levels currently ranked on Global.")
        return
    print(f"Hardest level on Global — #{level['position']} {level['name']}  ·  GD ID {level['gd_id']}")
    describe_level_hardest(db, level, in_profile=True)


def describe_level_hardest(db, level, *, in_profile=False):
    if level["position"] is None:
        print("Hardest level comparison unavailable — this level has no current Global rank.")
        return

    # Scan ranked levels first so SQLite can read completions from the by_level index.
    same, easier, harder, total = db.execute("""
        WITH best AS (
            SELECT a.player_id, min(l.position) AS best_rank, max(l.gd_id=:gd) AS has_level
            FROM levels l CROSS JOIN achievements a ON a.gd_id=l.gd_id
            WHERE l.position IS NOT NULL AND a.progress=100
            GROUP BY a.player_id
        )
        SELECT count(*) FILTER (WHERE best_rank=:rank AND has_level),
               count(*) FILTER (WHERE best_rank>:rank),
               count(*) FILTER (WHERE best_rank<:rank),
               count(*)
        FROM best
    """, {"gd": level["gd_id"], "rank": level["position"]}).fetchone()
    if in_profile:
        print(f"Other players with the same hardest level — {same - 1:,}")
    else:
        print(f"Players with this level as their hardest — {same:,}")
    print(f"Players whose hardest level is easier — {easier:,}")
    print(f"Players whose hardest level is harder — {harder:,}")
    if same:
        # Players tied on the same level share the first place in their group.
        rank = harder + 1
        percent = 100 * rank / total
        top = f"{percent:.2f}%" if percent >= 0.01 else f"{percent:.2g}%"
        print(f"Rank by hardest level — #{rank:,} of {total:,} players  ·  Top {top}")


def describe_player(db, pid):
    row = profile(db, pid)
    stats = db.execute("""SELECT count(*) AS levels, sum(progress=100) AS completed,
                          sum(verified) AS verified FROM results WHERE player_id=?""", (pid,)).fetchone()
    print(f"\n@{pid}  {row['nickname']}  ·  Country — {country(row['country'])}"
          f"  ·  Initial country — {country(row['initial_country'])}")
    if stats["levels"]:
        print(f"Unique levels completed — {stats['completed']}, verifications — {stats['verified']}, "
              f"levels in progress — {stats['levels'] - stats['completed']}.")
    profiles = json.loads(row["profiles"])
    n = db.execute("""SELECT count(*) FROM conflicts c JOIN players a ON a.id=c.left_id
                    JOIN players b ON b.id=c.right_id WHERE coalesce(a.redirect_to,a.id)=?
                    OR coalesce(b.redirect_to,b.id)=?""", (pid, pid)).fetchone()[0]
    if n:
        print(f"Matches to review — {n}. Type 'conflicts' to see them.")
    for p in profiles:
        status = "  [Banned]" if p["banned"] else ""
        print(f"  {LABEL[p['source']]}  {p['name']}  {p['country'] or '—'}  {p['profile']}{status}")
    possible = json.loads(row["possible_matches"])
    if possible:
        print("Possible match —", ", ".join(f"@{n}" for n in possible))


def describe_level(db, level):
    gd = level["gd_id"]
    print("\n" + location(level))
    if level["position"]:
        print(f"https://demonlist.org/classic/{level['position']}")
    # Use the level and achievement indexes to read only this level's confirmations.
    counts = Counter()
    for r in db.execute("""SELECT c.source,c.kind,c.nickname,c.video
                           FROM achievements a JOIN confirmations c ON c.achievement_id=a.id
                           WHERE a.gd_id=?""", (gd,)):
        counts[r["source"]] += 1
        if r["source"] == "global" and r["kind"] == "verification":
            print(f"Global verifier — {r['nickname']}  ·  Video — {r['video'] or 'Unavailable'}")
    full, partial = db.execute("""SELECT sum(progress=100),sum(progress<100)
                                 FROM results WHERE gd_id=?""", (gd,)).fetchone()
    print(f"Victors including verifiers — {full or 0}. Players with partial progress — {partial or 0}.")
    print("Confirmations —", "  ·  ".join(f"{LABEL[s]} {n}" for s, n in sorted(counts.items())))


def people(db, gd, partial=False, name="", region=""):
    cmp = "<" if partial else "="
    rows = db.execute(f"""SELECT r.*,p.country,p.nickname,p.profiles
        FROM results r JOIN players p ON r.player_id=p.id
        WHERE r.gd_id=? AND r.progress{cmp}100
        ORDER BY r.progress DESC,r.verified DESC,p.nickname COLLATE NOCASE,p.id""", (gd,))
    return [r for r in rows if (not region or norm(region) in (norm(r["country"] or ""), norm(country(r["country"]))))
            and (not name or any(name.casefold() in nick for nick in aliases(json.loads(r["profiles"]))))]


def player_levels(db, pid, cmd):
    sql = """SELECT r.*,l.name,l.position,l.pointer_position FROM results r
             JOIN levels l ON l.gd_id=r.gd_id WHERE player_id=?"""
    sql += {"progress": " AND r.progress<100", "completed": " AND r.progress=100"}.get(cmd, "")
    return list(db.execute(sql + " ORDER BY l.position IS NULL,l.position", (pid,)))


def details(db, pid, gd, raw=False):
    row = profile(db, pid)
    profiles = {p["origin"]: p for p in json.loads(row["profiles"])}
    lvl = db.execute("SELECT * FROM levels WHERE gd_id=?", (gd,)).fetchone()
    print(f"\n@{pid}  {row['nickname']}  ·  {location(lvl)}")
    records = db.execute("""SELECT c.* FROM achievements a JOIN confirmations c ON c.achievement_id=a.id
                            WHERE a.player_id=? AND a.gd_id=? ORDER BY a.progress DESC,a.id,c.source""", (pid, gd))
    previous = None
    for c in records:
        if previous != c["achievement_id"]:
            previous = c["achievement_id"]
            print(f"  Record {previous}")
        p = profiles[c["origin_id"]]
        flags = ("  [Banned]" if p["banned"] else "") + ("  [Deleted]" if c["deleted"] else "")
        print(f"    {LABEL[c['source']]}  {c['nickname']}  {c['progress']}%  {c['kind']}{flags}")
        print(f"    Profile — {p['profile']}  ·  Country — {country(p['country'])}")
        print("    Video —", c["video"] or "Unavailable")
        if c["achieved_at"]:
            print("    Completion date —", c["achieved_at"])
        if raw:
            print(json.dumps(json.loads(c["raw"]), ensure_ascii=False, indent=2))


def page(rows, offset, person):
    if not rows:
        print("No matching records.")
        return
    for i, row in enumerate(rows[offset:offset + PAGE], offset + 1):
        subject = location(row) if person else f"@{row['player_id']}  {row['nickname']}  ·  {country(row['country'])}"
        verified = "  [Verification]" if row["verified"] else ""
        print(f"{i:>4}.  {row['progress']:>3}%  {subject}{verified}")
    print(f"Rows {offset+1}–{min(offset+PAGE,len(rows))} of {len(rows)}. Enter a row number for confirmations and links.")


def history(db, level, pid):
    if pid:
        rows = db.execute("""SELECT observed_at,event,previous,current FROM events
                          WHERE entity='player' AND identifier=? ORDER BY id DESC LIMIT 25""", (str(pid),))
        for r in rows:
            print(r[0], r[1], r[2], "→", r[3])
    else:
        last = None
        for date, pos in db.execute("SELECT date,position FROM global_history WHERE global_id=? ORDER BY date",
                                    (level["global_id"],)):
            if pos != last:
                print(date[:10], f"#{pos}")
                last = pos
        for r in db.execute("""SELECT observed_at,event,current FROM events
                         WHERE entity='level' AND identifier=? ORDER BY id""", (str(level["gd_id"]),)):
            print(r[0][:10], r[1], r[2])


def links(db, pid):
    ids = {p["origin"]: p["name"] for p in json.loads(profile(db, pid)["profiles"])}
    rows = db.execute("""SELECT left_id,right_id,video_key FROM links
                   WHERE video_key NOT IN (SELECT video_key FROM excluded_videos) AND left_id IN
                   (SELECT id FROM players WHERE redirect_to=? OR id=?) ORDER BY video_key""", (pid, pid))
    for a, b, key in rows:
        if b in ids:
            print(f"{ids[a]} ↔ {ids[b]}  {key}")


def conflicts(db, pid=None):
    rows = db.execute("""SELECT coalesce(a.redirect_to,a.id) AS x,coalesce(b.redirect_to,b.id) AS y,
                  c.left_id,c.right_id,c.videos,
                  (SELECT video_key FROM links WHERE left_id=c.left_id AND right_id=c.right_id
                    AND video_key NOT IN (SELECT video_key FROM excluded_videos) LIMIT 1)
                  FROM conflicts c JOIN players a ON a.id=c.left_id JOIN players b ON b.id=c.right_id
                  ORDER BY c.videos DESC,c.left_id,c.right_id""")
    found = 0
    for a, b, left, right, n, example in rows:
        if pid and pid not in (a, b):
            continue
        found += 1
        if not pid and found > 25:
            continue
        labels = []
        for owner, origin in ((a, left), (b, right)):
            p = next(r for r in json.loads(profile(db, owner)["profiles"]) if r["origin"] == origin)
            labels.append(f"@{owner} {LABEL[p['source']]} {p['name']}")
        print(" ↔ ".join(labels), f"  ·  shared videos {n}  ·  {example}")
    print(f"Conflicting matches — {found}. The profiles remain separate.")
    if not pid and found > 25:
        print("Showing the first 25. Open a player with @ID to see all their conflicts.")


def commands(db, level=None, pid=None):
    """Return the next query, an empty string for the main menu, or None to exit."""
    def info():
        if pid:
            describe_player(db, pid)
        else:
            describe_level(db, level)
    info()
    help_text = PERSON if pid else LEVEL
    print(help_text)
    title = f"@{pid}" if pid else level["name"]
    rows, offset = [], 0
    while True:
        parts = input(f"\n{title} > ").strip().split(maxsplit=1)
        if not parts:
            continue
        cmd, arg = parts[0].casefold(), parts[1] if len(parts) > 1 else ""
        if cmd in ("exit", "quit", "q"):
            return None
        if cmd in ("level", "search"):
            return arg
        if cmd in ("0", "back"):
            return ""
        if cmd == "info":
            info()
        elif cmd == "hardest":
            if pid:
                describe_hardest(db, pid)
            else:
                describe_level_hardest(db, level)
        elif cmd == "history":
            history(db, level, pid)
        elif cmd == "links" and pid:
            links(db, pid)
        elif cmd == "conflicts" and pid:
            conflicts(db, pid)
        elif cmd == "countries" and not pid:
            counts = Counter(country(r["country"]) for r in people(db, level["gd_id"]))
            print("Total victors —", sum(counts.values()))
            for label, n in counts.most_common():
                print(f"{label:<26} {n:>6}")
        elif cmd in ("next", "prev", "previous"):
            new = offset + (PAGE if cmd == "next" else -PAGE)
            if 0 <= new < len(rows):
                offset = new
                page(rows, offset, pid)
            else:
                print("Page unavailable.")
        elif cmd.isdecimal() or cmd in ("profile", "data"):
            number = cmd if cmd.isdecimal() else arg
            if not number.isdecimal() or len(number)>9 or not 1 <= int(number) <= len(rows):
                print("Enter a row number from the last list.")
                continue
            item = rows[int(number) - 1]
            if cmd == "profile" and not pid:
                return commands(db, pid=item["player_id"])
            details(db, item["player_id"], item["gd_id"], cmd == "data")
        elif (pid and cmd in ("list", "completed", "progress")) or (
                not pid and cmd in ("victors", "list", "progress", "player", "country")):
            if cmd in ("player", "country") and not arg:
                print("Enter a player name or country after the command.")
                continue
            if pid:
                rows = player_levels(db, pid, cmd)
            else:
                rows = people(db, level["gd_id"], cmd == "progress",
                              arg if cmd == "player" else "", arg if cmd == "country" else "")
            offset = 0
            page(rows, offset, pid)
            if len(rows) == 1:
                details(db, rows[0]["player_id"], rows[0]["gd_id"])
        else:
            print(help_text)


def archive(db):
    # Старые снимки Global содержат только внутренний ID сайта.
    for row in db.execute("""SELECT h.global_id,h.name,max(h.date),l.gd_id FROM global_history h
            LEFT JOIN levels l ON l.global_id=h.global_id WHERE l.position IS NULL
            GROUP BY h.global_id ORDER BY h.name"""):
        print(f"{row[1]} · Global ID {row[0]} · GD ID {row[3] or 'unknown'} · {row[2][:10]}")
    for row in db.execute("SELECT * FROM levels WHERE position IS NULL AND global_id NOT IN (SELECT global_id FROM global_history)"):
        print(location(row))


def open_level(db, query):
    hits = find_levels(db, query)
    if len(hits) == 1:
        return commands(db, level=hits[0])
    if not hits:
        print("Level not found. Try part of the name.")
    else:
        for item in hits[:30]:
            print(location(item))
        print(f"Found {len(hits)} levels. Refine the name or enter 'id <GD ID>'.")
    return ""


def run(path):
    from sync import report
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        print("Demonlist Tracker  · ", path)
        report(db)
        print(HOME)
        pending = ""
        while pending is not None:
            if pending:
                pending = open_level(db, pending)
                continue
            text = input("\nSearch > ").strip()
            cmd = text.casefold()
            if cmd in ("exit", "quit", "q"):
                return
            if cmd in ("help", ""):
                print(HOME)
            elif cmd == "stats":
                report(db)
            elif cmd == "archive":
                archive(db)
            elif cmd == "conflicts":
                conflicts(db)
            elif cmd.startswith(("player ", "@")):
                hits = find_people(db, text if cmd.startswith("@") else text.split(maxsplit=1)[1])
                if not hits:
                    print("Player not found.")
                elif len(hits) == 1:
                    pending = commands(db, pid=hits[0])
                else:
                    for pid in hits[:30]:
                        p = profile(db, pid)
                        print(f"@{pid}  {p['nickname']}  ·  {country(p['country'])}")
                    print(f"Found {len(hits)} players. Refine the name or enter @ID.")
            else:
                pending = level_query(text)
                if not pending:
                    print(HOME)
