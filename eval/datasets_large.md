# Larger evaluation corpus with labels from outside our features

Date: 2026-11-21. Collector: `eval/collect_meta_large.py` (new file; uses `ftf.discover.meta_ads` and
`ftf.discover.to_records` unchanged). Everything is under `data/eval/` (gitignored). Nothing in
`ftf/graph.py`, `config/relations.toml`, `ftf/results.py`, `ftf/explain.py` or `ftf/api.py` was changed.

Layout per source: `data/eval/<source>/features/` (feature records, one JSON per material, validated
with `ftf.graph.load_items`) and `data/eval/<source>/labels.json`
(`{"label_source": {...}, "items": {<id>: {<label type>: <group> ...}}}`).

| source | status | materials | labels | domain |
|---|---|---|---|---|
| `meta_pl` (Meta Ad Library, Poland) | collected | 3,680 | `collation` (Meta), `page` (circular), `category`, `domain` | on-topic (12% control) |
| DynaPD phishing kits | **skipped**: the Drive file `processed_kits_130323.zip` is 21 GB, over the 10 GB limit | 0 | (family) | off-topic |
| urlscan extras | **skipped**: no label for Polish scam pages that is independent of our features | 0 | | |

## 1. `meta_pl`: Meta Ad Library, Poland

### How it was collected

- Headless Chromium through `ftf.discover.meta_ads.search`, no login, country PL, `active_status=all`,
  ads started in the 180 days up to 2026-11-21. One keyword per browser session; 5.3–8 s between
  scrolls and 8–14 s between keywords. No login wall, captcha, HTTP 429 or rate-limit error came up.
  One page query failed on a navigation race (`page:157762174246043`) and was skipped.
- Phase 1: 68 keywords, up to 70 ads each (40 for control keywords). 20:15–22:31 UTC+1, 2 h 16 min,
  3,565 ads.
- Phase 2 (`follow`): every ad of the 30 advertiser pages with the most red-flagged ads, up to 60 per
  page. 22:32–23:15, 43 min, 995 more ads. This gives Meta's collation groups more than one member
  on the scam pages.
- Records: `to_records.write_records` with images and OCR, `--no-video` (video poster frames only).
  Landing pages were never opened. Only `fbcdn.net` media were downloaded.
- Keyword list: built from the organizer sample (the Brzoska/InPost fake-news lure, Olejnik, "Poland
  Invest Summit", Uromexil Forte, Metabo RX, the Słodka Bonanza app, the "wyprowadzono go w
  kajdankach" hook) and from the red-flag rate per keyword in the earlier `data/discover` crawl.
- Disk: 3.0 GB (2.8 GB images and raw payloads in `runs/`, 35 MB records).

### Label hygiene (circularity)

- `to_records` stores Meta's collation id as an `ad_library_id` value (`collation:<id>`). That value
  would hand the engine the label, so the eval records **drop it**. They also drop
  `collation_id`/`versions` from the stored `ad` block. The collation id now exists only in
  `labels.json`.
- **Collation is nested in page.** 0 of 398 multi-member collation groups span more than one
  advertiser page. Every same-collation pair therefore also shares `ad_library_page_id`, which is an
  identifier in the `campaign_id` family (weight 1.0), so the page id alone links every collation
  pair at campaign level. Scoring `collation` on `features/` is inflated by construction. For that
  reason there is **`features_nopage/`**: the same 3,680 records without `ad_library_page_id`,
  `ad_library_page_name` or the page fields of `ad`. Score the collation label on that folder.
- 1,943 of 2,525 same-collation pairs (77%) have identical ad text. "Same creative and text" is
  Meta's definition, so text and image hashes agree with the label by nature. The collation label
  measures how well the engine recovers "the same ad with variants". It does not measure campaign
  recovery.

### Labels (`data/eval/meta_pl/labels.json`)

| field | source | independence |
|---|---|---|
| `collation` (`c:<id>`, or `null`) | Meta's `collation_id` ("this ad has multiple versions") | Independent of our features in `features_nopage/`. 807 ads have `null`: Meta gave no id, so treat them as unlabelled, not as singletons. `collation_count_reported` is Meta's own version count. |
| `page` (`p:<id>`) | Advertiser page id | **Circular.** It is a feature (`ad_library_page_id`). It is a weak campaign proxy: one page can run unrelated creatives, and hijacked pages exist. |
| `category`, `query` | Our keyword and its theme | Our choice. This is not a scam label. |
| `domain` | `on-topic`, or `control` (`category` `control` or `control-hard`) | |
| `red_flags`, `lang_pl` | `to_records.triage` heuristics; a crude Polish-language check | Heuristics only, not ground truth |

Counts (3,680 materials):

| label | labelled | groups | multi-member | singletons | group-size distribution |
|---|---|---|---|---|---|
| collation | 2,873 | 1,996 | 398 | 1,598 | 2:216, 3:89, 4:38, 5:13, 6:19, 7–10:16, 11–17:6, 27:1 |
| page | 3,680 | 1,028 | 405 | 623 | 2:162, 3:73, 4:43, 5:32, 6–10:49, 11–30:20, 33–73:26 (12 pages hit the 60 cap) |

### Relevance

Measured on the final set: 55% have at least one triage flag; 31% have a flag other than "page has
<50 likes"; 89% are in Polish (crude check on ad text plus OCR); 79% have at least one image hash.
Collation groups spanning more than one advertiser page: **0%**. Meta never groups across pages, so
this label carries no cross-page campaign signal.

| category | ads | any flag | strong flag | Polish |
|---|---|---|---|---|
| investment / fake news | 1,232 | 70% | 32% | 83% |
| gambling | 652 | 93% | 64% | 75% |
| health / supplements | 799 | 46% | 30% | 94% |
| loan | 257 | 26% | 10% | 100% |
| shop | 223 | 31% | 22% | 100% |
| crypto | 56 | 38% | 5% | 98% |
| giveaway | 19 | 32% | 16% | 100% |
| control (neutral keywords) | 210 | 5% | 3% | 100% |
| control-hard (lure keywords, brand ads) | 232 | 7% | 5% | 100% |

Best keywords (strong-flag share): Aviator gra 82%, Plinko 62%, Mentzen 61%, Kuczyński akcje 60%,
bonus kasyno 55%, cukrzyca 54%, XTB 50%, nagranie usunięto 40%, PKO inwestycje 39%, zarobić 1000 zł
dziennie 36%. The fake-news hooks ("wyprowadzono go w kajdankach", "skandal w studiu", "grupa WhatsApp
akcje") bring almost only throwaway pages ("N3ws 10", "TimeN3ws") but trip no text flag, because the
lure is in the image or on the landing page. The full per-keyword table is in
`data/eval/meta_pl/relevance.md`.

**Dropped** (16 keywords, 880 ads, records moved to `features_dropped/`): mostly legitimate or
off-topic ads. Bare celebrity names bring theatre, concert and NBP ads: Brzoska, Olejnik,
Kwaśniewski, Glapiński, Hołownia, "Lewandowski inwestycja" (DramaBox). Also "pasywny dochód",
"ostatnie sztuki", "wyprzedaż -70%", "Gates of Olympus" (short-drama apps), "trading AI" and
"Quantum AI" (English tutors and courses), "bitcoin zarabiaj" (OKX), "Elon Musk krypto" (1 ad),
"bon Biedronka" (leaflet sites) and "nadciśnienie" (clinical trials).

**Kept as `control-hard`** (232 ads): "zarabiaj" (Vinted), "darmowy bon", "konkurs wygraj iPhone"
and "tylko dziś" (Netflix, Empik, Wedel). These are genuine brand ads found by lure words, so they
make good hard negatives. Control in total: 442 / 3,680 = 12%.

Weak spots: the loan and shop keywords are mostly real lenders, debt advisers and shops (low flag
rates). 4 of the 30 follow-up pages turned out to be legitimate (0–7% flags): the triage regex is
noisy.

### Terms

Automated collection from the Ad Library web UI conflicts with Meta's terms. The official API is the
sanctioned route. This was a one-off research crawl at a low rate, with no account and only search
terms sent. Do not redistribute the data.

## 2. DynaPD (not collected)

github.com/lindsey98/DynaPD: about 6k de-weaponized kits in about 2,059 families. The Google Drive
file is `processed_kits_130323.zip`, **21 GB** (from Drive's virus-scan notice). That is over the
10 GB limit, so it was not downloaded. The repo has no licence file, so any later use would be
research-only. It is also off-topic: generic credential phishing, not Polish scam ads, so it would
only test the `tooling` level.

## 3. urlscan extras (not collected)

Skipped as instructed. A label for Polish investment or supplement pages that does not come from our
own features (a page title family is one of them) was not available without more time.

## What a benchmark should do with this

- Score `collation` on `features_nopage/` (main result) and on `features/` (shows the page-id
  shortcut). Score `page` only on `features_nopage/`, and then only as a weak proxy.
- Treat `collation: null` as unlabelled.
- Use `domain`/`category` for false-link checks: links between `control*` ads and on-topic scam ads
  should be rare.
