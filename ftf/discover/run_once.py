"""One discovery round: search the Ad Library, write records, rebuild campaigns, report what is new.

  python -m ftf.discover.run_once [--keywords-file F | --keyword K ...] [--days 14] [--country PL]
         [--max-per-query 20] [--max-total 300] [--root data/discover] [--no-video] [--no-ocr]
         [--every 6h] [--base-features DIR ...]

Layout under --root (default data/discover, gitignored):
  <run>/raw/           raw search payloads (untrusted JSON, kept for audit)
  <run>/ads.jsonl      normalised ads of this run
  <run>/media/         downloaded creatives (content-hash names)
  <run>/summary.md     what this run found and how it attached
  features/            one record per ad, accumulated across runs (input of ftf.run build)
  out/                 graph.json and report.md of the latest build
  state.json           campaign registry (keeps C-### ids stable across runs)
  _cache/              per-file media analyses

Periodic use: either `--every 6h` (a sleep loop with jitter; stops on Blocked) or cron, e.g.
  17 */6 * * * cd /path/to/follow-the-fake && .venv/bin/python -m ftf.discover.run_once >> data/discover/cron.log 2>&1
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import io
import json
import os
import random
import re
import sys
import time
from pathlib import Path

from ftf.discover import meta_ads, to_records

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Meta's keyword search also matches text inside the creative (empty-body casino ads came back for
# "Sweet Bonanza"), so names and phrases used only in images still work as queries.
KEYWORDS_PL = [
    # gambling / casino apps
    "Sweet Bonanza",
    "kasyno online",
    "darmowe spiny",
    "Aviator gra",
    "Plinko",
    # investment lures with celebrity / state-brand bait
    "Brzoska",
    "InPost akcje",
    "platforma inwestycyjna",
    "Baltic Pipe",
    "bitcoin zarabiaj",
    "Nawrocki",
    "Olejnik",
    "Tusk inwestycja",
    "zarobić 1000 zł dziennie",
    # health / supplements
    "prostata",
    "bóle stawów",
    "odchudzanie",
]


def parse_every(s: str) -> int:
    m = re.fullmatch(r"(\d+)\s*([smhd])", s.strip())
    if not m:
        raise argparse.ArgumentTypeError("use e.g. 30m, 6h, 1d")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def load_json(path: str, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return default


def combined_features(root: str, dirs: list[str]) -> str:
    """A folder of symlinks to the records of several feature folders (rebuilt every run)."""
    comb = os.path.join(root, "_combined_features")
    os.makedirs(comb, exist_ok=True)
    for f in os.listdir(comb):
        os.unlink(os.path.join(comb, f))
    for d in dirs:
        for f in os.listdir(d):
            if f.endswith(".json") and not os.path.exists(os.path.join(comb, f)):
                os.symlink(os.path.abspath(os.path.join(d, f)), os.path.join(comb, f))
    return comb


def build(features: str, out: str, state: str) -> str:
    """Run `ftf.run build` in-process; returns its console output."""
    from ftf import run as ftf_run

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ftf_run.main(["build", "--features", features, "--out", out, "--state", state])
    return buf.getvalue()


def group_evidence(members: list[str], recs: dict[str, dict]) -> dict:
    """What the members of one group visibly share (from the records, for the human summary)."""
    rs = [recs[m] for m in members if m in recs]

    def count(key):
        return collections.Counter(v for r in rs for v in set((r.get("features") or {}).get(key, [])))

    pages = {(r.get("ad") or {}).get("page_id"): (r.get("ad") or {}).get("page_name") for r in rs if r.get("ad")}
    vis = collections.Counter()
    for r in rs:
        vis.update(set(r.get("_visual_ids", [])))
    texts = collections.Counter((r.get("text") or "")[:200] for r in rs if len(r.get("text") or "") > 40)

    def shared(c):
        return {k: n for k, n in c.most_common(4) if n > 1}

    return dict(
        n=len(rs),
        pages=len(pages),
        page_names=sorted({str(v) for v in pages.values()})[:6],
        same_text=max(texts.values()) if texts else 0,
        shared_visual=shared(vis),
        display_domains=shared(count("ad_display_domain")),
        landing_domains=shared(count("page_reg_domain")),
        titles=shared(count("title")),
        triage=collections.Counter(f for r in rs for f in r.get("triage", [])).most_common(3),
        sample_text=((rs[0].get("text") or "")[:160].replace("\n", " ") if rs else ""),
    )


def run_once(args) -> int:
    root = os.path.abspath(args.root)
    run = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir = os.path.join(root, run)
    features, out, state = (os.path.join(root, "features"), os.path.join(root, "out"), os.path.join(root, "state.json"))
    os.makedirs(run_dir, exist_ok=True)
    keywords = args.keyword or (
        Path(args.keywords_file).read_text(encoding="utf-8").split("\n") if args.keywords_file else KEYWORDS_PL
    )
    keywords = [k.strip() for k in keywords if k.strip() and not k.startswith("#")]
    lo, hi = meta_ads.default_window(args.days)
    queries = [meta_ads.Query(k, args.country, args.status, lo, hi) for k in keywords]
    follow_path = os.path.join(root, "follow.json")
    follow = load_json(follow_path, {"pending": {}, "done": {}})
    for pid, why in list(follow["pending"].items())[: args.follow_pages]:
        # all ads of an advertiser page already tied to a suspicious group: new material of a known campaign
        queries.append(meta_ads.Query(f"page:{pid} ({why})", args.country, "all", lo, hi, page_id=pid))
    known_before = {f[:-5] for f in os.listdir(features) if f.endswith(".json")} if os.path.isdir(features) else set()
    prev_state = load_json(state, {})

    # progress lines for the API (/api/discover/{job}): "[run_once] stage: <name> <detail>"
    print(f"[run_once] round: {run}", flush=True)
    print(f"[run_once] stage: search {len(queries)} queries", flush=True)

    # 1. search
    try:
        results = meta_ads.search(
            queries, args.max_per_query, args.max_total, args.pause, raw_dir=os.path.join(run_dir, "raw")
        )
        blocked = None
    except meta_ads.BlockedError as exc:
        print(f"[run_once] STOPPED: {exc}. Not retrying; check by hand before the next run.")
        results, blocked = [], str(exc)
    for r in results:
        if r.query.page_id:
            follow["done"][r.query.page_id] = follow["pending"].pop(r.query.page_id, "")
    ads = {}
    for r in results:
        for ad in r.ads:
            ads.setdefault(ad["ad_archive_id"], ad)
    with open(os.path.join(run_dir, "ads.jsonl"), "w", encoding="utf-8") as fh:
        for ad in ads.values():
            fh.write(json.dumps(ad, ensure_ascii=False) + "\n")
    print(f"[run_once] {len(ads)} distinct ads from {len(results)} queries")
    if not ads:
        return 2 if blocked else 1

    # 2. records
    print(f"[run_once] stage: records {len(ads)} ads", flush=True)
    status = to_records.write_records(
        list(ads.values()), features, run_dir, root, run, run_video=not args.no_video, run_ocr=not args.no_ocr
    )

    # 3. campaigns (with --base-features: against the already analysed corpus too, so new ads that
    #    belong to a known campaign show up as attached to it)
    build_dir = features
    if args.base_features:
        build_dir = combined_features(root, [features, *args.base_features])
        for d in args.base_features:
            known_before |= {f[:-5] for f in os.listdir(d) if f.endswith(".json")}
    print("[run_once] stage: grouping", flush=True)
    console = build(build_dir, out, state)
    with open(os.path.join(run_dir, "build.log"), "w", encoding="utf-8") as fh:
        fh.write(console)
    graph = load_json(os.path.join(out, "graph.json"), {})

    # 4. what attached where
    recs = {}
    for f in os.listdir(build_dir):
        if f.endswith(".json"):
            with open(os.path.join(build_dir, f), encoding="utf-8") as fh:
                recs[f[:-5]] = json.load(fh)
    level = args.level
    edges = graph.get("levels", {}).get(level, {}).get("edges", [])
    vis_of = collections.defaultdict(set)  # shared visual cluster ids, read back from edge evidence
    for e in edges:
        for h in e["hits"]:
            if h["family"] in ("shared_visuals", "reused_image") and h["contribution"] > 0:
                for v in h["values"]:
                    vis_of[e["a"]].add(v.split("=", 1)[1])
                    vis_of[e["b"]].add(v.split("=", 1)[1])
    for rid, vs in vis_of.items():
        if rid in recs:
            recs[rid]["_visual_ids"] = sorted(vs)
    groups = graph.get("levels", {}).get(level, {}).get("groups", [])
    lines = [
        f"# Discovery run {run}",
        "",
        f"Queries: {len(queries)} ({lo} .. {hi}, country {args.country}); ads: {len(ads)} "
        f"({sum(s == 'new' for s in status.values())} new, {sum(s == 'updated' for s in status.values())} seen before); "
        f"corpus: {len(recs)} records.",
        "",
    ]
    if blocked:
        lines += [f"**Stopped early: {blocked}**", ""]
    lines += ["Per query: " + ", ".join(f"{r.query.q} {len(r.ads)}/{r.total_reported}" for r in results), ""]
    attached, formed = [], []
    structured = {"attached": [], "formed": []}
    for g in sorted(groups, key=lambda g: -len(g["members"])):
        mem = g["members"]
        new_here = [m for m in mem if status.get(m) == "new"]
        old = [m for m in mem if m in known_before]
        ev = group_evidence(mem, recs)
        prev = prev_state.get(level, {}).get(g["id"])
        desc = (
            f"**{g['id']}** {len(mem)} ads, {ev['pages']} advertiser pages, confidence {g['confidence']} "
            f"({g['score']}) via {', '.join(g['families'])}"
        )
        detail = [
            f"  - pages: {'; '.join(ev['page_names'])}",
            f"  - shared: visual {ev['shared_visual'] or '-'}; display {ev['display_domains'] or '-'}; "
            f"landing {ev['landing_domains'] or '-'}; titles {list(ev['titles'])[:2] or '-'}; "
            f"identical text in {ev['same_text']} ads",
            f"  - text: {ev['sample_text']}",
            f"  - red flags (heuristic): {ev['triage'] or '-'}",
        ]
        entry = dict(
            group=g["id"],
            size=len(mem),
            new=new_here,
            known=old,
            pages=ev["pages"],
            page_names=list(ev["page_names"])[:8],
            families=g["families"],
            confidence=g["confidence"],
            landing_domains=list(ev["landing_domains"])[:8] if ev["landing_domains"] else [],
            sample_text=ev["sample_text"],
            members=mem[:60],
            # members that are not Ad Library ads (organizer materials, reports): the link the demo is about
            materials=[m for m in mem if not m.startswith("fb_")][:20],
        )
        if new_here and (old or prev):
            attached.append([f"- {desc}: +{len(new_here)} new ads joined {len(old)} known", *detail])
            structured["attached"].append(entry)
        elif new_here:
            formed.append([f"- {desc}", *detail])
            structured["formed"].append(entry)
    lines += [f"## New ads attached to existing {level}s ({len(attached)})", ""]
    lines += [ln for blk in attached for ln in blk] + [""]
    lines += [f"## New {level}s formed ({len(formed)})", ""]
    lines += [ln for blk in formed for ln in blk] + [""]

    # follow-ups for the next run: advertiser pages of suspicious groups (red flags, or several pages)
    def suspicion(g):
        ev = group_evidence(g["members"], recs)
        strong = [f for f, _ in ev["triage"] if not f.startswith("page has")]
        return (len(strong), ev["pages"]), ev

    for g in sorted(groups, key=lambda g: suspicion(g)[0], reverse=True):
        (strong, pages), ev = suspicion(g)
        if strong or pages > 1:
            for m in g["members"]:
                pid = ((recs.get(m) or {}).get("ad") or {}).get("page_id")
                if pid and pid not in follow["done"] and pid not in follow["pending"]:
                    follow["pending"][pid] = g["id"]
    with open(follow_path, "w", encoding="utf-8") as fh:
        json.dump(follow, fh, indent=1)
    lines += [f"Follow-up advertiser pages queued for the next run: {len(follow['pending'])}", ""]
    singles = graph.get("levels", {}).get(level, {}).get("singletons", [])
    lines += [f"Unlinked ads: {sum(1 for s in singles if status.get(s) == 'new')} new, {len(singles)} total.", ""]
    events = graph.get("levels", {}).get(level, {}).get("events", [])
    if events:
        lines += ["## Registry events", "", *[f"- {e}" for e in events[:40]], ""]
    text = "\n".join(lines) + "\n"
    with open(os.path.join(run_dir, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    structured.update(
        run=run,
        level=level,
        ads=len(ads),
        new_ads=sum(s == "new" for s in status.values()),
        blocked=blocked,
        unlinked_new=sum(1 for x in singles if status.get(x) == "new"),
        keywords=keywords,
        country=args.country,
        window=[str(lo), str(hi)],
        per_query=[
            {"query": r.query.q, "ads": len(r.ads), "reported": r.total_reported, "page_id": r.query.page_id}
            for r in results
        ],
    )
    with open(os.path.join(run_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(structured, fh, ensure_ascii=False, indent=1, default=list)
    print(text)
    print(f"[run_once] summary: {os.path.join(run_dir, 'summary.json')}")
    return 0 if not blocked else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ftf.discover.run_once")
    ap.add_argument("--keyword", action="append")
    ap.add_argument("--keywords-file")
    ap.add_argument("--country", default="PL")
    ap.add_argument("--status", default="all", help="all finds ads Meta already took down (most scams)")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--max-per-query", type=int, default=20)
    ap.add_argument("--max-total", type=int, default=300)
    ap.add_argument("--pause", type=float, default=5.0)
    ap.add_argument("--root", default=os.path.join(HERE, "data", "discover"))
    ap.add_argument("--level", default="campaign", choices=["page", "campaign", "operator", "tooling"])
    ap.add_argument(
        "--follow-pages",
        type=int,
        default=5,
        help="advertiser pages of suspicious groups to re-query per run (all their ads)",
    )
    ap.add_argument(
        "--base-features",
        action="append",
        default=[],
        help="already analysed feature folder(s), e.g. the organizer sample; new ads are matched "
        "against their campaigns too (repeatable)",
    )
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--every", type=parse_every, help="repeat forever with this period, e.g. 6h")
    args = ap.parse_args(argv)
    while True:
        code = run_once(args)
        if not args.every:
            return code
        if code == 2:
            print("[run_once] blocked: leaving the loop")
            return code
        wait = args.every + random.uniform(0, args.every * 0.1)
        print(f"[run_once] next run in {wait / 3600:.1f} h")
        time.sleep(wait)


if __name__ == "__main__":
    sys.exit(main())
