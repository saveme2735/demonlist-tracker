"""Транзакционный импорт, постоянные ID игроков, сопоставление и история."""
import itertools
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from adapters import PRIORITY, video_key


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA cache_size=-65536")
    db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
    return db


UPSERT = """
INSERT INTO confirmations
    (source,remote_id,gd_id,origin_id,source_user,nickname,progress,kind,video,video_key,
     achieved_at,approved_at,deleted,raw,first_seen,updated)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(source,remote_id) DO UPDATE SET
    origin_id=excluded.origin_id, source_user=excluded.source_user, nickname=excluded.nickname,
    gd_id=excluded.gd_id, progress=excluded.progress, kind=excluded.kind, video=excluded.video,
    video_key=excluded.video_key, achieved_at=excluded.achieved_at, approved_at=excluded.approved_at,
    deleted=excluded.deleted,raw=excluded.raw,updated=excluded.updated
WHERE confirmations.raw IS NOT excluded.raw OR confirmations.deleted != excluded.deleted
   OR confirmations.origin_id != excluded.origin_id OR confirmations.gd_id != excluded.gd_id
   OR confirmations.video IS NOT excluded.video OR confirmations.progress != excluded.progress
   OR confirmations.kind != excluded.kind
"""


class Importer:
    """Используется внутри одной транзакции. Не открывает соединений с сетью."""
    def __init__(self, db):
        self.db = db
        self.now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.profiles = {}
        self.origin = {}
        self.levels = {r["gd_id"]: dict(r) for r in db.execute("SELECT * FROM levels")}
        for row in db.execute("SELECT profiles FROM players WHERE redirect_to IS NULL"):
            for profile in json.loads(row[0]):
                self.profiles[profile["origin"]] = profile
                self.origin[profile["source"], profile["uid"]] = profile["origin"]
        self.touched = set()
        self.changes = 0
        # Use individual statements to keep the caller's transaction open.
        db.execute("CREATE TEMP TABLE IF NOT EXISTS changed_levels(gd_id INTEGER PRIMARY KEY)")
        db.execute("CREATE TEMP TABLE IF NOT EXISTS changed_videos(video_key TEXT PRIMARY KEY)")
        db.execute("DELETE FROM changed_levels")
        db.execute("DELETE FROM changed_videos")
        db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS achievement_new
            AFTER INSERT ON main.confirmations BEGIN
                INSERT INTO changed_levels VALUES(NEW.gd_id) ON CONFLICT DO NOTHING;
                INSERT INTO changed_videos SELECT NEW.video_key WHERE NEW.video_key IS NOT NULL
                    ON CONFLICT DO NOTHING;
            END""")
        db.execute("""CREATE TEMP TRIGGER IF NOT EXISTS achievement_changed
            AFTER UPDATE OF origin_id,gd_id,video_key,progress,kind ON main.confirmations
            WHEN OLD.origin_id!=NEW.origin_id OR OLD.gd_id!=NEW.gd_id
                OR OLD.video_key IS NOT NEW.video_key OR OLD.progress!=NEW.progress OR OLD.kind!=NEW.kind
            BEGIN
                INSERT INTO changed_levels VALUES(OLD.gd_id) ON CONFLICT DO NOTHING;
                INSERT INTO changed_levels VALUES(NEW.gd_id) ON CONFLICT DO NOTHING;
                INSERT INTO changed_videos SELECT NEW.video_key WHERE NEW.video_key IS NOT NULL
                    AND (OLD.video_key IS NOT NEW.video_key OR OLD.origin_id!=NEW.origin_id)
                    ON CONFLICT DO NOTHING;
            END""")

    def event(self, entity, key, name, previous, current):
        self.db.execute("""INSERT INTO events(observed_at,entity,identifier,event,previous,current)
                           VALUES(?,?,?,?,?,?)""",
                        (self.now, entity, str(key), name, encode(previous), encode(current)))

    def level(self, gd_id, global_id, name, position):
        if not isinstance(gd_id, int) or gd_id < 1:
            raise ValueError(f"Invalid GD ID for level {name}")
        if gd_id not in self.levels:
            self.db.execute("""INSERT INTO levels(gd_id,global_id,name,position,first_seen)
                               VALUES(?,?,?,?,?)""", (gd_id, global_id, name, position, self.now))
            self.levels[gd_id] = dict(gd_id=gd_id, global_id=global_id, name=name,
                                      position=position, pointer_position=None)
            self.event("level", gd_id, "added", None, self.levels[gd_id])
            return
        old = self.levels[gd_id]
        if old["global_id"] != global_id:
            raise ValueError(f"Conflicting Global IDs for GD ID {gd_id}")
        if (old["name"], old["position"]) == (name, position):
            return
        for key, value in (("name", name), ("position", position)):
            if old[key] != value:
                self.event("level", gd_id, key, old[key], value)
                old[key] = value
        self.db.execute("UPDATE levels SET name=?,position=? WHERE gd_id=?", (name, position, gd_id))

    def positions(self, field, positions):
        if field not in ("position", "pointer_position"):
            raise ValueError(field)
        for gd_id, level in self.levels.items():
            pos = positions.get(gd_id)
            if pos != level[field]:
                self.event("level", gd_id, field, level[field], pos)
                self.db.execute(f"UPDATE levels SET {field}=? WHERE gd_id=?", (pos, gd_id))
                level[field] = pos

    def source_level(self, site, key, gd_id, payload):
        self.db.execute("""INSERT INTO source_levels VALUES(?,?,?,?,?)
            ON CONFLICT(source,remote_id) DO UPDATE SET
            gd_id=excluded.gd_id,payload=excluded.payload,updated=excluded.updated
            WHERE payload IS NOT excluded.payload OR gd_id!=excluded.gd_id""",
                        (site, str(key), gd_id, encode(payload), self.now))

    def observe(self, entry):
        key = entry.site, entry.user
        oid = self.origin.get(key)
        if oid is None:
            oid = self.db.execute("INSERT INTO players(nickname, first_seen) VALUES (?,?)",
                                  (entry.name, self.now)).lastrowid
            self.origin[key] = oid
            self.profiles[oid] = dict(origin=oid, source=entry.site, uid=entry.user,
                                      name=entry.name, profile=entry.profile, country=None, banned=False)
        profile = self.profiles[oid]
        # Короткие данные верификаторов часто не содержат страну и логин.
        if not entry.verification or oid not in self.touched:
            profile.update(name=entry.name, profile=entry.profile)
        if entry.username:
            profile["username"] = entry.username
        if entry.country:
            profile["country"] = entry.country
        if entry.banned is not None:
            profile["banned"] = bool(entry.banned)
        self.touched.add(oid)
        return oid

    def values(self, entries):
        for entry in entries:
            if entry.gd_id not in self.levels:
                continue
            if not entry.remote or not entry.user or entry.user == "None":
                raise ValueError("Record is missing a source ID or player ID")
            oid = self.observe(entry)
            yield (entry.site, entry.remote, entry.gd_id, oid, entry.user, entry.name,
                   entry.percent, entry.kind, entry.video, video_key(entry.video),
                   entry.raw.get("achieved_at"), entry.raw.get("approved_at"),
                   int(bool(entry.deleted)), encode(entry.raw), self.now, self.now)

    def add(self, entries):
        self.db.executemany(UPSERT, self.values(entries))

    def exclude(self, key, ignore):
        if not key:
            raise ValueError("Enter a video URL")
        if ignore:
            result = self.db.execute("INSERT OR IGNORE INTO excluded_videos VALUES(?)", (key,))
        else:
            result = self.db.execute("DELETE FROM excluded_videos WHERE video_key=?", (key,))
        if result.rowcount:
            self.event("video", key, "exclude" if ignore else "restore", not ignore, ignore)
            self.changes += 1

    def new_links(self):
        rows = self.db.execute("""
            SELECT video_key,source,origin_id FROM confirmations
             WHERE video_key IS NOT NULL AND video_key IN (
                SELECT video_key FROM confirmations WHERE video_key IS NOT NULL
                AND video_key IN (SELECT video_key FROM changed_videos)
                GROUP BY video_key HAVING min(source)<>max(source))
             GROUP BY video_key,source,origin_id ORDER BY video_key""")
        for key, matches in itertools.groupby(rows, key=lambda r: r[0]):
            for left, right in itertools.combinations(matches, 2):
                if left[1] != right[1]:
                    a, b = sorted((left[2], right[2]))
                    yield key, a, b, self.now

    def components(self):
        # Пересобираем граф из сохранённых доказательств. Исключение ошибочного
        # ролика восстанавливает исходные ID, если больше нет связывающих путей.
        self.db.executemany("INSERT OR IGNORE INTO links VALUES(?,?,?,?)", self.new_links())
        parent = {oid: oid for oid in self.profiles}
        sites = {oid: {p["source"]} for oid, p in self.profiles.items()}

        def root(x):
            while x != parent[x]:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        # Одну связь взвешиваем числом РАЗНЫХ роликов. При равном весе
        # порядок задают стабильные ID. Ник сам по себе не создаёт связь.
        previous = {(r[0], r[1]): r[2] for r in self.db.execute("SELECT * FROM conflicts")}
        conflicts = {}
        for left, right, count in self.db.execute("""SELECT left_id,right_id,count(*) n FROM links
                    WHERE video_key NOT IN (SELECT video_key FROM excluded_videos)
                    GROUP BY left_id,right_id ORDER BY n DESC,left_id,right_id"""):
            a, b = sorted((root(left), root(right)))
            if a == b:
                continue
            if sites[a] & sites[b]:
                conflicts[left, right] = count
                continue
            parent[b] = a
            sites[a].update(sites.pop(b))
        for pair in sorted(previous.keys() | conflicts.keys()):
            if previous.get(pair) != conflicts.get(pair):
                self.event("match", f"{pair[0]}:{pair[1]}", "conflict",
                           previous.get(pair), conflicts.get(pair))
        self.db.execute("DELETE FROM conflicts")
        self.db.executemany("INSERT INTO conflicts VALUES(?,?,?)",
                            ((a, b, count) for (a, b), count in conflicts.items()))
        return {oid: root(oid) for oid in parent}

    def resolve(self, *, full=False):
        if full:
            self.db.execute("""INSERT OR IGNORE INTO changed_videos
                SELECT video_key FROM confirmations WHERE video_key IS NOT NULL""")
        owners = self.components()
        self.db.execute("DELETE FROM changed_videos")
        counts = dict(self.db.execute("""SELECT origin_id,count(*) FROM confirmations
                                          WHERE deleted=0 GROUP BY origin_id"""))
        # Профили не теряют привязку к своему исходному ID после объединения.
        groups = defaultdict(list)
        names = defaultdict(set)
        for oid, pid in owners.items():
            p = self.profiles[oid]
            p["active"] = 0 if p["banned"] else counts.get(oid, 0)
            groups[pid].append(p)
            if p["country"] and p["name"].strip() not in ("", "-"):
                names[p["name"].strip().casefold(), p["country"]].add(pid)
        candidates = defaultdict(set)
        for ids in names.values():
            if len(ids) > 1:
                for pid in ids:
                    candidates[pid].update(ids - {pid})

        for row in self.db.execute("SELECT * FROM players ORDER BY id"):
            oid = row["id"]
            pid = owners[oid]
            target = pid if pid != oid else None
            profiles = sorted(groups.get(oid, []), key=lambda p: p["origin"])
            if row["redirect_to"] != target:
                self.event("player", oid, "redirect", row["redirect_to"], target)
                self.db.execute("""INSERT OR IGNORE INTO changed_levels
                    SELECT gd_id FROM confirmations WHERE origin_id=?""", (oid,))
            nick, country = self.summary(profiles or [self.profiles[oid]])
            old_profiles = json.loads(row["profiles"])
            if old_profiles and profiles != old_profiles:
                self.event("player", oid, "profiles", old_profiles, profiles)
            if row["nickname"] != nick or row["country"] != country:
                self.event("player", oid, "identity",
                           [row["nickname"], row["country"]], [nick, country])
            initial = row["initial_country"] or country
            at = row["initial_at"] or (self.now if initial else None)
            values = (nick, initial, at, country, encode(profiles), encode(sorted(candidates[oid])), target)
            old = tuple(row[k] for k in ("nickname", "initial_country", "initial_at", "country",
                                         "profiles", "possible_matches", "redirect_to"))
            if old != values:
                self.db.execute("""UPDATE players SET nickname=?,initial_country=?,initial_at=?,
                      country=?,profiles=?,possible_matches=?,redirect_to=? WHERE id=?""", (*values, oid))
        self.build_achievements(full=full)

    @staticmethod
    def summary(profiles):
        totals = Counter()
        for p in profiles:
            totals[p["source"]] += p["active"]
        site = min(totals, key=lambda s: (-totals[s], PRIORITY.index(s)))
        main = next(p for p in profiles if p["source"] == site)
        flags = [p["country"] for s in PRIORITY for p in profiles if p["source"] == s and p["country"]]
        # Counter оставляет равные значения в порядке первого появления.
        return main["name"], Counter(flags).most_common(1)[0][0] if flags else None

    def build_achievements(self, *, full=False):
        if full:
            self.db.execute("INSERT OR IGNORE INTO changed_levels SELECT gd_id FROM levels")
        if not self.db.execute("SELECT 1 FROM changed_levels LIMIT 1").fetchone():
            return
        # Без видео у каждой записи свой ключ. Повторные ролики с разными
        # идентификаторами учитываются отдельно даже на одном уровне.
        self.db.execute("DROP TABLE IF EXISTS temp.membership")
        self.db.execute("""CREATE TEMP TABLE membership AS
            SELECT c.id, coalesce(p.redirect_to,p.id) AS pid,
                min(c.id) OVER (PARTITION BY coalesce(p.redirect_to,p.id),c.gd_id,
                    coalesce(c.video_key,c.id)) AS aid
            FROM confirmations c JOIN players p ON p.id=c.origin_id
            WHERE c.gd_id IN (SELECT gd_id FROM changed_levels)""")
        self.db.execute("CREATE UNIQUE INDEX member_id ON membership(id)")
        self.db.execute("""UPDATE confirmations SET achievement_id=m.aid
            FROM membership m WHERE confirmations.id=m.id AND confirmations.achievement_id IS NOT m.aid""")
        self.db.execute("DELETE FROM achievements WHERE gd_id IN (SELECT gd_id FROM changed_levels)")
        self.db.execute("""INSERT INTO achievements
            SELECT m.aid,m.pid,c.gd_id,max(c.progress),
                CASE WHEN max(c.kind='verification') THEN 'verification'
                     WHEN max(c.progress)=100 THEN 'completion' ELSE 'progress' END, c.video_key
            FROM membership m JOIN confirmations c ON c.id=m.id GROUP BY m.aid""")
        self.db.execute("DROP TABLE membership")
        self.db.execute("DELETE FROM changed_levels")
