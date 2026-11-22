"""Rebuild the reference base for face and logo identification (ftf/extractor/identify.py).

  python -I scripts/build_reference.py [--what faces,logos,negatives] [--out data/reference]

Downloads freely licensed files from Wikimedia Commons through its API (no other source, nothing
from the organizer materials is sent anywhere) and writes:

  faces/<person key>/NN.jpg          up to FACES_BASE photos per person (the base identify.py uses)
  faces_heldout/<person key>/NN.jpg  further photos of the same people (evaluation only)
  negatives/<key>/NN.jpg             other public people (evaluation of false identifications)
  logos/<brand key>/NN.png           rasterised logos (SVG through rsvg-convert, else a PNG thumbnail)
  manifest.json                      per file: Commons page, file URL, author, licence

Person photos come from the person's Commons category; a photo is kept only when its licence is
CC BY / CC BY-SA / CC0 / public domain and the face detector finds exactly one face with two eyes
(group photos, profiles and posters are skipped). Look at the result before relying on it:
a category can contain a photo where only someone else's face is visible.
Keys match config/narrative_pl.toml.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ftf.extractor import identify

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "ftf-reference-builder/0.1 (research tool)"}
FACES_BASE = 6
FACES_MAX = 9
THUMB = 960
PHOTO_THUMB = 500  # photos narrower than the requested width come back as the original, which is throttled
LICENCE_OK = re.compile(r"^(cc[ -]by(-sa)?[ -]?\d|cc0|public domain|pd\b|cc[ -]by(-sa)?$)", re.I)

PERSONS = {
    "rafal_brzoska": "Rafał Brzoska",
    "mateusz_morawiecki": "Mateusz Morawiecki",
    "donald_tusk": "Donald Tusk",
    "robert_lewandowski": "Robert Lewandowski",
    "andrzej_duda": "Andrzej Duda",
    "karol_nawrocki": "Karol Nawrocki",
    "adam_glapinski": "Adam Glapiński",
    "monika_olejnik": "Monika Olejnik",
    "kuba_wojewodzki": "Kuba Wojewódzki",
    "elon_musk": "Elon Musk",
}
NEGATIVES = {
    "szymon_holownia": "Szymon Hołownia",
    "jaroslaw_kaczynski": "Jarosław Kaczyński",
    "rafal_trzaskowski": "Rafał Trzaskowski",
    "radoslaw_sikorski": "Radosław Sikorski",
    "iga_swiatek": "Iga Świątek",
    "slawomir_mentzen": "Sławomir Mentzen",
    "olaf_scholz": "Olaf Scholz",
    "emmanuel_macron": "Emmanuel Macron",
    "beata_szydlo": "Beata Szydło",
    "wladyslaw_kosiniak-kamysz": "Władysław Kosiniak-Kamysz",
    "krzysztof_bosak": "Krzysztof Bosak",
    "zbigniew_ziobro": "Zbigniew Ziobro",
    "ursula_von_der_leyen": "Ursula von der Leyen",
    "volodymyr_zelenskyy": "Volodymyr Zelenskyy",
    "mark_zuckerberg": "Mark Zuckerberg",
    "bill_gates": "Bill Gates",
}
NEGATIVES_PER = 4
# Group photos where the person's face is picked by position (checked by eye), and files excluded
# after looking at the result (another person's face, poster, drawing).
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


def _get(url: str, binary: bool = False):
    for attempt in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                body = r.read()
            time.sleep(1.0)
            return body if binary else json.loads(body)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503):
                raise
            wait = min(60, int(e.headers.get("Retry-After") or 15 * (attempt + 1)))
            print(f"  {e.code}, waiting {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"gave up on {url}")


def api(**params) -> dict:
    params.update(format="json", formatversion="2")
    return _get(API + "?" + urllib.parse.urlencode(params))


def category_files(category: str, limit: int = 120) -> list[str]:
    d = api(action="query", list="categorymembers", cmtitle=f"Category:{category}", cmtype="file", cmlimit=limit)
    return [m["title"] for m in d.get("query", {}).get("categorymembers", [])]


SKIP_SUBCATS = re.compile(r"with people|videos|hands|masks|signature|family|by location|audio|caricature|art", re.I)


def subcategories(category: str, limit: int = 12) -> list[str]:
    """Sub-categories (two levels) named after the person, newest years first; group and video
    categories are skipped."""
    surname = _fold(category.split()[-1])

    def subs(cat: str) -> list[str]:
        d = api(action="query", list="categorymembers", cmtitle=f"Category:{cat}", cmtype="subcat", cmlimit=50)
        return [
            m["title"]
            for m in d.get("query", {}).get("categorymembers", [])
            if surname in _fold(m["title"]) and not SKIP_SUBCATS.search(m["title"])
        ]

    first = subs(category)
    out = []
    for c in first:
        if re.search(r"\bby (year|activity)\b", c):
            out += sorted(subs(c[len("Category:") :]), reverse=True)[:limit]
        else:
            out.append(c)
    return out[:limit]


def search_files(query: str, limit: int = 40) -> list[str]:
    d = api(action="query", list="search", srsearch=query, srnamespace=6, srlimit=limit)
    return [s["title"] for s in d.get("query", {}).get("search", [])]


def file_info(titles: list[str], width: int = THUMB) -> list[dict]:
    """url, thumb url, mime, author, licence of up to 50 files."""
    out = []
    for i in range(0, len(titles), 40):
        d = api(
            action="query",
            titles="|".join(titles[i : i + 40]),
            prop="imageinfo",
            iiprop="url|mime|extmetadata",
            iiurlwidth=width,
        )
        for p in d.get("query", {}).get("pages", []):
            ii = (p.get("imageinfo") or [None])[0]
            if not ii:
                continue
            meta = ii.get("extmetadata") or {}
            val = lambda k: re.sub(r"<[^>]+>", "", html.unescape((meta.get(k) or {}).get("value") or "")).strip()
            out.append(
                dict(
                    title=p["title"],
                    page=ii.get("descriptionurl"),
                    url=ii.get("url"),
                    thumb=ii.get("thumburl"),
                    mime=ii.get("mime"),
                    author=val("Artist")[:200],
                    licence=val("LicenseShortName"),
                    licence_url=val("LicenseUrl"),
                )
            )
    order = {t: n for n, t in enumerate(titles)}
    return sorted(out, key=lambda f: order.get(f["title"], 1e9))


def pick_face(path: str, which: str | None = None):
    """Box of the person's face: the only face (eye pair found, no other face at least half its size),
    or for a manual pick the leftmost / rightmost eye-verified face. None when unsure."""
    g = identify.load_grey(path)
    faces = identify.detect_faces(g, min_side=56, require_eyes=True)
    if which:
        faces = sorted(faces, key=lambda f: f["box"][0])
        return (faces[0] if which == "left" else faces[-1])["box"] if faces else None
    if len(faces) != 1:
        return None
    w = faces[0]["box"][2]
    eq = identify.cv2.equalizeHist(g)
    raw = identify._cascade("haarcascade_frontalface_alt2.xml").detectMultiScale(eq, 1.1, 3, minSize=(40, 40))
    return faces[0]["box"] if sum(1 for b in raw if b[2] >= 0.5 * w) == 1 else None


def _fold(s: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFKD", s.replace("ł", "l").replace("Ł", "L"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def people(out: str, names: dict, base_dir: str, extra_dir: str | None, per: int, base_n: int, manifest: dict):
    from PIL import Image

    for key, name in names.items():
        print(f"{key}: {name}")
        manual = dict(MANUAL.get(key, []))
        have = {v["title"]: k for k, v in manifest.items() if v.get("person") == name}
        kept = len(have)  # top-up run: keep what is there, add only new files
        in_base = sum(1 for k in have.values() if k.startswith(base_dir + "/"))
        if kept >= per:
            print(f"  kept {kept}")
            continue
        surname = _fold(name.split()[-1])
        titles = list(manual) + [t for t in category_files(name) if t not in manual]
        for sub in subcategories(name):
            titles += [t for t in category_files(sub[len("Category:") :]) if t not in titles]
        titles += [t for t in search_files(f'"{name}"', 100) if t not in titles and surname in _fold(t)]
        titles = [
            t for t in titles if re.search(r"\.(jpe?g|png|webp)$", t, re.I) and t not in EXCLUDE and t not in have
        ]
        for f in file_info(titles[:200], PHOTO_THUMB):
            if kept >= per:
                break
            if not LICENCE_OK.match(f["licence"] or "") or "/thumb/" not in (f["thumb"] or ""):
                continue
            with tempfile.NamedTemporaryFile(suffix=".img", delete=False) as tmp:
                tmp.write(_get(f["thumb"], binary=True))
            try:
                box = pick_face(tmp.name, manual.get(f["title"]))
                im = Image.open(tmp.name).convert("RGB")
            except Exception:
                box = None
            os.remove(tmp.name)
            if box is None:
                continue
            if f["title"] in manual:  # keep only the chosen person's head and shoulders
                x, y, w, h = box
                s = im.width / max(identify.load_grey(im).shape[1], 1)
                im = im.crop((int((x - w) * s), int((y - h) * s), int((x + 2 * w) * s), int((y + 2.5 * h) * s)))
            to_base = in_base < base_n or not extra_dir
            in_base += to_base
            dest_dir = os.path.join(out, base_dir if to_base else extra_dir, key)
            os.makedirs(dest_dir, exist_ok=True)
            n = kept
            while any(
                os.path.exists(os.path.join(out, d, key, f"{n:02d}.jpg")) for d in (base_dir, extra_dir or base_dir)
            ):
                n += 1
            dest = os.path.join(dest_dir, f"{n:02d}.jpg")
            im.save(dest, quality=92)
            manifest[os.path.relpath(dest, out)] = dict(
                person=name,
                cropped=f["title"] in manual,
                **{k: f[k] for k in ("title", "page", "url", "thumb", "author", "licence", "licence_url")},
            )
            kept += 1
        print(f"  kept {kept}")


def logos(out: str, manifest: dict):
    from ftf.extractor.images import RSVG

    for key, titles in LOGOS.items():
        for n, f in enumerate(file_info(titles)):
            dest_dir = os.path.join(out, "logos", key)
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, f"{n:02d}.png")
            # SVG: rasterise the original locally; upload.wikimedia.org throttles original downloads
            # (HTTP 429), so fall back to the server-rendered PNG thumbnail in a standard width.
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


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", default=identify.REFERENCE_DIR)
    p.add_argument("--what", default="faces,negatives,logos")
    args = p.parse_args(argv)
    what = set(args.what.split(","))
    os.makedirs(args.out, exist_ok=True)
    mpath = os.path.join(args.out, "manifest.json")
    manifest = json.load(open(mpath, encoding="utf-8")) if os.path.exists(mpath) else {}
    try:
        if "faces" in what:
            people(args.out, PERSONS, "faces", "faces_heldout", FACES_MAX, FACES_BASE, manifest)
        if "negatives" in what:
            people(args.out, NEGATIVES, "negatives", None, NEGATIVES_PER, NEGATIVES_PER, manifest)
        if "logos" in what:
            logos(args.out, manifest)
    finally:
        manifest = {k: v for k, v in manifest.items() if os.path.exists(os.path.join(args.out, k))}
        with open(mpath, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print(f"{len(manifest)} files in {mpath}")


if __name__ == "__main__":
    main()
