"""Labellers: render pairs, emit batch files for Claude agents, ingest their answers.

  .venv/bin/python -I eval/gold/labelling.py rubric
  .venv/bin/python -I eval/gold/labelling.py emit --labeller A|B [--round dev] [--first 40] [--batch-size 20]
  .venv/bin/python -I eval/gold/labelling.py ingest data/gold/label_batches/<batch>.answers.json [...]
  .venv/bin/python -I eval/gold/labelling.py status

Both labellers are Claude subagents (same model family; no external model API is called):
  A  reads eval/gold/RUBRIC.md; sees the pair as "Material A / Material B"; pairs in one hash order.
  B  a fresh agent with no shared context; gets the rubric rephrased as a checklist (gold.RUBRIC_CHECKLIST,
     embedded in its batch file); sees the sides swapped ("Material 1" = A's B); pairs in another hash order;
     never sees A's answers.
Agreement between two runs of one model family overstates real reliability, so human review of contested
pairs and the 5% hash sample stay mandatory (review.py).

Each batch is data/gold/label_batches/<L>_<round>_<nnn>.md (what the agent reads) plus a .manifest.json
(question key -> pair id; the agent must not read it: pair ids contain material ids). The agent writes
<batch>.answers.json = {"q1": {"label": ..., "confidence": ..., "note": ...}, ...}.
Labellers see only raw content: titles, text, domains, advertiser names, tracker/ad ids found in the page,
image/file names and OCR text. Never engine scores, families, verdicts, strata, or the other labeller.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from pydantic import ValidationError  # noqa: E402

from gold import BATCH_DIR, RUBRIC, RUBRIC_CHECKLIST, RUBRIC_PATH, Answer, Round, load_entries, save_entries, unit_hash  # noqa: E402

TEXT_MAX, OCR_MAX, LIST_MAX = 700, 400, 8
ID_TYPES = (
    "aio_campaign_name",
    "aio_campaign_uuid",
    "aio_campaign_human_id",
    "aio_flow_uuid",
    "aio_owner_uuid",
    "aio_landing_name",
    "binom_trk_camp",
    "binom_camp_id",
    "binom_user_id",
    "binom_land_id",
    "fb_campaign_id",
    "fb_adset_id",
    "fb_ad_id",
    "fb_campaign_name",
    "fb_pixel",
    "google_ads_id",
    "google_campaign_id",
    "gtm_id",
    "ga4_id",
    "offer_name",
    "cloaker_domain",
)
HOST_TYPES = ("third_party_host", "cloaker_domain", "redirect_host")


# ---------------------------------------------------------------- rendering


def _clip(s: str | None, n: int) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n].rstrip() + " …"


def _host(u: str) -> str:
    try:
        return (urlsplit(u if "//" in u else "//" + u).hostname or "").lower()
    except ValueError:
        return ""


def _uniq(xs, n=LIST_MAX):
    out = []
    for x in xs:
        x = (x or "").strip()
        if x and x not in out:
            out.append(x)
    return out[:n]


def _basename(p: str) -> str:
    p = urlsplit(p).path if "://" in p else p
    return os.path.basename(p.rstrip("/"))


def render_material(rec: dict, source: str, tag: str) -> str:
    f = rec.get("features") or {}
    lines = [f"### Material {tag}"]
    if source == "meta_ad":
        ad = rec.get("ad") or {}
        lines.append("- Kind: ad from the Meta Ad Library")
        lines.append(f"- Advertiser page: {ad.get('page_name') or '?'} (page id {ad.get('page_id') or '?'})")
        lines.append(
            f"- Ran from: {(ad.get('start_date') or '?')[:10]} to {(ad.get('end_date') or '?')[:10]}; "
            f"platforms: {', '.join(ad.get('platforms') or []) or '?'}"
        )
        if ad.get("titles"):
            lines.append(f"- Link titles: {' | '.join(_clip(t, 120) for t in _uniq(ad['titles'], 4))}")
        if ad.get("link_descriptions"):
            lines.append(f"- Link descriptions: {' | '.join(_clip(t, 120) for t in _uniq(ad['link_descriptions'], 3))}")
        doms = _uniq(
            [_host(u) for u in ad.get("landing_urls") or []]
            + list(ad.get("display_domains") or [])
            + list(ad.get("captions") or [])
        )
        lines.append(f"- Landing / display domains: {', '.join(doms) or 'none'}")
        if ad.get("cta_text"):
            lines.append(f"- Button: {_clip(str(ad['cta_text']), 60)}")
        body = ad.get("body")
        body = " || ".join(_uniq(body, 3)) if isinstance(body, list) else body
        lines.append(f"- Ad text: {_clip(body or rec.get('text'), TEXT_MAX) or '(none)'}")
        if rec.get("ocr_text"):
            lines.append(f"- Text read from the creative (OCR): {_clip(rec['ocr_text'], OCR_MAX)}")
        files = _uniq(
            [_basename(u) for u in ad.get("image_urls") or []]
            + [_basename(v.get("url", "") if isinstance(v, dict) else str(v)) for v in ad.get("videos") or []]
        )
        lines.append(f"- Creative files: {', '.join(files) or 'none'}")
    else:
        lines.append("- Kind: saved landing page (web capture)")
        lines.append(f"- Page title: {_clip(rec.get('title'), 200) or '(none)'}")
        if rec.get("headline"):
            lines.append(f"- Main headline: {_clip(rec['headline'], 200)}")
        doms = _uniq([_host(u) for u in rec.get("page_urls_redacted") or []] + list(f.get("page_domain") or []))
        lines.append(f"- Page domain(s): {', '.join(doms) or '?'}")
        if f.get("ad_library_page_name"):
            lines.append(f"- Advertiser page name seen: {', '.join(_uniq(f['ad_library_page_name'], 3))}")
        lines.append(f"- Page text: {_clip(rec.get('text'), TEXT_MAX) or '(none)'}")
        hosts = _uniq([h for t in HOST_TYPES for h in f.get(t) or []])
        if hosts:
            lines.append(f"- Other hosts the page contacts: {', '.join(hosts)}")
        files = _uniq([_basename(m.get("file", "")) for m in rec.get("media") or [] if isinstance(m, dict)])
        if files:
            lines.append(f"- Files / screenshots: {', '.join(files)}")
    ids = [f"{t}={v}" for t in ID_TYPES for v in (f.get(t) or [])[:2]]
    if ids:
        lines.append(f"- Tracker / ad-account identifiers found: {', '.join(_clip(x, 80) for x in ids[:10])}")
    return "\n".join(lines)


_DISABLED = re.compile(r"run by an account or page we later disabled", re.I)


def has_content(rec: dict) -> bool:
    """A material a labeller can judge: some text, link title, page title or text read from the creative.

    Ads Meta took down often keep only the "disabled" notice; pairs with such a side
    can only be labelled `unclear`, so they are left out of the draw.
    """
    ad = rec.get("ad") or {}
    body = ad.get("body")
    body = " ".join(body) if isinstance(body, list) else (body or "")
    text = " ".join(x for x in (body, rec.get("text") or "") if x and not _DISABLED.search(x)).strip()
    if ad:  # an ad record's title is composed from the page name, so it says nothing about the content
        return bool(text or rec.get("ocr_text") or ad.get("titles"))
    return bool(text or rec.get("ocr_text") or (rec.get("title") or "").strip())


def render_pair(rec_a: dict, rec_b: dict, sources: tuple[str, str], tags: tuple[str, str]) -> str:
    return render_material(rec_a, sources[0], tags[0]) + "\n\n" + render_material(rec_b, sources[1], tags[1])


# ---------------------------------------------------------------- batches

HEAD_A = """# Labelling batch {batch} (labeller A)

Read the rubric first: `eval/gold/RUBRIC.md` (in the project root). Then label every pair below.
Use only this file and the rubric. Do not open any other file under data/ (in particular not the
.manifest.json next to this file), do not run the engine, and do not search the web.

Write your answers as JSON to `{answers}`:
`{{"q1": {{"label": "...", "confidence": "high|medium|low", "note": "one line"}}, ...}}`
Labels: same_campaign, same_operator_or_tooling, different, unclear.
"""

HEAD_B = """# Labelling batch {batch} (labeller B)

Label every pair below using the checklist in this file. Use only this file. Do not open any other file
under data/ or eval/ (in particular not the .manifest.json next to this file), do not run any code on the
materials, and do not search the web.

Write your answers as JSON to `{answers}`:
`{{"q1": {{"label": "...", "confidence": "high|medium|low", "note": "one line"}}, ...}}`
Labels: same_campaign, same_operator_or_tooling, different, unclear.

{checklist}
"""


PROMPT_A = (
    "You are a labeller for a research gold set (fraud-campaign linking). 1. Read the rubric: {rubric} "
    "2. Read the batch: {batch} 3. Label every pair following the rubric and write the answers as JSON "
    "(the format the batch header gives) to {answers}. Use only those two files: do not open any other "
    "project file (no .manifest.json, no other batch or answers file), do not run code on the materials, "
    "do not search the web. One-line notes. Hand back a one-line confirmation with the count."
)
PROMPT_B = (
    "You are an independent labeller for a research data set. 1. Read: {batch} (instructions, a checklist "
    "and the pairs). 2. Answer every pair using that checklist and write the answers as JSON (the format "
    "its header gives) to {answers}. Use only that one file: no .manifest.json, no other batch or answers "
    "file, nothing under eval/; do not run code; do not search the web. One-line notes. Hand back a "
    "one-line confirmation with the count."
)


def agent_prompt(batch_md: str) -> str:
    """The prompt for a fresh Claude subagent (one agent per batch, no shared context)."""
    answers = batch_md.replace(".md", ".answers.json")
    tpl = PROMPT_A if os.path.basename(batch_md).startswith("A_") else PROMPT_B
    return tpl.format(rubric=RUBRIC_PATH, batch=batch_md, answers=answers)


def emit(labeller: str, rnd: str, first: int | None, batch_size: int) -> list[str]:
    entries = load_entries()
    todo = [
        e
        for e in entries
        if e.round == rnd
        and (first is None or e.draw_rank < first)
        and (e.labeller_a if labeller == "A" else e.labeller_b) is None
    ]
    pending = set()
    for mf in glob.glob(os.path.join(BATCH_DIR, f"{labeller}_{rnd}_*.manifest.json")):
        if not os.path.exists(mf.replace(".manifest.json", ".answers.json")):
            pending |= set(json.loads(Path(mf).read_text(encoding="utf-8")).values())
    todo = [e for e in todo if e.pair_id not in pending]
    todo.sort(key=lambda e: unit_hash(e.pair_id, f"order-{labeller}:"))
    os.makedirs(BATCH_DIR, exist_ok=True)
    n0 = len(glob.glob(os.path.join(BATCH_DIR, f"{labeller}_{rnd}_*.manifest.json")))
    out = []
    for k in range(0, len(todo), batch_size):
        chunk = todo[k : k + batch_size]
        batch = f"{labeller}_{rnd}_{n0 + k // batch_size:03d}"
        base = os.path.join(BATCH_DIR, batch)
        answers = os.path.relpath(base + ".answers.json", os.path.dirname(os.path.dirname(HERE)))
        head = (
            HEAD_A.format(batch=batch, answers=answers)
            if labeller == "A"
            else HEAD_B.format(batch=batch, answers=answers, checklist=RUBRIC_CHECKLIST)
        )
        body, manifest = [head], {}
        for n, e in enumerate(chunk, 1):
            q = f"q{n}"
            manifest[q] = e.pair_id
            body.append(f"\n---\n\n## Pair {q}\n\n" + (e.rendered if labeller == "A" else e.rendered_b))
        with open(base + ".md", "w", encoding="utf-8") as fh:
            fh.write("\n".join(body) + "\n")
        with open(base + ".manifest.json", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=1)
        out.append(base + ".md")
    return out


def ingest(paths: list[str]) -> None:
    entries = load_entries()
    byid = {e.pair_id: e for e in entries}
    for path in paths:
        batch = os.path.basename(path).replace(".answers.json", "")
        labeller = batch.split("_")[0]
        manifest = json.loads(Path(os.path.join(os.path.dirname(path), batch + ".manifest.json")).read_text(encoding="utf-8"))
        answers = json.loads(Path(path).read_text(encoding="utf-8"))
        ok, bad = 0, []
        for q, pid in manifest.items():
            raw = answers.get(q)
            if raw is None:
                bad.append(f"{q}: missing")
                continue
            try:
                ans = Answer.model_validate({**raw, "note": (raw.get("note") or "")[:400], "by": f"claude:{batch}"})
            except ValidationError as exc:
                bad.append(f"{q}: {exc.errors()[0]['msg']}")
                continue
            if labeller == "A":
                byid[pid].labeller_a = ans
            else:
                byid[pid].labeller_b = ans
            ok += 1
        print(f"{batch}: ingested {ok}" + (f", rejected {bad}" if bad else ""))
    save_entries(entries)


def status() -> None:
    import collections

    entries = load_entries()
    c = collections.Counter()
    for e in entries:
        c[(e.round.value, "entries")] += 1
        c[(e.round.value, "A")] += e.labeller_a is not None
        c[(e.round.value, "B")] += e.labeller_b is not None
        c[(e.round.value, e.review_status.value)] += 1
    for r in Round:
        print(r.value, {k[1]: v for k, v in c.items() if k[0] == r.value})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rubric")
    e = sub.add_parser("emit")
    e.add_argument("--labeller", choices=("A", "B"), required=True)
    e.add_argument("--round", default="dev", choices=[r.value for r in Round])
    e.add_argument("--first", type=int, help="only entries with draw_rank < FIRST (the pilot)")
    e.add_argument("--batch-size", type=int, default=20)
    i = sub.add_parser("ingest")
    i.add_argument("paths", nargs="+")
    sub.add_parser("status")
    args = ap.parse_args()
    if args.cmd == "rubric":
        with open(RUBRIC_PATH, "w", encoding="utf-8") as fh:
            fh.write(RUBRIC)
        print(RUBRIC_PATH)
    elif args.cmd == "emit":
        for p in emit(args.labeller, args.round, args.first, args.batch_size):
            print(p)
            print("  agent prompt:", agent_prompt(p))
    elif args.cmd == "ingest":
        ingest(args.paths)
    else:
        status()


if __name__ == "__main__":
    main()
