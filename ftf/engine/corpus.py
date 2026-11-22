"""The corpus: items indexed for scoring, with value frequency counted in independent sources (rarity, common values)."""

from __future__ import annotations

import collections
import copy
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
        self._normalise(items)
        self.visual_pool: list = []  # set by the builder: (kind, pHash, dHash, cluster) per corpus image
        # How widely a value is used, counted in independent sources (advertiser page, posting
        # account, else site) when scoring.source_keys is set, else in items. One prolific
        # campaign with 40 ads on its own domain does not make that domain "common"; a URL
        # shortener used by 40 unrelated advertisers does.
        self._df_sets: dict[str, dict[str, set[str]]] = collections.defaultdict(dict)
        self._sources: set[str] = set()
        for it in items:
            src = self._source(it)
            self._sources.add(src)
            for t, vals in it.features.items():
                per = self._df_sets[t]
                for v in vals:
                    per.setdefault(v, set()).add(src)
        self.df: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for t, per in self._df_sets.items():
            self.df[t].update({v: len(srcs) for v, srcs in per.items()})
        self._set_limits()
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

    def _normalise(self, items: list[Item]) -> None:
        """Per-item value clean-up, the same for a built corpus and for items added later."""
        cfg = self.cfg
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

    def _source(self, it: Item) -> str:
        """The independent source an item counts for in value frequencies."""
        for k in self.cfg.scoring.get("source_keys") or []:
            vals = it.features.get(k)
            if vals:
                return f"{k}={min(vals)}"
        # re-captures of one page (same site, same title) are one source, so a duplicate does not
        # double the frequency of everything it carries
        site = sorted(it.features.get("page_reg_domain", ()))
        title = " ".join(it.title.lower().split())
        if self.cfg.scoring.get("dedup_sources") and site and len(title) >= 8:
            return f"dup={site[0]}|{title[:120]}"
        return f"item={it.id}"

    def _set_limits(self) -> None:
        cfg = self.cfg
        share = cfg.scoring["over_correlation_share"]
        min_items = cfg.scoring["over_correlation_min_items"]
        # limits and rarity are relative to the number of independent sources (= items when unset)
        self.n_sources = len(self._sources) or 1
        self.common_limit = min(
            max(min_items, math.ceil(share * self.n_sources)), cfg.scoring.get("over_correlation_max_items", 10**9)
        )

    def extend(self, new_items: list[Item]) -> Corpus:
        """This corpus with new items added, without rebuilding it (for assigning new material).

        Value frequencies, limits and rarity include the new items, as in a rebuild; the corpus' own
        items and structures are shared, not copied (copy-on-write for the touched values). Text
        vectors of the new items use the corpus term frequencies (Similarities.extend). Visual cluster
        ids must be attached first (items.attach_visual_ids).
        """
        out = copy.copy(self)
        out._normalise(new_items)
        out.items = {**self.items, **{it.id: it for it in new_items}}
        out.n = len(out.items)
        out._sources = set(self._sources)
        out._df_sets = dict(self._df_sets)
        out.df = collections.defaultdict(collections.Counter, self.df)
        copied: set[str] = set()
        for it in new_items:
            src = out._source(it)
            out._sources.add(src)
            for t, vals in it.features.items():
                if t not in copied:
                    out._df_sets[t] = dict(out._df_sets.get(t, {}))
                    out.df[t] = collections.Counter(out.df.get(t, {}))
                    copied.add(t)
                per = out._df_sets[t]
                for v in vals:
                    per[v] = per.get(v, set()) | {src}
                    out.df[t][v] = len(per[v])
        out._set_limits()
        out._common_memo = {}
        out.sim = self.sim.extend(new_items)
        return out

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
