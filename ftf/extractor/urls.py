"""Features of the landing-page URLs (from the save comment, HAR, capture manifest, tracker object, MHTML).

Relies on URL structure only. Query values are never stored except numeric
ad-platform ids and the parameters listed below; click ids and tokens are dropped.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlparse

from ftf.extractor.common import Record, path_pattern, reg_domain

# Meta ads URL macros ({{campaign.id}}, {{adset.id}}, {{ad.id}}) as commonly mapped to UTM or plain parameters.
FB_ID_PARAMS = {
    "fb_campaign_id": ("campaign_id", "utm_campaign", "utm_id", "fb_campaign_id"),
    "fb_adset_id": ("adset_id", "utm_term", "fb_adset_id", "ad_set_id"),
    "fb_ad_id": ("ad_id", "utm_content", "fb_ad_id"),
}
FB_ID = re.compile(r"\d{15,20}")


def url_features(rec: Record, page_urls: list[str]) -> None:
    """Domain, registered domain, TLD, parameter names and schema, path pattern, pixel / click-tracker ids."""
    domains, schemas = set(), set()
    for u in page_urls:
        pu = urlparse(u or "")
        if pu.scheme not in ("http", "https") or not pu.netloc:
            continue
        domains.add(pu.netloc.lower().split(":")[0])
        names = [k for k, _ in parse_qsl(pu.query, keep_blank_values=True)]
        if names:
            schemas.add("&".join(sorted(set(names))))
            for n in names:
                rec.add("url_param_name", n)
        if pu.path and pu.path != "/":
            rec.add("landing_path_pattern", path_pattern(re.sub(r"/[A-Za-z0-9]{6,}(?=/|$)", "/{tok}", pu.path)))
        query_ids(rec, dict(parse_qsl(pu.query)))
    for d in domains:
        rec.add("page_domain", d)
        rec.add("page_reg_domain", reg_domain(d))
        rec.add("page_tld", d.rsplit(".", 1)[-1])
    for s in schemas:
        rec.add("url_param_schema", s)
    rec.info["page_urls_redacted"] = sorted(
        {
            urlparse(u)._replace(query="", fragment="").geturl()
            for u in page_urls
            if u and urlparse(u).scheme in ("http", "https")
        }
    )


def query_ids(rec: Record, q: dict) -> None:
    """Pixel ids, Binom click-tracker ids, ad-account tag and numeric Meta campaign/ad-set/ad ids."""
    for k in ("pxl", "fbpx", "pixel"):
        if q.get(k, "").isdigit():
            rec.add("fb_pixel", q[k])
    for k in ("land_id", "_camp_id", "user_id", "trafficsource", "_trk"):
        if q.get(k):
            rec.add(f"binom_{k.strip('_')}", q[k])
    if q.get("_camp_id") and q.get("_trk"):
        rec.add("binom_trk_camp", f"{q['_trk']}/{q['_camp_id']}")
    if q.get("acc"):
        rec.add("ad_account_tag", re.sub(r"\d+", "#", q["acc"].split("_")[0]))
    for ftype, keys in FB_ID_PARAMS.items():
        for k in keys:
            if FB_ID.fullmatch(q.get(k, "")):
                rec.add(ftype, q[k])
