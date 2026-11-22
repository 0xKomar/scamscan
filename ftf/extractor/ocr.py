"""Tesseract OCR (pol+eng) and parsing of ad fields from OCR lines.

Relies on the visible layout of Meta ads and the Meta Ad Library as captured in
screenshots (Polish and English UI): the advertiser name sits on or just above the
"Sponsorowane"/"Sponsored" line, the library card reads "Identyfikator biblioteki:
<id>" / "Library ID: <id>" and "Data zamieszczenia: <d mon yyyy>" / "Started
running on <d Mon yyyy>", CTA buttons use a small fixed vocabulary, and a phone
in-app browser shows the page domain in the top bar. Images are passed to
tesseract on stdin, so nothing is written to disk.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass

from PIL import Image, ImageOps

TESSERACT = shutil.which("tesseract")
LANGS = "pol+eng"


@dataclass
class Line:
    text: str
    top: int
    height: int


def available() -> bool:
    return TESSERACT is not None


def run_tesseract(im: Image.Image, psm: int = 3, timeout: int = 120) -> list[Line]:
    """OCR one image; returns text lines with their vertical position (from TSV output)."""
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    r = subprocess.run(
        [TESSERACT, "stdin", "stdout", "-l", LANGS, "--psm", str(psm), "tsv"],
        input=buf.getvalue(),
        capture_output=True,
        timeout=timeout,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    lines: dict[tuple, list] = {}
    for row in r.stdout.decode("utf-8", "replace").splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        key = (int(cols[2]), int(cols[3]), int(cols[4]))
        lines.setdefault(key, []).append((int(cols[7]), int(cols[9]), cols[11].strip()))
    out = [
        Line(" ".join(w for _, _, w in words), min(t for t, _, _ in words), max(h for _, h, _ in words))
        for words in lines.values()
    ]
    return sorted(out, key=lambda ln: ln.top)


def lines_to_json(lines: list[Line], height: int, portrait: bool) -> dict:
    """Cacheable form of OCR output; fields are parsed from it at use time (see ad_fields)."""
    return dict(height=height, portrait=portrait, lines=[[ln.text, ln.top, ln.height] for ln in lines])


def lines_from_json(d: dict) -> list[Line]:
    return [Line(*x) for x in d.get("lines", [])]


def prepare_screenshot(im: Image.Image) -> Image.Image:
    """Grey image for OCR: small crops are upscaled 2x, phone screens get autocontrast."""
    g = ImageOps.grayscale(im)
    if g.width < 1000:
        return g.resize((g.width * 2, g.height * 2), Image.LANCZOS)
    return ImageOps.autocontrast(g)


# ---------------------------------------------------------------- text cleaning

SHORT_WORDS = {
    "w",
    "z",
    "i",
    "a",
    "o",
    "u",
    "e",
    "ż",
    "że",
    "do",
    "na",
    "we",
    "ze",
    "to",
    "ja",
    "ty",
    "on",
    "my",
    "mi",
    "ci",
    "go",
    "je",
    "ją",
    "się",
    "nie",
    "tak",
    "już",
    "co",
    "jak",
    "ten",
    "po",
    "od",
    "za",
    "bo",
    "of",
    "in",
    "at",
    "is",
    "it",
    "be",
    "an",
    "or",
    "by",
    "no",
    "so",
    "up",
}


def _good_token(tok: str) -> bool:
    w = tok.strip(",.!?:;\"'„”()-–—")
    if not w:
        return False
    if w.isdigit():
        return True
    if not all(c.isalpha() for c in w):
        return False
    if len(w) <= 2 and w.lower() not in SHORT_WORDS and not (len(w) == 2 and w.isupper()):
        return False
    return w.islower() or w.isupper() or (w[0].isupper() and w[1:].islower())


def clean_line(text: str) -> str:
    """Longest run of word-like tokens in an OCR line (drops icon noise such as 'Q QO 6 ©')."""
    best, cur = [], []
    for tok in [*text.split(), "\x00"]:
        if tok != "\x00" and _good_token(tok):
            cur.append(tok)
        else:
            best, cur = (cur if len(cur) > len(best) else best), []
    return " ".join(best)


def readable_text(lines: list[Line], min_words: int = 2) -> list[str]:
    """Cleaned lines with at least `min_words` words, one of them a real word (3+ letters)."""
    out = []
    for c in (clean_line(ln.text) for ln in lines):
        words = c.split()
        if len(words) >= min_words and any(sum(ch.isalpha() for ch in w) >= 3 for w in words):
            out.append(c)
    return out


def fold(s: str) -> str:
    """Lower-case, strip diacritics (OCR often drops them), collapse spaces."""
    s = unicodedata.normalize("NFKD", s.replace("ł", "l").replace("Ł", "L"))
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip().lower()


# ---------------------------------------------------------------- ad fields

SPONSORED = re.compile(r"\b(Sponsorowan\w*|Sponsored|Gesponsert|Sponsoris\w*)\b", re.I)
UI_WORDS = {
    "zamknij",
    "instagram",
    "facebook",
    "messenger",
    "reklama",
    "sponsorowane",
    "sponsored",
    "lubie to",
    "komentarz",
    "udostepnij",
    "obserwuj",
    "follow",
    "like",
    "share",
    "comment",
}
CTA_PHRASES = [
    "dowiedz sie wiecej",
    "zagraj w gre",
    "zainstaluj teraz",
    "zainstaluj",
    "wyslij wiadomosc",
    "kup teraz",
    "zarejestruj sie",
    "zarejestruj",
    "zamow teraz",
    "zobacz wiecej",
    "skontaktuj sie",
    "pobierz",
    "zapisz sie",
    "obejrzyj wiecej",
    "aplikuj teraz",
    "learn more",
    "play game",
    "install now",
    "shop now",
    "sign up",
    "send message",
    "order now",
    "download",
    "watch more",
    "apply now",
    "book now",
    "get offer",
]
LIBRARY_ID = re.compile(r"(?:Identyfikator\s+biblioteki|Library\s+ID|ID\s+biblioteki)\s*:?\s*(\d{12,20})", re.I)
STARTED = re.compile(
    r"(?:Data\s+zamieszczenia|Started\s+running\s+on)\s*:?\s*(\d{1,2})\s+([A-Za-zżźćńółęąś]{3})\w*\.?\s+(20\d\d)", re.I
)
MONTHS = {
    "sty": 1,
    "lut": 2,
    "mar": 3,
    "kwi": 4,
    "maj": 5,
    "cze": 6,
    "lip": 7,
    "sie": 8,
    "wrz": 9,
    "paz": 10,
    "paź": 10,
    "lis": 11,
    "gru": 12,
    "jan": 1,
    "feb": 2,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
TLDS = (
    "com|net|org|info|biz|pl|eu|de|uk|fr|it|es|cz|sk|ua|ru|lt|lv|ee|ro|hu|at|ch|nl|be|top|xyz|live|pro|icu|life|"
    "me|shop|site|online|store|click|link|club|fun|space|website|cc|io|co|app|news|today|world|blog|media|digital|"
    "cfd|sbs|bond|cyou|buzz|quest|rest|monster|work|tech|vip|win|bet|casino|ltd|group|agency|best|lol|homes|tv"
)
DOMAIN = re.compile(rf"\b((?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.)+(?:{TLDS}))\b", re.I)
# Lines of platform / browser / comment-form chrome (folded text). They repeat on every screenshot of the
# Ad Library or a feed whatever the ad, so they are kept out of the creative-text shingles.
UI_LINE = re.compile(
    r"identyfikator biblioteki|id biblioteki|library id|data zamieszczenia|started running|"
    r"transparentnosc|szczegoly reklamy|see ad details|ad details|kilka wersji|multiple versions|"
    r"reklama pochodzi|pochodzi z linku|adresem url|this ad has|sponsorowan|sponsored|zobacz tlumaczenie|"
    r"see translation|wiecej$|lubie to|udostepnij|odpowiedz|komentarz|imie i nazwisko|twoje imie|"
    r"most relevant|najtrafniejsze|napisz komentarz|write a comment|biblioteka reklam|ad library|"
    r"zgloszenie reklamy|report ad|zamknij"
)


def creative_lines(lines: list[str]) -> list[str]:
    """OCR lines minus platform/browser chrome (see UI_LINE)."""
    return [ln for ln in lines if not UI_LINE.search(fold(ln))]


PLATFORM_DOMAINS = re.compile(
    r"(^|\.)(facebook\.com|fb\.me|fb\.com|instagram\.com|messenger\.com|whatsapp\.com|"
    r"meta\.com|google\.com|apple\.com|youtube\.com|tiktok\.com)$"
)


def _trim_name(s: str) -> str:
    toks = s.strip(" ·-—•|:,.;").split()

    def junk(t):
        return len(t) <= 3 and (not t.isalpha() or t.islower())

    while toks and junk(toks[0]):
        toks.pop(0)
    while toks and junk(toks[-1]):
        toks.pop()
    return " ".join(toks)


def _name_like(s: str) -> bool:
    letters = sum(c.isalpha() for c in s)
    words = s.split()
    return (
        letters >= 4
        and len(s) <= 50
        and 1 <= len(words) <= 5
        and ":" not in s
        and letters >= 0.7 * len(s.replace(" ", ""))
        and any(sum(c.isalpha() for c in w) >= 3 for w in words)
        and fold(s) not in UI_WORDS
    )


def advertisers(lines: list[Line]) -> set[str]:
    """Advertiser name next to each 'Sponsored' label: after it on the same line, before it, or up to 3 lines above."""
    out = set()
    texts = [ln.text for ln in lines]
    for i, t in enumerate(texts):
        m = SPONSORED.search(t)
        if not m:
            continue
        candidates = [t[m.end() :], t[: m.start()]] + [texts[j] for j in range(i - 1, max(-1, i - 4), -1)]
        for c in candidates:
            c = _trim_name(c)
            if _name_like(c):
                out.add(c)
                break
    return out


def ad_fields(lines: list[Line], image_height: int, portrait: bool) -> dict:
    """Typed fields from OCR lines: advertiser, cta, library ids, start dates, URL-bar and displayed domains."""
    text = "\n".join(ln.text for ln in lines)
    folded = fold(text)
    out = dict(
        advertiser=advertisers(lines),
        library_id=set(LIBRARY_ID.findall(text)),
        started=set(),
        url_bar=set(),
        display_domain=set(),
    )
    found = {p for p in CTA_PHRASES if re.search(rf"\b{p}\b", folded)}
    out["cta"] = {c for c in found if not any(c != o and c in o for o in found)}  # longest phrase only
    for d, mon, y in STARTED.findall(text):
        month = MONTHS.get(fold(mon)[:3]) or MONTHS.get(mon.lower()[:3])
        if month:
            out["started"].add(f"{y}-{month:02d}-{int(d):02d}")
    for ln in lines:
        for dom in DOMAIN.findall(ln.text):
            dom = dom.lower().removeprefix("www.")
            if PLATFORM_DOMAINS.search(dom):
                continue
            in_bar = portrait and ln.top < 0.12 * image_height
            out["url_bar" if in_bar else "display_domain"].add(dom)
    return out


def creative_shingles(ocr_text: str, n: int = 4, limit: int = 300) -> list[str]:
    """Hashed word 4-grams of the text read from the creative (OCR), for the proposed `creative_text` family.

    Scam networks re-use one lure template across throwaway pages with re-worded captions; the
    words burned into the image stay the same. Stored hashed (h16) to keep records small.
    """
    from ftf.extractor.common import h16

    words = re.findall(r"[a-z]{3,}", fold(ocr_text or ""))
    grams = dict.fromkeys(" ".join(words[k : k + n]) for k in range(len(words) - n + 1))
    return sorted({h16(g)[:12] for g in list(grams)[:limit]})
