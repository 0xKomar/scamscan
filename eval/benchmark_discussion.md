## Discussion

Written for the run of 2026-11-21 evening (engine after the `FeatureRecord` refactor, commit 0ea65f2;
`config/relations.toml` and `config/relations_full.toml` as on disk then; the default config changed while this
benchmark was being built: an earlier run had ours_default at ext 0.89 / 0.90 and Purino 0.98). Numbers below are 2-fold, tuned
baselines, unless "whole set" is stated. Re-check this section after a re-run: the tables above are regenerated,
this text is not.

### Caveats that limit every conclusion

- **The relevant labelled data is small.** The headline rests on 113 + 13 real materials (16 + 3 multi-material
  campaigns), one synthetic set built from the same 13, and 351 live ads whose only non-circular label
  (Meta's collation) is narrower than a campaign. Differences of a few F1 points on ext are 1–3 pairs of
  materials. The larger Meta Ad Library set (`data/eval/meta_pl/`) had no `labels.json` yet at this run.
- **ext is our tuning set.** The engine's weights were adjusted on it, the baselines were not. A win for us on ext
  is weaker evidence than a win for a baseline.
- **Splitting hurts the engine on tiny sets.** Rarity is computed per half; with 6–7 materials per half the sample
  numbers (0.55) say little. On the whole sample the engine scores 0.77 (campaign) and 0.84 (tooling).
- **Collation is not a campaign label.** On the live ads every method recovers ~all collation pairs (recall
  0.93–1.00). Precision against collation only measures how narrowly a method groups: the engine links ads with
  identical copy but a different image (e.g. "Poradnik Mineralny: 🎃 Naturalne wsparcie…", "Vagasino Poland:
  Bonus powitalny" in different collations), which is the correct campaign decision and costs it precision there.
  Drew & Moore picks tau 0.1 there, i.e. it learns "near-identical creative", which is what collation means.
- **Off-domain sets with page-id labels are circular.** On Purino and NetLab the label is the advertiser page id
  that `naive_page` and our `campaign_id` family read directly, so 1.00 there is not skill.

### Where we win, tie or lose

| comparison | result |
|---|---|
| vs naive analyst rules (domain, page, title) | **win** on every relevant column; exact title is the best naive rule (ext 0.79 vs 0.91) |
| vs text-only (TF-IDF agglomerative, DBSCAN) | **win** everywhere; on the landing-page sets most materials have little or no visible text (20 of 113 in ext) |
| vs visual-only | **win** (ext 0.77, synth 0.61 with precision 0.65) |
| vs structure-only | **win**; DOM tags exist for few relevant materials |
| vs unweighted union of all modalities | **lose on ext campaign** (0.95 vs 0.91), tie on ext operator (0.93 vs 0.94), **win clearly on synth** (campaign 0.75 vs 0.44, precision 1.00 vs 0.28: the union chains all decoys and negatives into 6 groups). On the whole ext set (no split) the union drops to precision 0.87 (0.90 F1) while the engine keeps 1.00 (0.91 F1) |
| vs Drew & Moore optimized combined clustering (tuned) | **tie on ext** (campaign 0.90 vs 0.91, whole set 0.92 vs 0.91; operator 0.88 vs 0.94), **win on synth** (campaign 0.75 vs 0.73, tooling 0.87 vs 0.54) and sample tooling (1.00 vs 0.12) |
| unseen campaigns ("new" decision) | **win or tie**: our "new" precision is 1.00 on ext campaign, sample, synth and the live ads, 0.99 on ext operator; single-modality baselines give 0.85–0.93; Drew & Moore and the union also reach 1.00 on ext but the union then misses 10% of new campaigns |
| false links into genuine / phishing pages (`mix`) | **win**: 0 on ext for all methods; on PhreshPhish 1 mixed group (us) vs 12 (text), 19 (union) |
| ours_full (43 families) vs ours_default (15) | equal on every relevant column in this run; on PhreshPhish full has 3 mixed groups vs 1; on Purino (off-domain, circular) the current default **regressed**: pair precision 0.84 (whole set 0.61) vs 0.95 for full, while an earlier run of the default today had 0.96 |

Summary: the engine beats every single-signal method and the published combined method on the relevant data, and
it is the only method that is good on both ext and synth. The cheap "link on any signal" union matches or beats it
on the real 113 materials, so on real data most of the engine's advantage over the union is precision under
adversarial conditions (synth) and the clean "new" decision, not recall.

### What the baselines get right that we miss

1. **Identical long titles across rotated domains.** ext campaign H: the organizer material `36` and 8 urlscan
   pages (`b1/pis/kamozazaxive`, `…/kenunonarotazaxome`, …) all titled "Poland Invest Summit 2026 – Gdzie
   Kapitał…" on different `.life`/`.digital` domains. `naive_title` and the union group them; we do not. The
   pair has `same_kit` 1.0, `shared_backend_host` 0.63 and `same_copy` 0.63, but the primary campaign weight is
   only 0.52 < 0.8: the title is shared by 9 of 113 materials, so rarity cuts it to 0.63, and kit/backend are
   tooling/operator tier. The campaign mass-produces the page, and the rarity rule reads mass reuse as "common".
2. **Same image + same title across organizer campaigns C.** `48` + `61/strona_1` have primary weight 1.3
   (reused image, same title) but end in different groups: the chaining guard cuts the single bridge between two
   multi-material groups (it is below 1.5). The manual truth says one campaign; the tracker ids say two. Visual,
   title and the union keep them together.
3. **Genuine pages of the same site** (`b4/gazeta-home` + `b4d/gazeta-wiadomosci-home`, same domain): we leave
   them apart because the shared values are on the background-common list. Harmless for fraud work, but it
   counts against us in ext.
4. **On synth, single-modality methods attach some paraphrase / missing-title variants** that the engine sends to
   `new` (e.g. `miss_title::61/strona_3::0`, `dup_near::2::0` + `variant_hard::2::0`), at the price of many more
   false pairs (visual: 1,666 false pairs ours avoids for 686 true pairs gained).

### What we should change (proposals only, not applied)

1. **Let a long, specific shared title count as campaign evidence even when it is repeated.** E.g. exempt
   `title`/`headline` values above N characters from the rarity decay (as `exempt_from_common` does for
   creatives), or let `same_copy` + `same_kit` + `shared_backend_host` together cross the campaign threshold.
   Measure on ext (expect campaign H to join: ~+8 true pairs), synth short-title negatives (must stay `new`) and
   PhreshPhish false links.
2. **Revisit the chaining guard for bridges with two independent strong families** (reused image + identical
   title, weight 1.3): cut only when the bridge rests on one family. Measure on sample (manual vs by-ids truth)
   and synth merges.
3. **Do not adopt the union or Drew & Moore as the engine.** The union is the best number on ext but collapses on
   synth; Drew & Moore ties on ext only with tuned weights and loses on tooling. Both are cheap and useful as a
   **second opinion in the report**: list pairs the union links and the engine does not as "possible missed
   links" for the analyst.
4. **Evaluate on the larger Meta set with a campaign-level label**, not collation only: collation should be used
   as must-link pairs (recall) and the advertiser page as a separate circular check; a few hundred hand-checked
   cross-page pairs would give the first non-circular precision number on ads.
5. **Keep the 15-family default, but check the latest edit to `config/relations.toml` on Purino**: between two runs
   today its Purino pair precision fell from 0.96 to 0.84 (whole set 0.94 to 0.61) with no change on the relevant
   sets. Off-domain, but it is the only set with 1,000 scam ads and it shows over-merging across advertiser pages.
