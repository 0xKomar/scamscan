"""Rebuild the reference base for face and logo identification (ftf/extractor/identify.py).

  python -I scripts/build_reference.py [--what faces,logos,doc] [--out data/reference] [--no-cache]

Everything comes from Wikimedia Commons through its API (Wikidata only to resolve a person's item
and Commons category). Nothing from the organizer materials is sent anywhere. The script writes:

  faces/<person key>/<id>.jpg          split "reference": the examples the identifier may use
  faces_heldout/<person key>/<id>.jpg  splits "calibration" and "test" of the same people
  background/<key>/<id>.jpg            other public people, calibration / test only, never reference
  logos/<brand key>/NN.png             rasterised logos
  manifest.json                        per file: person, split, Commons page, file URL, author,
                                       licence, date and the metadata that gave the label
  splits.json                          reference / calibration / test lists (see eval/identify_dataset.md)

<id> is the first 10 hex digits of sha1(Commons file title), so a rebuild gives the same names.

Labels come from Commons metadata only, never from looking at the face:
  - the file is in the person's Commons category (Wikidata P373) or a sub-category named after the
    person, and its title or description names the person (surname), or
  - its structured data says it depicts (P180) the person's Wikidata item.
Files naming another person of the base, or depicting two of them, are dropped.
Kept only: licence CC0 / public domain / CC BY / CC BY-SA (not NonFree), and exactly one sufficiently
large face (OpenCV Haar frontal face with an eye pair, no other face at least half its width).
Diversity: candidates are taken round-robin over years, at most one photo per (person, date), and
near-duplicates (crop of the same file, a re-upload) are dropped by title and by a hash of the
aligned face crop.

Splits (deterministic, per person): photos are ordered by sha1("<key>/<title>"); the first
3 (4 when a person has 8 or more photos; fewer for people with under 5) are "reference", the rest
alternate calibration / test. Background people are assigned whole to calibration or test
(ordered by sha1(key), alternating), so test background faces are unseen during calibration.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ftf.extractor import identify

API = "https://commons.wikimedia.org/w/api.php"
WIKIDATA = "https://www.wikidata.org/w/api.php"
UA = {"User-Agent": "FollowTheFake-reference/0.2 (hackathon research; low volume)"}
PER_PERSON = 12  # photos kept per person (aim 6-12)
PER_BACKGROUND = 4  # photos per background person
MAX_TRIES = 70  # downloads tried per person before giving up
PHOTO_THUMB = 500  # px, a standard Commons thumbnail width (other widths and originals are throttled)
THUMB_STEPS = (330, 250)  # standard widths for photos narrower than PHOTO_THUMB
FACE_MIN = 56  # px, face box side in the 500 px thumbnail
DUP_BITS = 6  # face crops with a dHash distance up to this are the same photo
LICENCE_OK = re.compile(r"^(cc[ -]by(-sa)?[ -]?\d|cc0|public domain|pd\b|cc[ -]by(-sa)?$)", re.I)

# key -> (name, Wikidata QID or None, Commons category or None); None = resolved from the plwiki /
# enwiki article of that name. Keys of config/narrative_pl.toml [persons] plus people frequent in
# the collected ads (data/eval/meta_pl texts: Mentzen in 131 ads, Michał Piela in 21).
PERSONS = {
    "piotr_kuczynski": ("Piotr Kuczyński", "Q104249394", "Piotr Kuczyński"),  # the economist; the plwiki title is a footballer
    "karol_nawrocki": ("Karol Nawrocki", None, None),
    "slawomir_mentzen": ("Sławomir Mentzen", None, None),
    "michal_piela": ("Michał Piela", None, None),
    "monika_olejnik": ("Monika Olejnik", None, None),
    "adam_glapinski": ("Adam Glapiński", None, None),
    "rafal_brzoska": ("Rafał Brzoska", None, None),
    "mateusz_morawiecki": ("Mateusz Morawiecki", None, None),
    "donald_tusk": ("Donald Tusk", None, None),
    "tomasz_lis": ("Tomasz Lis", None, None),
    "tomasz_sekielski": ("Tomasz Sekielski", None, None),
    "andrzej_duda": ("Andrzej Duda", None, None),
    "robert_lewandowski": ("Robert Lewandowski", None, None),
    "aleksander_kwasniewski": ("Aleksander Kwaśniewski", None, None),
    "jerzy_owsiak": ("Jerzy Owsiak", None, None),
    "kuba_wojewodzki": ("Kuba Wojewódzki", None, None),
    "cristiano_ronaldo": ("Cristiano Ronaldo", None, None),
    "elon_musk": ("Elon Musk", None, None),
}
# Mateusz Grzesiak (13 ads) has no photo on Commons.

BACKGROUND = {
    # Polish politicians
    "szymon_holownia": "Szymon Hołownia",
    "jaroslaw_kaczynski": "Jarosław Kaczyński",
    "rafal_trzaskowski": "Rafał Trzaskowski",
    "radoslaw_sikorski": "Radosław Sikorski",
    "beata_szydlo": "Beata Szydło",
    "wladyslaw_kosiniak-kamysz": "Władysław Kosiniak-Kamysz",
    "krzysztof_bosak": "Krzysztof Bosak",
    "zbigniew_ziobro": "Zbigniew Ziobro",
    "przemyslaw_czarnek": "Przemysław Czarnek",
    "robert_biedron": "Robert Biedroń",
    "mariusz_blaszczak": "Mariusz Błaszczak",
    "adrian_zandberg": "Adrian Zandberg",
    "lech_walesa": "Lech Wałęsa",
    "bronislaw_komorowski": "Bronisław Komorowski",
    "grzegorz_schetyna": "Grzegorz Schetyna",
    "ryszard_petru": "Ryszard Petru",
    "leszek_balcerowicz": "Leszek Balcerowicz",
    "marek_belka": "Marek Belka",
    "jacek_rostowski": "Jacek Rostowski",
    "waldemar_kuczynski": "Waldemar Kuczyński",
    # TV presenters, journalists, actors
    "piotr_krasko": "Piotr Kraśko",
    "bogdan_rymanowski": "Bogdan Rymanowski",
    "krzysztof_ibisz": "Krzysztof Ibisz",
    "hubert_urbanski": "Hubert Urbański",
    "marcin_prokop": "Marcin Prokop",
    "szymon_majewski": "Szymon Majewski",
    "dorota_wellman": "Dorota Wellman",
    "martyna_wojciechowska": "Martyna Wojciechowska",
    "justyna_pochanke": "Justyna Pochanke",
    "magda_gessler": "Magda Gessler",
    "cezary_pazura": "Cezary Pazura",
    # businessmen
    "michal_solowow": "Michał Sołowow",
    "zygmunt_solorz": "Zygmunt Solorz",
    "dominika_kulczyk": "Dominika Kulczyk",
    "leszek_czarnecki": "Leszek Czarnecki",
    # sport
    "wojciech_szczesny": "Wojciech Szczęsny",
    "kamil_glik": "Kamil Glik",
    "jakub_blaszczykowski": "Jakub Błaszczykowski",
    "zbigniew_boniek": "Zbigniew Boniek",
    "jerzy_dudek": "Jerzy Dudek",
    "iga_swiatek": "Iga Świątek",
    "adam_malysz": "Adam Małysz",
    "lionel_messi": "Lionel Messi",
    # international
    "olaf_scholz": "Olaf Scholz",
    "emmanuel_macron": "Emmanuel Macron",
    "ursula_von_der_leyen": "Ursula von der Leyen",
    "volodymyr_zelenskyy": "Volodymyr Zelenskyy",
    "mark_zuckerberg": "Mark Zuckerberg",
    "bill_gates": "Bill Gates",
    "jeff_bezos": "Jeff Bezos",
    "warren_buffett": "Warren Buffett",
    "viktor_orban": "Viktor Orbán",
}

# Group photos where the person's face is picked by position from the caption order
# ("Omenaa Mensah i Rafał Brzoska" = left, right), and files excluded after review of metadata
# (archival photo of another person, protest placard, stylised portrait).
MANUAL = {
    "rafal_brzoska": [
        ("File:Omenaa Mensah i Rafał Brzoska podczas gali Global Woman of Impact Award 2026.jpg", "right")
    ],
}
EXCLUDE = {
    "File:Donald Franciszek Tusk - Wojciech Grzegorz Domagała - DSCF9868.jpg",  # stylised low-key portrait
    "File:Donald Tusk młody 1 (cropped 2).jpg",
    "File:Donald Tusk młody 1 (cropped).jpg",  # 1980s photo
    "File:Karol Nawrocki cropped.jpg",  # a different person (archival photo)
    "File:Marta Nawrocka Karol Nawrocki.jpg",  # only his wife's face is whole
    "File:Marta Nawrocka Karol Nawrocki Zbigniew Bogucki Adam Andruszkiewicz (cropped).jpg",
    "File:Strajk Wszystkich Polakow - Miska ryzu dla Morawieckiego.jpg",  # protest placard
}
LOGOS = {
    "tvn24": ["File:Tvn24 Logo.svg", "File:TVN24 2025.svg"],
    "gazeta_pl": ["File:Gazeta.pl logo.jpg"],
    "onet": ["File:Onet.pl logo.svg"],  # "Logo Onet.svg" is the French company ONET
    "wp_pl": ["File:Wirtualna Polska Logo.png", "File:Wirtualna-Polska-Logo-2014.png"],
    "polsat_news": ["File:Polsat News Logo.svg"],
    # fakt: no Commons file of the Polish daily's logo ("Fakt logo.svg" is the German ARD programme)
    "business_insider": ["File:Business Insider Logo.svg", "File:Business Insider 2023 logo.svg"],
    "pko": ["File:PKO Bank Polski logo.svg", "File:PKO BP logo no-background 2026.svg"],
    "inpost": ["File:InPost logo.svg"],
    "orlen": ["File:Orlen wordmark logo.svg"],
    "xtb": ["File:XTB logo.svg"],
    "allegro": ["File:Allegro.pl sklep.svg", "File:Allegro-logo.svg"],
    "nbp": ["File:Narodowy Bank Polski logo (2021).svg", "File:Narodowy Bank Polski logo and wordmark (2021).svg"],
}
FACE_DIRS = ("faces", "faces_heldout", "background", "negatives")


# ---------------------------------------------------------------- HTTP


def _get(url: str, binary: bool = False):
    for attempt in range(8):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                body = r.read()
            time.sleep(1.0)
            return body if binary else json.loads(body)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504):
                raise
            wait = min(90, int(e.headers.get("Retry-After") or 15 * (attempt + 1)) + 2)
            print(f"  {e.code}, waiting {wait}s", file=sys.stderr)
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"  {e}, retrying", file=sys.stderr)
            time.sleep(10)
    raise RuntimeError(f"gave up on {url}")


def api(base: str = API, **params) -> dict:
    params.update(format="json", formatversion="2")
    return _get(base + "?" + urllib.parse.urlencode(params))


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.replace("ł", "l").replace("Ł", "L"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- Wikidata / Commons


def resolve(people: dict) -> dict:
    """key -> dict(name, qid, category). QID from the plwiki (else enwiki) article of the name,
    category from the item's P373 (else the name)."""
    out = {k: dict(name=v[0], qid=v[1], category=v[2]) for k, v in people.items()}
    todo = [k for k, v in out.items() if not v["qid"]]
    for site in ("plwiki", "enwiki"):
        names = [out[k]["name"] for k in todo]
        for i in range(0, len(names), 40):
            d = api(WIKIDATA, action="wbgetentities", sites=site, titles="|".join(names[i : i + 40]), props="sitelinks|claims", sitefilter=site)
            for e in d.get("entities", {}).values():
                if "missing" in e:
                    continue
                title = e.get("sitelinks", {}).get(site, {}).get("title")
                humans = [c["mainsnak"].get("datavalue", {}).get("value", {}).get("id") for c in e["claims"].get("P31", [])]
                for k in todo:
                    if out[k]["name"] == title and "Q5" in humans:
                        out[k]["qid"] = e["id"]
                        p373 = [c["mainsnak"].get("datavalue", {}).get("value") for c in e["claims"].get("P373", [])]
                        out[k]["category"] = out[k]["category"] or (p373[0] if p373 else None)
        todo = [k for k in todo if not out[k]["qid"]]
    need_cat = [k for k, v in out.items() if v["qid"] and not v["category"]]
    for i in range(0, len(need_cat), 40):
        d = api(WIKIDATA, action="wbgetentities", ids="|".join(out[k]["qid"] for k in need_cat[i : i + 40]), props="claims")
        for k in need_cat[i : i + 40]:
            claims = d["entities"].get(out[k]["qid"], {}).get("claims", {})
            p373 = [c["mainsnak"].get("datavalue", {}).get("value") for c in claims.get("P373", [])]
            out[k]["category"] = p373[0] if p373 else None
    for k, v in out.items():
        if not v["qid"]:
            print(f"  {k}: no Wikidata item for {v['name']}", file=sys.stderr)
    return out


def category_files(category: str, limit: int = 500) -> list[str]:
    d = api(action="query", list="categorymembers", cmtitle=f"Category:{category}", cmtype="file", cmlimit=limit)
    return [m["title"] for m in d.get("query", {}).get("categorymembers", [])]


SKIP_SUBCATS = re.compile(
    r"with people|videos|hands|masks|signature|family|by location|audio|caricature|\bart\b|portraits? (by|of)|"
    r"paintings|drawings|murals|graffiti|statues|wax|posters|billboards|cartoons|campaign|election",
    re.I,
)


def subcategories(category: str, limit: int = 15) -> list[str]:
    """Sub-categories (two levels) named after the person, newest years first; group, video and
    artwork categories are skipped."""
    surname = _fold(category.split(" (")[0].split()[-1])

    def subs(cat: str) -> list[str]:
        d = api(action="query", list="categorymembers", cmtitle=f"Category:{cat}", cmtype="subcat", cmlimit=100)
        return [
            m["title"][len("Category:") :]
            for m in d.get("query", {}).get("categorymembers", [])
            if surname in _fold(m["title"]) and not SKIP_SUBCATS.search(m["title"])
        ]

    out = []
    for c in subs(category):
        if re.search(r"\bby (year|activity|date|month)\b", c):
            out += sorted(subs(c), reverse=True)[:limit]
        else:
            out.append(c)
    return out[:limit]


def depicts_files(qid: str, limit: int = 200) -> list[str]:
    d = api(action="query", list="search", srsearch=f"haswbstatement:P180={qid}", srnamespace=6, srlimit=limit)
    return [s["title"] for s in d.get("query", {}).get("search", [])]


def file_info(titles: list[str], width: int = PHOTO_THUMB) -> dict[str, dict]:
    """title -> url, thumb url, mime, author, licence, description, date, depicted QIDs."""
    out = {}
    for i in range(0, len(titles), 40):
        d = api(action="query", titles="|".join(titles[i : i + 40]), prop="imageinfo", iiprop="url|mime|size|extmetadata", iiurlwidth=width)
        for p in d.get("query", {}).get("pages", []):
            ii = (p.get("imageinfo") or [None])[0]
            if not ii:
                continue
            meta = ii.get("extmetadata") or {}

            def val(k):
                return re.sub(r"<[^>]+>", " ", html.unescape(str((meta.get(k) or {}).get("value") or ""))).strip()

            out[p["title"]] = dict(
                title=p["title"],
                mid=f"M{p['pageid']}" if p.get("pageid") else None,
                page=ii.get("descriptionurl"),
                url=ii.get("url"),
                thumb=ii.get("thumburl"),
                mime=ii.get("mime"),
                width=ii.get("width") or 0,
                author=re.sub(r"\s+", " ", val("Artist"))[:200],
                licence=val("LicenseShortName"),
                licence_url=val("LicenseUrl"),
                nonfree=val("NonFree").lower() == "true",
                description=re.sub(r"\s+", " ", val("ImageDescription") + " " + val("ObjectName"))[:600],
                date=val("DateTimeOriginal") or val("DateTime"),
                depicts=[],
            )
        mids = {f["mid"]: t for t, f in out.items() if f["mid"] and t in titles[i : i + 40]}
        if mids:
            d = api(action="wbgetentities", ids="|".join(mids), props="claims")
            for mid, e in (d.get("entities") or {}).items():
                st = e.get("statements") or e.get("claims") or {}
                if isinstance(st, dict) and mid in mids:
                    out[mids[mid]]["depicts"] = [
                        s["mainsnak"].get("datavalue", {}).get("value", {}).get("id") for s in st.get("P180", [])
                    ]
    return out


# ---------------------------------------------------------------- faces


def pick_face(path: str, which: str | None = None):
    """(box, aligned crop) of the person's face: the only face (eye pair found, at least FACE_MIN px,
    no other face at least half its size), or for a manual pick the leftmost / rightmost eye-verified
    face. None when unsure."""
    g = identify.load_grey(path)
    faces = identify.detect_faces(g, min_side=FACE_MIN, require_eyes=True)
    if which:
        faces = sorted(faces, key=lambda f: f["box"][0])
        return (faces[0] if which == "left" else faces[-1]) if faces else None
    if len(faces) != 1:
        return None
    w = faces[0]["box"][2]
    eq = identify.cv2.equalizeHist(g)
    raw = identify._cascade("haarcascade_frontalface_alt2.xml").detectMultiScale(eq, 1.1, 3, minSize=(32, 32))
    return faces[0] if sum(1 for b in raw if b[2] >= 0.5 * w) == 1 else None


def dhash(crop) -> int:
    small = identify.cv2.resize(crop, (9, 8), interpolation=identify.cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def _year(f: dict) -> str:
    m = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", f["date"] or "") or re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", f["title"])
    return m.group(1) if m else "?"


def _day(f: dict) -> str | None:
    m = re.search(r"\b((19|20)\d\d)[-:](\d\d)[-:](\d\d)\b", f["date"] or "")
    return f"{m.group(1)}-{m.group(3)}-{m.group(4)}" if m else None


def _base(title: str) -> str:
    stem = re.sub(r"\.\w+$", "", title[len("File:") :])
    stem = re.sub(r"\s*\((cropped|crop|retouched|edit)[^)]*\)|[ _-]*\bcrop(ped)?\b[ _-]*\d*", "", stem, flags=re.I)
    return _fold(re.sub(r"[\s_\-]+", " ", stem)).strip()


def candidates(key: str, p: dict, others: list[tuple[str, str]], manual: dict) -> list[tuple[dict, list[str]]]:
    """Files whose Commons metadata labels them as this person, with the evidence, in download order
    (round-robin over years, deterministic within a year)."""
    surname = _fold(p["name"].split()[-1])
    surname = surname[:-1] if len(surname) > 5 else surname  # stem: "nawrock" matches Nawrockiego
    source: dict[str, set] = {}
    cats = [p["category"]] + subcategories(p["category"]) if p["category"] else []
    for c in cats:
        for t in category_files(c):
            source.setdefault(t, set()).add(f"category:{c}")
    if p["qid"]:
        for t in depicts_files(p["qid"]):
            source.setdefault(t, set())
    titles = [t for t in source if re.search(r"\.(jpe?g|png|webp|tiff?)$", t, re.I) and t not in EXCLUDE]
    titles = sorted(titles, key=lambda t: (t not in manual, _sha(t)))[:400]
    info = file_info(titles)
    other_names = [(_fold(n), q) for k, (n, q) in others if k != key]
    out, bases = [], set()
    for t in titles:
        f = info.get(t)
        if not f:
            continue
        text = _fold(f"{t} {f['description']}")
        ev = sorted(source[t])
        if p["qid"] and p["qid"] in f["depicts"]:
            ev.append(f"depicts:P180={p['qid']}")
        named = re.search(r"\b" + re.escape(surname), text) is not None
        if t in manual:
            ev.append("caption-order:" + manual[t])
        elif not (any(e.startswith("depicts") for e in ev) or (ev and named)):
            continue
        if any(n in text for n, _ in other_names) or any(q and q in f["depicts"] for _, q in other_names):
            if t not in manual:
                continue
        if not LICENCE_OK.match(f["licence"] or "") or f["nonfree"]:
            continue
        if "/thumb/" not in (f["thumb"] or ""):  # narrower than PHOTO_THUMB: a smaller standard thumbnail
            w = next((w for w in THUMB_STEPS if w < f["width"]), None)
            if not w or "/commons/" not in (f["url"] or ""):
                continue
            u = f["url"].split("?")[0]
            f["thumb"] = u.replace("/commons/", "/commons/thumb/", 1) + f"/{w}px-" + u.rsplit("/", 1)[1]
        b = _base(t)
        if b in bases:
            continue
        bases.add(b)
        f["evidence"] = ev
        out.append(f)
    by_year: dict[str, list] = {}
    for f in sorted(out, key=lambda f: (f["title"] not in manual, _sha(f["title"]))):
        by_year.setdefault(_year(f), []).append(f)
    order, years = [], sorted(by_year, reverse=True)
    while any(by_year.values()):
        for y in years:
            if by_year[y]:
                order.append(by_year[y].pop(0))
    return order


def collect(key: str, p: dict, per: int, others, cache: str | None, pool: str) -> list[dict]:
    from PIL import Image

    manual = dict(MANUAL.get(key, []))
    kept, days, hashes, tries = [], set(), [], 0
    for f in candidates(key, p, others, manual):
        if len(kept) >= per or tries >= MAX_TRIES:
            break
        day = _day(f)
        if day and day in days:
            continue
        fid = _sha(f["title"])[:10]
        cached = os.path.join(cache, fid + ".img") if cache else None
        if cached and os.path.exists(cached):
            body = Path(cached).read_bytes()
        else:
            tries += 1
            try:
                body = _get(f["thumb"], binary=True)
            except Exception as e:
                print(f"  {f['title']}: {e}", file=sys.stderr)
                continue
            if cached:
                Path(cached).write_bytes(body)
        with tempfile.NamedTemporaryFile(suffix=".img", delete=False) as tmp:
            tmp.write(body)
        try:
            face = pick_face(tmp.name, manual.get(f["title"]))
            im = Image.open(tmp.name).convert("RGB")
        except Exception:
            face = None
        os.remove(tmp.name)
        if face is None:
            continue
        h = dhash(face["crop"])
        if any(bin(h ^ o).count("1") <= DUP_BITS for o in hashes):
            continue
        x, y, w, hh = face["box"]
        s = im.width / max(identify.load_grey(im).shape[1], 1)
        cropped = f["title"] in manual
        if cropped:  # keep only the chosen person's head and shoulders
            im = im.crop((int((x - w) * s), int((y - hh) * s), int((x + 2 * w) * s), int((y + 2.5 * hh) * s)))
        os.makedirs(os.path.join(pool, key), exist_ok=True)
        im.save(os.path.join(pool, key, fid + ".jpg"), quality=92)
        hashes.append(h)
        if day:
            days.add(day)
        kept.append(
            dict(
                id=fid,
                key=key,
                person=p["name"],
                qid=p["qid"],
                cropped=cropped,
                year=_year(f),
                date=f["date"][:40],
                face_box=None if cropped else [int(v * s) for v in face["box"]],
                label_evidence=f["evidence"],
                **{k: f[k] for k in ("title", "page", "url", "thumb", "author", "licence", "licence_url")},
            )
        )
    print(f"  {key}: kept {len(kept)} (downloads {tries})")
    return kept


# ---------------------------------------------------------------- splits


def n_reference(n: int) -> int:
    if n >= 8:
        return 4
    if n >= 5:
        return 3
    return max(1, min(2, n - 1))


def assign_splits(persons: dict[str, list], background: dict[str, list]) -> dict[str, str]:
    """photo id -> split. Persons: per person by sha1(key/title); background: whole person by sha1(key)."""
    split = {}
    for key, photos in persons.items():
        ordered = sorted(photos, key=lambda r: _sha(f"{key}/{r['title']}"))
        r = n_reference(len(ordered))
        for i, ph in enumerate(ordered):
            split[ph["id"]] = "reference" if i < r else ("calibration" if (i - r) % 2 == 0 else "test")
    for i, key in enumerate(sorted((k for k in background if background[k]), key=_sha)):
        for ph in background[key]:
            split[ph["id"]] = "calibration" if i % 2 == 0 else "test"
    return split


# ---------------------------------------------------------------- logos


def logos(out: str, manifest: dict):
    from ftf.extractor.images import RSVG

    for key, titles in LOGOS.items():
        for n, f in enumerate(file_info(titles, 960).values()):
            dest_dir = os.path.join(out, "logos", key)
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, f"{n:02d}.png")
            # SVG: rasterise the original locally; upload.wikimedia.org throttles original downloads
            # (HTTP 429), so fall back to the server-rendered PNG thumbnail.
            done = False
            if f["mime"] == "image/svg+xml" and RSVG:
                try:
                    with urllib.request.urlopen(urllib.request.Request(f["url"], headers=UA), timeout=60) as r:
                        body = r.read()
                    with tempfile.TemporaryDirectory() as td:
                        svg = os.path.join(td, "logo.svg")
                        with open(svg, "wb") as fh:
                            fh.write(body)
                        subprocess.run([RSVG, "-w", "800", "-o", dest, svg], check=True, timeout=60)
                    done = True
                except (urllib.error.URLError, subprocess.SubprocessError, OSError):
                    pass
            if not done:
                with open(dest, "wb") as fh:
                    fh.write(_get(f["thumb"] or f["url"], binary=True))
            manifest[os.path.relpath(dest, out)] = dict(
                brand=key, **{k: f[k] for k in ("title", "page", "url", "author", "licence", "licence_url")}
            )
            print(f"{key}: {f['title']} ({f['licence']})")


# ---------------------------------------------------------------- documentation

DOC = os.path.join(ROOT, "eval", "identify_dataset.md")
# Mentions in the collected Meta ad texts (data/eval/meta_pl/features, title + body + OCR,
# folded, config/narrative_pl.toml patterns or the full name), counted 2026-11-22. Only counts.
AD_MENTIONS = {
    "slawomir_mentzen": 131, "piotr_kuczynski": 145, "karol_nawrocki": 124, "michal_piela": 21,
    "monika_olejnik": 4, "adam_glapinski": 3, "elon_musk": 1, "robert_lewandowski": 1, "donald_tusk": 1,
    "rafal_brzoska": 1,
}


def write_doc(out: str) -> None:
    """eval/identify_dataset.md from splits.json and manifest.json."""
    import collections

    sp = json.loads(Path(out, "splits.json").read_text(encoding="utf-8"))
    man = json.loads(Path(out, "manifest.json").read_text(encoding="utf-8"))
    faces = {k: v for k, v in man.items() if v.get("role") in ("person", "background")}
    S = ("reference", "calibration", "test")
    L = ["# Face identification dataset", ""]
    L += [
        "Reference base and evaluation splits for `ftf/extractor/identify.py`, rebuilt from scratch by",
        "`python -I scripts/build_reference.py` (Wikimedia Commons API only; this file is regenerated by",
        "`--what doc`). Files live in `data/reference/` (gitignored): `faces/` = reference split,",
        "`faces_heldout/` = person calibration + test, `background/` = other people (calibration / test),",
        "`splits.json` = the three lists, `manifest.json` = source, author, licence, date and label evidence",
        "of every file.",
        "",
        "## How a photo gets in",
        "",
        "- **Label from Commons metadata only**: the file is in the person's Commons category (Wikidata P373)",
        "  or a person-named sub-category and its title or description names the person, or its structured",
        "  data says it depicts (P180) the person's Wikidata item. Files naming or depicting another person of",
        "  the base are dropped. Identity is never judged from the face.",
        "- **Licence**: CC0, public domain, CC BY, CC BY-SA (no GFDL-only, no NonFree).",
        "- **One face**: OpenCV Haar frontal face with an eye pair, at least 56 px in the 500 px thumbnail,",
        "  and no other face at least half its width (classical CV, no neural models).",
        "- **Spread**: round-robin over years, at most one photo per person and date, near-duplicates",
        "  (crops / re-uploads) dropped by title and by a 64-bit hash of the aligned face crop.",
        "- **Splits** (deterministic): per person, photos ordered by sha1(`<key>/<Commons title>`); the first",
        "  4 (n >= 8), 3 (n >= 5) or min(2, n-1) (at least 1) are `reference`, the rest alternate",
        "  `calibration` / `test`. Background people go whole to `calibration` or `test` (ordered by",
        "  sha1(key), alternating), so test background faces are unseen during calibration; never `reference`.",
        "",
        "## Persons",
        "",
        "| key | in config | ad mentions | reference | calibration | test | total | years |",
        "|---|---|---|---|---|---|---|---|",
    ]
    years = collections.defaultdict(set)
    for v in faces.values():
        years[v["key"]].add(v.get("year", "?"))
    tot = collections.Counter()
    for k, v in sorted(sp["persons"].items(), key=lambda kv: -sum(kv[1][s] for s in S)):
        n = sum(v[s] for s in S)
        tot.update({s: v[s] for s in S})
        yrs = sorted(y for y in years[k] if y != "?")
        L.append(
            f"| {k} | {'yes' if v['in_config'] else 'no'} | {AD_MENTIONS.get(k, 0)} | {v['reference']} | "
            f"{v['calibration']} | {v['test']} | {n} | {yrs[0] + '-' + yrs[-1] if yrs else '?'} |"
        )
    L.append(f"| **all** | | | {tot['reference']} | {tot['calibration']} | {tot['test']} | {sum(tot.values())} | |")
    bg = {k: v for k, v in sp["background"].items() if sum(v[s] for s in S)}
    bt = collections.Counter()
    for v in bg.values():
        bt.update({s: v[s] for s in S})
    L += [
        "",
        "## Background (other public people)",
        "",
        f"{len(bg)} people, {sum(bt.values())} photos: calibration {bt['calibration']} photos of "
        f"{sum(1 for v in bg.values() if v['calibration'])} people, test {bt['test']} photos of "
        f"{sum(1 for v in bg.values() if v['test'])} people. Polish politicians, TV presenters and journalists,",
        "businessmen and footballers / athletes, plus international politicians and tech founders.",
        "",
        "| split | people |",
        "|---|---|",
    ]
    for s in ("calibration", "test"):
        L.append(f"| {s} | " + ", ".join(f"{k} ({v[s]})" for k, v in sorted(bg.items()) if v[s]) + " |")
    lic = collections.Counter(re.sub(r"\s+", " ", v["licence"]) for v in faces.values())
    fam = collections.Counter(
        "CC0" if l.upper().startswith("CC0") else "public domain" if l.lower().startswith(("public", "pd"))
        else "CC BY-SA" if "SA" in l.upper() else "CC BY" for l in lic.elements()
    )
    L += [
        "",
        "## Licences",
        "",
        "| family | photos |",
        "|---|---|",
        *[f"| {k} | {n} |" for k, n in fam.most_common()],
        "",
        "Exact licences: " + ", ".join(f"{k} ({n})" for k, n in lic.most_common()) + ".",
        "Author and source page of each photo: `manifest.json` (attribution required for CC BY / BY-SA).",
        "",
        "## Limits",
        "",
        "- Commons has very few free photos of some people who matter most in the ads: Piotr Kuczyński",
        "  (the most mentioned name), Brzoska, Glapiński, Olejnik, Tomasz Lis. Their calibration / test",
        "  splits are tiny or empty, so per-person recall there is not measurable; precision is measured",
        "  mostly through the background and the other persons' photos.",
        "- Mateusz Grzesiak (13 ads) has no photo on Commons and is not in the base.",
        "- Commons photos are press / event photos, unlike ad creatives (screenshots of TV, deepfake frames);",
        "  the split measures identification on clean photos, an upper bound for ad images.",
        "",
    ]
    Path(DOC).write_text("\n".join(L), encoding="utf-8")
    print(f"wrote {DOC}")


# ---------------------------------------------------------------- main


def faces(out: str, manifest: dict, cache: str | None) -> None:
    config_keys = set(tomllib.loads(Path(ROOT, "config", "narrative_pl.toml").read_text(encoding="utf-8"))["persons"])
    print("resolving Wikidata items")
    persons = resolve(PERSONS)
    bg = resolve({k: (n, None, None) for k, n in BACKGROUND.items()})
    others = [(k, (v["name"], v["qid"])) for k, v in persons.items()]
    pool = os.path.join(out, "_pool")
    shutil.rmtree(pool, ignore_errors=True)
    kept_p = {k: collect(k, v, PER_PERSON, others, cache, pool) for k, v in persons.items()}
    others_all = others + [(k, (v["name"], v["qid"])) for k, v in bg.items()]
    kept_b = {k: collect(k, v, PER_BACKGROUND, others_all, cache, pool) for k, v in bg.items() if v["category"] or v["qid"]}
    split = assign_splits(kept_p, kept_b)

    for d in FACE_DIRS:
        shutil.rmtree(os.path.join(out, d), ignore_errors=True)
    for k in [k for k in manifest if k.split("/")[0] in FACE_DIRS]:
        del manifest[k]
    lists = {"reference": [], "calibration": [], "test": []}
    for role, kept in (("person", kept_p), ("background", kept_b)):
        for key, photos in kept.items():
            for ph in photos:
                s = split[ph["id"]]
                d = "background" if role == "background" else ("faces" if s == "reference" else "faces_heldout")
                rel = f"{d}/{key}/{ph['id']}.jpg"
                os.makedirs(os.path.join(out, d, key), exist_ok=True)
                os.replace(os.path.join(pool, key, ph["id"] + ".jpg"), os.path.join(out, rel))
                manifest[rel] = dict(ph, role=role, split=s)
                lists[s].append(dict(path=rel, key=key, background=role == "background"))
    shutil.rmtree(pool, ignore_errors=True)

    def info(src, role):
        return {
            k: dict(
                name=v["name"],
                qid=v["qid"],
                commons_category=v["category"],
                in_config=k in config_keys if role == "person" else False,
                **{s: sum(1 for ph in (kept_p if role == "person" else kept_b).get(k, []) if split[ph["id"]] == s) for s in lists},
            )
            for k, v in src.items()
        }

    splits = dict(
        version=1,
        rule=(
            "persons: photos ordered by sha1('<key>/<Commons title>'); first n_ref (4 if n>=8, 3 if n>=5, "
            "else min(2, n-1), at least 1) = reference, the rest alternate calibration/test. "
            "background: whole person by sha1(key), alternating calibration/test; never reference."
        ),
        root="data/reference",
        persons=info(persons, "person"),
        background=info(bg, "background"),
        **{s: sorted(v, key=lambda r: r["path"]) for s, v in lists.items()},
    )
    with open(os.path.join(out, "splits.json"), "w", encoding="utf-8") as fh:
        json.dump(splits, fh, ensure_ascii=False, indent=1)
    print({s: len(v) for s, v in lists.items()})


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", default=identify.REFERENCE_DIR)
    p.add_argument("--what", default="faces,logos", help="faces, logos, doc (eval/identify_dataset.md only)")
    p.add_argument("--no-cache", action="store_true", help="do not reuse downloaded thumbnails in <out>/_cache")
    args = p.parse_args(argv)
    what = set(args.what.split(","))
    os.makedirs(args.out, exist_ok=True)
    cache = None if args.no_cache else os.path.join(args.out, "_cache")
    if cache:
        os.makedirs(cache, exist_ok=True)
    mpath = os.path.join(args.out, "manifest.json")
    manifest = json.loads(Path(mpath).read_text(encoding="utf-8")) if os.path.exists(mpath) else {}
    try:
        if "faces" in what:
            faces(args.out, manifest, cache)
        if "logos" in what:
            for k in [k for k in manifest if k.startswith("logos/")]:
                del manifest[k]
            logos(args.out, manifest)
    finally:
        manifest = {k: v for k, v in manifest.items() if os.path.exists(os.path.join(args.out, k))}
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print(f"{len(manifest)} files in {mpath}")
    if what & {"faces", "doc"} and os.path.exists(os.path.join(args.out, "splits.json")):
        write_doc(args.out)


if __name__ == "__main__":
    main()
