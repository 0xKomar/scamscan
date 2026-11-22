"""Coverage table: feature type x item.

Cell = number of distinct values; 0 = the input the feature needs is present but
nothing was found; '-' = that input is absent for the item.
"""

from __future__ import annotations

import os

INPUTS = ("html", "har_live", "aio", "assets", "img", "video", "ytdlp")


def has_input(r: dict, need: str) -> bool:
    s = r.get("sources", {})
    media = r.get("media", [])
    checks = {
        "html": lambda: bool(r.get("pages")),
        "har": lambda: bool(s.get("har")),
        "har_live": lambda: bool(s.get("har")) and not any("local file" in n for n in r.get("notes", [])),
        "url": lambda: bool(r.get("page_urls_redacted")),
        "aio": lambda: bool(r.get("aio_present")),
        "assets": lambda: r.get("n_asset_files", 0) > 0,
        "media": lambda: bool(media),
        "img": lambda: any(m["kind"] == "image" for m in media),
        "video": lambda: any(m["kind"] in ("video", "page_video") and not m.get("skipped") for m in media),
        "ytdlp": lambda: bool(s.get("info")),
        "html_or_har": lambda: bool(r.get("pages")) or bool(s.get("har")),
        "media_or_assets": lambda: bool(media) or r.get("n_asset_files", 0) > 0,
    }
    return checks[need]()


GROUPS = [
    (
        "URL / domain",
        [
            ("page_domain", "url"),
            ("page_tld", "url"),
            ("url_param_name", "url"),
            ("url_param_schema", "url"),
            ("landing_path_pattern", "url"),
        ],
    ),
    (
        "HAR network",
        [
            ("har_host", "har"),
            ("third_party_host", "har"),
            ("server_ip", "har"),
            ("server_ip_shared_infra", "har"),
            ("server_header", "har"),
            ("bunny_zone", "har"),
        ],
    ),
    (
        "aio tracker object",
        [
            ("aio_landing_uuid", "aio"),
            ("aio_campaign_uuid", "aio"),
            ("aio_owner_uuid", "aio"),
            ("aio_template_uuid", "aio"),
            ("aio_flow_uuid", "aio"),
            ("aio_form_uuid", "aio"),
            ("aio_source_name", "aio"),
            ("offer_name", "aio"),
            ("cdn_tenant", "html_or_har"),
            ("cdn_landing_path", "html_or_har"),
        ],
    ),
    (
        "Binom-like tracker",
        [("tracker_marker", "html"), ("binom_trk_camp", "html"), ("binom_land_id", "html"), ("binom_user_id", "html")],
    ),
    (
        "Ad ids",
        [
            ("fb_pixel", "html_or_har"),
            ("google_ads_id", "html_or_har"),
            ("google_campaign_id", "html"),
            ("fb_campaign_id", "url"),
            ("fb_adset_id", "url"),
            ("fb_ad_id", "url"),
            ("push_sdk_client", "html_or_har"),
            ("cloaker_domain", "html"),
            ("ad_library_page_id", "ytdlp"),
        ],
    ),
    (
        "Forms",
        [
            ("form_signature", "html"),
            ("form_action_path", "html"),
            ("hidden_field_name", "html"),
            ("hidden_field_value", "html"),
        ],
    ),
    (
        "Assets",
        [
            ("asset_sha256", "assets"),
            ("asset_sha256_library", "assets"),
            ("favicon_sha256", "assets"),
            ("favicon_phash", "assets"),
            ("image_phash", "assets"),
            ("script_name", "html"),
            ("css_name", "html"),
            ("url_path_pattern", "html_or_har"),
            ("inline_script_hash", "html"),
        ],
    ),
    ("Structure", [("css_class", "html")]),
    (
        "Text",
        [
            ("title", "html"),
            ("headline", "html"),
            ("meta_description", "html"),
            ("price", "html"),
            ("person_name", "html"),
            ("asset_name_token", "html"),
            ("language", "html"),
        ],
    ),
    (
        "Media",
        [
            ("screenshot_phash", "img"),
            ("video_frame_phash", "video"),
            ("media_sha256", "media"),
            ("ocr_shingle", "media_or_assets"),
        ],
    ),
    (
        "Ad (OCR / yt-dlp)",
        [
            ("ad_library_id", "media"),
            ("ad_library_page_name", "media"),
            ("ad_display_domain", "media"),
            ("cta_text", "media"),
        ],
    ),
    ("Provenance", [("c2pa_generator", "media_or_assets"), ("editing_software", "media_or_assets")]),
]

EXTRA = [
    (
        "Fuzzy",
        "html_ssdeep",
        lambda r: "y" if r.get("fuzzy", {}).get("html_ssdeep") else ("0" if has_input(r, "html") else "-"),
    ),
    (
        "Fuzzy",
        "css_ssdeep",
        lambda r: "y" if r.get("fuzzy", {}).get("css_ssdeep") else ("0" if has_input(r, "assets") else "-"),
    ),
    (
        "Fuzzy",
        "js_ssdeep",
        lambda r: "y" if r.get("fuzzy", {}).get("js_ssdeep") else ("0" if has_input(r, "assets") else "-"),
    ),
    ("Structure", "dom_tag_seq (len)", lambda r: str(len(r.get("tags", []))) if r.get("tags") else "-"),
    ("Text", "text incl. OCR (chars)", lambda r: str(r.get("text_len", 0))),
    (
        "Text",
        "OCR lines (screenshots)",
        lambda r: str(sum(m.get("ocr_lines", 0) for m in r.get("media", []))) if has_input(r, "img") else "-",
    ),
    (
        "Text",
        "on-screen text (video chars)",
        lambda r: str(sum(m.get("transcript_chars", 0) for m in r.get("media", []))) if has_input(r, "video") else "-",
    ),
    ("Meta", "timestamps", lambda r: str(len(r.get("timestamps", [])))),
    ("Meta", "errors", lambda r: str(len(r.get("errors", [])))),
]


def _short(item_id: str) -> str:
    return item_id.replace("/strona_", "/s").replace("/capture", "/c").replace("/save", "/s")


def table(records: list[dict]) -> list[list[str]]:
    rows = []
    for group, feats in GROUPS:
        for ftype, need in feats:
            cells = []
            for r in records:
                n = len(r.get("features", {}).get(ftype, []))
                cells.append(str(n) if n else ("0" if has_input(r, need) else "-"))
            rows.append([group, ftype, need] + cells)
    for group, name, fn in EXTRA:
        rows.append([group, name, "*"] + [fn(r) for r in records])
    listed = {t for _, feats in GROUPS for t, _ in feats}
    others = sorted({t for r in records for t in r.get("features", {})} - listed)
    for ftype in others:
        rows.append(["Other", ftype, "*"] + [str(len(r["features"].get(ftype, []))) for r in records])
    return rows


def write(records: list[dict], routing: list[dict], out: str) -> None:
    records = sorted(records, key=lambda r: r["id"])
    ids = [_short(r["id"]) for r in records]
    lines = [
        "# Coverage: feature type x item",
        "",
        "number = distinct values; 0 = input present but nothing found; - = required input absent",
        "",
        "Inputs per item: "
        + "; ".join(f"{r['id']}: " + ",".join(k for k in INPUTS if has_input(r, k)) for r in records),
        "",
        "|group|feature|needs|" + "|".join(ids) + "|",
        "|---|---|---|" + "---|" * len(ids),
    ]
    lines += ["|" + "|".join(row) + "|" for row in table(records)]
    lines += ["", "## HAR routing", ""]
    lines += [
        f"- {r['har']}: filed under {r['filed_under']}, page host {r['page_host'] or '?'}"
        + (f", **routed to {r['assigned_to']}**" if r["assigned_to"] != r["filed_under"] else "")
        for r in routing
    ]
    errors = [f"- {r['id']}: {e}" for r in records for e in r.get("errors", [])]
    lines += ["", "## Errors", ""] + (errors or ["- none"])
    lines += ["", "## Capture timestamps", ""] + [f"- {r['id']}: {r.get('timestamps')}" for r in records]
    with open(os.path.join(out, "coverage.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
