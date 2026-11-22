"""The narrative layer of a material: who appears, which brand is imitated, what is sold, how it persuades.

Reads only the text a material already carries (visible page text, OCR of
screenshots and video subtitles, ad copy, post text, title) and adds feature types:

  person_ref            a person from the reference base (config/narrative_pl.toml), by name or caption
  brand_impersonated    a news site or company whose name, logo text or watermark appears
  scam_category         what is sold or promised (investment, crypto, health, gambling, ...)
  persuasion_technique  social-engineering technique (urgency, scarcity, authority, ...)
  keyword               the most characteristic content words of the material

These describe a campaign's narrative, the layer NASK's work on scam campaigns puts
first ("narratives, templates, variants, delivery"). In scoring they only corroborate
(a celebrity or a category is shared by many unrelated operators), but they feed the
explanations and the campaign descriptions.
"""

from __future__ import annotations

import collections
import functools
import os
import re
import tomllib
import unicodedata

CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "narrative_pl.toml")

_STOP = set(
    [
        "a",
        "aby",
        "ale",
        "albo",
        "bardzo",
        "bez",
        "bo",
        "by",
        "byc",
        "byl",
        "byla",
        "byli",
        "bylo",
        "co",
        "czy",
        "dla",
        "do",
        "dzis",
        "gdy",
        "gdzie",
        "go",
        "i",
        "ich",
        "ile",
        "im",
        "ja",
        "jak",
        "jako",
        "jakie",
        "je",
        "jego",
        "jej",
        "jest",
        "jestem",
        "jesli",
        "juz",
        "ktora",
        "ktore",
        "ktorego",
        "ktory",
        "ktorzy",
        "kto",
        "ma",
        "maja",
        "mam",
        "mi",
        "mnie",
        "moze",
        "mozna",
        "my",
        "na",
        "nad",
        "nam",
        "nas",
        "nawet",
        "nic",
        "nie",
        "niego",
        "niej",
        "nim",
        "no",
        "o",
        "od",
        "oraz",
        "po",
        "pod",
        "przed",
        "przez",
        "przy",
        "sa",
        "sie",
        "sobie",
        "swoje",
        "swoj",
        "ta",
        "tak",
        "takze",
        "tam",
        "te",
        "tego",
        "tej",
        "ten",
        "teraz",
        "tez",
        "to",
        "tu",
        "tutaj",
        "tym",
        "u",
        "w",
        "we",
        "wiec",
        "wszystko",
        "wszystkich",
        "z",
        "za",
        "ze",
        "zeby",
        "oraz",
        "the",
        "and",
        "to",
        "of",
        "in",
        "for",
        "is",
        "on",
        "you",
        "your",
        "with",
        "lubie",
        "odpowiedz",
        "godz",
        "min",
        "temu",
        "komentarz",
        "komentarze",
        "czytaj",
        "wiecej",
        "zobacz",
        "kliknij",
        "tutaj",
        "strona",
        "www",
        "http",
        "https",
        "com",
        "pl",
    ]
)


def fold(text: str) -> str:
    """Lower-case, strip Polish diacritics (ł -> l included), collapse whitespace."""
    text = text.replace("ł", "l").replace("Ł", "L")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", text)


@functools.lru_cache(maxsize=1)
def reference() -> dict[str, dict[str, list[re.Pattern]]]:
    with open(CONFIG, "rb") as fh:
        raw = tomllib.load(fh)
    return {
        section: {name: [re.compile(p) for p in pats] for name, pats in entries.items()}
        for section, entries in raw.items()
    }


def _matches(text: str, section: str, min_hits: int = 1) -> set[str]:
    """Entries of a reference section with at least `min_hits` distinct patterns found in the text."""
    return {name for name, pats in reference()[section].items() if sum(1 for p in pats if p.search(text)) >= min_hits}


def keywords(text: str, n: int = 8) -> list[str]:
    """Most frequent content words (light Polish stems), a cheap, explainable keyword list."""
    words = re.findall(r"[a-z]{5,}", text)
    stems = collections.Counter(stem(w) for w in words if w not in _STOP)
    return [s for s, c in stems.most_common(n) if c >= 2]


def narrative_features(title: str, text: str) -> dict[str, set[str]]:
    folded = fold(f"{title}\n{text}")
    out = {
        "person_ref": _matches(folded, "persons"),
        "brand_impersonated": _matches(folded, "brands"),
        # one stray word ("zysk", "lekarz") does not make a category; two distinct cues do
        "scam_category": _matches(folded, "categories", min_hits=2),
        "persuasion_technique": _matches(folded, "techniques"),
        "keyword": set(keywords(folded)),
    }
    return {k: v for k, v in out.items() if v}


# Light Polish stemmer: strips common inflectional endings from accent-folded words, keeping a
# stem of at least 4 letters ("inwestycji", "inwestycja" -> "inwestycj"; "zarabiac", "zarabiaj"
# kept apart from "zarobek"). Rule based, no dictionary or model.
_SUFFIXES = sorted(
    [
        "owania",
        "owanie",
        "owaniu",
        "owaniem",
        "ościami",
        "ościach",
        "osciami",
        "osciach",
        "ości",
        "osci",
        "ach",
        "ami",
        "owi",
        "ego",
        "emu",
        "ymi",
        "imi",
        "ych",
        "ich",
        "iej",
        "ej",
        "om",
        "ow",
        "owie",
        "ie",
        "ia",
        "ii",
        "iu",
        "io",
        "y",
        "a",
        "e",
        "i",
        "o",
        "u",
        "em",
        "am",
        "cie",
        "ac",
        "ow",
    ],
    key=len,
    reverse=True,
)


def stem(word: str) -> str:
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            return word[: -len(suf)]
    return word
