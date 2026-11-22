"""netlab-ufrj/bases-de-dados-sobre-anuncios-fraudulentos (GitHub; non-commercial teaching
and research use, data from the public Meta Ad Library).

Ten CSVs ``studyN_caseM.csv`` with ad_id, ad_url, ad_start_date, ad_end_date,
page_id, page_name, sponsor_name, publisher_platforms,
ads_with_same_creative_text, political_disclaimer. No ad text or image. Each
row becomes an ad-only record (advertiser page id and name, ad id, start date);
the case file name is kept as ``extra.case`` (a case-study grouping usable as a
coarse label: one case = one scam theme, often several advertiser pages).
"""

from __future__ import annotations

import csv
import glob
import os

from ftf.adapters import ad_record, write

DATASET = "github:netlab-ufrj/bases-de-dados-sobre-anuncios-fraudulentos"


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return None if v in ("", "-") else v


def run(src_dir: str, out_dir: str, per_case: int | None = None) -> int:
    os.makedirs(out_dir, exist_ok=True)
    n = 0
    for path in sorted(glob.glob(os.path.join(src_dir, "study*_case*.csv"))):
        case = os.path.basename(path)[:-4]
        with open(path, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        for k, row in enumerate(rows[:per_case] if per_case else rows):
            ad_id = _clean(row.get("ad_id"))
            extra = dict(
                dataset=DATASET,
                row=f"{case}:{k}",
                case=case,
                label="fraudulent_ad_case_study",
                sponsor_name=_clean(row.get("sponsor_name")),
                publisher_platforms=_clean(row.get("publisher_platforms")),
                ads_with_same_creative_text=_clean(row.get("ads_with_same_creative_text")),
                political_disclaimer=_clean(row.get("political_disclaimer")),
                ad_end_date=_clean(row.get("ad_end_date")),
            )
            rec = ad_record(
                f"netlab/{case}/{ad_id or k}",
                None,
                None,
                _clean(row.get("page_id")),
                _clean(row.get("page_name")),
                ad_id,
                extra,
                _clean(row.get("ad_start_date")),
            )
            write(out_dir, rec)
            n += 1
    return n
