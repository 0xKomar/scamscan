"""Larger Meta Ad Library crawl (Poland) for the evaluation corpus, with Meta's own labels.

  .venv/bin/python eval/collect_meta_large.py crawl  [--root data/eval/meta_pl] [--max-per-query 70]
  .venv/bin/python eval/collect_meta_large.py labels [--drop KEYWORD ...]
  .venv/bin/python eval/collect_meta_large.py follow [--follow-pages 30 --follow-cap 40]

`crawl` runs one keyword at a time (a fresh headless browser per keyword, so a block
loses at most the current keyword), appends the normalised ads to <root>/ads.jsonl,
then writes feature records with ftf.discover.to_records (images only, no video,
OCR on). Pauses: 5.3 s + jitter between scrolls (5.3-8 s), 8-14 s between keywords.
It stops for good on a login wall, captcha, HTTP 429 or a rate-limit GraphQL error.
Landing pages are never opened; only fbcdn media are downloaded.

Label hygiene: to_records puts Meta's collation id into the `ad_library_id` feature
("collation:<id>"), which would hand the engine the label. The eval records drop it,
and drop `collation_id`/`versions` from the stored `ad` block too. The label lives only
in <root>/labels.json.

`labels` writes <root>/labels.json:
  {"label_source": {...}, "items": {"fb_<id>": {"collation": "c:<id>" | null,
    "collation_count_reported": n, "page": "p:<id>", "query": "...", "category": "..."}}}

Terms: automated collection from the Ad Library web UI conflicts with Meta's terms;
this is a one-off research crawl at low rate, no login, only search terms sent.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import random
import re
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ftf.discover import meta_ads, to_records  # noqa: E402

# Built from the organizer sample (Brzoska/InPost fake-news lure, Olejnik, "Poland Invest Summit",
# Uromexil Forte, Metabo RX, Słodka Bonanza app, "wyprowadzono go w kajdankach" fake-news hook) and
# from the red-flag rate per keyword of the earlier small crawl (data/discover).
KEYWORDS = {
    "investment": [
        "Brzoska",
        "InPost akcje",
        "platforma inwestycyjna",
        "Baltic Pipe",
        "Orlen inwestycja",
        "Olejnik",
        "Kwaśniewski",
        "Lewandowski inwestycja",
        "Kuczyński akcje",
        "Glapiński",
        "Morawiecki inwestycja",
        "Hołownia",
        "Mentzen",
        "XTB",
        "PKO inwestycje",
        "zarobić 1000 zł dziennie",
        "zarabiaj",
        "pasywny dochód",
        "dochód pasywny",
        "inwestuj 1000 zł",
        "Poland Invest Summit",
        "wyprowadzono go w kajdankach",
        "nagranie usunięto",
        "skandal w studiu",
        "grupa WhatsApp akcje",
    ],
    "crypto": ["bitcoin zarabiaj", "kryptowaluty inwestycja", "Quantum AI", "trading AI", "Elon Musk krypto"],
    "health": [
        "prostata",
        "bóle stawów",
        "odchudzanie",
        "cukrzyca",
        "nadciśnienie",
        "grzybica stóp",
        "potencja",
        "lekarz ujawnia",
        "Uromexil",
        "Metabo RX",
        "cudowny lek",
        "profesor odkrył",
    ],
    "gambling": [
        "kasyno online",
        "Sweet Bonanza",
        "Słodka Bonanza",
        "darmowe spiny",
        "Plinko",
        "Aviator gra",
        "Gates of Olympus",
        "bonus kasyno",
    ],
    "shop": ["tylko dziś", "ostatnie sztuki", "likwidacja magazynu", "wyprzedaż -70%", "zamknięcie sklepu wyprzedaż"],
    "loan": ["pożyczka bez BIK", "chwilówka", "pożyczka dla zadłużonych", "kredyt bez zaświadczeń"],
    "giveaway": ["bon Biedronka", "konkurs wygraj iPhone", "darmowy bon", "karta podarunkowa Lidl"],
    "control": ["kawiarnia", "księgarnia", "kurs językowy", "biuro podróży", "przedszkole", "fotograf ślubny"],
}
CONTROL_CAP = 40  # control keywords: ~10-15% of the corpus
CATEGORY = {k: c for c, ks in KEYWORDS.items() for k in ks}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def strip_label(path: str) -> None:
    with open(path, encoding="utf-8") as fh:
        rec = json.load(fh)
    ids = [v for v in rec["features"].get("ad_library_id", []) if not v.startswith("collation:")]
    if ids:
        rec["features"]["ad_library_id"] = ids
    else:
        rec["features"].pop("ad_library_id", None)
    for k in ("collation_id", "versions"):
        rec.get("ad", {}).pop(k, None)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def crawl(a) -> int:
    lo, hi = meta_ads.default_window(a.days)
    todo = [
        (kw, meta_ads.Query(kw, "PL", "all", lo, hi), cat, CONTROL_CAP if cat == "control" else a.max_per_query)
        for kw, cat in CATEGORY.items()
    ]
    if a.only:
        todo = [t for t in todo if t[0] in a.only]
    return run_queries(a, todo)


def follow(a) -> int:
    """Phase 2: all ads (any status, same window) of the advertiser pages with the most red-flagged ads.

    Adds the other versions of the same creatives, so Meta's collation groups get more than one member.
    Pages are picked from the kept (not dropped) keywords by count of ads with a non-'likes' red flag.
    """
    root = os.path.abspath(a.root)
    lab = json.loads(Path(os.path.join(root, "labels.json")).read_text(encoding="utf-8"))["items"]
    score = collections.Counter()
    cat_of = {}
    for v in lab.values():
        if v["domain"] == "on-topic" and [f for f in v["red_flags"] if not f.startswith("page has")]:
            score[v["page"]] += 1
            cat_of.setdefault(v["page"], v["category"])
    lo, hi = meta_ads.default_window(a.days)
    todo = []
    for page, _n in score.most_common(a.follow_pages):
        pid = page[2:]
        todo.append(
            (f"page:{pid}", meta_ads.Query(f"page:{pid}", "PL", "all", lo, hi, page_id=pid), cat_of[page], a.follow_cap)
        )
    return run_queries(a, todo)


def run_queries(a, todo) -> int:
    root = os.path.abspath(a.root)
    feats = os.path.join(root, "features")
    run = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    run_dir = os.path.join(root, "runs", run)
    os.makedirs(feats, exist_ok=True)
    ads_path = os.path.join(root, "ads.jsonl")
    done_path = os.path.join(root, "done_queries.json")
    done = json.loads(Path(done_path).read_text()) if os.path.exists(done_path) else {}
    seen = set()
    if os.path.exists(ads_path):
        with open(ads_path, encoding="utf-8") as fh:
            for line in fh:
                seen.add(json.loads(line)["ad_archive_id"])
    todo = [t for t in todo if t[0] not in done]
    log(f"{len(todo)} queries to go, {len(seen)} ads already")
    for n, (key, q, cat, cap) in enumerate(todo):
        try:
            res = meta_ads.search(
                [q], cap, cap, a.pause, raw_dir=os.path.join(run_dir, "raw", f"k{len(done):03d}"), log=log
            )
        except meta_ads.BlockedError as exc:
            log(f"STOPPED (blocked): {exc}")
            return 2
        except Exception as exc:  # timeouts etc.: note and move on
            log(f"error on {key!r}: {type(exc).__name__}: {exc}")
            done[key] = dict(error=str(exc)[:200])
            Path(done_path).write_text(json.dumps(done, ensure_ascii=False, indent=1))
            continue
        r = res[0]
        new = []
        for ad in r.ads:
            ad["category"] = cat
            if ad["ad_archive_id"] not in seen:
                seen.add(ad["ad_archive_id"])
                new.append(ad)
        with open(ads_path, "a", encoding="utf-8") as fh:
            for ad in new:
                fh.write(json.dumps(ad, ensure_ascii=False) + "\n")
        if new:
            to_records.write_records(
                new, feats, run_dir, root, run, run_video=False, run_ocr=True, jobs=4, log=lambda *_: None
            )
            for ad in new:
                strip_label(os.path.join(feats, f"fb_{ad['ad_archive_id']}.json"))
        done[key] = dict(kept=len(r.ads), new=len(new), reported=r.total_reported, pages=r.pages, warnings=r.warnings)
        Path(done_path).write_text(json.dumps(done, ensure_ascii=False, indent=1))
        log(f"[{n + 1}/{len(todo)}] {key!r}: {len(r.ads)} ads, {len(new)} new, total {len(seen)}")
        time.sleep(8 + random.uniform(0, 6))
    return 0


PL_WORDS = {
    "i",
    "w",
    "na",
    "się",
    "z",
    "do",
    "nie",
    "jest",
    "to",
    "dla",
    "jak",
    "że",
    "od",
    "po",
    "za",
    "już",
    "tylko",
    "oraz",
    "są",
    "być",
    "może",
    "przez",
    "twoje",
    "twój",
    "ty",
    "pan",
    "pani",
    "ich",
    "który",
    "która",
    "które",
    "czy",
    "też",
    "bardzo",
    "teraz",
    "dziś",
    "zł",
}
EN_WORDS = {
    "the",
    "and",
    "to",
    "of",
    "for",
    "you",
    "your",
    "is",
    "are",
    "with",
    "this",
    "that",
    "on",
    "in",
    "our",
    "we",
    "now",
    "get",
    "free",
}


def lang_pl(text: str) -> bool:
    """Crude Polish check: Polish diacritics or more Polish than English function words."""
    words = re.findall(r"\w+", text.lower())
    pl = sum(w in PL_WORDS for w in words) + 3 * len(re.findall(r"[ąćęłńśźż]", text.lower()))
    en = sum(w in EN_WORDS for w in words)
    return pl >= 3 and pl > en


def write_nopage(root: str) -> None:
    """features_nopage/: the same records without the advertiser page id and name (and the page fields
    of the stored ad block), for scoring the collation label without the page-id shortcut."""
    src, dst = os.path.join(root, "features"), os.path.join(root, "features_nopage")
    os.makedirs(dst, exist_ok=True)
    for f in os.listdir(dst):
        os.remove(os.path.join(dst, f))
    for f in os.listdir(src):
        rec = json.loads(Path(os.path.join(src, f)).read_text(encoding="utf-8"))
        for k in ("ad_library_page_id", "ad_library_page_name"):
            rec["features"].pop(k, None)
        for k in ("page_id", "page_name", "page_profile_uri"):
            rec.get("ad", {}).pop(k, None)
        with open(os.path.join(dst, f), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1)


def labels(a) -> None:
    root = os.path.abspath(a.root)
    feats = os.path.join(root, "features")
    dropped_dir = os.path.join(root, "features_dropped")
    drop = set(a.drop or [])
    hard = set(a.as_control or [])  # lure keywords that returned mostly brand ads: kept as hard negatives
    if os.path.isdir(dropped_dir):  # re-runs start from the full set
        for f in os.listdir(dropped_dir):
            os.replace(os.path.join(dropped_dir, f), os.path.join(feats, f))
    items, info = {}, {}
    with open(os.path.join(root, "ads.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            ad = json.loads(line)
            rid = f"fb_{ad['ad_archive_id']}"
            path = os.path.join(feats, rid + ".json")
            if ad.get("query") in drop:
                if os.path.exists(path):
                    os.makedirs(dropped_dir, exist_ok=True)
                    os.replace(path, os.path.join(dropped_dir, rid + ".json"))
                continue
            if not os.path.exists(path):
                continue
            rec = json.loads(Path(path).read_text(encoding="utf-8"))
            flags = rec.get("triage") or []
            strong = [f for f in flags if not f.startswith("page has")]
            text = " ".join(ad["body"] + ad["titles"] + ad["link_descriptions"]) + " " + (rec.get("ocr_text") or "")
            cat = "control-hard" if ad.get("query") in hard else ad.get("category")
            items[rid] = dict(
                collation=f"c:{ad['collation_id']}" if ad.get("collation_id") else None,
                collation_count_reported=ad.get("versions"),
                page=f"p:{ad['page_id']}" if ad.get("page_id") else None,
                query=ad.get("query"),
                category=cat,
                domain="control" if cat.startswith("control") else "on-topic",
                red_flags=flags,
                lang_pl=lang_pl(text),
            )
            info[rid] = dict(
                flag=bool(flags), strong=bool(strong), pl=items[rid]["lang_pl"], media=bool(rec.get("visual_hashes"))
            )
    out = dict(
        dataset="meta_ad_library_pl",
        domain="on-topic (Polish Meta ads from scam-lure keywords; category 'control' = neutral keywords)",
        label_source=dict(
            collation=(
                "Meta Ad Library collation_id: Meta's own grouping of ads that share creative and text "
                "('this ad has multiple versions'). Assigned by Meta, not by us. Independent of our "
                "features after the eval records dropped the 'collation:<id>' ad_library_id value. "
                "Caveat: it means 'same ad, variants' (page level), not 'same campaign'; and it is "
                "partly correlated with visual hashes, OCR and text by definition (same creative). "
                "null = Meta gave no collation id (treat as unlabelled, not as singleton)."
            ),
            page=(
                "Advertiser page id from the Ad Library. Weak campaign proxy and CIRCULAR: the records "
                "carry it as the ad_library_page_id feature (campaign_id family, identifier). Drop that "
                "feature (and ad_library_page_name) before scoring against this label. Collation is nested in page "
                "(no collation group spans two pages), so the page id also links every same-collation pair: "
                "score collation on features_nopage/ (page id, page name removed) as well."
            ),
            query="Search keyword that returned the ad (our choice, not a label of campaign identity).",
            category="Coarse theme of the keyword (investment, crypto, gambling, health, shop, loan, giveaway, "
            "control; control-hard = lure keywords that returned mostly "
            "legitimate brand ads, kept as hard negatives). Not a scam label: Meta's keyword search returns benign ads too.",
            red_flags="ftf.discover.to_records.triage heuristics (regex on ad text, page likes). Not ground truth.",
            lang_pl="crude Polish-language check on ad text + OCR (diacritics / function words).",
        ),
        dropped_keywords=sorted(drop),
        hard_negative_keywords=sorted(hard),
        items=items,
    )
    with open(os.path.join(root, "labels.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    write_nopage(root)
    for key in ("collation", "page"):
        groups = collections.Counter(v[key] for v in items.values() if v[key])
        sizes = collections.Counter(groups.values())
        print(
            f"{key}: items {len(items)}, labelled {sum(groups.values())}, groups {len(groups)}, "
            f"multi {sum(1 for s in groups.values() if s > 1)}, singletons {sizes.get(1, 0)}, "
            f"sizes {sorted(sizes.items())}"
        )
    # relevance per keyword
    by_kw = collections.defaultdict(list)
    for rid, v in items.items():
        by_kw[(v["category"], v["query"])].append(rid)
    pages_of = collections.defaultdict(set)
    for v in items.values():
        if v["collation"]:
            pages_of[v["collation"]].add(v["page"])
    print("\n| category | keyword | ads | any flag | strong flag | Polish | with image |")
    print("|---|---|---|---|---|---|---|")

    def pct(xs):
        return f"{100 * sum(xs) / max(1, len(xs)):.0f}%"

    for (cat, kw), rids in sorted(by_kw.items()):
        print(
            f"| {cat} | {kw} | {len(rids)} | {pct([info[r]['flag'] for r in rids])} | "
            f"{pct([info[r]['strong'] for r in rids])} | {pct([info[r]['pl'] for r in rids])} | "
            f"{pct([info[r]['media'] for r in rids])} |"
        )
    for cat in sorted({v["category"] for v in items.values()}):
        rids = [r for r, v in items.items() if v["category"] == cat]
        print(
            f"| {cat} | (all) | {len(rids)} | {pct([info[r]['flag'] for r in rids])} | "
            f"{pct([info[r]['strong'] for r in rids])} | {pct([info[r]['pl'] for r in rids])} | "
            f"{pct([info[r]['media'] for r in rids])} |"
        )
    allr = list(items)
    print(
        f"| all | | {len(allr)} | {pct([info[r]['flag'] for r in allr])} | {pct([info[r]['strong'] for r in allr])} "
        f"| {pct([info[r]['pl'] for r in allr])} | {pct([info[r]['media'] for r in allr])} |"
    )
    multi = [
        c for c, n in collections.Counter(v["collation"] for v in items.values() if v["collation"]).items() if n > 1
    ]
    cross = [c for c in multi if len(pages_of[c]) > 1]
    print(
        f"\ncollation groups with >1 member: {len(multi)}; spanning >1 advertiser page: {len(cross)} "
        f"({100 * len(cross) / max(1, len(multi)):.0f}%)"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["crawl", "follow", "labels"])
    ap.add_argument("--root", default=os.path.join(ROOT, "data", "eval", "meta_pl"))
    ap.add_argument("--max-per-query", type=int, default=70)
    ap.add_argument("--pause", type=float, default=5.3)
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--as-control", nargs="*", help="labels: keywords relabelled as control-hard")
    ap.add_argument("--follow-pages", type=int, default=30)
    ap.add_argument("--follow-cap", type=int, default=40)
    ap.add_argument("--drop", nargs="*", help="labels: keywords whose records move to features_dropped/")
    a = ap.parse_args()
    if a.cmd in ("crawl", "follow"):
        sys.exit(crawl(a) if a.cmd == "crawl" else follow(a))
    labels(a)


if __name__ == "__main__":
    main()
