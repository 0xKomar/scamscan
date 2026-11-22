"""Synthetic perturbations of feature records, for stress-testing the clustering engine.

  python eval/synth.py --features DIR --out DIR [--seed 7]

Writes one JSON feature record per perturbed copy into OUT/records/ and a manifest
OUT/manifest.json with, for every copy: the operator that made it, the original it
came from, and the expected outcome ("attach" to the origin's group, or "new").

Every operator is deterministic: its random generator is seeded from
(seed, operator, origin, k) with a stable hash. The operators test robustness to
changes WE chose. They say nothing about changes the organizers' hidden set makes
that we did not think of.
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import random
import re
import string
import unicodedata
import zlib

# ---------------------------------------------------------------- constants

TRACKER_PREFIXES = ("aio_", "binom_", "cdn_")
TRACKER_EXTRA = {
    "tracker_marker",
    "cloaker_sid",
    "cloaker_domain",
    "hidden_field_value",
    "fb_campaign_id",
    "fb_adset_id",
    "fb_ad_id",
    "google_campaign_id",
    "fb_campaign_name",
}
HAR_TYPES = {
    "har_host",
    "har_host_all",
    "server_ip",
    "server_ip_shared_infra",
    "server_header",
    "third_party_host",
    "bunny_zone",
}
VISUAL = ("image_phash", "screenshot_phash", "video_frame_phash")
ASSET_HASH_TYPES = ("asset_sha256", "media_sha256", "inline_script_hash", "favicon_sha256")
NAME_TYPES = ("script_name", "css_name", "asset_name_token")
TLDS = ["com", "live", "pro", "top", "online", "site", "info", "life", "xyz", "store"]
FIRST = [
    "Marek",
    "Joanna",
    "Piotr",
    "Katarzyna",
    "Tomasz",
    "Magdalena",
    "Krzysztof",
    "Agata",
    "Paweł",
    "Ewelina",
    "Grzegorz",
    "Dorota",
    "Michał",
    "Beata",
    "Rafał",
    "Iwona",
]
LAST = [
    "Zieliński",
    "Wójcik",
    "Kaczmarek",
    "Mazur",
    "Krawczyk",
    "Piotrowski",
    "Grabowski",
    "Pawlak",
    "Michalski",
    "Jabłoński",
    "Wróblewski",
    "Sikora",
    "Baran",
    "Szulc",
]
BOILERPLATE = [
    "Ta strona korzysta z plików cookies w celu realizacji usług zgodnie z Polityką Prywatności.",
    "Możesz określić warunki przechowywania lub dostępu do cookie w Twojej przeglądarce.",
    "Wszelkie prawa zastrzeżone.",
    "Regulamin serwisu.",
    "Polityka prywatności.",
    "Kontakt.",
    "Wyniki mogą się różnić w zależności od indywidualnych predyspozycji.",
    "Zapisz się do newslettera, aby otrzymywać najnowsze informacje.",
    "Zostaw swoje dane, a nasz konsultant skontaktuje się z Tobą w ciągu 24 godzin.",
    "Liczba miejsc jest ograniczona.",
    "Oferta ważna tylko dzisiaj.",
    "Podaj imię, nazwisko i numer telefonu.",
    "Akceptuję regulamin i politykę prywatności.",
    "Komentarze",
    "Odpowiedz",
    "Lubię to",
    "Udostępnij",
    "Czytaj więcej",
    "Zaloguj",
    "Menu",
]
FRESH_WORDS = [
    "rynek",
    "inwestycja",
    "platforma",
    "zysk",
    "technologia",
    "system",
    "portfel",
    "algorytm",
    "konto",
    "rejestracja",
    "dochód",
    "kapitał",
    "bezpieczeństwo",
    "ekspert",
    "analiza",
    "wynik",
    "klient",
    "strategia",
    "miesiąc",
    "tydzień",
    "przyszłość",
    "szansa",
    "wiedza",
    "decyzja",
    "rodzina",
    "zdrowie",
    "energia",
    "ogród",
    "podróż",
    "samochód",
    "dom",
]

SENT = re.compile(r"(?<=[.!?…])\s+")


def rng_for(seed: int, *parts) -> random.Random:
    return random.Random(zlib.crc32("|".join(map(str, (seed,) + parts)).encode()))


def rand_hex(r: random.Random, n: int) -> str:
    return "".join(r.choice("0123456789abcdef") for _ in range(n))


def rand_uuid(r: random.Random) -> str:
    h = rand_hex(r, 32)
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def rand_domain(r: random.Random, tld: str | None = None) -> str:
    syl = ["ka", "lo", "mi", "ra", "ne", "to", "vu", "zi", "pe", "do", "sa", "fy", "ex", "on"]
    return "".join(r.choice(syl) for _ in range(r.randint(3, 5))) + "." + (tld or r.choice(TLDS))


def rand_like(r: random.Random, v: str) -> str:
    """Random value with the same shape (hex/uuid/digits/other)."""
    if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", v):
        return rand_uuid(r)
    if re.fullmatch(r"[0-9a-f]+", v):
        return rand_hex(r, len(v))
    if re.fullmatch(r"\d+", v):
        return str(r.randint(1, 9)) + "".join(r.choice(string.digits) for _ in range(len(v) - 1))
    return "".join(r.choice(string.ascii_lowercase) for _ in range(max(4, min(len(v), 12))))


def flip_bits(r: random.Random, h: str, k: int) -> str:
    x = int(h, 16)
    for b in r.sample(range(64), k):
        x ^= 1 << b
    return f"{x:016x}"


def base_record(rec: dict) -> dict:
    """The fields the engine reads (id, parent, title, text, tags, timestamps, features)."""
    return dict(
        id=rec["id"],
        parent=rec.get("parent", rec["id"]),
        title=rec.get("title") or "",
        text=rec.get("text") or "",
        tags=list(rec.get("tags") or []),
        timestamps=[list(t) for t in rec.get("timestamps", [])],
        features={t: list(v) for t, v in rec.get("features", {}).items()},
    )


def feats(rec: dict) -> dict:
    return rec["features"]


# ---------------------------------------------------------------- positive operators
# Each takes (record copy, rng, context) and mutates the copy. Returns a short note.


def op_dup_exact(rec, r, ctx):
    return "identical copy"


def op_dup_near(rec, r, ctx):
    f = feats(rec)
    multi = [t for t, v in f.items() if len(v) >= 3]
    for t in r.sample(multi, min(3, len(multi))):
        f[t].remove(r.choice(f[t]))
    if f.get("asset_sha256"):
        i = r.randrange(len(f["asset_sha256"]))
        f["asset_sha256"][i] = rand_like(r, f["asset_sha256"][i])
    words = rec["text"].split(" ")
    if len(words) > 10:
        words[r.randrange(len(words))] = r.choice(FRESH_WORDS)
        rec["text"] = " ".join(words)
    return "3 values dropped, 1 asset hash changed, 1 word changed"


def _rotate_hosts(rec, r):
    f = feats(rec)
    old_dom = set(f.get("page_domain", [])) | set(f.get("page_reg_domain", []))
    old_hosts = (
        set(f.get("har_host", [])) | set(f.get("third_party_host", [])) | set(f.get("cloaker_domain", [])) | old_dom
    )
    tld = r.choice(TLDS)
    new_reg = rand_domain(r, tld)
    mapping = {}
    for h in sorted(old_hosts):
        mapping[h] = new_reg if h in old_dom else rand_domain(r)
    for t in ("page_domain", "page_reg_domain"):
        if t in f:
            f[t] = [new_reg]
    if "page_tld" in f:
        f["page_tld"] = [tld]
    for t in ("har_host", "har_host_all", "third_party_host", "cloaker_domain", "referenced_host"):
        if t in f:
            f[t] = sorted({mapping.get(v, v) for v in f[t]})
    for t in ("server_ip",):
        if t in f:
            f[t] = [f"{r.randint(5, 220)}.{r.randint(0, 255)}.{r.randint(0, 255)}.{r.randint(1, 254)}" for _ in f[t]]
    for t in ("aio_domain_uuid", "bunny_zone"):
        if t in f:
            f[t] = [rand_like(r, v) for v in f[t]]
    for old, new in mapping.items():
        rec["text"] = rec["text"].replace(old, new)
        rec["title"] = rec["title"].replace(old, new)
    return mapping


def op_domain_rotation(rec, r, ctx):
    m = _rotate_hosts(rec, r)
    return f"{len(m)} hosts rotated"


def op_tracker_strip(rec, r, ctx):
    f = feats(rec)
    gone = [t for t in f if t.startswith(TRACKER_PREFIXES) or t in TRACKER_EXTRA]
    for t in gone:
        del f[t]
    if "url_path_pattern" in f:
        f["url_path_pattern"] = [v for v in f["url_path_pattern"] if not re.search(r"aio|_cdn|landing-cdn", v)]
    if "hidden_field_name" in f:
        f["hidden_field_name"] = [v for v in f["hidden_field_name"] if "aio" not in v]
    return f"removed {len(gone)} tracker feature types"


def op_asset_rehash(rec, r, ctx):
    f = feats(rec)
    for t in ASSET_HASH_TYPES:
        if t in f:
            f[t] = [rand_like(r, v) for v in f[t]]
    for t in NAME_TYPES:
        if t in f:
            f[t] = [
                "".join(r.choice(string.ascii_lowercase) for _ in range(6))
                + (os.path.splitext(v)[1] if t != "asset_name_token" else "")
                for v in f[t]
            ]
    return "asset hashes and file names replaced"


def _replace_names(s: str, pairs: list[tuple[re.Pattern, str]]) -> str:
    for pat, new in pairs:
        s = pat.sub(new, s)
    return s


def op_text_paraphrase(rec, r, ctx):
    f = feats(rec)
    pairs, new_names = [], []
    for pn in f.get("person_name", []):
        toks = pn.split()
        if len(toks) != 2:
            continue
        new = f"{r.choice(FIRST)} {r.choice(LAST)}"
        pat = re.compile(r"\b" + re.escape(toks[0]) + r"\w*\s+" + re.escape(toks[1]) + r"\w*", re.I | re.U)
        pairs.append((pat, new))
        new_names.append(" ".join(t.lower()[:5] for t in new.split()))
    num = lambda m: str(r.randint(1, 9)) + "".join(r.choice(string.digits) for _ in range(len(m.group(0)) - 1))
    text = re.sub(r"\d+", num, _replace_names(rec["text"], pairs))
    sents = SENT.split(text)
    r.shuffle(sents)
    keep = [s for s in sents if r.random() > 0.3] or sents[:1]
    rec["text"] = " ".join(keep)
    old_title = rec["title"]
    rec["title"] = re.sub(r"\d+", num, _replace_names(rec["title"], pairs))
    for t in ("title", "headline", "meta_description"):
        if t in f:
            f[t] = [re.sub(r"\d+", num, _replace_names(v, pairs)) for v in f[t]]
    if "person_name" in f:
        f["person_name"] = sorted(set(new_names))
    if "price" in f:
        f["price"] = [f"{r.randint(1, 99) * 10} PLN" for _ in f["price"]]
    return f"{len(pairs)} names swapped, numbers changed, {len(sents) - len(keep)}/{len(sents)} sentences dropped, title {'changed' if rec['title'] != old_title else 'unchanged'}"


def op_miss_har(rec, r, ctx):
    f = feats(rec)
    gone = [t for t in f if t in HAR_TYPES]
    for t in gone:
        del f[t]
    return f"dropped {gone}"


def op_miss_text_visual(rec, r, ctx):
    rec["features"] = {t: v for t, v in feats(rec).items() if t in VISUAL}
    rec["title"], rec["tags"] = "", []
    return "kept only text and visual hashes"


def op_miss_title(rec, r, ctx):
    rec["features"] = {t: v for t, v in feats(rec).items() if t == "title"}
    rec["text"], rec["tags"] = "", []
    return "kept only the title"


def op_format_noise(rec, r, ctx):
    """Same content, different capture format: www. prefix, typographic quotes, NFD unicode,
    uppercase hex, slightly different perceptual hashes (re-encoded images / other viewport)."""
    f = feats(rec)
    if "page_domain" in f:
        f["page_domain"] = ["www." + v if not v.startswith("www.") else v[4:] for v in f["page_domain"]]
    swap = lambda s: unicodedata.normalize("NFD", s.replace("«", '"').replace("»", '"').replace("—", "-")).strip() + " "
    for t in ("title", "headline", "meta_description"):
        if t in f:
            f[t] = [swap(v) for v in f[t]]
    rec["title"] = swap(rec["title"])
    rec["text"] = re.sub(r"\s+", "  ", rec["text"].replace("«", '"').replace("»", '"'))
    for t in ("image_phash", "video_frame_phash"):
        if t in f:
            f[t] = [flip_bits(r, v, r.randint(2, 4)) for v in f[t]]
    if "screenshot_phash" in f:
        f["screenshot_phash"] = [flip_bits(r, v, 10) for v in f["screenshot_phash"]]
    for t in ("asset_sha256", "media_sha256", "favicon_sha256"):
        if t in f:
            f[t] = [v.upper() for v in f[t]]
    return "www., quotes, NFD, uppercase hashes, phash jitter"


def op_variant_combo(rec, r, ctx):
    """A plausible new variant: new domain, new ads, paraphrased copy; same tracker account and pixel."""
    _rotate_hosts(rec, r)
    f = feats(rec)
    for t in ("fb_ad_id", "fb_adset_id", "aio_landing_uuid", "cdn_landing_path"):
        if t in f:
            f[t] = [rand_like(r, v) if t != "cdn_landing_path" else v.split("/")[0] + "/" + rand_uuid(r) for v in f[t]]
    op_text_paraphrase(rec, r, ctx)
    if "screenshot_phash" in f:
        f["screenshot_phash"] = [flip_bits(r, v, 12) for v in f["screenshot_phash"]]
    return "new domain + new ad/landing ids + paraphrase"


def op_miss_text_only(rec, r, ctx):
    rec["features"], rec["title"], rec["tags"] = {}, "", []
    return "kept only the text"


def op_miss_visual_only(rec, r, ctx):
    rec["features"] = {t: v for t, v in feats(rec).items() if t in VISUAL}
    rec["text"], rec["title"], rec["tags"] = "", "", []
    return "kept only visual hashes"


def op_variant_hard(rec, r, ctx):
    """Same campaign moved to an unknown kit: new hosts, no tracker ids, re-hashed assets,
    paraphrased copy. Left: images (phash), CSS vocabulary, DOM, pixel, offer wording."""
    _rotate_hosts(rec, r)
    op_tracker_strip(rec, r, ctx)
    op_asset_rehash(rec, r, ctx)
    op_text_paraphrase(rec, r, ctx)
    return "rotation + tracker strip + rehash + paraphrase"


def _partial_visuals(rec, r, keep=0.6, bits=(2, 5)):
    f = feats(rec)
    for t in VISUAL:
        if t in f:
            vs = f[t]
            kept = r.sample(vs, max(1, round(len(vs) * keep)))
            f[t] = [flip_bits(r, h, r.randint(*bits)) for h in kept]


def op_text_only_paraphrased(rec, r, ctx):
    op_text_paraphrase(rec, r, ctx)
    rec["features"], rec["title"], rec["tags"] = {}, "", []
    return "paraphrased text only"


def op_visual_only_partial(rec, r, ctx):
    rec["features"] = {t: v for t, v in feats(rec).items() if t in VISUAL}
    _partial_visuals(rec, r)
    rec["text"], rec["title"], rec["tags"] = "", "", []
    return "60% of visual hashes, re-encoded (2-5 bits)"


def op_variant_banned_account(rec, r, ctx):
    """variant_hard + the ad account was banned: new pixel and ad ids, 40% of creatives replaced,
    the rest re-encoded."""
    op_variant_hard(rec, r, ctx)
    f = feats(rec)
    for t in ("fb_pixel", "google_ads_id", "ad_library_page_id", "push_sdk_client", "ad_library_id"):
        if t in f:
            f[t] = [rand_like(r, v) for v in f[t]]
    _partial_visuals(rec, r)
    return "variant_hard + new ad account + 40% new creatives"


POSITIVE_OPS = {
    "dup_exact": op_dup_exact,
    "dup_near": op_dup_near,
    "domain_rotation": op_domain_rotation,
    "tracker_strip": op_tracker_strip,
    "asset_rehash": op_asset_rehash,
    "text_paraphrase": op_text_paraphrase,
    "miss_har": op_miss_har,
    "miss_text_visual": op_miss_text_visual,
    "miss_title": op_miss_title,
    "format_noise": op_format_noise,
    "variant_combo": op_variant_combo,
    "miss_text_only": op_miss_text_only,
    "miss_visual_only": op_miss_visual_only,
    "variant_hard": op_variant_hard,
    "text_only_paraphrased": op_text_only_paraphrased,
    "visual_only_partial": op_visual_only_partial,
    "variant_banned_account": op_variant_banned_account,
}


# ---------------------------------------------------------------- negatives


def corpus_stats(originals: list[dict], truth_tool: dict) -> dict:
    df = collections.defaultdict(collections.Counter)
    groups_of = collections.defaultdict(lambda: collections.defaultdict(set))
    for rec in originals:
        for t, vs in feats(rec).items():
            for v in set(vs):
                df[t][v] += 1
                groups_of[t][v].add(truth_tool.get(rec["id"], rec["id"]))
    # values seen in more than one TOOLING group: the corpus itself shows they are not kit-specific
    cross = {t: sorted(v for v, g in m.items() if len(g) >= 2) for t, m in groups_of.items()}
    return dict(df=df, cross={t: v for t, v in cross.items() if v})


def fresh_core(r: random.Random, tag: str) -> dict:
    """Unique identity for a negative: own domain, own assets, own pixel, own text."""
    dom = rand_domain(r)
    words = [r.choice(FRESH_WORDS) for _ in range(r.randint(250, 500))]
    sents = [" ".join(words[i : i + 12]).capitalize() + "." for i in range(0, len(words), 12)]
    return dict(
        title=f"{r.choice(FRESH_WORDS).capitalize()} {r.choice(FRESH_WORDS)} {r.randint(2, 99)} – {tag}",
        text=" ".join(sents),
        features={
            "page_domain": [dom],
            "page_reg_domain": [dom],
            "page_tld": [dom.rsplit(".", 1)[1]],
            "har_host": [dom],
            "har_host_all": [dom, "connect.facebook.net"],
            "asset_sha256": [rand_hex(r, 20) for _ in range(r.randint(5, 25))],
            "inline_script_hash": [rand_hex(r, 16) for _ in range(r.randint(1, 4))],
            "fb_pixel": [str(r.randint(10**14, 10**16 - 1))],
            "image_phash": [rand_hex(r, 16) for _ in range(r.randint(3, 10))],
            "screenshot_phash": [rand_hex(r, 16)],
        },
    )


def neg_generic(r, originals, stats, k):
    """Shares only generic material: libraries, utm parameter names, TLD, server header,
    language, main.js/main.css, the most frequent CSS classes and asset name tokens."""
    rec = fresh_core(r, "generic")
    f = rec["features"]
    donor = r.choice(originals)
    pick = lambda t: list(feats(donor).get(t, []))
    f["asset_sha256_library"] = pick("asset_sha256_library")
    f["url_param_name"] = ["utm_campaign", "utm_content", "utm_id", "utm_medium", "utm_source", "fbclid"]
    f["url_param_schema"] = sorted({v for o in originals for v in feats(o).get("url_param_schema", [])})[:1]
    f["page_tld"] = [r.choice(sorted({v for o in originals for v in feats(o).get("page_tld", [])}))]
    f["server_header"] = sorted({v for o in originals for v in feats(o).get("server_header", [])})[:2]
    f["language"] = ["pl"]
    f["script_name"], f["css_name"] = ["main.js", "script.js"], ["main.css", "style.css"]
    css = stats["df"]["css_class"].most_common(60)
    f["css_class"] = [c for c, _ in css]
    f["asset_name_token"] = [t for t, _ in stats["df"]["asset_name_token"].most_common(5)]
    f["referenced_host"] = ["connect.facebook.net", "fonts.googleapis.com", "cdn.jsdelivr.net"]
    return rec, "generic libraries, params, TLD, server, top CSS classes"


def neg_crossgroup(r, originals, stats, k):
    """Carries EVERY value that already occurs in two or more tooling groups of the corpus."""
    rec = fresh_core(r, "crossgroup")
    for t, vs in stats["cross"].items():
        rec["features"].setdefault(t, [])
        rec["features"][t] = sorted(set(rec["features"][t]) | set(vs))
    return rec, f"all cross-group values ({sum(len(v) for v in stats['cross'].values())})"


def neg_boilerplate(r, originals, stats, k):
    """Scam-typical boilerplate text plus a few sentences lifted from known items (<=15%)."""
    rec = fresh_core(r, "boilerplate")
    donors = [o for o in originals if len(o["text"]) > 500]
    lifted = []
    for d in r.sample(donors, min(3, len(donors))):
        s = SENT.split(d["text"])
        lifted += r.sample(s, min(2, len(s)))
    body = BOILERPLATE * 2 + lifted
    fresh = SENT.split(rec["text"])
    body += fresh[: max(len(body) * 5, 10)]
    r.shuffle(body)
    rec["text"] = " ".join(body)
    rec["features"]["person_name"] = ["anna kowal", "jan kowal"]  # generic placeholder names
    rec["features"]["price"] = ["69 PLN", "1000 PLN"]
    return rec, "boilerplate text + 6 lifted sentences + generic names/prices"


def neg_skeleton(r, originals, stats, k):
    """Built with the same page builder as a known item: identical DOM tag sequence, nothing else."""
    rec = fresh_core(r, "skeleton")
    donor = r.choice([o for o in originals if o["tags"]])
    rec["tags"] = list(donor["tags"])
    rec["features"]["css_class"] = [c for c, _ in stats["df"]["css_class"].most_common(30)]
    return rec, f"DOM skeleton of {donor['id']}"


def neg_stock_image(r, originals, stats, k):
    """Unrelated item reusing one or two stock photos of a known item (celebrity photo, re-encoded)."""
    rec = fresh_core(r, "stock")
    donor = r.choice([o for o in originals if feats(o).get("image_phash")])
    imgs = feats(donor)["image_phash"]
    rec["features"]["image_phash"] += [flip_bits(r, h, 2) for h in r.sample(imgs, min(2, len(imgs)))]
    return rec, f"2 stock images of {donor['id']}"


def neg_short_title(r, originals, stats, k):
    """Unrelated item whose title equals a short (<=3 words) title of a known item, e.g. a product name."""
    rec = fresh_core(r, "shorttitle")
    short = sorted({v for o in originals for v in feats(o).get("title", []) if len(v.split()) <= 3})
    t = short[k % len(short)]
    rec["features"]["title"] = [t]
    rec["title"] = t
    return rec, f"title '{t}'"


NEGATIVE_OPS = {
    "neg_generic": neg_generic,
    "neg_crossgroup": neg_crossgroup,
    "neg_boilerplate": neg_boilerplate,
    "neg_skeleton": neg_skeleton,
    "neg_stock_image": neg_stock_image,
    "neg_short_title": neg_short_title,
}


# ---------------------------------------------------------------- cross-campaign decoys

DECOY_TYPES = [
    "fb_pixel",
    "har_host",
    "asset_sha256",
    "inline_script_hash",
    "title",
    "image_phash",
    "favicon_sha256",
    "hidden_field_value",
    "person_name",
]


def make_decoys(r, originals, truth_camp, per_type: int):
    """Copy of item B (everything) plus ONE rare value from item A of another campaign."""
    out = []
    by_id = {o["id"]: o for o in originals}
    df = corpus_stats(originals, {})["df"]
    for t in DECOY_TYPES:
        donors = [o for o in originals if feats(o).get(t)]
        pairs = [(a, b) for a in donors for b in originals if truth_camp.get(a["id"]) != truth_camp.get(b["id"])]
        r.shuffle(pairs)
        for a, b in pairs[:per_type]:
            rec = base_record(b)
            vals = sorted(feats(a)[t], key=lambda v: (df[t][v], v))  # rarest first
            v = vals[0]
            if t == "title":
                rec["features"]["title"] = [v]
                rec["title"] = v
            else:
                rec["features"].setdefault(t, [])
                rec["features"][t] = sorted(set(rec["features"][t]) | {v})
            out.append((rec, b["id"], a["id"], t, f"copy of {b['id']} + {t} of {a['id']}"))
    return out


# ---------------------------------------------------------------- main


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--features", required=True)
    ap.add_argument("--truth", default=os.path.join(os.path.dirname(__file__), "truth.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--copies", type=int, default=1, help="copies per (operator, original)")
    ap.add_argument("--negatives", type=int, default=6, help="records per negative operator")
    ap.add_argument("--decoys", type=int, default=3, help="decoys per borrowed feature type")
    a = ap.parse_args(argv)

    with open(a.truth, encoding="utf-8") as fh:
        truth = json.load(fh)
    truth_camp, truth_tool = truth["campaign"]["by_identifiers"], truth["tooling"]["manual"]
    originals = []
    for p in sorted(glob.glob(os.path.join(a.features, "*.json"))):
        with open(p, encoding="utf-8") as fh:
            originals.append(base_record(json.load(fh)))
    stats = corpus_stats(originals, truth_tool)

    rec_dir = os.path.join(a.out, "records")
    os.makedirs(rec_dir, exist_ok=True)
    for old in glob.glob(os.path.join(rec_dir, "*.json")):
        os.remove(old)
    manifest = []

    def emit(rec, op, origin, expected, note, **extra):
        with open(os.path.join(rec_dir, safe(rec["id"]) + ".json"), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)
        manifest.append(dict(id=rec["id"], op=op, origin=origin, expected=expected, note=note, **extra))

    for op, fn in POSITIVE_OPS.items():
        for o in originals:
            for k in range(a.copies):
                r = rng_for(a.seed, op, o["id"], k)
                rec = base_record(o)
                note = fn(rec, r, stats)
                if op != "dup_exact" and rec == base_record(o):
                    continue  # operator does not apply to this item
                rec["id"] = f"{op}::{o['id']}::{k}"
                rec["parent"] = rec["id"]
                emit(rec, op, o["id"], "attach", note)
    for op, fn in NEGATIVE_OPS.items():
        for k in range(a.negatives):
            r = rng_for(a.seed, op, k)
            rec, note = fn(r, originals, stats, k)
            rec = dict(
                id=f"{op}::{k}",
                parent=f"{op}::{k}",
                title=rec["title"],
                text=rec["text"],
                tags=rec.get("tags", []),
                timestamps=[["synthetic", "2026-10-15T12:00:00Z"]],
                features=rec["features"],
            )
            emit(rec, op, None, "new", note)
    r = rng_for(a.seed, "decoy")
    for k, (rec, b, src, t, note) in enumerate(make_decoys(r, originals, truth_camp, a.decoys)):
        rec["id"] = f"decoy_{t}::{b}<{src}::{k}"
        rec["parent"] = rec["id"]
        emit(rec, f"decoy:{t}", b, "attach", note, bridge_from=src)

    with open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(
            dict(seed=a.seed, features=os.path.abspath(a.features), items=manifest), fh, ensure_ascii=False, indent=1
        )
    c = collections.Counter(m["op"] for m in manifest)
    print(f"wrote {len(manifest)} records to {rec_dir}")
    for op, n in c.items():
        print(f"  {op}: {n}")


if __name__ == "__main__":
    main()
