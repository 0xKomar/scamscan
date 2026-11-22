"""The corpus: items indexed for scoring, with value frequency counted in independent sources (rarity, common values)."""

from __future__ import annotations

import collections
import json
import math
import os
import re

from ftf.engine.config import VISUAL_TYPES, Config, Family
from ftf.engine.items import Item
from ftf.engine.similarity import Similarities

_PLACEHOLDER = re.compile(r"^\s*(0+|-+|null|none|undefined|nan|n/a|\{\{?[^}]*\}\}?|\[[^\]]*\]|x+)\s*$", re.I)


class Corpus:
    def __init__(self, items: list[Item], cfg: Config):
        self.cfg = cfg
        self._common_memo: dict[tuple[str, str], bool] = {}  # frequencies are fixed once the corpus is built
        self.items = {it.id: it for it in items}
        self.n = len(items)
        # Placeholder ids (binom_user_id="0", "{clickid}", "null") are not identities: one such value
        # linked 84 unrelated pages in PhreshPhish because identifiers are never treated as common.
        id_types = {t for t, f in cfg.type_to_family.items() if cfg.families[f].identifier}
        for it in items:
            for t in id_types & set(it.features):
                it.features[t] = {v for v in it.features[t] if not _PLACEHOLDER.match(v.split("=", 1)[-1])}
                if not it.features[t]:
                    del it.features[t]
        # Name-like values compared in a compact form (accents, case, spaces and punctuation removed),
        # so "Pio tr Kuczynski" and "Piotr Kuczyński" are one value.
        compact = set(cfg.scoring.get("compact_values", ()))
        if compact:
            from ftf.narrative import fold

            for it in items:
                for t in compact & set(it.features):
                    it.features[t] = {re.sub(r"[^0-9a-z]", "", fold(v)) or v for v in it.features[t]}
        # How widely a value is used, counted in independent sources (advertiser page, posting
        # account, else site) when scoring.source_keys is set, else in items. One prolific
        # campaign with 40 ads on its own domain does not make that domain "common"; a URL
        # shortener used by 40 unrelated advertisers does.
        source_keys = cfg.scoring.get("source_keys") or []

        dedup = bool(cfg.scoring.get("dedup_sources"))

        def source(it: Item) -> str:
            for k in source_keys:
                vals = it.features.get(k)
                if vals:
                    return f"{k}={min(vals)}"
            # re-captures of one page (same site, same title) are one source, so a duplicate does not
            # double the frequency of everything it carries
            site = sorted(it.features.get("page_reg_domain", ()))
            title = " ".join(it.title.lower().split())
            if dedup and site and len(title) >= 8:
                return f"dup={site[0]}|{title[:120]}"
            return f"item={it.id}"

        df_sets: dict[str, dict[str, set]] = collections.defaultdict(lambda: collections.defaultdict(set))
        sources = set()
        for it in items:
            src = source(it)
            sources.add(src)
            for t, vals in it.features.items():
                for v in vals:
                    df_sets[t][v].add(src)
        self.df: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for t, per in df_sets.items():
            self.df[t].update({v: len(srcs) for v, srcs in per.items()})
        share = cfg.scoring["over_correlation_share"]
        min_items = cfg.scoring["over_correlation_min_items"]
        # limits and rarity are relative to the number of independent sources (= items when unset)
        self.n_sources = len(sources) or 1
        self.common_limit = min(
            max(min_items, math.ceil(share * self.n_sources)), cfg.scoring.get("over_correlation_max_items", 10**9)
        )
        self.judged: dict[tuple[str, str], float] = {}  # filled by ftf.judge when enabled
        self.sim = Similarities(
            items, int(cfg.scoring.get("text_containment_min_words", 0)), bool(cfg.scoring.get("text_stemming", False))
        )
        self.background: dict[str, set[str]] = {}
        bg = cfg.scoring.get("background_common")
        if bg:
            path = bg if os.path.isabs(bg) else os.path.join(os.path.dirname(cfg.path), "..", bg)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    self.background = {t: set(v) for t, v in json.load(fh).items() if not t.startswith("_")}
        self.unmapped = sorted(
            {t for it in items for t in it.features}
            - set(cfg.type_to_family)
            - set(VISUAL_TYPES)
            - {"har_host_all", "asset_sha256_library", "server_ip_shared_infra", "_errors"}
        )

    def _family(self, t: str) -> Family | None:
        return self.cfg.families.get(self.cfg.type_to_family.get(t, ""))

    def is_common(self, t: str, v: str) -> bool:
        key = (t, v)
        hit = self._common_memo.get(key)
        if hit is None:
            hit = self._is_common(t, v)
            self._common_memo[key] = hit
        return hit

    def _is_common(self, t: str, v: str) -> bool:
        fam = self._family(t)
        if fam is not None and (fam.exempt_from_common or fam.identifier):
            return False
        if v in self.background.get(t, ()):
            return True
        return self.df[t][v] >= self.common_limit

    def rarity(self, t: str, v: str) -> float:
        d = self.df[t][v]
        if d <= 0 or self.is_common(t, v):
            return 0.0
        fam = self._family(t)
        if fam is not None and fam.identifier:
            # a page id shared by 200 ads means one prolific owner, not a generic value
            return 1.0
        n = self.n_sources
        if n <= 2:
            return 1.0
        return max(0.0, min(1.0, math.log(n / d) / math.log(n / 2)))
