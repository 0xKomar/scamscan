# Stress test of the clustering engine (synthetic perturbations)

Engine: `ftf/graph.py` + `config/relations.toml` as of 2026-11-21 16:25 (the version with
`shared_backend_host`, `min_shared`, `brand_favicon` and the chaining guard), frozen in a copy
and run without `--data` (no raw HTML/HAR, so `similar_html`, `same_layout`, `tracking_id`,
`backend_shape`, `kit_runtime` never fire on these records).

Reproduce:

    .venv/bin/python eval/synth.py --features <features dir> --out <scratch>/synth          # seed 7
    .venv/bin/python eval/stress.py --features <features dir> --synth <scratch>/synth \
        --rdap <rdap_summary.json> --variants base,corr_cap+skeleton_corr+pixel_operator --md out.md
    # FTF_ROOT=<dir with ftf/ and config/> runs against a frozen copy of the engine.

275 records: 239 expected-attach (17 operators x 13 originals, operators that change nothing are skipped,
plus 27 cross-campaign decoys) and 36 expected-new negatives (6 operators x 6).
Truth: campaign = `by_identifiers`, tooling = `manual` from `eval/truth.json`.

## Before (current config)

Single mode (each record assigned alone against the 13 originals):

| operator | campaign | tooling | note |
|---|---|---|---|
| dup_exact, dup_near, domain_rotation, tracker_strip, asset_rehash, text_paraphrase, miss_har, miss_text_visual, format_noise, variant_combo, variant_hard, variant_banned_account, visual_only_partial, miss_visual_only | all correct | all correct | |
| miss_text_only | 12/13 | 12/13 | item 5 has no text; the rest link at exactly 0.8 = threshold (no margin) |
| miss_title | 0/13 (false new) | 0/13 | same_copy 0.7 < 0.8 by design |
| text_only_paraphrased | 0/13 (false new) | 0/13 | cosine to origin 0.58-0.73; near_identical_text starts at 0.85 |
| neg_generic, neg_boilerplate, neg_stock_image, neg_short_title | 6/6 each | 6/6 each | |
| neg_crossgroup | 6/6 | **0/6 (wrong attach)** | page_structure 0.62 + corroboration 0.21 = 0.83 |
| neg_skeleton | 6/6 | **4/6** | dom_skeleton 0.5 + page_structure 0.22 + diversity 0.15 |
| decoys (copy of B + one rare value of A) | 27/27 attach to B | 27/27 | |

Totals: campaign 212/239 attach, 36/36 negatives, 0 wrong; tooling 212/239 attach, 28/36 negatives, 8 wrong.

Batch mode (records added all at once, regrouped):
- No merge of two original campaigns from any non-decoy operator, nor from ALL records together.
- Decoys: one borrowed `fb_pixel` merges 10+3 and 36+47 (campaign and tooling); one borrowed
  `hidden_field_value` merges 3+47 (tooling). The chaining guard does not cut these because one side is a singleton.
- **Duplicates split a true campaign:** adding dup_exact (also dup_near, asset_rehash, text_paraphrase, miss_har)
  detaches 61/strona_3 from 61/strona_1-2. Cause: document frequency counts duplicates, so with 26 items the
  shared tracker values go from df 3/13 to df 6/26 and their rarity falls from 0.78 to 0.57 (id weight below 0.8).
  No cut edge is involved. Engine issue (`Corpus.__init__` / `rarity`, `ftf/graph.py`), not fixable in config.

## Changes tested (correct campaign / correct tooling; batch = merges in ALL, decoy subsets causing a merge)

| operator | n | base | corr_cap | skeleton_corr | text_floor55 | pixel_operator | title_085 | linkage50 | corr_cap+skeleton_corr+text_floor55+pixel_operator | corr_cap+skeleton_corr+text_floor55+pixel_operator+linkage50 |
|---|---|---|---|---|---|---|---|---|---|---|
| dup_exact | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| dup_near | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| domain_rotation | 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| tracker_strip | 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 |
| asset_rehash | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| text_paraphrase | 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| miss_har | 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 |
| miss_text_visual | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| miss_title | 13 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 7 / 7 | 0 / 0 | 0 / 0 | 0 / 0 |
| format_noise | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| variant_combo | 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| miss_text_only | 13 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| miss_visual_only | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| variant_hard | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| text_only_paraphrased | 13 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| visual_only_partial | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| variant_banned_account | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| neg_generic | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| neg_crossgroup | 6 | 6 / 0 | 6 / 6 | 6 / 0 | 6 / 0 | 6 / 0 | 6 / 0 | 6 / 0 | 6 / 6 | 6 / 6 |
| neg_boilerplate | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| neg_skeleton | 6 | 6 / 4 | 6 / 4 | 6 / 6 | 6 / 4 | 6 / 4 | 6 / 4 | 6 / 4 | 6 / 6 | 6 / 6 |
| neg_stock_image | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| neg_short_title | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | 2 / 2 | 6 / 6 | 6 / 6 | 6 / 6 |
| decoy (all) | 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 |
| batch merges, ALL except decoys (campaign by-id / campaign manual / tooling) | | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 1 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| batch merges, ALL (campaign by-id / campaign manual / tooling) | | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| batch: decoy subsets causing a merge (campaign / tooling) | | 1 / 2 | 1 / 2 | 1 / 2 | 1 / 2 | 0 / 2 | 1 / 2 | 1 / 1 | 0 / 2 | 0 / 1 |
| batch ALL: truth groups split (campaign / tooling) | | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 0 / 1 | 1 / 1 | 0 / 1 | 1 / 1 |
| batch ALL: negatives grouped with known items (c / t) | | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

Engine-level patch (simulated in eval/stress.py, not in the engine): `df_distinct` = document frequency counts distinct value-sets.

| operator | n | base | df_distinct | corr_cap+skeleton_corr+pixel_operator | corr_cap+skeleton_corr+pixel_operator+df_distinct |
|---|---|---|---|---|---|
| dup_exact | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| dup_near | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| domain_rotation | 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| tracker_strip | 9 | 9 / 9 | 9 / 9 | 9 / 9 | 9 / 9 |
| asset_rehash | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| text_paraphrase | 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| miss_har | 11 | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 |
| miss_text_visual | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| miss_title | 13 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| format_noise | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| variant_combo | 12 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| miss_text_only | 13 | 12 / 12 | 12 / 12 | 12 / 12 | 12 / 12 |
| miss_visual_only | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| variant_hard | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| text_only_paraphrased | 13 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| visual_only_partial | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| variant_banned_account | 13 | 13 / 13 | 13 / 13 | 13 / 13 | 13 / 13 |
| neg_generic | 6 | 6 / 6 | 6 / 3 | 6 / 6 | 6 / 4 |
| neg_crossgroup | 6 | 6 / 0 | 6 / 0 | 6 / 6 | 6 / 0 |
| neg_boilerplate | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| neg_skeleton | 6 | 6 / 4 | 6 / 4 | 6 / 6 | 6 / 6 |
| neg_stock_image | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| neg_short_title | 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| decoy (all) | 27 | 27 / 27 | 27 / 27 | 27 / 27 | 27 / 27 |
| batch merges, ALL except decoys (campaign by-id / campaign manual / tooling) | | 0 / 0 / 0 | 1 / 0 / 1 | 0 / 0 / 0 | 1 / 0 / 0 |
| batch merges, ALL (campaign by-id / campaign manual / tooling) | | 0 / 0 / 0 | 2 / 2 / 1 | 0 / 0 / 0 | 2 / 1 / 1 |
| batch: decoy subsets causing a merge (campaign / tooling) | | 1 / 2 | 2 / 4 | 0 / 2 | 1 / 4 |
| batch ALL: truth groups split (campaign / tooling) | | 0 / 1 | 0 / 0 | 0 / 1 | 0 / 0 |
| batch ALL: negatives grouped with known items (c / t) | | 0 / 0 | 0 / 18 | 0 / 0 | 0 / 18 |

## Proposed (in `eval/proposed_relations.toml`)

| change | fixes | measured effect | side effects |
|---|---|---|---|
| `corroboration_cap` 0.5 -> 0.25 | neg_crossgroup | tooling negatives 28/36 -> 34/36 | none on any positive operator, batch, or real leave-one-out |
| `dom_skeleton` corroboration_only | neg_skeleton | tooling negatives 28/36 -> 30/36 | none |
| `ad_account` tier campaign -> operator | pixel decoy merges | decoy subsets merging at campaign 1 -> 0 | none here; pixel-only campaign links become operator links. **Check recall on the 113-item set first.** |
| all three | | tooling negatives 36/36, wrong attaches 8 -> 0, campaign unchanged (212/239, 36/36) | real 13-item `ftf.run eval`: identical before/after on every level |

Rejected:
- `same_copy` weight 0.85: fixes 7/13 miss_title but attaches 4/6 short-title negatives ("Metabo RX", "Czytać").
  To fix it, the extractor would need to tell long, specific titles apart from short ones.
- near_identical_text floor 0.55: no effect. Similarity strength rises linearly from the floor, so cosine 0.65 gives
  only 0.18. Paraphrase-only linking needs an engine change, such as a step strength above the floor. Unrelated pairs
  in the sample peak at a cosine of 0.14, so there is room.
- Average-linkage grouping (`linkage50`): removes the hidden_field_value tooling merge but splits campaign 61 in batch.
- `df_distinct`: fixes the duplicate split but raises rarity everywhere. It adds 3 tooling wrong attaches and groups
  18 negatives in batch. The better fix is df counted over page-level duplicate clusters (untested).

## Limits

- These operators test robustness to changes we chose, applied to 13 items, not to the hidden set. Most of them
  change one dimension and keep exact copies of the others, so "all correct" mostly shows that one surviving
  identical signal is enough. Real variants drift on everything at once.
- With 13 items, any value shared by 2 items has rarity 1.0. The negatives can only borrow what the sample has.
- No raw HTML/HAR, so the new `--data` families are not exercised. Perceptual hash jitter is synthetic bit flips.
- The 48 vs 61 split depends on which truth is used (`by_identifiers` vs `manual`). tracker_strip copies merge them,
  which is wrong under one and correct under the other.
