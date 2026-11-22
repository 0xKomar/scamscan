"""Adapters: public datasets -> feature records in the shape ftf.graph.load_items reads.

One module per dataset (purino, phreshphish, netlab). Each writes one JSON per
item into an output folder and keeps the dataset's provenance in the record:
``extra.dataset`` (source id), ``extra.label`` (the dataset's own label),
``extra.row`` (row key in the source) and any dataset-specific group label.

Downloaded content is untrusted. Adapters only parse it (HTML with
BeautifulSoup, images with Pillow); nothing is executed, rendered or fetched.
Run them through eval/adapt.py with ``python -I``.
"""

from __future__ import annotations

import json
import os
import re

from ftf import generic
from ftf.extractor import assets as assets_mod
from ftf.extractor.common import Record
from ftf.extractor.page import page_features, parse_html, person_names, prices
from ftf.extractor.urls import url_features


def safe_name(item_id: str) -> str:
    return re.sub(r"[^\w.\-]", "_", item_id.replace("/", "__")) + ".json"


def finish(rec: Record, extra: dict) -> dict:
    out = rec.to_json()
    out["extra"] = extra
    return out


def write(out_dir: str, rec: dict) -> None:
    with open(os.path.join(out_dir, safe_name(rec["id"])), "w", encoding="utf-8") as fh:
        json.dump(rec, fh, ensure_ascii=False, indent=1, default=sorted)


def html_record(
    item_id: str, html: str, url: str | None, extra: dict, html_rel: str | None = None, observed: str | None = None
) -> dict:
    """Record of one saved page: the production page and URL extractors plus the
    kit-agnostic DOM skeleton and tracking ids that graph.enrich_generic adds."""
    rec = Record(item_id, item_id)
    page_urls = [url] if url else []
    p = parse_html(html.encode("utf-8", "replace"), html_rel or item_id)
    page_features(rec, p, page_urls)
    url_features(rec, page_urls)
    sk = generic.dom_skeleton(html)
    if sk:
        rec.add("dom_skeleton_hash", sk)
    for t in generic.tracking_ids(html):
        rec.add("tracking_id", t)
    if html_rel:
        rec.source("html", html_rel)
    rec.timestamp("dataset.date", observed)
    return finish(rec, extra)


def ad_record(
    item_id: str,
    text: str | None,
    image: bytes | None,
    page_id: str | None,
    page_name: str | None,
    ad_id: str | None,
    extra: dict,
    observed: str | None = None,
) -> dict:
    """Record of an ad without its landing page: advertiser page, ad id, ad text, image hashes."""
    rec = Record(item_id, item_id)
    rec.add("ad_library_page_id", page_id)
    rec.add("ad_library_page_name", (page_name or "").strip() or None)
    rec.add("ad_library_id", ad_id)
    text = (text or "").strip()
    if text:
        rec.texts.append(text)
        for n in person_names(text):
            rec.add("person_name", n)
        for pr in prices(text):
            rec.add("price", pr)
        hosts = re.findall(r"\b((?:[a-z0-9\-]+\.)+[a-z]{2,10})\b(?:/|\s|$)", text.lower())
        for h in hosts:
            if not re.fullmatch(r"[\d.]+", h):
                rec.add("ad_display_domain", h)
    rec.info["title"] = (page_name or "").strip()
    if image:
        assets_mod.image_asset(rec, image, f"{item_id}#image")
    rec.timestamp("dataset.date", observed)
    return finish(rec, extra)
