# Ablation on every dataset, and a simpler model

Script: `eval/ablation_all.py` (reproduce: `.venv/bin/python -I eval/ablation_all.py --data <organizer data>`
for the ablation, add `--mode compare --config eval/proposals/relations_simple.toml` for the comparison).
Engine and `config/relations.toml` as of 2026-11-21 18:00, unchanged. The synth numbers equal
`eval/stress.py --no-batch` on the same engine (193/239 + 36/36 campaign, 199 + 24 tooling, 12 wrong).

Sizes and trust: ext 113 archive captures (labelled, no DOM/trackers/media); sample 13 items (tiny);
synth 275 perturbations of those 13 (synthetic); disc 351 live ads (page id is a weak label);
Purino 1,010 scam ads (page id label) + 2,695 synthetic non-scam; netlab 4,767 ads (page id, case);
PhreshPhish 1,762 pages (hashed half of the eval half, no campaign labels: only false-link classes).

Bold = differs from the full model on that dataset (sometimes in a field not shown in the cell).

## Leave one family / group out

Cells per dataset:
- ext: campaign P/R · operator P/R (·negN+M = groups mixing phishing/genuine pages with scams, shown when > 0)
- sample: leave-one-out correct/13 · batch campaign pairwise P/R
- synth: campaign `c attach_ok+new_ok wWrong` (of 239 attach + 36 new) · tooling same · batch ALL campaign `merges/splits/negatives grouped`
- disc: campaign pairwise P/R vs advertiser page · Cyrillic casino ads in N campaign groups (1 = together) · XTB impersonator ads in the genuine XTB group (campaign/operator) · groups spanning >1 page
- purino: scam-only campaign P/R vs page id · campaign groups mixing scam and synthetic non-scam
- netlab: campaign P/R vs page id · vs case study
- pp: campaign links benign–other-site / benign–phish / phish–other-target (phish–same-target) · operator benign–other / benign–phish

| variant | ext | sample | synth | disc | purino | netlab | pp |
|---|---|---|---|---|---|---|---|
| full | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −ad_account | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+24 w12 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/370 (1334) · op 892/266** |
| −ad_display | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.94/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −ad_page | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | **0.76/0.86 · cyr 4g · xtb 0/0 · x12** | **0.77/0.14 · mix 1** | **0.00/0.00 · case 0.00/0.00** | 2/9/370 (1334) · op 1012/266 |
| −affiliate_keys | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/370 (1334) · op 954/256** |
| −creative_text | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | **0.79/1.00 · cyr 1g · xtb 0/0 · x12** | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −domain_shape | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/344 (1333) · op 1012/266** |
| −kit_template | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **1/9/368 (1334) · op 971/259** |
| −narrative_entities | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/349 (1333) · op 1012/266** |
| −near_identical_text | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 190+36 w0 · t 196+24 w12 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **1.00/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **2/9/370 (1074) · op 1012/266** |
| −operator_account | **1.00/0.84 · 0.97/0.91** | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/378 (1337) · op 183/20** |
| −page_structure | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/368 (1334) · op 1011/266** |
| −referenced_hosts | **1.00/0.84 · 0.97/0.90** | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/362 (1324) · op 1012/266** |
| −reused_image | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 192+36 w0 · t 193+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −same_copy | **1.00/0.81 · 0.97/0.89** | 13/13 · 1.00/1.00 | **c 191+36 w0 · t 199+24 w12 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **1/9/321 (1321) · op 1011/266** |
| −same_layout | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/368 (1230) · op 1012/266** |
| −same_offer | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+24 w12 · b 1/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.94/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −server_fingerprint | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −shared_backend_host | **1.00/0.84 · 1.00/0.76** | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −shared_domain | **1.00/0.71 · 0.87/0.79** | **12/13 · 1.00/0.60** | **c 193+36 w0 · t 199+24 w12 · b 0/1/0** | **0.75/1.00 · cyr 1g · xtb 0/0 · x9** | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/8/294 (1226) · op 1012/265** |
| −shared_inline_scripts | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **1/2/239 (1207) · op 1012/259** |
| −shared_page_assets | **1.00/0.77 · 0.97/0.89** | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −shared_visuals | **1.00/0.83 · 0.97/0.88** | 13/13 · 1.00/1.00 | **c 158+36 w0 · t 197+24 w12 · b 0/0/0** | **0.75/1.00 · cyr 1g · xtb 0/0 · x10** | **0.94/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −similar_html | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/322 (1150) · op 1012/266** |
| −[page tier (all)] | **1.00/0.14 · 0.90/0.39** | 13/13 · 1.00/1.00 | **c 135+36 w0 · t 193+24 w12 · b 0/0/0** | **0.76/1.00 · cyr 1g · xtb 0/0 · x9** | **1.00/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **1/8/267 (784) · op 1011/265** |
| −[exact-copy content] | **1.00/0.14 · 0.90/0.39** | 13/13 · 1.00/1.00 | **c 135+36 w0 · t 160+30 w6 · b 0/0/0** | **0.81/1.00 · cyr 1g · xtb 0/0 · x6** | **1.00/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **1/8/267 (784) · op 1011/265** |
| −[text families] | **1.00/0.81 · 0.97/0.89** | 13/13 · 1.00/1.00 | **c 188+36 w0 · t 196+30 w6 · b 0/0/0** | **0.80/1.00 · cyr 1g · xtb 0/0 · x12** | **1.00/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **1/9/301 (1060) · op 1011/266** |
| −[identifiers] | **1.00/0.87 · 0.97/0.91** | **10/13 · 0.62/1.00** | **c 190+36 w0 · t 196+24 w12 · b 0/0/0** | **0.76/0.85 · cyr 4g · xtb 0/0 · x12** | **0.77/0.14 · mix 1** | **0.00/0.00 · case 0.00/0.00** | **2/9/378 (1337) · op 63/19** |
| −[operator non-identifiers] | **1.00/0.84 · 1.00/0.76** | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **2/9/370 (1334) · op 954/256** |
| −[tooling / kit] | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 192+36 w0 · t 192+36 w0 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **1/9/352 (1324) · op 968/259** |
| −[ad-only families] | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 190+36 w0 · t 196+24 w12 · b 0/0/0** | **0.81/0.85 · cyr 4g · xtb 0/0 · x13** | **0.78/0.14 · mix 1** | **0.00/0.00 · case 0.00/0.00** | 2/9/370 (1334) · op 1012/266 |
| −[offer names] | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+24 w12 · b 1/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.94/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| −[corroboration-only (all)] | **1.00/0.84 · 0.97/0.90** | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.94/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **2/9/305 (1320) · op 1012/266** |
| −[all tier tooling] | **1.00/0.78 · 0.96/0.83** | 13/13 · 1.00/1.00 | **c 192+36 w0 · t 192+36 w0 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | **1/3/306 (1200) · op 967/252** |

No change on any dataset (18): −ad_creative, −ad_cta, −backend_shape, −brand_favicon, −dom_skeleton, −generic_names, −kit_paths, −kit_runtime, −media_provenance, −narrative, −registrar_ns, −registration_batch, −same_landing, −tracker_campaign, −tracking_vocabulary, −traffic_setup, −url_parameters, −[infrastructure (RDAP)]

## Full vs simple model vs rule-based scorers

| variant | ext | sample | synth | disc | purino | netlab | pp |
|---|---|---|---|---|---|---|---|
| full | 1.00/0.84 · 0.97/0.89 | 13/13 · 1.00/1.00 | c 193+36 w0 · t 199+24 w12 · b 0/0/0 | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | 0.94/1.00 · mix 1 | 1.00/1.00 · case 1.00/0.04 | 2/9/370 (1334) · op 1012/266 |
| relations_simple | **1.00/0.84 · 0.97/0.90** | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.94/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **1/2/146 (802) · op 130/9** |
| simple_plus_html | **1.00/0.84 · 0.97/0.90** | 13/13 · 1.00/1.00 | **c 193+36 w0 · t 199+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.94/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **1/2/167 (1142) · op 130/9** |
| rule A: id or domain or 2 copies | **1.00/0.81 · 1.00/0.73** | 13/13 · 1.00/1.00 | **c 154+36 w0 · t 192+36 w0 · b 0/0/0** | **0.79/1.00 · cyr 1g · xtb 0/0 · x11** | **1.00/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **0/2/246 (843) · op 953/249** |
| rule B: A + assets strong | **1.00/0.81 · 1.00/0.73** | 13/13 · 1.00/1.00 | **c 154+36 w0 · t 192+36 w0 · b 0/0/0** | **0.79/1.00 · cyr 1g · xtb 0/0 · x11** | **1.00/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **0/2/246 (843) · op 953/249** |
| rule C: B + backend host strong | **1.00/0.81 · 0.84/0.89** | 13/13 · 1.00/1.00 | **c 154+36 w0 · t 192+36 w0 · b 0/0/0** | **0.79/1.00 · cyr 1g · xtb 0/0 · x11** | **1.00/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **0/2/246 (843) · op 953/249** |
| rule D: C + kit/offer as copies | **1.00/0.81 · 0.84/0.89** | 13/13 · 1.00/1.00 | **c 158+36 w0 · t 192+36 w0 · b 0/0/0** | **0.79/1.00 · cyr 1g · xtb 0/0 · x11** | **0.99/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **0/2/246 (843) · op 953/249** |
| rule E (simple families): one strong signal or 2 weak | **1.00/0.81 · 0.84/0.89** | 13/13 · 1.00/1.00 | **c 189+36 w0 · t 196+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.99/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **0/2/231 (578) · op 186/9** |
| rule F: E, visuals weak | **1.00/0.81 · 0.84/0.89** | 13/13 · 1.00/1.00 | **c 158+36 w0 · t 196+30 w6 · b 0/0/0** | **0.75/1.00 · cyr 1g · xtb 0/0 · x10** | **0.99/1.00 · mix 0** | 1.00/1.00 · case 1.00/0.04 | **0/2/231 (578) · op 186/9** |
| rule G: E, strength >= 0.3 | **1.00/0.84 · 0.84/0.89** | 13/13 · 1.00/1.00 | **c 188+35 w1 · t 196+30 w6 · b 0/0/0** | **0.75/1.00 · cyr 1g · xtb 0/0 · x12** | **0.99/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **0/2/235 (594) · op 186/9** |
| rule H: one strong signal (rarity >= 0.9) or any 2 signals (>= 0.3) | **1.00/0.75 · 0.79/0.80** | **12/13 · 1.00/0.60** | **c 188+36 w0 · t 196+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.99/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **0/2/125 (468) · op 125/3** |
| rule I: H with strong rarity >= 0.8 | **1.00/0.81 · 0.78/0.90** | **12/13 · 1.00/0.60** | **c 189+36 w0 · t 196+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.99/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **0/2/166 (480) · op 129/9** |
| rule J: one strong signal (>= 0.9) or 2 weak (>= 0.5) | **1.00/0.75 · 0.94/0.71** | **12/13 · 1.00/0.60** | **c 186+36 w0 · t 196+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.99/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **0/2/118 (432) · op 125/3** |
| rule K: one strong signal (>= 0.9) or any 2 signals (>= 0.5) | **1.00/0.75 · 0.80/0.79** | **12/13 · 1.00/0.60** | **c 187+36 w0 · t 196+30 w6 · b 0/0/0** | 0.75/1.00 · cyr 1g · xtb 0/0 · x11 | **0.99/1.00 · mix 1** | 1.00/1.00 · case 1.00/0.04 | **0/2/121 (452) · op 125/3** |

`simple_plus_html` = relations_simple + similar_html + same_layout (only changes PhreshPhish
phish-same-target links 802 -> 1,142; nothing labelled moves).

## Findings

- Carrying results: ad_page (netlab, Purino, live ads), shared_domain (ext, sample, synth, live ads),
  shared_visuals (synth 193 -> 158), shared_page_assets / same_copy / near_identical_text (ext, synth),
  shared_backend_host (ext operator recall), same_offer (its conflict weight prevents a synth batch merge),
  creative_text (live-ads impersonator group), reused_image (synth tooling), same_landing + tracker ids
  together (sample LOO 13 -> 10 without identifiers; each alone is redundant).
- Redundant everywhere (18): ad_creative, ad_cta, backend_shape, brand_favicon, dom_skeleton,
  generic_names, kit_paths, kit_runtime, media_provenance, narrative, registrar_ns, registration_batch,
  same_landing, tracker_campaign (alone), tracking_vocabulary, traffic_setup, url_parameters, RDAP group.
- Harmful somewhere: page_structure, narrative_entities, server_fingerprint (6 wrong synth tooling
  attaches each); shared_inline_scripts (7 of 9 PhreshPhish benign-phish campaign links);
  operator_account via `binom_user_id = "0"` on 84 PhreshPhish pages (an identifier is never common, so a
  placeholder links them: operator benign-other links 1,012 -> 183 without it); affiliate_keys
  (PhreshPhish form-plugin defaults); all corroboration-only families together (no gain anywhere).
- Identifier conflict vetoes cost a little ext recall (removing all identifiers: campaign R 0.84 -> 0.87).
