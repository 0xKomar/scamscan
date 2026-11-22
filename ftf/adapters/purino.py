"""Purino/scam-ads-detection-dataset (Hugging Face, MIT): Meta Ad Library ads.

Columns: id (Ad Library id), page_id, page_name, text, rule_score, rule_hits,
label_suggested, image_filename, image {bytes, path}, label (0 non_scam, 1 scam).
Each row becomes an ad-only record: advertiser page id and name, ad id, ad text,
pHash + dHash of the ad image (extractor size/entropy filter), prices and names
read from the text.
"""

from __future__ import annotations

import glob
import os
from concurrent.futures import ProcessPoolExecutor

import pyarrow.parquet as pq

from ftf.adapters import ad_record, write

DATASET = "hf:Purino/scam-ads-detection-dataset"
LABELS = {0: "non_scam", 1: "scam"}


def _one(row: dict) -> dict:
    img = (row.get("image") or {}).get("bytes")
    extra = dict(
        dataset=DATASET,
        row=row["id"],
        label=LABELS.get(row["label"], str(row["label"])),
        label_suggested=row.get("label_suggested"),
        rule_score=row.get("rule_score"),
        page_id=row.get("page_id"),
        image_filename=row.get("image_filename"),
        image_bytes=len(img) if img else 0,
    )
    return ad_record(
        f"purino/{row['id']}", row.get("text"), img, row.get("page_id"), row.get("page_name"), row["id"], extra
    )


def run(src_dir: str, out_dir: str, limit: int | None = None, jobs: int = 6) -> int:
    os.makedirs(out_dir, exist_ok=True)
    n = 0
    with ProcessPoolExecutor(jobs) as pool:
        for path in sorted(glob.glob(os.path.join(src_dir, "*.parquet"))):
            for batch in pq.ParquetFile(path).iter_batches(batch_size=64):
                rows = batch.to_pylist()
                for rec in pool.map(_one, rows):
                    write(out_dir, rec)
                    n += 1
                    if limit and n >= limit:
                        return n
    return n
