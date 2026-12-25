"""Поиск уровней и викторов в локальной выгрузке Global Demonlist."""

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

DEFAULT_FILE = dl.DATA_DIR / dl.LEVELS_FILE


def normalize(text):
    return " ".join(text.casefold().replace("-", " ").split())


def load_levels(path):
    with path.open(encoding="utf-8-sig") as file:
        levels = json.load(file)
    if not isinstance(levels, list):
        raise ValueError("Ожидался массив уровней из levels.json.")
    required = {"id", "name", "position", "level_url", "verification_url",
                "verifier", "completions", "partial_progress"}
    for i, level in enumerate(levels, 1):
        if not isinstance(level, dict) or not required.issubset(level):
            raise ValueError(f"Уровень №{i} не соответствует формату выгрузки.")
    return sorted(levels, key=lambda item: item["position"])


def open_progress(path):
    # Не создаём базу и не удерживаем соединение, пока пользователь вводит команду.
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def load_source(path):
    if path.is_file():
        levels = load_levels(path)
        print(f"Global Demonlist   ·   Уровней в файле — {len(levels)}\n{path}")
        return levels, None
    if path != DEFAULT_FILE:
        sys.exit(f"Файл не найден — {path}")

    catalog = path.parent / dl.CATALOG_FILE
    cache = path.parent / dl.CACHE_FILE
    if not (catalog.is_file() and cache.is_file()):
        sys.exit(f"Выгрузка ещё не готова — {path}\nЗапустите download.cmd для загрузки.")
    with catalog.open(encoding="utf-8-sig") as file:
        levels = json.load(file)
    with open_progress(cache) as db:
        ready = {row[0] for row in db.execute("SELECT level_id FROM records")}
    for item in levels:
        item["position"] = item["placement"]
    count = sum(item["id"] in ready for item in levels)
    print(f"Global Demonlist   ·   Выгрузка не завершена. Записи доступны для {count} из {len(levels)} уровней.")
    print("Для продолжения загрузки запустите download.cmd. Новые записи доступны при следующем поиске.")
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
    print(f"Верификатор — {verifier['nickname']}   {verifier['profile_url']}")
    print("Видео верификации —", level["verification_url"] or "нет ссылки")
    full = level["completions"]
    print(f"Викторов — {len(full)}   ·   Неполных записей — {len(level['partial_progress'])}")
    if full:
        print("Первый в списке викторов —", full[0]["nickname"], full[0]["video_url"] or "нет ссылки")


HELP = """Команды
  викторы          все прохождения на 100%
  игрок <ник>      поиск среди викторов по части ника
  страны           число викторов по странам
  страна <страна>  фильтр, например «страна Russia» или «страна US»
  прогресс         записи ниже 100%
  далее / назад    страницы результатов
  номер строки     профиль и видео игрока, например 3
  инфо / помощь    карточка уровня или список команд
  уровень / выход  новый поиск или завершение"""
PAGE = 15


def show(rows, offset):
    if not rows:
        print("Нет подходящих записей.")
        return
    end = min(offset + PAGE, len(rows))
    for i, row in enumerate(rows[offset:end], offset + 1):
        print(f"{i:>5}  {row['nickname']:<24} {row['progress']:>3}%   {row['country'] or 'не указана'}")
    print(f"Строки {offset+1}–{end} из {len(rows)}. Введите номер для просмотра профиля и видео.")
    if end < len(rows):
        print("Следующая страница — «далее».")


def details(row):
    print(f"{row['nickname']}   ·   {row['progress']}%   ·   {row['country'] or 'страна не указана'}")
    print("Профиль —", row["profile_url"])
    print("Флаг —", row["flag_url"] or "нет")
    print("Видео —", row.get("youtube_url") or row.get("video_url") or "нет ссылки")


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
        if cmd in ("выход", "exit", "q"):
            return False
        if cmd in ("уровень", "поиск", "back", "0"):
            return True
        if cmd == "инфо":
            describe(level)
        elif cmd in ("викторы", "список", "прогресс", "игрок", "страна"):
            if cmd in ("игрок", "страна") and not arg:
                print("Укажите ник или страну после команды.")
                continue
            rows = level["partial_progress"] if cmd == "прогресс" else level["completions"]
            if cmd == "игрок":
                rows = [p for p in rows if arg.casefold() in p["nickname"].casefold()]
            elif cmd == "страна":
                rows = [p for p in rows if normalize(arg) in
                        (normalize(p["country"] or "не указана"), normalize(country_code(p)))]
            offset = 0
            show(rows, offset)
            if len(rows) == 1:
                details(rows[0])
        elif cmd == "страны":
            counts = Counter(p["country"] or "не указана" for p in level["completions"])
            print("Статистика по всем викторам —", sum(counts.values()))
            for country, n in counts.most_common():
                print(f"{country:<28} {n:>5}")
        elif cmd in ("далее", "назад"):
            new = offset + (PAGE if cmd == "далее" else -PAGE)
            if 0 <= new < len(rows):
                offset = new
                show(rows, offset)
            else:
                print("Такой страницы нет.")
        elif cmd.isdecimal() and len(cmd) < 10 and 1 <= int(cmd) <= len(rows):
            details(rows[int(cmd) - 1])
        else:
            print(HELP)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path,
                        help="Путь к demonlist.sqlite3 или levels.json")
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
        sys.exit("Файл не содержит уровней.")
    while True:
        query = input("\nНазвание уровня или #позиция («выход» для завершения) > ").strip()
        if query.casefold() in ("выход", "exit"):
            return
        if not query:
            continue
        # download.cmd заменяет JSON целиком после каждой успешной выгрузки.
        current = path.stat().st_mtime_ns if path.is_file() else None
        if current != version:
            levels, cache = load_source(path)
            version = current
        hits = search(levels, query)
        if not hits:
            print("Уровень не найден. Попробуйте часть названия.")
            continue
        if len(hits) > 1:
            for item in hits[:20]:
                print(f"#{item['position']}  {item['name']}")
            if len(hits) > 20:
                print(f"Показаны первые 20 из {len(hits)}.")
            print("Уточните название или введите позицию со знаком #.")
            continue
        level = hits[0]
        if cache is not None:
            level = read_progress_level(cache, level)
            if level is None:
                print(f"#{hits[0]['position']} {hits[0]['name']} — записи ещё не скачаны.")
                continue
        if not commands(level):
            return


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Ошибка чтения базы — {error}")
