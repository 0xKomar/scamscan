"""Feature extraction from scam-ad materials (saved pages, HARs, captures, screenshots, videos).

The command line lives in ftf/extract.py. Modules:

- items:    walk a data root and group files into items; route misfiled HARs.
- har:      parse HAR files (hosts, IPs, response bodies, page URL).
- page:     HTML features (text, trackers, window.aio, Binom, forms, scripts, URLs).
- assets:   page files (saved *_files, capture resources, HAR bodies, MHTML parts).
- urls:     features of the landing URL (domain, parameter schema, ad-platform ids).
- kit:      kit leftovers (pinned CDN repos, intl-tel config, geo-IP, cloakers, build paths) and lead sinks.
- images:   perceptual hashes with a size/entropy filter, provenance metadata.
- ocr:      tesseract wrapper and ad-field parsing (advertiser, CTA, library id, domains).
- video:    frame sampling, ad-region crop, frame hashes, on-screen text, per-file cache.
- coverage: coverage table of feature types x items.

All parsing is local: no network access, no ML models, nothing from the data is executed.
"""
