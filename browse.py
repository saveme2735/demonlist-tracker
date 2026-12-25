"""Консоль объединённой базы. Соединение открывается только для чтения."""
import json
import sqlite3
from collections import Counter
from contextlib import closing

from adapters import LABEL, COUNTRIES

PAGE = 15
KIND = {"completion": "прохождение", "verification": "верификация", "progress": "прогресс"}
HOME = """
  Название, #позиция или id <GD ID>   поиск уровня
  игрок <ник> или @ID                 карточка игрока
  архив / конфликты                   история Global / спорные связи
  статистика / помощь / выход"""
LEVEL = """
  викторы / прогресс        игроки с максимальным результатом 100% / ниже 100%
  игрок <ник>               поиск викторов по нику на любом сайте
  страна <код> / страны     выборка по стране / статистика
  номер / профиль <номер>   подтверждения строки / все достижения игрока
  данные <номер>            исходные поля подтверждений
  далее / назад             листать список
  история / инфо            позиции / карточка уровня
  уровень / выход           новый поиск / завершение"""
PERSON = """
  список / пройдено / прогресс     все уровни / 100% / ниже 100%
  номер / данные <номер>            подтверждения / исходные поля
  связи / конфликты                  общие видео / спорные связи
  история / инфо                     изменения / карточка
  далее / назад / уровень / выход"""


def norm(value):
    return " ".join(value.casefold().replace("-", " ").split())


def location(level):
    rank = level["position"]
    prefix = f"#{rank}" if rank is not None else "Архив"
    pc = level["pointer_position"]
    tag = f"  [Pointercrate #{pc}]" if pc else ""
    return f"{prefix}  {level['name']}  ·  GD ID {level['gd_id']}{tag}"


def country(code):
    return COUNTRIES.get(code, code) or "не указана"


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


def describe_player(db, pid):
    row = profile(db, pid)
    stats = db.execute("SELECT * FROM player_stats WHERE player_id=?", (pid,)).fetchone()
    print(f"\n@{pid}  {row['nickname']}  ·  Страна — {country(row['country'])}"
          f"  ·  Изначально — {country(row['initial_country'])}")
    if stats:
        print(f"Уникальных уровней на 100% — {stats['completed']}, верификаций — {stats['verified']}, "
              f"с неполным прогрессом — {stats['levels'] - stats['completed']}.")
    profiles = json.loads(row["profiles"])
    n = db.execute("""SELECT count(*) FROM conflicts c JOIN players a ON a.id=c.left_id
                    JOIN players b ON b.id=c.right_id WHERE coalesce(a.redirect_to,a.id)=?
                    OR coalesce(b.redirect_to,b.id)=?""", (pid, pid)).fetchone()[0]
    if n:
        print(f"Требуют проверки — {n}. Введите «конфликты» для просмотра.")
    for p in profiles:
        status = "  [Бан]" if p["banned"] else ""
        print(f"  {LABEL[p['source']]}  {p['name']}  {p['country'] or '—'}  {p['profile']}{status}")
    possible = json.loads(row["possible_matches"])
    if possible:
        print("Возможное совпадение —", ", ".join(f"@{n}" for n in possible))


def describe_level(db, level):
    gd = level["gd_id"]
    print("\n" + location(level))
    if level["position"]:
        print(f"https://demonlist.org/classic/{level['position']}")
    for r in db.execute("""SELECT nickname,video FROM confirmations
                           WHERE gd_id=? AND source='global' AND kind='verification'""", (gd,)):
        print(f"Верификатор Global — {r['nickname']}  ·  Видео — {r['video'] or 'Отсутствует'}")
    full, partial = db.execute("""SELECT sum(progress=100),sum(progress<100)
                                 FROM results WHERE gd_id=?""", (gd,)).fetchone()
    print(f"Прошли с учётом верификаторов — {full or 0}. Частичный прогресс — {partial or 0}.")
    counts = db.execute("SELECT source,count(*) FROM confirmations WHERE gd_id=? GROUP BY source", (gd,))
    print("Подтверждения —", "  ·  ".join(f"{LABEL[s]} {n}" for s, n in counts))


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
    sql += {"прогресс": " AND r.progress<100", "пройдено": " AND r.progress=100"}.get(cmd, "")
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
            print(f"  Запись {previous}")
        p = profiles[c["origin_id"]]
        flags = ("  [Бан]" if p["banned"] else "") + ("  [Удалено]" if c["deleted"] else "")
        print(f"    {LABEL[c['source']]}  {c['nickname']}  {c['progress']}%  {KIND[c['kind']]}{flags}")
        print(f"    Профиль — {p['profile']}  ·  Страна — {country(p['country'])}")
        print("    Видео —", c["video"] or "Отсутствует")
        if c["achieved_at"]:
            print("    Дата прохождения —", c["achieved_at"])
        if raw:
            print(json.dumps(json.loads(c["raw"]), ensure_ascii=False, indent=2))


def page(rows, offset, person):
    if not rows:
        print("Нет подходящих записей.")
        return
    for i, row in enumerate(rows[offset:offset + PAGE], offset + 1):
        subject = location(row) if person else f"@{row['player_id']}  {row['nickname']}  ·  {country(row['country'])}"
        verified = "  [Верификация]" if row["verified"] else ""
        print(f"{i:>4}.  {row['progress']:>3}%  {subject}{verified}")
    print(f"Строки {offset+1}–{min(offset+PAGE,len(rows))} из {len(rows)}. Номер строки — подтверждения и ссылки.")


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
        print(" ↔ ".join(labels), f"  ·  общих видео {n}  ·  {example}")
    print(f"Спорных связей — {found}. Профили оставлены раздельно.")
    if not pid and found > 25:
        print("Показаны первые 25. В карточке @ID доступны все конфликты игрока.")


def commands(db, level=None, pid=None):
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
        if cmd in ("выход", "exit", "q"):
            return False
        if cmd in ("уровень", "поиск", "0", "back"):
            return True
        if cmd == "инфо":
            info()
        elif cmd == "история":
            history(db, level, pid)
        elif cmd == "связи" and pid:
            links(db, pid)
        elif cmd == "конфликты" and pid:
            conflicts(db, pid)
        elif cmd == "страны" and not pid:
            counts = Counter(country(r["country"]) for r in people(db, level["gd_id"]))
            print("Всего прошли —", sum(counts.values()))
            for label, n in counts.most_common():
                print(f"{label:<26} {n:>6}")
        elif cmd in ("далее", "назад"):
            new = offset + (PAGE if cmd == "далее" else -PAGE)
            if 0 <= new < len(rows):
                offset = new
                page(rows, offset, pid)
            else:
                print("Такой страницы нет.")
        elif cmd.isdecimal() or cmd in ("профиль", "данные"):
            number = cmd if cmd.isdecimal() else arg
            if not number.isdecimal() or len(number)>9 or not 1 <= int(number) <= len(rows):
                print("Выберите номер из последнего списка.")
                continue
            item = rows[int(number) - 1]
            if cmd == "профиль" and not pid:
                return commands(db, pid=item["player_id"])
            details(db, item["player_id"], item["gd_id"], cmd == "данные")
        elif (pid and cmd in ("список", "пройдено", "прогресс")) or (
                not pid and cmd in ("викторы", "список", "прогресс", "игрок", "страна")):
            if cmd in ("игрок", "страна") and not arg:
                print("Укажите ник или страну.")
                continue
            if pid:
                rows = player_levels(db, pid, cmd)
            else:
                rows = people(db, level["gd_id"], cmd == "прогресс",
                              arg if cmd == "игрок" else "", arg if cmd == "страна" else "")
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
        print(f"{row[1]} · Global ID {row[0]} · GD ID {row[3] or 'неизвестен'} · {row[2][:10]}")
    for row in db.execute("SELECT * FROM levels WHERE position IS NULL AND global_id NOT IN (SELECT global_id FROM global_history)"):
        print(location(row))


def run(path):
    from sync import report
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        print("Demonlist Tracker  · ", path)
        report(db)
        print(HOME)
        while True:
            text = input("\nПоиск > ").strip()
            cmd = text.casefold()
            if cmd in ("выход", "exit"):
                return
            if cmd in ("помощь", "help", ""):
                print(HOME)
            elif cmd == "статистика":
                report(db)
            elif cmd == "архив":
                archive(db)
            elif cmd == "конфликты":
                conflicts(db)
            elif cmd.startswith(("игрок ", "@")):
                hits = find_people(db, text if cmd.startswith("@") else text.split(maxsplit=1)[1])
                if not hits:
                    print("Игрок не найден.")
                elif len(hits) == 1:
                    if not commands(db, pid=hits[0]):
                        return
                else:
                    for pid in hits[:30]:
                        p = profile(db, pid)
                        print(f"@{pid}  {p['nickname']}  ·  {country(p['country'])}")
                    print(f"Найдено {len(hits)}. Уточните ник или введите @ID.")
            else:
                hits = find_levels(db, text)
                if not hits:
                    print("Уровень не найден. Попробуйте часть названия.")
                elif len(hits) == 1:
                    if not commands(db, level=hits[0]):
                        return
                else:
                    for item in hits[:30]:
                        print(location(item))
                    print(f"Найдено {len(hits)}. Уточните название или введите id и номер уровня.")
