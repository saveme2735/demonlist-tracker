"""Приведение публичных записей трёх списков к общему формату."""
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qs, quote, urlsplit

from demonlist import FLAGS, video_links

GLOBAL = "global"
AREDL = "aredl"
PC = "pointercrate"
PRIORITY = (PC, GLOBAL, AREDL)
LABEL = {PC: "Pointercrate", GLOBAL: "Global", AREDL: "AREDL"}
COUNTRIES = {v.upper(): k for k, v in FLAGS.items()}
# AREDL использует числовой ISO 3166-1, Pointercrate — alpha-2.
ISO = {int(pair[2:]): pair[:2] for pair in """
AF004 AX248 AL008 DZ012 AS016 AD020 AO024 AI660 AQ010 AG028 AR032 AM051 AW533 AU036 AT040 AZ031
BS044 BH048 BD050 BB052 BY112 BE056 BZ084 BJ204 BM060 BT064 BO068 BQ535 BA070 BW072 BV074 BR076
IO086 BN096 BG100 BF854 BI108 CV132 KH116 CM120 CA124 KY136 CF140 TD148 CL152 CN156 CX162 CC166
CO170 KM174 CG178 CD180 CK184 CR188 CI384 HR191 CU192 CW531 CY196 CZ203 DK208 DJ262 DM212 DO214
EC218 EG818 SV222 GQ226 ER232 EE233 ET231 FK238 FO234 FJ242 FI246 FR250 GF254 PF258 TF260 GA266
GM270 GE268 DE276 GH288 GI292 GR300 GL304 GD308 GP312 GU316 GT320 GG831 GN324 GW624 GY328 HT332
HM334 VA336 HN340 HK344 HU348 IS352 IN356 ID360 IR364 IQ368 IE372 IM833 IL376 IT380 JM388 JP392
JE832 JO400 KZ398 KE404 KI296 KP408 KR410 KW414 KG417 LA418 LV428 LB422 LS426 LR430 LY434 LI438
LT440 LU442 MO446 MK807 MG450 MW454 MY458 MV462 ML466 MT470 MH584 MQ474 MR478 MU480 YT175 MX484
FM583 MD498 MC492 MN496 ME499 MS500 MA504 MZ508 MM104 NA516 NR520 NP524 NL528 NC540 NZ554 NI558
NE562 NG566 NU570 NF574 MP580 NO578 OM512 PK586 PW585 PS275 PA591 PG598 PY600 PE604 PH608 PN612
PL616 PT620 PR630 QA634 RE638 RO642 RU643 RW646 BL652 SH654 KN659 LC662 MF663 PM666 VC670 WS882
SM674 ST678 SA682 SN686 RS688 SC690 SL694 SG702 SX534 SK703 SI705 SB090 SO706 ZA710 GS239 SS728
ES724 LK144 SD729 SR740 SJ744 SZ748 SE752 CH756 SY760 TW158 TJ762 TZ834 TH764 TL626 TG768 TK772
TO776 TT780 TN788 TR792 TM795 TC796 TV798 UG800 UA804 AE784 GB826 US840 UM581 UY858 UZ860 VU548
VE862 VN704 VG092 VI850 WF876 EH732 YE887 ZM894 ZW716
""".split()}


def video_key(value):
    """Не переходим по пользовательским ссылкам. Пустые адреса не связывают игроков."""
    url, yt = video_links(value)
    if not url:
        return None
    parts = urlsplit(url)
    host = parts.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/")
    query = parse_qs(parts.query)
    if yt:
        code = query.get("v", [""])[0] if path == "/watch" else path.split("/")[-1]
        return "youtube:" + code if re.fullmatch(r"[a-zA-Z0-9_-]{11}", code) else None
    if not path or host in ("youtube.com", "youtu.be"):
        return None
    providers = (
        ("twitch.tv", r"^/videos/(\d+)", "twitch"),
        ("medal.tv", r"/(?:clips|clip)/([\w-]+)", "medal"),
        ("bilibili.com", r"/video/([\w-]+)", "bilibili"),
        ("tiktok.com", r"/video/(\d+)", "tiktok"),
        ("rutube.ru", r"/video/([\w-]+)", "rutube"),
        ("vimeo.com", r"^/(\d+)", "vimeo"),
        ("drive.google.com", r"/file/d/([\w-]+)", "drive"),
        ("vk.com", r"/video(-?\d+_\d+)", "vk"),
        ("vkvideo.ru", r"/video(-?\d+_\d+)", "vk"),
    )
    for domain, pattern, prefix in providers:
        if host == domain or host.endswith("." + domain):
            match = re.search(pattern, path)
            if match:
                return prefix + ":" + match[1]
    if host == "drive.google.com" and query.get("id"):
        return "drive:" + query["id"][0]
    if host in ("b23.tv", "vt.tiktok.com", "vm.tiktok.com", "streamable.com"):
        return host + path
    # У неизвестного хостинга параметры могут идентифицировать разные ролики.
    return host + path + ("?" + parts.query if parts.query else "")


@dataclass
class Entry:
    site: str
    remote: str
    gd_id: int
    user: str
    name: str
    profile: str
    country: Optional[str]
    percent: int
    video: Optional[str]
    verification: bool
    raw: dict
    banned: Optional[bool] = None
    deleted: Optional[bool] = None
    username: Optional[str] = None

    @property
    def kind(self):
        return "verification" if self.verification else "completion" if self.percent == 100 else "progress"


def global_entries(level, gd_id):
    for verifier, rows in ((True, [level["verifier"]]), (False, level["completions"]),
                           (False, level["partial_progress"])):
        for row in rows:
            key = f"v:{level['id']}" if verifier else str(row["record_id"])
            country = row.get("country")
            # Scores depend on rank. The global_record_points view computes them
            # without recording every change of rank as a new player event.
            raw = row.copy()
            raw.pop("points", None)
            yield Entry(GLOBAL, key, gd_id, str(row["user_id"]), row["nickname"],
                        row["profile_url"], FLAGS.get(country, "").upper() or None,
                        row["progress"], row.get("video_url"), verifier, raw,
                        row.get("is_banned"), row.get("deleted"))


def aredl_entries(level):
    for verification, rows in ((True, level["verifications"]), (False, level["records"])):
        for row in rows:
            person = row["submitted_by"]
            uid = str(person["id"])
            username = person.get("username")
            slug = username if username and username != "-" else uid
            url = "https://aredl.net/profile/user/" + quote(slug, safe="")
            country = ISO.get(int(person.get("country") or 0))
            # Не восстанавливать скрытые видео и не дублировать данные Discord.
            video = None if row.get("hide_video") else row.get("video_url")
            raw = dict(row, video_url=video, submitted_by={
                k: v for k, v in person.items() if not k.startswith("discord_")})
            yield Entry(AREDL, str(row["id"]), level["level_id"], uid,
                        person.get("global_name") or slug, url, country, 100, video,
                        verification, raw, person.get("banned"), row.get("deleted"), username)


def pointer_entries(level):
    for verifier, rows in ((True, [level]), (False, level["records"])):
        for row in rows:
            person = row.get("verifier" if verifier else "player")
            if not person:
                continue
            status = row.get("status", "approved" if verifier else None)
            if status not in ("approved", "deleted", "removed"):
                continue
            uid = str(person["id"])
            key = f"v:{level['id']}" if verifier else str(row["id"])
            nation = row.get("nationality") or person.get("nationality") or {}
            raw = {"verifier": person, "video": row.get("video")} if verifier else row
            yield Entry(PC, key, level["level_id"], uid, person["name"],
                        f"https://pointercrate.com/demonlist/statsviewer/?player={uid}",
                        nation.get("country_code") or None, 100 if verifier else row["progress"],
                        row.get("video"), verifier, raw, person.get("banned"),
                        status in ("deleted", "removed"), None)
