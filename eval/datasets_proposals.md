# Proposed engine and config changes from the public datasets (not applied)

Every number below is measured with `eval/datasets_eval.py`, which gives the same groups as
`ftf.run build` on the 113-item set. "113 set" means `eval/external_check.py` against
`expected_grouping.json`. The baseline there is campaign P 1.00 / R 0.84 and operator
P 0.97 / R 0.89. All runs are in the session scratchpad `.../scratchpad/ds/`.

## 1. Identifiers keep full strength however often they occur (graph.py)

**Problem.** For `kind = "id"` families, strength is the value's rarity, `log(n/d)/log(n/2)`, and
any value in 25 or more items is ignored as common.
- That is right for generic values. For one-to-one identifiers (advertiser page id, pixel,
  tracker campaign or owner id) a high count means one prolific owner, not a generic value.
- In netlab, 84% of ads are on pages with 25 or more ads. With n = 4,767, a page id shared by 10
  or more ads already scores below the 0.8 threshold.

**Change.** Add a flag to such families (for example `identifier = true` on `ad_account`,
`tracker_campaign`, `operator_account` ids and the proposed `ad_page`). Values of a flagged family
are never "common" and score 1.0. Blank or placeholder values must be filtered first; adapters
already drop `-` and empty strings.

**Measured** (simulated with `--exempt-cap`, which patches `Corpus.is_common` and `Corpus.rarity`):

| data | before | after |
|---|---|---|
| netlab, ≤60 ads per page (4,767 ads), operator level vs page id | P 1.00 / R 0.072 | P 1.00 / R 1.00 |
| netlab, same, vs case label | groups 228, items grouped 1,391 | groups 294, items grouped 4,566, P 1.00 (4 false pairs, from pages that appear in two cases) |
| 113 set, all 15 identifier types exempted | unchanged | campaign 1.00 / 0.84, operator 0.97 / 0.89 |

**Risk.** A placeholder or shared default id would link everything. Synthetic example: Purino's 17
placeholder pages each became one group. Keep the over-correlation cap for every family that is
not flagged.

## 2. Advertiser page id as its own campaign-tier family (relations.toml)

**Change.** Move `ad_library_page_id` out of `ad_account` (operator tier) into a new family
`ad_page` (campaign tier, weight 1.0, kind id). The ready-made variant is
`eval/proposals/relations_ad_page_campaign.toml`.

**Why.** Pixels moved to operator tier because a borrowed pixel merged two campaigns. A Meta
advertiser page is different: in netlab, 478 of 482 pages stay inside one case study. For an
ad-only input, the page is the only identity it has.

**Measured** (together with 1):

| data | before | after |
|---|---|---|
| netlab ≤60/page, campaign level | 0 groups | 294 groups, 4,566 ads; P 1.00 vs case (4 false pairs), R 1.00 vs page |
| Purino scam-only, campaign level vs page id | P 0.76 / R 0.14 | P 0.94 / R 1.00 (the 60 "false" pairs are cross-page identical copy, judged same operator) |
| 113 set | 1.00 / 0.84, 0.97 / 0.89 | identical (only 1 item has a page id) |

Without proposal 1, this change alone only reaches pages with 9 or fewer ads (netlab campaign
recall vs page 0.072).

## 3. Tighter visual pair distance: `visual_pair_max_distance` 12 → 10

**Measured.**
- Purino: the two false visual pairs found sit at pHash/dHash (12, 12) and (10, 11). The first
  links a "season 1, episode 3" ad to a CS-giveaway ad; the second links a scam ad to a synthetic
  banner.
- At ≤ 10, campaign groups that mix scam and non-scam go from 1 to 0, and grouped ads go from
  1,060 to 1,037 (the lost links are augmented copies of synthetic banners).
- 113 set: unchanged at both ≤ 10 and ≤ 8.

**Caveat.** The evidence is two false pairs. The extractor's earlier test found 19/19 true pairs
at ≤ 12, and how many of those sit at 11–12 is not known here. Check before applying.

## 4. Background common-values list (graph.py: optional "always common" input)

**Change.** Let `Corpus` take `data/background/common_values.json` (type → values) and treat
listed values as common. How the list is built is in `eval/background.py`:
- benign PhreshPhish pages, values in ≥ 10 of 1,960;
- identifier families excluded;
- form-plugin `hidden_field_value` included.

**Measured.**

| | 113 set campaign | 113 set operator | PhreshPhish eval half (3,524 pages), campaign: benign other-site / benign–phish / phish other-target |
|---|---|---|---|
| no list | 1.00 / 0.84 | 0.97 / 0.89 | 40 / 18 / 1,483 |
| list (`common_values.json`) | 1.00 / 0.84, groups identical | 0.97 / 0.89 | 40 → **32** / 18 → **17** / 1,483 → 1,479; operator level: benign other-site 973 → **474**, benign–phish 200 → **141**; benign-vs-phish false pairs (campaign) 43 → 26, (operator) 514 → 318 |

Effect on the 113 set: no group changes, so it is safe. Its value is on unseen, generic pages
(see the PhreshPhish columns). Rebuild it from more benign pages before relying on the counts.

## 5. Hosting platforms in `shared_domain` (generic.py / extractor)

**Problem.** `page_reg_domain` uses the last two labels, so every Blogger tenant on `blogspot.ug`
shares `blogspot.ug`.
- This produced the largest false campaign chain in PhreshPhish: 308 pages, many brands.
- `generic.MULTI_TENANT_APEX` lists netlify, vercel and others, but only for hosts, not for
  `page_reg_domain`, and it lacks blogspot.* (country domains), r2.dev, weebly, webflow, gitbook.

**Change.** Do not emit `page_reg_domain` (keep `page_domain`) for a multi-tenant apex, and extend
the list. **Measured** (simulated by adding the platforms to the background list,
`common_values_with_platforms.json`):

| | 113 set campaign | 113 set operator | PhreshPhish campaign: benign other-site / benign–phish / phish other-target, largest group |
|---|---|---|---|
| before | 1.00 / 0.84 | 0.97 / 0.89 | 40 / 18 / 1,483, 308 |
| after | 1.00 / **0.83** | **0.90** / 0.88 | 40 → **32** / 18 → **17** / 1,483 → **961**; largest group 308 → **95** |

**Trade-off.** The 113 pair `b2/legal/ersteplatform` – `pkoplatform` is linked only by
`netlify.app`. Losing it costs one true pair. At operator level the chaining then lets
`ersteplatform` join the `b1/pis` group. Recommended: apply only to the platforms that caused
false links (blogspot.*, r2.dev), and add the missing kit evidence for the LEGAL pair (the labels
say "same app.js/emailjs") rather than rely on the platform domain.

## 6. Smaller items (no engine change, measured or observed)

- **Ad text placeholders.** Meta replaces the text of removed ads with "This ad was run by an
  account or page we later disabled for not following our Advertising Standards". Two Purino ads
  were linked by it (`near_identical_text`). Proposal: strip it in the ad extractor or adapters.
- **`near_identical_text` cannot link at its floor.** With weight 0.8, it reaches the 0.8 link
  threshold alone only at cosine ≈ 1.0. Setting weight 1.0 (link from cosine ≈ 0.97) on
  Purino content-only scam ads doubles text links (69 → 151 pairs). The same-page share stays at
  0.52 (cross-page pairs are mostly same-operator copy). 113 set unchanged. Neutral to weakly
  positive; apply only if ad-only inputs matter.
- **`person_name` heuristic.** It fires on English UI words ("about our", "accou log"): 323 such
  values occur in 10 or more benign pages. They are corroboration only, so there is no grouping
  effect, but the evidence text is noisy. The background list now hides them.
- **Dataset-processing provenance.** All Purino scam images carry the C2PA generator "Google C2PA
  Core Generator Library", added by the dataset pipeline. The cap made it harmless here. In a
  small batch of images re-saved through one tool it would corroborate false links.
