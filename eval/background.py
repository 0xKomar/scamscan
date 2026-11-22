"""Background "always common" values: build the list, and load it into the engine.

  .venv/bin/python -I eval/background.py build FEATURES_DIR [FEATURES_DIR ...] --out FILE
        [--min-pages N] [--min-share S] [--exclude-label phish]
  .venv/bin/python -I eval/background.py run FILE -- build --features DIR --out DIR ...

`build` counts, per feature type scored by config/relations.toml, in how many
background pages each value occurs, and keeps values seen in at least
max(N, S * pages) of them. The result maps feature type -> sorted values, plus
a `_meta` block (sources, thresholds, page counts).

`run` is a proposal harness: it wraps `python -m ftf.run` and makes
Corpus.is_common also return True for values in FILE (so they are listed as
"common, ignored" and never scored), without editing ftf/graph.py. Host values
are shared across host feature types (a host common in page code is also
common as a HAR or third-party host).
"""

from __future__ import annotations

import collections
import glob
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

HOST_ALIASES = ("referenced_host", "har_host", "third_party_host", "cloaker_domain")
# page_reg_domain lists hosting platforms; their tenants' full host names stay scored
# Never listed: identifiers. A value of these families seen on many pages means one
# owner runs many pages (a GA id on 20 phishing pages is one operator), which is
# exactly the evidence the engine exists to find, not a generic value.
SKIP_FAMILIES = {
    "same_landing",
    "tracker_campaign",
    "ad_account",
    "operator_account",
    "shared_domain",
    "ad_creative",
    "same_offer",
}
SKIP_TYPES = {"page_domain", "page_reg_domain", "ad_library_id"}
# ...except form plugin defaults (Gravity Forms, Shopify, Contact Form 7), which sit in
# operator_account but are the same on every site using the plugin
ALLOW_TYPES = {"hidden_field_value"}
# A registered domain under which BENIGN background pages use at least this many
# distinct hosts is a hosting platform (blogspot.*, github.io ...): its tenants are
# unrelated. Phishing pages are not counted: an attacker domain with many
# subdomains (seen in PhreshPhish) is one operator, i.e. evidence. Blogger's
# country domains are one platform, so one qualifying blogspot.* adds all seen.
MULTI_TENANT_MIN_HOSTS = 3


def load_background(path: str) -> dict[str, set[str]]:
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    bg = {t: set(v) for t, v in raw.items() if not t.startswith("_")}
    hosts = set().union(*(bg.get(t, set()) for t in HOST_ALIASES))
    for t in HOST_ALIASES:
        bg[t] = bg.get(t, set()) | hosts
    return bg


def install(path: str) -> dict[str, set[str]]:
    """Patch ftf.graph.Corpus so background values count as common."""
    from ftf import graph

    bg = load_background(path)
    original = graph.Corpus.is_common

    def is_common(self, t: str, v: str) -> bool:
        return v in bg.get(t, ()) or original(self, t, v)

    graph.Corpus.is_common = is_common
    return bg


def build(dirs: list[str], out: str, min_pages: int, min_share: float, exclude_label: str | None) -> None:
    from ftf.graph import Config

    cfg = Config.load(os.path.join(ROOT, "config", "relations.toml"))
    scored = ({t for t, f in cfg.type_to_family.items() if f not in SKIP_FAMILIES} | ALLOW_TYPES) - SKIP_TYPES
    hosts_of, all_reg = collections.defaultdict(set), set()
    df: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    n, by_label = 0, collections.Counter()
    for d in dirs:
        for path in glob.glob(os.path.join(d, "*.json")):
            with open(path, encoding="utf-8") as fh:
                rec = json.load(fh)
            label = (rec.get("extra") or {}).get("label")
            feats = rec.get("features", {})
            if label != "phish":
                for rd in feats.get("page_reg_domain", []):
                    hosts_of[rd].update(feats.get("page_domain", []))
            all_reg.update(feats.get("page_reg_domain", []))
            if exclude_label and label == exclude_label:
                continue
            n += 1
            by_label[label] += 1
            for t, vals in rec.get("features", {}).items():
                if t in scored:
                    df[t].update(set(vals))
    limit = max(min_pages, math.ceil(min_share * n))
    result = {t: sorted(v for v, c in cnt.items() if c >= limit) for t, cnt in sorted(df.items())}
    result = {t: v for t, v in result.items() if v}
    tenants = {rd for rd, h in hosts_of.items() if len(h) >= MULTI_TENANT_MIN_HOSTS}
    if any(rd.startswith("blogspot.") for rd in tenants):
        tenants |= {rd for rd in all_reg if rd.startswith("blogspot.")}
    result["page_reg_domain"] = sorted(tenants)
    result["_meta"] = dict(
        sources=dirs,
        pages=n,
        pages_by_label=dict(by_label),
        min_pages=min_pages,
        min_share=min_share,
        limit=limit,
        excluded_label=exclude_label,
        values_per_type={t: len(v) for t, v in result.items() if not t.startswith("_")},
    )
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    print(
        f"{n} background pages, limit {limit}: "
        f"{sum(len(v) for t, v in result.items() if not t.startswith('_'))} values in {len(result) - 1} types -> {out}"
    )


def main() -> None:
    if sys.argv[1] == "build":
        import argparse

        p = argparse.ArgumentParser()
        p.add_argument("cmd")
        p.add_argument("dirs", nargs="+")
        p.add_argument("--out", required=True)
        p.add_argument("--min-pages", type=int, default=20)
        p.add_argument("--min-share", type=float, default=0.005)
        p.add_argument("--exclude-label")
        a = p.parse_args()
        build(a.dirs, a.out, a.min_pages, a.min_share, a.exclude_label)
    elif sys.argv[1] == "run":
        install(sys.argv[2])
        from ftf import run

        sys.argv = ["ftf.run"] + sys.argv[sys.argv.index("--") + 1 :]
        run.main()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
