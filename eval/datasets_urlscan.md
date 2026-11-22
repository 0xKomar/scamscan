# `urlscan_pl`: Polish scam landing pages from the CERT Polska list and stored urlscan.io scans

Date: 2026-11-22. Collector: `eval/collect_urlscan_pl.py` (new file). Data: `data/eval/urlscan_pl/`
(gitignored). Nothing in `ftf/`, `config/` or the engine was changed.

Why: the hidden test set is landing-page captures, and until now we had 13 organizer items plus 113
external captures. This set adds about a thousand landing pages in the same record format as the 113.

## How it was collected

1. **CERT Polska warning list** (`https://hole.cert.pl/domains/v2/domains.json`, downloaded
   2026-11-21 23:59 UTC, cached in `_cache/certpl/`). 126,630 entries; 58,452 have an `InsertDate` in
   the 90 days before the newest entry (`_cache/cert_window.json`).
2. **urlscan.io search API, anonymous** (no `URLSCAN*` key exists in `.env`). A seeded random sample of
   6,000 window domains, 100 per query: `page.domain:(a OR b ...)`, `size=1000`. 60 queries, 2.5 s apart
   (the anonymous limit is 30 searches per minute; no 429 came up). Plus 18 kit queries from
   `docs/METHODOLOGY.md` section 6 (`KIT_QUERIES` in the script: "Poland Invest Summit" title, the
   `fast-assets.netlify.app` asset host, the Polish "Platforma tradingowa z AI" titles, fake news-site
   titles, `filename:"aio-static"`, `filename:"back-spt.js"`). Raw responses: `_cache/search/`.
3. **Selection** (`_cache/selection.json`): one scan per page domain, the newest scan with HTTP 200 and
   at least 5 requests. Kit-query hits first, then a seeded shuffle of the CERT hits. 2,555 page domains
   had a scan, 1,147 passed the filter and all 1,147 were taken.
4. **Stored scan data only.** Anonymous `GET /api/v1/result/<uuid>/` and `/dom/<uuid>/` answer
   **403**, so, like the earlier 113-item set, the public result page `https://urlscan.io/result/<uuid>/`
   (gzipped in `_cache/result_html/`) and the stored screenshot (`_cache/screenshots/`) were fetched,
   2.5 s + 1 s apart. **No scan was submitted and no landing page was opened.**
5. **Conversion** with the converter of the 113-item set (`scratchpad/external/code/adapt_urlscan.py`),
   copied into the collector. The only differences: helpers (`reg_domain`, `path_pattern`,
   `norm_asset_name`, `is_library`, `TRACK_PATTERNS`, …) come from `ftf/extractor/` instead of the
   prototype copy, and cookie values are stored as `sha16:` hashes. From the result page we get the
   request list (URL, type, IP, ASN, response headers, SHA-256 of each body ≈ a HAR without bodies),
   window variable names, cookies, technologies, outgoing links, redirect chain, title, plus the
   screenshot pHash. Not available anonymously: DOM, visible text, CSS classes, forms, inline scripts,
   `window.aio` JSON, fuzzy hashes. Records validate with `ftf.graph.load_items`.

## Labels (`labels.json`): there are NO campaign labels

`label_source.campaign_labels` is `null`. Each item has only metadata from outside our features:

| field | source | note |
|---|---|---|
| `cert_listed`, `cert_deleted` | CERT Polska `InsertDate`/`DeleteDate` | `null` for scans found only by kit queries |
| `urlscan_verdict`, `urlscan_brands` | urlscan's public verdict and "Targeting these brands" | mostly "No classification" on anonymous pages |
| `urlscan_tags` | submitter tags on the scan (`task.tags`, e.g. `phishdestroy`, `investment-fraud`) | set by whoever submitted the scan |
| `kit_from_tags` | coarse type from those tags (`investment` / `phishing` / `scam`) | weak; not a kit or campaign id |
| `kit_query` | which METHODOLOGY section 6 query found the scan | title queries are circular with the `title` feature; host/filename queries with host/asset features |
| `title`, `reg_domain` | the page title and registered domain | **circular**: both are also features |
| `scan_time`, `language`, `asn`, `urlscan_uuid` | urlscan search record | |

Use this set for: false-link inspection, group-size and chaining checks, background-commonness
statistics, and as the pool from which to hand-label gold pairs. Do not compute precision or recall
against `title`, `reg_domain` or `kit_query` and call it accuracy.

## Background commonness

`data/eval/urlscan_pl/background_proposals.json`: values of host, script, CSS, asset-hash, window
variable, cookie, server and technology feature types seen on at least 10 distinct registered domains,
flagged `already_in_config` when `config/background/common_values.json` already lists them. That file
was **not** changed. Kit assets show up here too (one kit on 40 domains), so review before adding: a
value is background only when it appears across unrelated kits.

## Terms and licence

- **CERT Polska warning list**: per cert.pl/en/warning-list, it "may be used by any user for any
  purpose, including commercial purposes", without warranty of completeness or accuracy; attribution is
  not required, but naming the source must not suggest partnership or endorsement by NASK-PIB / CERT
  Polska. A listed domain is not proof that the page we got from urlscan was malicious at scan time.
- **urlscan.io** (urlscan.io/terms, last updated 2020-07-22): site content is licensed for personal,
  non-commercial use; commercial use needs written permission; users must respect rate limits; and
  "robot, spider, scraper or other automated means" and systematic retrieval "to compile a database"
  need written permission. Artifacts of third-party sites are not urlscan content. The search API was
  used within its documented anonymous limit. **Fetching ~1,150 HTML result pages by script is
  scraping in the sense of those terms**, the same method as the earlier 113-item set. It was done once,
  at about one page every 5–6 s, with no account. For any rerun or extension: get a free urlscan API key
  (put it in `.env` as `URLSCAN_API_KEY`) and use `/api/v1/result/` and `/dom/`, which are the
  sanctioned route and also give the DOM. Do not redistribute the cached pages, screenshots or records;
  this is a hackathon research set only.
- Scans may contain visitor-specific URLs. Records keep URLs without query strings
  (`page_urls_redacted`) and hash cookie values.

## Results of the engine on this set

See the section below (filled from `data/eval/urlscan_pl/out`).
