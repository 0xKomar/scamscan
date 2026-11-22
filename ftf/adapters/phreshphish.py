"""PhreshPhish (Hugging Face phreshphish-anon/phreshphish, CC BY 4.0, arXiv 2507.10854).

Columns: sha256, url, label (benign / phish), target (impersonated brand or
None), date, lang, lang_score, html. Each row becomes a page record through the
production HTML and URL extractors. The HTML is also written to
``<html_dir>/<sha256[:16]>.html`` and listed under sources["html"], so
graph.enrich_generic can recompute the DOM skeleton and TLSH when the engine is
run with ``--data <html_dir>``. HTML is only parsed, never rendered.
"""

from __future__ import annotations

import glob
import os
from concurrent.futures import ProcessPoolExecutor

import pyarrow.parquet as pq

from ftf.adapters import html_record, write

DATASET = "hf:phreshphish-anon/phreshphish"
MAX_HTML = 2_000_000


def _one(args: tuple[dict, str, str]) -> dict | None:
    row, html_dir, shard = args
    html = row.get("html") or ""
    if not html or len(html) > MAX_HTML:
        return None
    key = row["sha256"][:16]
    rel = f"{key}.html"
    with open(os.path.join(html_dir, rel), "w", encoding="utf-8", errors="replace") as fh:
        fh.write(html)
    target = row.get("target")
    extra = dict(
        dataset=DATASET,
        row=row["sha256"],
        shard=shard,
        label=row.get("label"),
        target=None if target in (None, "None") else target,
        lang=row.get("lang"),
        url=row.get("url"),
    )
    date = row["date"].isoformat() if row.get("date") else None
    return html_record(f"pp/{key}", html, row.get("url"), extra, rel, date)


def run(
    src_dir: str, out_dir: str, html_dir: str, limit: int | None = None, jobs: int = 6, shards: list[str] | None = None
) -> tuple[int, int]:
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(html_dir, exist_ok=True)
    n, skipped = 0, 0
    paths = sorted(glob.glob(os.path.join(src_dir, "*.parquet")))
    if shards:
        paths = [p for p in paths if os.path.basename(p).split(".")[0] in shards]
    cols = ["sha256", "url", "label", "target", "date", "lang", "html"]
    with ProcessPoolExecutor(jobs) as pool:
        for path in paths:
            shard = os.path.basename(path).split(".")[0]
            for batch in pq.ParquetFile(path).iter_batches(batch_size=48, columns=cols):
                for rec in pool.map(_one, [(r, html_dir, shard) for r in batch.to_pylist()]):
                    if rec is None:
                        skipped += 1
                        continue
                    write(out_dir, rec)
                    n += 1
                    if limit and n >= limit:
                        return n, skipped
    return n, skipped
