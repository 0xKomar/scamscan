"""Bridge from the X bot to the analysis: reported posts -> feature records -> campaigns -> result back.

The X bot (bot/xbot) stores every post it is tagged under in its database
(SQLite locally, Supabase in GitHub Actions). This module closes the loop:

  1. read posts the analysis has not seen yet (analyzed_at is empty),
  2. turn each into a feature record: post text, landing domains from its links,
     image hashes and on-image text (OCR) of its media, the posting account,
  3. run the pipeline over the reported posts together with the other material
     we already have (organizer materials, Ad Library ads), so a post can join an
     existing campaign or form a new one with other reports,
  4. write the result back to the post row: campaign id, decision, a Polish
     sentence explaining why, and the run id that produced it.

  python -m ftf.intake.xposts --sqlite bot/xbot.db [--base-features DIR ...] [--every 10m]
  python -m ftf.intake.xposts --supabase [...]        # SUPABASE_URL, SUPABASE_SECRET_KEY from env or .env

Media are fetched only from X's own media CDN (pbs.twimg.com, video.twimg.com).
Links in posts are recorded as data and never opened.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from ftf import pipeline
from ftf.extractor.common import is_public_host, reg_domain, sha256
from ftf.extractor.page import person_names, prices

HERE = pipeline.HERE
DEFAULT_ROOT = os.path.join(HERE, "data", "intake", "x")
RESULT_COLUMNS = {  # added to the bot's posts table (see bot/schema.sql)
    "campaign_id": "TEXT",
    "campaign_decision": "TEXT",
    "campaign_summary": "TEXT",
    "analysis": "TEXT",
    "analyzed_at": "TEXT",
}
MEDIA_HOSTS = ("pbs.twimg.com", "video.twimg.com")
PLATFORM_HOSTS = re.compile(
    r"(^|\.)(x\.com|twitter\.com|t\.co|facebook\.com|fb\.me|instagram\.com|youtube\.com|"
    r"youtu\.be|tiktok\.com|linkedin\.com|lnkd\.in)$"
)
MAX_IMAGE_BYTES = 8 * 1024 * 1024
UA = "Mozilla/5.0 (compatible; research-client)"


# ---------------------------------------------------------------- bot database


class SQLiteSource:
    """The bot's local SQLite database (STORAGE_BACKEND=sqlite)."""

    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(posts)")}
        if not cols:
            raise SystemExit(f"no posts table in {path}: is this the bot database?")
        for name, typ in RESULT_COLUMNS.items():
            if name not in cols:
                self.conn.execute(f"ALTER TABLE posts ADD COLUMN {name} {typ}")
        self.conn.commit()

    def pending(self, limit: int) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM posts WHERE analyzed_at IS NULL ORDER BY tagged_at LIMIT ?", (limit,))
        out = []
        for r in rows:
            d = dict(r)
            for k in ("media", "links", "raw"):
                if isinstance(d.get(k), str):
                    try:
                        d[k] = json.loads(d[k])
                    except ValueError:
                        d[k] = []
            out.append(d)
        return out

    def write(self, post_id: str, result: dict) -> None:
        self.conn.execute(
            "UPDATE posts SET campaign_id=?, campaign_decision=?, campaign_summary=?, analysis=?, analyzed_at=? "
            "WHERE post_id=?",
            (
                result["campaign_id"],
                result["decision"],
                result["summary"],
                json.dumps(result, ensure_ascii=False),
                result["analyzed_at"],
                post_id,
            ),
        )
        self.conn.commit()


class SupabaseSource:
    """The bot's Supabase database (PostgREST). Needs the result columns from bot/schema.sql."""

    def __init__(self, url: str, key: str):
        self.base = url.rstrip("/") + "/rest/v1"
        self.headers = {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": UA,
        }

    def _call(self, method: str, path: str, body: dict | None = None) -> list:
        req = urllib.request.Request(
            self.base + path,
            method=method,
            headers=self.headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            if "analyzed_at" in detail or "column" in detail:
                detail += " (run the ALTER TABLE statements from bot/schema.sql first)"
            raise SystemExit(f"Supabase {method} {path.split('?')[0]}: HTTP {exc.code}: {detail}") from exc
        return json.loads(raw) if raw else []

    def pending(self, limit: int) -> list[dict]:
        return self._call("GET", f"/posts?select=*&analyzed_at=is.null&order=tagged_at.asc&limit={limit}")

    def write(self, post_id: str, result: dict) -> None:
        self._call(
            "PATCH",
            f"/posts?post_id=eq.{post_id}",
            {
                "campaign_id": result["campaign_id"],
                "campaign_decision": result["decision"],
                "campaign_summary": result["summary"],
                "analysis": result,
                "analyzed_at": result["analyzed_at"],
            },
        )


def _env(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    for path in (os.path.join(HERE, ".env"), os.path.join(HERE, "bot", ".env"), os.path.join(HERE, "..", ".env")):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip().startswith(name + "="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


# ---------------------------------------------------------------- post -> feature record


def _host(url: str) -> str | None:
    try:
        return (urlparse(url if "://" in url else "http://" + url).hostname or "").removeprefix("www.") or None
    except ValueError:
        return None


def _fetch_media(url: str, media_dir: str) -> str | None:
    """Download one image from X's media CDN; anything else is never fetched."""
    if _host(url) not in MEDIA_HOSTS:
        return None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
            body = r.read(MAX_IMAGE_BYTES + 1)
    except (OSError, ValueError, http.client.HTTPException):  # caller records "media not fetched"
        return None
    if not body or len(body) > MAX_IMAGE_BYTES:
        return None
    path = os.path.join(media_dir, sha256(body)[:20] + (".png" if body[:4] == b"\x89PNG" else ".jpg"))
    if not os.path.exists(path):
        with open(path, "wb") as fh:
            fh.write(body)
    return path


def post_record(row: dict, media_dir: str, run_ocr: bool = True) -> dict:
    """One feature record per reported post, in the shape ftf.graph.load_items reads."""
    from ftf.discover.to_records import analyse_image
    from ftf.extractor.ocr import creative_shingles

    feats: dict[str, set[str]] = {}

    def add(t: str, v) -> None:
        if v not in (None, ""):
            feats.setdefault(t, set()).add(str(v))

    text = row.get("text") or ""
    if row.get("author_id"):
        add("social_account", f"x:{row['author_id']}")
    for link in row.get("links") or []:
        h = _host(link)
        if h and not PLATFORM_HOSTS.search(h) and not is_public_host(h):
            add("page_domain", h)
            add("page_reg_domain", reg_domain(h))
    for n in person_names(text):
        add("person_name", n)
    for p in prices(text):
        add("price", p)
    visual, ocr_lines, media_paths, errors = [], [], [], []
    for m in row.get("media") or []:
        url = m.get("url") or m.get("preview_image_url")
        if not url:
            continue
        path = _fetch_media(url, media_dir)
        if not path:
            errors.append(f"media not fetched: {m.get('media_key') or url[:60]}")
            continue
        try:
            res = analyse_image(path, run_ocr)
        except Exception as exc:  # noqa: BLE001  a broken image must not stop the post; recorded in errors
            errors.append(f"media {os.path.basename(path)}: {type(exc).__name__}")
            continue
        media_paths.append(path)
        if res.get("phash"):
            visual.append(dict(kind="image", source=os.path.basename(path), phash=res["phash"], dhash=res["dhash"]))
        ocr_lines += res.get("ocr", [])
    ocr_text = "\n".join(dict.fromkeys(ocr_lines))
    for g in creative_shingles(ocr_text):
        add("ocr_shingle", g)
    stamps = [[k, row[k]] for k in ("created_at", "tagged_at") if row.get(k)]
    who = f"@{row['author_username']}" if row.get("author_username") else f"konto {row.get('author_id')}"
    flat = " ".join(text.split())
    return dict(
        id=f"x_{row['post_id']}",
        parent=f"x_{row['post_id']}",
        sources=dict(x_post=[row.get("url")], media=[os.path.basename(p) for p in media_paths]),
        title=f"{who}: {flat[:100]}",
        headline=None,
        text=(text + ("\n" + ocr_text if ocr_text else ""))[:20000],
        timestamps=[[f"x.{k}", v] for k, v in stamps],
        features={k: sorted(v) for k, v in sorted(feats.items())},
        visual_hashes=visual,
        ocr_text=ocr_text[:5000],
        errors=errors,
        x=dict(
            post_id=row["post_id"],
            url=row.get("url"),
            author_username=row.get("author_username"),
            tagged_by_username=row.get("tagged_by_username"),
            links=row.get("links") or [],
        ),
    )


# ---------------------------------------------------------------- analysis


def _corpus_dir(root: str, intake_features: str, base: list[str]) -> str:
    """One features folder for the run: the reported posts plus links to the other material."""
    corpus = os.path.join(root, "corpus")
    shutil.rmtree(corpus, ignore_errors=True)
    os.makedirs(corpus)
    for d in [intake_features, *base]:
        for f in os.listdir(d):
            if f.endswith(".json") and not os.path.exists(os.path.join(corpus, f)):
                os.symlink(os.path.abspath(os.path.join(d, f)), os.path.join(corpus, f))
    return corpus


def result_for(item_id: str, run, level: str = "campaign") -> dict:
    graph = json.loads(Path(run.path("05_group", "graph.json")).read_text(encoding="utf-8"))
    expl = json.loads(Path(run.path("06_report", "explanations.json")).read_text(encoding="utf-8"))
    lv = graph["levels"][level]
    group = next((g for g in lv["groups"] if item_id in g["members"]), None)
    sentence = (expl["levels"][level]["items"].get(item_id) or {}).get("sentence", "")
    titles = {n["id"]: n["title"] for n in graph["nodes"]}
    if group is None:
        decision = "new"
    else:
        others = [m for m in group["members"] if m != item_id]
        decision = "attach" if any(not m.startswith("x_") for m in others) else "new_with_reports"
    return dict(
        decision=decision,
        campaign_id=group["id"] if group else None,
        level=level,
        confidence=group["confidence"] if group else None,
        members=[dict(id=m, title=titles.get(m, "")[:120]) for m in (group["members"] if group else [])][:20],
        summary=sentence,
        run_id=run.id,
        analyzed_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    )


def run_once(
    source,
    root: str,
    base: list[str],
    runs_dir: str,
    limit: int,
    run_ocr: bool,
    rdap: str | None,
    database: str | None = None,
) -> int:
    rows = source.pending(limit)
    if not rows:
        print("no new reported posts")
        return 0
    features = os.path.join(root, "features")
    media_dir = os.path.join(root, "media")
    os.makedirs(features, exist_ok=True)
    os.makedirs(media_dir, exist_ok=True)
    new_ids = []
    for row in rows:
        rec = post_record(row, media_dir, run_ocr)
        with open(os.path.join(features, rec["id"] + ".json"), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1)
        new_ids.append((row["post_id"], rec["id"]))
        print(
            f"{rec['id']}: {len(rec['features'])} feature types, {len(rec['visual_hashes'])} images"
            + (f", {len(rec['errors'])} problems" if rec["errors"] else "")
        )
    corpus = _corpus_dir(root, features, [b for b in base if os.path.isdir(b)])
    run = pipeline.new_run(
        runs_dir,
        dict(
            data=None,
            features=corpus,
            rdap=rdap,
            config=pipeline.DEFAULT_CONFIG,
            state=os.path.join(root, "state.json"),
            no_video=True,
            jobs=2,
            database=database,
        ),
    )
    pipeline.execute(run)
    if run.status != "done":
        print(f"run {run.id} failed; posts stay pending")
        return 0
    for post_id, item_id in new_ids:
        res = result_for(item_id, run)
        source.write(post_id, res)
        print(f"{item_id}: {res['decision']} {res['campaign_id'] or ''} | {res['summary'][:140]}")
    print(f"run {run.id}: {len(new_ids)} reported posts analysed")
    return len(new_ids)


def parse_every(s: str) -> int:
    m = re.fullmatch(r"(\d+)\s*([smh])", s.strip())
    if not m:
        raise argparse.ArgumentTypeError("use e.g. 30s, 10m, 1h")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ftf.intake.xposts", description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--sqlite", help="path to the bot's SQLite database")
    src.add_argument("--supabase", action="store_true", help="use SUPABASE_URL and SUPABASE_SECRET_KEY")
    ap.add_argument(
        "--base-features",
        action="append",
        default=[],
        help="other feature folders to analyse together with the posts (repeatable)",
    )
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--runs", default=pipeline.DEFAULT_RUNS)
    ap.add_argument("--rdap")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--every", type=parse_every, help="repeat forever with this period, e.g. 10m")
    ap.add_argument("--database", default=None, help="database URL for materials and campaigns (default: none)")
    a = ap.parse_args(argv)
    if a.supabase:
        url, key = _env("SUPABASE_URL"), _env("SUPABASE_SECRET_KEY")
        if not url or not key:
            sys.exit("SUPABASE_URL and SUPABASE_SECRET_KEY are needed (environment or .env)")
        source = SupabaseSource(url, key)
    else:
        source = SQLiteSource(a.sqlite)
    while True:
        run_once(source, a.root, a.base_features, a.runs, a.limit, not a.no_ocr, a.rdap, a.database)
        if not a.every:
            break
        time.sleep(a.every)


if __name__ == "__main__":
    main()
