# Public datasets: what they do to the campaign engine

Date: 2026-11-21. Records are written by `ftf/adapters/` (one module per dataset) via
`eval/adapt.py`. Evaluation is done with `eval/datasets_eval.py`. It runs the engine's own
functions (`pair_hits`, `edge_at`, chaining guard, `components`), but only on pairs that can reach
a link. On the 113-item external set it produced the same groups as `ftf.run build` at all four
levels (`--check`), and `external_check.py` gave the same numbers. Feature dirs and result JSONs
are in the session scratchpad (`.../scratchpad/ds/`). Nothing in `ftf/graph.py`, `ftf/run.py`,
`ftf/generic.py`, the extractor or `config/relations.toml` was changed.

Measured = computed by a script. Judgement = my reading of examples, not labelled.

## Downloads (`data/`, gitignored), total 3.2 GB

| dir | source | licence / terms | pulled | disk |
|---|---|---|---|---|
| `purino_scam_ads/` | HF `Purino/scam-ads-detection-dataset` | MIT | all 5 parquet shards, 3,705 rows | 696 MB |
| `phreshphish/` | HF `phreshphish-anon/phreshphish` (arXiv 2507.10854) | CC BY 4.0, "only for anti-phishing research" | `train-000`, `test-000`, `test-001` (7,236 rows of ~666k); HTML also unpacked to `html/` for the TLSH and DOM-skeleton features | 437 MB parquet + 1.7 GB HTML |
| `netlab_ufrj/` | GitHub `netlab-ufrj/bases-de-dados-sobre-anuncios-fraudulentos` | no SPDX licence; README allows free non-commercial teaching and research use | all 10 CSVs, 10,582 rows | 1.8 MB |
| Phishpedia | Google Drive `phish_sample_30k.zip` | repo CC0 | **skipped**: the file is 18 GB, over the 5 GB limit | 0 |
| DynaPD, `0xDanielLopez/phishing_kits` | | | **skipped** as instructed: they contain working credential-harvesting kits | 0 |

(`data/discover/` was already there and is not from this work.) Package added to `.venv`:
`pyarrow` 26.0.1 (Apache-2.0), used to read parquet. No ML models and no remote APIs were used.

## 1. Purino scam-ads (ads without landing pages)

**Fields.** `id` (Ad Library id), `page_id`, `page_name`, `text`, `rule_score`, `rule_hits`,
`label_suggested`, `image`, `label`. **Records:** 3,705, each with `ad_library_id`,
`ad_library_page_id`, `ad_library_page_name`, the ad text, and pHash + dHash of the image (3,641
pass the extractor's size and entropy filter). Prices, names and domains read from the text are
added too.

**Measured facts about the data.**
- The 1,010 `scam` rows are real Meta ads: 694 advertiser pages, the busiest with 17 ads. All
  their images are 1024×1024 PNGs carrying a C2PA manifest from "Google C2PA Core Generator
  Library". This comes from how the dataset was built, not from the advertisers. Our
  `media_provenance` family would read it as evidence, but here it occurs in more than 25 items,
  so the engine ignores it as common.
- The 2,695 `non_scam` rows are **synthetic**. They sit on 17 placeholder pages
  (`100001001`…`100017001`, about 170 ads each). The images are 224 px Roboflow-augmented banners
  (`*.rf.<hash>.jpg`) and the texts come from templates. They are useless as "real benign ads".
  They are still useful for checking that the two labels stay apart.

**Engine results.**
- Scam and non-scam stay apart. At campaign level, 1 group of 2 mixes the labels, caused by one
  false visual pair at pHash 10 / dHash 11.
- Scam ads only, scored against the advertiser page (pairs of ads from the same page):

| scam only, 1,010 ads | campaign P / R | operator P / R |
|---|---|---|
| records as built | 0.76 / 0.14 | 0.94 / 1.00 |
| page id and name removed (content only) | 0.52 / 0.04 | 0.52 / 0.04 |

  At campaign level, two ads from the same page link only when their text is identical. A shared
  page id is operator-tier, and a shared page name (`same_offer`, weight 0.6) cannot create a
  link alone. Most "false" pairs cross pages with identical copy, such as `Lanter Odyssey·ⅵ/ⅶ/ⅷ`,
  `Dreamy-LoveSparks-jl18/jl24`, or the same drone ad on three hijacked pages. My judgement is
  that these are the same operator. Two are generic: Meta's placeholder text "This ad was run by
  an account or page we later disabled…" and "flash sale now! free shipping too!".
- Text similarity, measured over 495k scam pairs: same-page pairs at cosine ≥ 0.85: 145;
  cross-page: 126. `near_identical_text` (floor 0.85, weight 0.8) only reaches the 0.8 link
  threshold on its own at cosine ≈ 1.0, so the floor never matters in practice.
- Images: only 1 scam–scam visual link in 1,010 ads, and it is false (pHash 12 / dHash 12,
  exactly at the limit). Scam creatives are not reused as images in this sample.

## 2. PhreshPhish (HTML background and false links at scale)

**Fields.** sha256, url, label (benign/phish), target (impersonated brand), date, lang, html.
**Records:** 7,124 pages built with the production `page_features` and `url_features`, plus the
DOM skeleton and tracking ids. 112 pages were skipped (empty or larger than 2 MB). The pages were
split by hashing their id: 3,600 form the background half and 3,524 the evaluation half.

**False links among unrelated pages, evaluation half (3,524 pages, no background list).** There
are no campaign labels, so `eval/datasets_pp_links.py` sorts the links into classes:

| level | groups (largest) | benign–benign other site | benign–phish | phish–phish other target | phish–phish same target |
|---|---|---|---|---|---|
| page | 196 (48) | 8 | 2 | 636 | 4,182 |
| campaign | 266 (308) | 40 | 18 | 1,483 | 4,515 |
| operator | 291 (308) | 973 | 200 | 1,521 | 4,548 |

What drives them (measured, values in the falsely linked pairs):
- **Hosting platforms.** At campaign level, `shared_domain` on `page_reg_domain` links unrelated
  tenants of `blogspot.<cc>` (blogspot.ug 40 links, .tw 33, .li 25, …) and `r2.dev`. The largest
  campaign group (308 pages: google 135, roblox 50, trezor 21, facebook 17 …) is a chain through
  Blogger country domains. `generic.MULTI_TENANT_APEX` covers netlify, vercel and others, but only
  for hosts. It is not applied to `page_reg_domain`, and it does not list blogspot.* or r2.dev.
- **Form-plugin defaults in `operator_account`.** `hidden_field_value` holds values every site
  with the plugin shares: `gform_submission_method=iframe` (108 false operator links),
  `form_type=localization` (Shopify, 68), `contact[tags]=newsletter` (50). Plugin field names
  (`_wpcf7_version`, `gform_ajax`) also show up.
- Shared GTM/GA ids (for example GTM-5P3SZGS, 104 links) join different benign domains. Judgement:
  these are usually one owner's sites, so the links are probably correct.
- Phish–phish links with the same target come from `dom_skeleton`, `similar_html` (TLSH) and
  `near_identical_text`: kit clones. They are plausible but unverified.

**Background "always common" list** (`data/background/common_values.json`, built by
`eval/background.py build`):
- Counts come from the 1,960 **benign** background pages only. A value is kept when it occurs in
  at least 10 pages.
- Identifier families (tracker, ad-account, operator ids, domains) are never listed. A GA id on 20
  phishing pages is one operator, which is evidence. A list built from all pages, phishing
  included, contained kit titles such as "GPT Crypto Trading - AI Trading Project" and shared
  tracking ids, which would suppress real campaign evidence.
- `hidden_field_value` is allowed into the list.
- Hosting platforms: registered domains with 3 or more benign hosts. On this sample that rule found
  mostly big companies (google.com, wikipedia.org, gov.uk …) and **no blogspot**, so a hand list of
  platforms was tested separately (variant "+platforms").
- Result: 9,467 values in 17 types, mostly `css_class` (Tailwind and Bootstrap utilities),
  `person_name` (323 false "names" such as "about our" and "accou log": the name heuristic fires on
  English UI words), `referenced_host` (ad-tech), `script_name`, `url_path_pattern`.
- `eval/background.py run LIST -- build …` patches `Corpus.is_common` without editing the engine,
  so listed values appear as "common, ignored".

Effect, measured:

| list | 113-set campaign P / R | 113-set operator P / R | PhreshPhish eval half, campaign: benign other-site / benign–phish / phish other-target links |
|---|---|---|---|
| none | 1.00 / 0.84 | 0.97 / 0.89 | 40 / 18 / 1,483 |
| benign, ≥10 pages | 1.00 / 0.84 (groups identical at all 4 levels) | 0.97 / 0.89 | 40 → **32** / 18 → **17** / 1,483 → 1,479; operator level: benign other-site 973 → **474**, benign–phish 200 → **141**; benign-vs-phish false pairs (campaign) 43 → 26, (operator) 514 → 318 |
| + hand-listed platforms (blogspot.*, r2.dev, netlify.app …) | 1.00 / **0.83** | **0.90** / 0.88 | 40 → **32** / 18 → **17** / 1,483 → **961**; largest group 308 → **95** |

On the 113 set the data-derived list changes no group: 1,610 more values are shown as "common,
ignored" and 5 tooling edges are added inside existing groups. Listing the platforms costs one
true pair. `b2/legal/ersteplatform` and `pkoplatform` are linked only by `netlify.app`. Removing
that link also lets the operator-level chaining guard behave differently, and
`ersteplatform` joins the `b1/pis` group (precision 0.97 → 0.90).

## 3. netlab-ufrj (Brazilian fraudulent Meta ads)

**Fields.** ad_id, ad_url, start and end dates, page_id, page_name, sponsor_name (political ads),
publisher_platforms, ads_with_same_creative_text, political_disclaimer. There is **no ad text and
no image**. **Records:** 10,582 ad-only records. `extra.case` (10 case studies) is a coarse label:
one scam theme, usually spread over many pages.

**Measured facts.**
- 482 advertiser pages. Only 4 appear in more than one case, all Desenrola/Voa Brasil pages shared
  between study-2 cases. So page → case is 99% one-to-one.
- 8,926 of 10,582 ads (84%) sit on 62 pages with 25 or more ads. The largest page has 2,137.
- The page name "Desenrola Brasil" is used by 26 different page ids (impersonation of a
  government programme).

**Engine results.**
- On all 10,582 records: **0 campaign groups**. Operator level has 231 groups covering only 1,421
  ads (precision against case 0.999).
- Two things stop page-id links:
  1. The over-correlation cap ignores any value in 25 or more items.
  2. Rarity scaling: an `id` family's strength is `log(n/d)/log(n/2)`. With 4,767 items, a page
     id shared by 10 or more ads scores below the 0.8 threshold. A one-to-one identifier is
     treated as generic simply because the advertiser is prolific.
- On a sample capped at 60 ads per page (4,767 ads), scored against the page id: operator recall
  0.072, campaign recall 0. See proposals 1 and 2 for the fix and its measured effect.

## Not done / limits

- Phishpedia was not pulled (18 GB). PhreshPhish `target` gives brand labels for 3,189 phishing
  pages. I did not build a brand-impersonation annotator; the labels are kept in `extra.target`
  for that.
- PhreshPhish has no campaign labels, so "false link" covers only benign-to-other-site and
  benign-to-phish links. Phish–phish links are counted, not verified.
- Purino's non-scam half is synthetic, so the "non-scam ads stay apart" result says little about
  real benign ads.
- netlab has no creative content, so only the advertiser-identity path is tested.

Side effect of the list on PhreshPhish (measured): same-site benign links at campaign level drop
from 923 to 740, because the hosting-platform rule also lists big-company domains (google.com,
wikipedia.org, gov.uk), whose subdomains are then not linked by `page_reg_domain`. That is
acceptable for scam work, but it is a side effect.
