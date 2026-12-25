"""Resume paginated downloads and reuse verifier profiles."""
import json
import os
import time


def read_json(path, default):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def tail_records(known_ids, page_size, fetch):
    """Return additions after checking the last saved page, or None if it needs a full scan."""
    page = max(0, len(known_ids) - 1) // page_size
    total, rows = fetch(page)
    seen = set()
    additions = []
    while True:
        if len(rows) != max(0, min(page_size, total - page * page_size)):
            return None
        for row in rows:
            if row["id"] in seen:
                return None
            seen.add(row["id"])
            if row["id"] not in known_ids:
                additions.append(row)
        page += 1
        if page * page_size >= total:
            break
        next_total, rows = fetch(page)
        if next_total != total:
            return None
    if len(known_ids) + len(additions) == total:
        return additions
    # Rows can be inserted before the last page or disappear from the public list.
    return None


class Countries:
    def __init__(self, path):
        self.path = path
        self.entries = read_json(path, {})
        self.now = time.time()

    def get(self, user_id, fetch):
        key = str(user_id)
        expires, code = self.entries.get(key, (0, None))
        if expires > self.now:
            return code
        code = fetch()
        self.entries[key] = (self.now + (7 * 86400 if code and code != "Unknown" else 86400), code)
        return code

    def save(self):
        write_json(self.path, self.entries)
