# Ablation: which relation families matter

Scores: external campaign P / R | operator P / R | groups mixing negatives (campaign+operator) | sample leave-one-out (campaign)

**Full model:** 1.00 / 0.84 | 0.97 / 0.89 | 0+0 | 13/13

## Leave one family out (only rows that change something)

| family removed | campaign P / R | operator P / R | neg. mixed | sample LOO | Δ campaign R | Δ operator P |
|---|---|---|---|---|---|---|
| shared_domain | 1.00 / 0.71 | 0.87 / 0.79 | 0+0 | 12 | -0.13 | -0.10 |
| shared_page_assets | 1.00 / 0.77 | 0.97 / 0.89 | 0+0 | 13 | -0.07 | +0.00 |
| same_copy | 1.00 / 0.81 | 0.97 / 0.89 | 0+0 | 13 | -0.03 | +0.00 |
| shared_visuals | 1.00 / 0.83 | 0.97 / 0.88 | 0+0 | 13 | -0.01 | -0.00 |
| referenced_hosts | 1.00 / 0.84 | 0.97 / 0.90 | 0+0 | 13 | +0.00 | +0.00 |
| operator_account | 1.00 / 0.84 | 0.97 / 0.91 | 0+0 | 13 | +0.00 | +0.00 |
| shared_backend_host | 1.00 / 0.84 | 1.00 / 0.76 | 0+0 | 13 | +0.00 | +0.03 |

Removing any of these changes nothing measured (33): ad_account, ad_creative, ad_cta, ad_display, ad_page, affiliate_keys, backend_shape, brand_favicon, creative_text, dom_skeleton, domain_shape, generic_names, kit_paths, kit_runtime, kit_template, media_provenance, narrative, narrative_entities, near_identical_text, page_structure, registrar_ns, registration_batch, reused_image, same_landing, same_layout, same_offer, server_fingerprint, shared_inline_scripts, similar_html, tracker_campaign, tracking_vocabulary, traffic_setup, url_parameters

## Minimal models

| model | scores |
|---|---|
| identifiers only | 1.00 / 0.03 | 1.00 / 0.03 | 0+0 | 12/13 |
| identifiers + own domain + exact copies | 1.00 / 0.76 | 1.00 / 0.69 | 0+0 | 12/13 |
| + visuals and creative text | 1.00 / 0.76 | 1.00 / 0.69 | 0+0 | 12/13 |
| + kit families (no corroboration) | 1.00 / 0.84 | 0.97 / 0.90 | 0+0 | 13/13 |

## Decisive families (full model, campaign links)

A family is decisive for a link when the link disappears without it. Links: external 123, sample 5.

| family | external | sample |
|---|---|---|
| shared_domain | 11 | 2 |
| shared_page_assets | 10 | 0 |
| shared_visuals | 1 | 0 |
| same_copy | 1 | 0 |
