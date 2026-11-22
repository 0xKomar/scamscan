"""Benchmark: our evidence-graph engine against naive, single-modality and published clustering baselines.

  .venv/bin/python -I eval/benchmark.py [--datasets ext,sample,synth,disc,purino,netlab,pp,meta_pl,...]
        [--methods ours_default,ours_full,naive_domain,...] [--out eval/benchmark_report.md]
        [--json FILE] [--scratch DIR] [--organizer-data DIR] [--max-items 6000] [--no-unseen]

Datasets. Built-in: the seven sets of eval/ablation_all.py (same files, same preprocessing), plus every
folder data/eval/<source>/ that has features/*.json and labels.json. A new folder needs no code change:
labels.json = {"label_source": ..., "domain": "relevant"|"off-topic", "items": {id: {type: label}}}; each
label type with at least one shared label becomes a truth column (collation/page/campaign -> campaign
level, operator -> operator, family/kit/tooling -> tooling; override with "levels": {type: level}).
Optional keys: "circular": {type: [method, ...]}, "negatives": [ids], "synthetic": true.

Protocol. Every truth column is split 2-fold by whole label groups (hash of the label; unlabelled items
by hash of the id). Every method clusters each half on its own (the engine builds its corpus from that
half only). Threshold baselines are tuned on the other half (max pairwise F1) = "tuned"; the best single
setting on the pooled evaluation = "oracle" (upper bound, not a fair result). Metrics are computed on
the pooled partition of both halves. Similarity matrices for the baselines are computed once on the
whole set (TF-IDF IDF is fitted on all items, unsupervised).

Unseen-campaign test (campaign/tooling/operator columns): for each half H, the other half minus one
probe item per multi-item group is the reference; queries = items of H (truly new) + the probes (known).
The engine uses ablation_all.assign; baselines attach to the cluster of the most similar reference item
that passes their link rule, otherwise "new".

Circular labels are detected automatically (a label value equal to a feature value a method uses, or an
advertiser-page id that determines the label) and listed per method; columns with any circular method go
to separate sections, never the headline. Datasets are "relevant" (Polish scam ads and landing pages) or
"off-domain"; the headline uses relevant, non-circular, non-negatives-only columns.

Nothing in ftf/ or config/ is modified. No ML models; scikit-learn / scipy / numpy only.
"""

from __future__ import annotations

import argparse
import collections
import copy
import datetime as dt
import hashlib
import itertools
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial.distance import squareform
from sklearn.cluster import DBSCAN
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import adjusted_rand_score

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from eval.ablation_all import Variant  # noqa: E402
from eval.ablation_all import assign as engine_assign  # noqa: E402
from eval.ablation_all import graph as engine_graph  # noqa: E402
from ftf.graph import (  # noqa: E402
    VISUAL_TYPES,
    Config,
    Corpus,
    enrich_generic,
    enrich_with_rdap,
    load_items,
    merge_visual_hashes,
    tag_shingles,
)

CFG_PATHS = {
    "ours_default": os.path.join(ROOT, "config", "relations.toml"),
    "ours_full": os.path.join(ROOT, "config", "relations_full.toml"),
}
sys.path.insert(0, os.path.join(ROOT, "eval"))
from eval_paths import eval_paths  # noqa: E402  ($FTF_EVAL_DATA, default <repo>/data/eval)
PAGE_TYPES = {"ad_library_page_id", "social_account"}
LEVEL_OF = {
    "collation": "campaign",
    "page": "campaign",
    "campaign": "campaign",
    "operator": "operator",
    "family": "tooling",
    "kit": "tooling",
    "tooling": "tooling",
}
OFF_DOMAIN_HINTS = ("phresh", "purino", "netlab", "dynapd", "phish", "kit")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def h32(s: str) -> int:
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16)


def norm_label(v) -> str:
    return re.sub(r"^[a-z_]{1,12}:", "", str(v)).strip().lower()


# ================================================================ datasets


@dataclass
class Truth:
    key: str  # column name, e.g. "campaign" or "collation"
    level: str  # engine level the column is compared with
    labels: dict  # id -> label or None (None = not scored)
    source: str  # where the labels come from
    circular: dict = field(default_factory=dict)  # method -> reason
    negatives_only: bool = False  # no campaign truth: only precision / false links mean something
    note: str = ""


@dataclass
class BenchSet:
    name: str
    items: list  # enriched Items, visual hashes NOT merged yet
    truths: list
    domain: str  # "relevant" | "off-domain"
    synthetic: bool = False
    negatives: set = field(default_factory=set)  # ids that must never share a group with the others
    note: str = ""


def _strip_visual(items):
    for it in items:
        it.features.pop("visual_phash", None)
        it.features.pop("visual_reuse", None)


def load_ext(sc, data_root):
    P = eval_paths(sc)
    items = load_items(P["ext"])
    enrich_with_rdap(items, P["rdap"])
    enrich_generic(items, None)
    exp = json.loads(Path(P["expected"]).read_text(encoding="utf-8"))["items"]

    def lab(lv):
        return {it.id: (None if it.id not in exp or exp[it.id].get("unsure") else exp[it.id][lv]) for it in items}

    src = (
        "hand-written expected grouping (data/eval/external/expected_grouping.json), fixed before the first "
        "scoring; 29 'unsure' materials excluded. The engine's weights were later tuned on this set."
    )
    neg = {i for i, x in exp.items() if str(x.get("bucket")) in ("3", "4")}
    return BenchSet(
        "ext",
        items,
        [Truth("campaign", "campaign", lab("campaign"), src), Truth("operator", "operator", lab("operator"), src)],
        "relevant",
        negatives=neg,
        note="113 archive captures (organizer + urlscan pivots + phishing + genuine)",
    )


def load_sample(sc, data_root):
    P = eval_paths(sc)
    items = load_items(os.path.join(ROOT, "out/features"))
    enrich_with_rdap(items, P["rdap"])
    enrich_generic(items, data_root)
    tr = json.loads(Path(os.path.join(ROOT, "eval/truth.json")).read_text(encoding="utf-8"))
    return BenchSet(
        "sample",
        items,
        [
            Truth("campaign", "campaign", tr["campaign"]["manual"], "organizer grouping, manual (eval/truth.json)"),
            Truth(
                "campaign_by_ids",
                "campaign",
                tr["campaign"]["by_identifiers"],
                "eval/truth.json 'by_identifiers': split where tracker campaign ids differ",
                circular={
                    "ours_default": "labels follow tracker campaign ids (campaign_id family)",
                    "ours_full": "labels follow tracker campaign ids (tracker_campaign family)",
                },
            ),
            Truth("tooling", "tooling", tr["tooling"]["manual"], "manual tooling grouping (eval/truth.json)"),
        ],
        "relevant",
        note="13 organizer materials, 8 campaigns: tiny",
    )


def load_synth(sc, data_root):
    P = eval_paths(sc)
    tr = json.loads(Path(os.path.join(ROOT, "eval/truth.json")).read_text(encoding="utf-8"))
    man = json.loads(Path(os.path.join(P["synth"], "manifest.json")).read_text(encoding="utf-8"))["items"]
    orig = load_items(os.path.join(ROOT, "out/features"))
    syn = {it.id: it for it in load_items(os.path.join(P["synth"], "records"))}
    items = orig + [syn[m["id"]] for m in man]
    enrich_with_rdap(items, P["rdap"])
    enrich_generic(items, None)
    truths = []
    for key, t in (("campaign", tr["campaign"]["manual"]), ("tooling", tr["tooling"]["manual"])):
        lab = {i: t.get(i) for i in (it.id for it in orig)}
        for m in man:
            lab[m["id"]] = t.get(m["origin"]) if m["expected"] == "attach" and m.get("origin") else "new:" + m["id"]
        truths.append(
            Truth(
                key,
                key,
                lab,
                "by construction (eval/synth.py): a perturbed copy keeps its origin's "
                "label, negatives and decoys-as-new get their own label",
            )
        )
    return BenchSet(
        "synth",
        items,
        truths,
        "relevant",
        synthetic=True,
        note="13 organizer materials + 275 perturbations; operators were written knowing the engine's families",
    )


def load_disc(sc, data_root):
    items = load_items(os.path.join(ROOT, "data/discover/features"))
    col, page = {}, {}
    for it in items:
        ids = it.features.get("ad_library_id", set())
        c = sorted(v for v in ids if v.startswith("collation:"))
        col[it.id] = c[0] if c else "solo:" + it.id
        rest = ids - set(c)  # label hygiene: the engine must not see Meta's collation id
        if rest:
            it.features["ad_library_id"] = rest
        else:
            it.features.pop("ad_library_id", None)
        page[it.id] = min(it.features.get("ad_library_page_id", {None}) - {None}, default=None)
    enrich_generic(items, None)
    return BenchSet(
        "disc",
        items,
        [
            Truth(
                "collation",
                "campaign",
                col,
                "Meta's own collation id (same creative and text, several versions); removed from the engine's "
                "features. Narrow label: different collations can be one campaign, so precision is a lower bound.",
                note="ads without a collation id form their own group",
            ),
            Truth("page", "campaign", page, "Meta advertiser page id (weak label)"),
        ],
        "relevant",
        note="351 live Meta Ad Library ads (Polish queries), no landing pages",
    )


def load_purino(sc, data_root):
    P = eval_paths(sc)
    from eval.datasets_eval import load as dload

    items, extras = dload([os.path.join(P["ds"], "purino_feats")], None, set(), None, None, set())
    enrich_generic(items, None)
    lab = {it.id: extras[it.id].get("label") for it in items}
    page = {
        it.id: (
            min(it.features.get("ad_library_page_id", {None}) - {None}, default=None) if lab[it.id] == "scam" else None
        )
        for it in items
    }
    return BenchSet(
        "purino",
        items,
        [Truth("page", "campaign", page, "advertiser page id, scam ads only (hf:Purino/scam-ads-detection-dataset)")],
        "off-domain",
        negatives={i for i, lb in lab.items() if lb != "scam"},
        note="1,010 scam ads (labelled) + 2,695 synthetic non-scam ads (in the corpus, not scored)",
    )


def load_netlab(sc, data_root):
    P = eval_paths(sc)
    from eval.datasets_eval import load as dload

    items, extras = dload([os.path.join(P["ds"], "netlab60")], None, set(), None, None, set())
    enrich_generic(items, None)
    page = {it.id: min(it.features.get("ad_library_page_id", {None}) - {None}, default=None) for it in items}
    case = {it.id: extras[it.id].get("case") for it in items}
    return BenchSet(
        "netlab",
        items,
        [
            Truth("page", "campaign", page, "advertiser page id (netlab-ufrj, Brazil)"),
            Truth("case", "campaign", case, "NetLab case study the ad was collected for"),
        ],
        "off-domain",
        note="4,767 Brazilian ads capped at 60 per page; no text, no images",
    )


def load_pp(sc, data_root):
    P = eval_paths(sc)
    from eval.datasets_eval import load as dload

    html_root = os.path.join(ROOT, "data/phreshphish/html")
    items, extras = dload([os.path.join(P["ds"], "pp_eval")], html_root, set(), None, 4, {1})
    enrich_generic(items, html_root)
    lab = {it.id: ("dom:" + (it.domain or it.id)) if extras[it.id].get("label") == "benign" else None for it in items}
    return BenchSet(
        "pp",
        items,
        [
            Truth(
                "benign_site",
                "campaign",
                lab,
                "PhreshPhish class label; benign pages labelled by their registered domain, "
                "phishing pages unlabelled (no campaign labels exist)",
                circular={"naive_domain": "labels are the registered domain"},
                negatives_only=True,
            )
        ],
        "off-domain",
        negatives={i for i, lb in lab.items() if lb is None},
        note="1,762 pages (hashed half of the eval split); benign vs phishing only",
    )


def load_folder(path, name):
    lj = json.loads(Path(os.path.join(path, "labels.json")).read_text(encoding="utf-8"))
    per = lj.get("items", lj)
    per = {k: v for k, v in per.items() if isinstance(v, dict)}
    items = load_items(os.path.join(path, "features"))
    rdap = next(
        (os.path.join(path, f) for f in sorted(os.listdir(path)) if f.startswith("rdap") and f.endswith(".json")), None
    )
    enrich_with_rdap(items, rdap)
    enrich_generic(items, path)
    ids = {it.id for it in items}
    src = lj.get("label_source", "not stated")
    src = json.dumps(src, ensure_ascii=False) if not isinstance(src, str) else src
    levels = {**LEVEL_OF, **lj.get("levels", {})}
    types = sorted({t for v in per.values() for t in v})
    truths, skipped = [], []
    for t in types:
        if t not in levels:
            skipped.append(t)
            continue
        lab = {i: (per.get(i, {}).get(t)) for i in ids}
        cnt = collections.Counter(v for v in lab.values() if v is not None)
        if not cnt or max(cnt.values()) < 2:
            skipped.append(t)
            continue
        circ = dict.fromkeys(lj.get("circular", {}).get(t) or [], "declared in labels.json")
        note = "narrow label (same creative), precision is a lower bound" if t == "collation" else ""
        truths.append(Truth(t, levels[t], lab, f"{src}", circular=circ, note=note))
    dom = lj.get("domain")
    if dom is None:
        dom = "off-domain" if any(h in name.lower() for h in OFF_DOMAIN_HINTS) else "relevant"
    dom = "relevant" if dom == "relevant" else "off-domain"
    return BenchSet(
        name,
        items,
        truths,
        dom,
        synthetic=bool(lj.get("synthetic")),
        negatives=set(lj.get("negatives", [])),
        note=f"data/eval/{name}" + (f"; label types not scored: {', '.join(skipped)}" if skipped else ""),
    )


BUILTIN = {
    "ext": load_ext,
    "sample": load_sample,
    "synth": load_synth,
    "disc": load_disc,
    "purino": load_purino,
    "netlab": load_netlab,
    "pp": load_pp,
}


def discover_folders(base):
    if not os.path.isdir(base):
        return {}
    return {
        d: os.path.join(base, d)
        for d in sorted(os.listdir(base))
        if os.path.isfile(os.path.join(base, d, "labels.json")) and os.path.isdir(os.path.join(base, d, "features"))
    }


def cap_items(bs: BenchSet, max_items: int):
    """Deterministic subsample keeping whole groups of the first truth column."""
    if len(bs.items) <= max_items:
        return
    lab = bs.truths[0].labels if bs.truths else {}

    def key(it):
        return h32(str(lab.get(it.id)) if lab.get(it.id) is not None else it.id)

    keep = sorted(bs.items, key=key)[:max_items]
    log(f"  {bs.name}: capped {len(bs.items)} -> {len(keep)} items (whole label groups)")
    bs.note += f"; capped to {len(keep)} of {len(bs.items)} items"
    bs.items = keep


# ================================================================ circularity


def method_types(cfgs) -> dict:
    t = {k: set(c.type_to_family) for k, c in cfgs.items()}
    t.update(naive_domain={"page_reg_domain", "page_domain"}, naive_page=set(PAGE_TYPES), naive_title={"title"})
    naive = t["naive_domain"] | t["naive_page"] | t["naive_title"]
    t.update(union=naive, drew_moore=naive)
    return t


def detect_circular(bs: BenchSet, cfgs):
    """Flag a method when the label equals a feature value it uses for >= 80% of labelled items,
    or when an advertiser-page / account id determines the label (purity >= 0.98)."""
    mt = method_types(cfgs)
    for tr in bs.truths:
        labelled = [it for it in bs.items if tr.labels.get(it.id) is not None]
        if not labelled:
            continue
        hit = collections.Counter()
        for it in labelled:
            lv = norm_label(tr.labels[it.id])
            vals = {t for t, vs in it.features.items() if any(norm_label(v) == lv for v in vs)}
            if it.domain and norm_label(it.domain) == lv:
                vals.add("page_reg_domain")
            if it.title and it.title.strip().lower() == lv:
                vals.add("title")
            hit.update(vals)
        reasons = {
            t: f"label = {t} value for {n / len(labelled):.0%} of materials"
            for t, n in hit.items()
            if n >= 0.8 * len(labelled)
        }
        for t in PAGE_TYPES:
            vals = collections.defaultdict(collections.Counter)
            for it in labelled:
                for v in it.features.get(t, ()):
                    vals[v][tr.labels[it.id]] += 1
            cov = sum(1 for it in labelled if it.features.get(t))
            if cov < 0.8 * len(labelled) or t in reasons:
                continue
            pure = sum(c.most_common(1)[0][1] for c in vals.values()) / max(
                sum(sum(c.values()) for c in vals.values()), 1
            )
            if pure >= 0.98 and len(vals) < 0.9 * len(labelled):
                reasons[t] = f"{t} determines the label (purity {pure:.2f})"
        for t, why in reasons.items():
            for m, types in mt.items():
                if t in types and m not in tr.circular:
                    tr.circular[m] = why


# ================================================================ modality matrices (whole set)


def _hv(v, key):
    """Visual hash field from a plain dict (older engine) or a VisualHash model (newer engine)."""
    return v.get(key) if isinstance(v, dict) else getattr(v, key, None)


class Mods:
    """Dense item x item similarity / link matrices, computed once per dataset."""

    def __init__(self, items):
        self.items = items
        self.ids = [it.id for it in items]
        self.n = len(items)
        self.cost = {}
        self._c = {}

    def get(self, name):
        if name not in self._c:
            t = time.time()
            self._c[name] = getattr(self, "_" + name)()
            self.cost[name] = time.time() - t
        return self._c[name]

    def _eq_from_values(self, vals):
        rows, cols, index = [], [], {}
        for i, vs in enumerate(vals):
            for v in vs:
                rows.append(i)
                cols.append(index.setdefault(v, len(index)))
        avail = np.array([bool(v) for v in vals])
        if not index:
            return np.zeros((self.n, self.n), bool), avail
        m = csr_matrix((np.ones(len(rows), np.float32), (rows, cols)), shape=(self.n, len(index)))
        eq = (m @ m.T).toarray() > 0
        np.fill_diagonal(eq, True)
        return eq, avail

    def _domain(self):
        return self._eq_from_values([{it.domain} if it.domain else set() for it in self.items])

    def _page(self):
        return self._eq_from_values(
            [{f"{t}={v}" for t in PAGE_TYPES for v in it.features.get(t, ())} for it in self.items]
        )

    def _title(self):
        return self._eq_from_values(
            [{re.sub(r"\s+", " ", it.title.strip().lower())} if it.title.strip() else set() for it in self.items]
        )

    def _text(self):
        has = np.array([len(it.text) > 50 for it in self.items])
        s = np.zeros((self.n, self.n), np.float32)
        idx = np.flatnonzero(has)
        if len(idx) > 1:
            vec = TfidfVectorizer(token_pattern=r"(?u)\b\w\w\w+\b", ngram_range=(1, 2), sublinear_tf=True)
            x = vec.fit_transform([self.items[i].text for i in idx])
            s[np.ix_(idx, idx)] = (x @ x.T).toarray()
        np.fill_diagonal(s, 1.0)
        return np.clip(s, 0, 1), has

    def _visual(self):
        """Item-level image distance: min over image pairs of max(pHash, dHash) Hamming distance
        (pHash-only records: 2 x pHash). Link = both distances <= 12 (pHash <= 6 without dHash), as the engine."""
        owner, ph, dh, hasd = [], [], [], []
        for n, it in enumerate(self.items):
            if it.visual_hashes:
                for v in it.visual_hashes:
                    p_, d_ = _hv(v, "phash"), _hv(v, "dhash")
                    if p_:
                        owner.append(n)
                        ph.append(int(p_, 16))
                        dh.append(int(d_, 16) if d_ else 0)
                        hasd.append(bool(d_))
            else:
                for t in VISUAL_TYPES:
                    for hx in it.features.get(t, ()):
                        owner.append(n)
                        ph.append(int(hx, 16))
                        dh.append(0)
                        hasd.append(False)
        dist = np.full((self.n, self.n), 64, np.int16)
        avail = np.zeros(self.n, bool)
        if owner:
            owner = np.array(owner)
            avail[owner] = True
            ph, dh, hasd = np.array(ph, np.uint64), np.array(dh, np.uint64), np.array(hasd)
            order = np.argsort(owner, kind="stable")
            owner, ph, dh, hasd = owner[order], ph[order], dh[order], hasd[order]
            starts = np.flatnonzero(np.r_[True, owner[1:] != owner[:-1]])
            items_with = owner[starts]
            ends = np.r_[starts[1:], len(ph)]
            red = np.empty((len(starts), len(starts)), np.int16)
            step = 512  # item groups per chunk: memory stays O(chunk x hashes)
            for g0 in range(0, len(starts), step):
                g1 = min(g0 + step, len(starts))
                a, b = starts[g0], ends[g1 - 1]
                dp = np.bitwise_count(ph[a:b, None] ^ ph[None, :]).astype(np.int16)
                dd = np.bitwise_count(dh[a:b, None] ^ dh[None, :]).astype(np.int16)
                both = hasd[a:b, None] & hasd[None, :]
                hd = np.where(both, np.maximum(dp, dd), 2 * dp)
                hd = np.minimum.reduceat(hd, starts, axis=1)
                red[g0:g1] = np.minimum.reduceat(hd, starts[g0:g1] - a, axis=0)
            dist[np.ix_(items_with, items_with)] = red
        np.fill_diagonal(dist, 0)
        return dist, avail

    def _vis_sim(self):
        dist, avail = self.get("visual")
        return np.clip(1.0 - dist.astype(np.float32) / 32.0, 0, 1), avail

    def _dom(self):
        sh = [tag_shingles(it.tags) if it.tags else set() for it in self.items]
        avail = np.array([bool(s) for s in sh])
        s = np.zeros((self.n, self.n), np.float32)
        rows, cols, index = [], [], {}
        for i, vs in enumerate(sh):
            for v in vs:
                rows.append(i)
                cols.append(index.setdefault(v, len(index)))
        if index:
            m = csr_matrix((np.ones(len(rows), np.float32), (rows, cols)), shape=(self.n, len(index)))
            inter = (m @ m.T).toarray()
            size = np.array([len(x) for x in sh], np.float32)
            union = size[:, None] + size[None, :] - inter
            s = np.where(union > 0, inter / np.maximum(union, 1), 0).astype(np.float32)
        np.fill_diagonal(s, 1.0)
        return s, avail

    def _tlsh(self):
        from ftf.generic import tlsh_similarity

        idx = [n for n, it in enumerate(self.items) if it.html_tlsh]
        avail = np.zeros(self.n, bool)
        avail[idx] = True
        s = np.zeros((self.n, self.n), np.float32)
        for a, b in itertools.combinations(idx, 2):
            v = tlsh_similarity(self.items[a].html_tlsh, self.items[b].html_tlsh) or 0.0
            s[a, b] = s[b, a] = v
        np.fill_diagonal(s, 1.0)
        return s, avail


# ================================================================ clustering helpers


def comps(adj: np.ndarray) -> np.ndarray:
    if adj.shape[0] == 0:
        return np.zeros(0, int)
    return connected_components(csr_matrix(adj), directed=False)[1]


def avg_linkage(dist: np.ndarray):
    if dist.shape[0] < 2:
        return None
    d = dist.astype(np.float64, copy=True)
    np.fill_diagonal(d, 0)
    return linkage(squareform(d, checks=False), "average")


def cut(z, n, t):
    return np.zeros(n, int) if z is None else fcluster(z, t, "distance")


# ================================================================ methods


class Method:
    name = ""
    desc = ""
    mods: tuple = ()
    tuned = False

    def grid(self, M):
        return [{}]

    def cluster_grid(self, M, idx, grid):
        """labels per grid point for the items idx (indices into M)."""
        return [comps(self.link(M, idx, idx, p)) for p in grid]

    def link(self, M, qi, ri, p):
        raise NotImplementedError

    def score(self, M, qi, ri, p):
        return self.link(M, qi, ri, p).astype(np.float32)


class Naive(Method):
    def __init__(self, name, mod, desc):
        self.name, self.mods, self.desc = name, (mod,), desc

    def link(self, M, qi, ri, p):
        eq, avail = M.get(self.mods[0])
        return eq[np.ix_(qi, ri)] & avail[qi][:, None] & avail[ri][None, :]


class Visual(Method):
    name, mods = "visual", ("visual",)
    desc = "pHash/dHash near-duplicate images (both <= 12), connected components"

    def link(self, M, qi, ri, p):
        dist, avail = M.get("visual")
        return (dist[np.ix_(qi, ri)] <= 12) & avail[qi][:, None] & avail[ri][None, :]

    def score(self, M, qi, ri, p):
        return M.get("vis_sim")[0][np.ix_(qi, ri)]


class TextAgglo(Method):
    name, mods, tuned = "text_agglo", ("text",), True
    desc = "TF-IDF (1-2 grams) cosine, average-linkage agglomerative, distance threshold t"

    def grid(self, M):
        return [{"t": t} for t in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)]

    def cluster_grid(self, M, idx, grid):
        s, has = M.get("text")
        d = 1.0 - s[np.ix_(idx, idx)]
        hi = has[idx]
        d[~hi, :] = 1.0
        d[:, ~hi] = 1.0
        z = avg_linkage(d)
        return [cut(z, len(idx), p["t"]) for p in grid]

    def link(self, M, qi, ri, p):
        s, has = M.get("text")
        return (s[np.ix_(qi, ri)] >= 1 - p["t"]) & has[qi][:, None] & has[ri][None, :]

    def score(self, M, qi, ri, p):
        return M.get("text")[0][np.ix_(qi, ri)]


class TextDBSCAN(TextAgglo):
    name = "text_dbscan"
    desc = "TF-IDF cosine + DBSCAN (Phillips & Wilder 2020); noise = singletons"

    def grid(self, M):
        return [{"eps": e, "min_samples": m} for m in (2, 3) for e in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7)]

    def cluster_grid(self, M, idx, grid):
        s, has = M.get("text")
        d = np.clip(1.0 - s[np.ix_(idx, idx)], 0, 1).astype(np.float64)
        hi = has[idx]
        d[~hi, :] = 2.0
        d[:, ~hi] = 2.0
        np.fill_diagonal(d, 0)
        out = []
        for p in grid:
            lab = DBSCAN(eps=p["eps"], min_samples=p["min_samples"], metric="precomputed").fit_predict(d)
            noise = lab < 0
            lab[noise] = lab.max() + 1 + np.arange(noise.sum())
            out.append(lab)
        return out

    def link(self, M, qi, ri, p):
        return TextAgglo.link(self, M, qi, ri, {"t": p["eps"]})


class Structure(Method):
    name, mods, tuned = "structure", ("dom", "tlsh"), True
    desc = "DOM tag-shingle Jaccard >= j or HTML TLSH similarity >= s, connected components"

    def grid(self, M):
        has_tlsh = M.get("tlsh")[1].any()
        return [
            {"j": j, "s": s}
            for j in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
            for s in ((0.6, 0.7, 0.8, 0.9, 1.01) if has_tlsh else (1.01,))
        ]

    def link(self, M, qi, ri, p):
        js, ja = M.get("dom")
        ts, ta = M.get("tlsh")
        a = (js[np.ix_(qi, ri)] >= p["j"]) & ja[qi][:, None] & ja[ri][None, :]
        b = (ts[np.ix_(qi, ri)] >= p["s"]) & ta[qi][:, None] & ta[ri][None, :]
        return a | b

    def score(self, M, qi, ri, p):
        return np.maximum(M.get("dom")[0][np.ix_(qi, ri)], M.get("tlsh")[0][np.ix_(qi, ri)])


class Union(Method):
    name, tuned = "union", True
    desc = "link if any single modality links (naive x3, text_agglo, visual, structure), components"

    def __init__(self, parts):
        self.parts = parts  # name -> Method
        self.mods = tuple(m for p in parts.values() for m in p.mods)

    def link(self, M, qi, ri, p):
        out = np.zeros((len(qi), len(ri)), bool)
        for name, m in self.parts.items():
            out |= m.link(M, qi, ri, p.get(name, {}))
        return out

    def cluster_grid(self, M, idx, grid):
        out = []
        for p in grid:
            adj = np.zeros((len(idx), len(idx)), bool)
            for name, m in self.parts.items():
                if name == "text_agglo":  # its own clusters, not single-link cosine
                    lab = m.cluster_grid(M, idx, [p[name]])[0]
                    adj |= lab[:, None] == lab[None, :]
                else:
                    adj |= m.link(M, idx, idx, p.get(name, {}))
            out.append(comps(adj))
        return out

    def score(self, M, qi, ri, p):
        return self.link(M, qi, ri, p).astype(np.float32)


class DrewMoore(Method):
    """Drew & Moore 2014 'optimized combined clustering': weighted average of per-modality similarity
    matrices (over the modalities both items have), average-linkage hierarchical clustering at
    distance tau; weights and tau chosen on the tuning half to maximise pairwise F1."""

    name, tuned = "drew_moore", True
    desc = "weighted per-modality similarities (weights + tau tuned for pairwise F1), average linkage"
    MODS = ("text", "vis_sim", "dom", "tlsh", "domain", "page", "title")
    mods = MODS

    def grid(self, M):
        rng = np.random.default_rng(0)
        k = len(self.MODS)
        ws = [tuple(np.eye(k)[i]) for i in range(k)] + [tuple(np.ones(k) / k)]
        ws += [tuple(np.round(w, 3)) for w in rng.dirichlet(np.ones(k), 40)]
        return [{"w": w, "tau": t} for w in ws for t in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)]

    def combined(self, M, qi, ri, w):
        num = np.zeros((len(qi), len(ri)), np.float32)
        den = np.zeros((len(qi), len(ri)), np.float32)
        for wk, m in zip(w, self.MODS, strict=True):
            if wk <= 0:
                continue
            s, avail = M.get(m)
            mask = avail[qi][:, None] & avail[ri][None, :]
            num += wk * np.where(mask, s[np.ix_(qi, ri)], 0)
            den += wk * mask
        return np.where(den > 0, num / np.maximum(den, 1e-9), 0.0)

    def cluster_grid(self, M, idx, grid):
        out, cache = [], {}
        for p in grid:
            if p["w"] not in cache:
                c = self.combined(M, idx, idx, p["w"])
                np.fill_diagonal(c, 1.0)
                cache.clear()
                cache[p["w"]] = avg_linkage(1.0 - c)
            out.append(cut(cache[p["w"]], len(idx), p["tau"]))
        return out

    def link(self, M, qi, ri, p):
        return self.combined(M, qi, ri, p["w"]) >= 1 - p["tau"]

    def score(self, M, qi, ri, p):
        return self.combined(M, qi, ri, p["w"])


def build_methods():
    nd = Naive("naive_domain", "domain", "same registered domain")
    npg = Naive("naive_page", "page", "same advertiser page / account id")
    nt = Naive("naive_title", "title", "exact (case-folded) title match")
    ta, vi, st = TextAgglo(), Visual(), Structure()
    ms = [
        nd,
        npg,
        nt,
        ta,
        TextDBSCAN(),
        vi,
        st,
        Union(
            {"naive_domain": nd, "naive_page": npg, "naive_title": nt, "text_agglo": ta, "visual": vi, "structure": st}
        ),
        DrewMoore(),
    ]
    return {m.name: m for m in ms}


# ================================================================ metrics


def c2(x):
    return x * (x - 1) // 2


def metrics(pred: dict, truth: dict, negatives: set, all_ids: list, negatives_only=False) -> dict:
    """pred: id -> cluster key (over all items of the evaluation); truth: id -> label or None."""
    L = [i for i in all_ids if truth.get(i) is not None]
    size = collections.Counter(pred[i] for i in all_ids)
    out = dict(n=len(L))
    if len(L) < 2:
        return out
    cont = collections.Counter((pred[i], truth[i]) for i in L)
    pc = collections.Counter(pred[i] for i in L)
    tc = collections.Counter(truth[i] for i in L)
    tp = sum(c2(v) for v in cont.values())
    pp, tpairs = sum(c2(v) for v in pc.values()), sum(c2(v) for v in tc.values())
    P = tp / pp if pp else 1.0
    R = tp / tpairs if tpairs else 1.0
    out.update(pP=P, pR=R, pF=2 * P * R / (P + R) if P + R else 0.0, fp_pairs=pp - tp, true_pairs=tpairs)
    bp = sum(cont[(pred[i], truth[i])] / pc[pred[i]] for i in L) / len(L)
    br = sum(cont[(pred[i], truth[i])] / tc[truth[i]] for i in L) / len(L)
    out.update(bP=bp, bR=br, bF=2 * bp * br / (bp + br) if bp + br else 0.0)
    out["ari"] = adjusted_rand_score([truth[i] for i in L], [str(pred[i]) for i in L])
    out.update(
        groups=len(pc),
        groups_multi=sum(1 for v in pc.values() if v > 1),
        true_groups=len(tc),
        true_multi=sum(1 for v in tc.values() if v > 1),
    )
    singles = [i for i in L if tc[truth[i]] == 1]
    out["single_alone"] = (sum(1 for i in singles if size[pred[i]] == 1) / len(singles)) if singles else None
    if negatives:
        members = collections.defaultdict(list)
        for i in all_ids:
            members[pred[i]].append(i)
        out["mix"] = sum(
            1
            for g in members.values()
            if len(g) > 1 and any(m in negatives for m in g) and any(m not in negatives for m in g)
        )
    out["largest"] = max(size.values())
    if negatives_only:
        out.update(pR=None, pF=None, bR=None, bF=None, ari=None)
    return out


# ================================================================ engine runs


class Engine:
    def __init__(self, bs: BenchSet, cfgs: dict):
        self.bs, self.cfgs = bs, cfgs
        self.byid = {it.id: it for it in bs.items}
        self.cache = {}

    def corpus(self, key, ids):
        ck = (key, tuple(sorted(ids)))
        if ck not in self.cache:
            t = time.time()
            items = copy.deepcopy([self.byid[i] for i in sorted(ids)])
            _strip_visual(items)
            cfg = self.cfgs[key]
            merge_visual_hashes(
                items, cfg.scoring["phash_max_distance"], cfg.scoring.get("visual_pair_max_distance", 12)
            )
            corpus = Corpus(items, cfg)
            if len(items) > 300:
                from eval.datasets_eval import candidate_pairs

                pairs = candidate_pairs(corpus)
            else:
                pairs = itertools.combinations(sorted(corpus.items), 2)
            from ftf.graph import pair_hits

            hits = {}
            for a, b in pairs:
                hh = pair_hits(corpus.items[a], corpus.items[b], corpus)
                if hh:
                    hits[(a, b)] = hh
            self.cache[ck] = (corpus, hits, time.time() - t)
        return self.cache[ck]

    def cluster(self, key, ids, level):
        corpus, hits, tc = self.corpus(key, ids)
        t = time.time()
        groups, _ = engine_graph(corpus, hits, level, Variant(key))
        return groups, tc + time.time() - t


# ================================================================ protocol


def folds_for(tr: Truth, ids):
    f = {}
    for i in ids:
        lab = tr.labels.get(i)
        f[i] = h32(("L:" + str(lab)) if lab is not None else ("I:" + i)) % 2
    return [[i for i in ids if f[i] == k] for k in (0, 1)]


def f1_of(labels_by_fold, folds, tr):
    """pooled pairwise F1 (and per fold)."""
    pred = {}
    per = []
    for k, (ids, lab) in enumerate(zip(folds, labels_by_fold, strict=True)):
        p = {i: (k, int(lb)) for i, lb in zip(ids, lab, strict=True)}
        pred.update(p)
        m = metrics(p, tr.labels, set(), ids)
        per.append(m.get("pF") or 0.0)
    m = metrics(pred, tr.labels, set(), [i for f in folds for i in f])
    return (m.get("pF") or 0.0), per


def pooled(labels_by_fold, folds):
    return {
        i: (k, int(lb))
        for k, (ids, lab) in enumerate(zip(folds, labels_by_fold, strict=True))
        for i, lb in zip(ids, lab, strict=True)
    }


def fmt_params(p):
    if not p:
        return ""
    if "w" in p:
        names = ("txt", "vis", "dom", "tlsh", "domain", "page", "title")
        w = ",".join(f"{n}{x:.2f}" for n, x in zip(names, p["w"], strict=True) if x >= 0.05)
        return f"tau {p['tau']} · {w}"
    if any(isinstance(v, dict) for v in p.values()):
        return "; ".join(f"{k}: {fmt_params(v)}" for k, v in p.items() if v)
    return ", ".join(f"{k} {v}" for k, v in p.items())


def run_truth(bs: BenchSet, tr: Truth, M: Mods, methods: dict, engine: Engine, want: list, idx_of: dict):
    ids = [it.id for it in bs.items]
    folds = folds_for(tr, ids)
    fidx = [np.array([idx_of[i] for i in f], int) for f in folds]
    res = {}
    all_ids = folds[0] + folds[1]
    # ---- ours
    runs = [(k, k, tr.level) for k in engine.cfgs if k in want]
    if tr.key == "collation" and "ours_default" in engine.cfgs:  # collation = same creative: page tier
        runs.append(("ours_default@page", "ours_default", "page"))
    for name, key, level in runs:
        labs, t = [], 0.0
        for f in folds:
            groups, dt_ = engine.cluster(key, f, level)
            where = {m: n for n, g in enumerate(groups) for m in g}
            labs.append(np.array([where[i] for i in f]))
            t += dt_
        m = metrics(pooled(labs, folds), tr.labels, bs.negatives, all_ids, tr.negatives_only)
        res[name] = dict(variant="as is", params=f"level {level}", time=t, **m, _eng=(key, level))
        res[name]["_pred"] = pooled(labs, folds)
    # ---- baselines
    union_params = {}
    for name in [n for n in want if n in methods]:
        meth = methods[name]
        if name == "union":
            continue
        grid = meth.grid(M)
        t0 = time.time()
        per_fold = [meth.cluster_grid(M, fi, grid) for fi in fidx]
        tcl = (time.time() - t0) / len(grid) + sum(M.cost.get(x, 0) for x in meth.mods)
        if not meth.tuned or len(grid) == 1:
            labs = [per_fold[0][0], per_fold[1][0]]
            m = metrics(pooled(labs, folds), tr.labels, bs.negatives, all_ids, tr.negatives_only)
            res[name] = dict(variant="as is", params="", time=tcl, **m, _pred=pooled(labs, folds), _p=grid[0])
            union_params[name] = (grid[0], grid[0])
            continue
        fold_f1 = [[f1_of([per_fold[k][g]], [folds[k]], tr)[0] for g in range(len(grid))] for k in (0, 1)]
        # tuned: fold k uses the best setting on the other fold
        best = [int(np.argmax(fold_f1[1 - k])) for k in (0, 1)]
        labs = [per_fold[k][best[k]] for k in (0, 1)]
        m = metrics(pooled(labs, folds), tr.labels, bs.negatives, all_ids, tr.negatives_only)
        same = best[0] == best[1]
        ptxt = fmt_params(grid[best[0]]) + ("" if same else f" | {fmt_params(grid[best[1]])}")
        res[name] = dict(
            variant="tuned",
            params=ptxt,
            time=tcl,
            **m,
            _pred=pooled(labs, folds),
            _p=grid[best[0]],
            _pk=[grid[best[0]], grid[best[1]]],
        )
        pooled_f1 = [f1_of([per_fold[0][g], per_fold[1][g]], folds, tr)[0] for g in range(len(grid))]
        go = int(np.argmax(pooled_f1))
        labs = [per_fold[0][go], per_fold[1][go]]
        m = metrics(pooled(labs, folds), tr.labels, bs.negatives, all_ids, tr.negatives_only)
        res[name + "*"] = dict(
            variant="oracle", params=fmt_params(grid[go]), time=tcl, **m, _pred=pooled(labs, folds), _p=grid[go]
        )
        union_params[name] = ([grid[best[0]], grid[best[1]]], grid[go])
    if "union" in want and "union" in methods:
        u = methods["union"]
        parts = [n for n in u.parts if n in union_params]
        for star, variant in (("", "tuned"), ("*", "oracle")):
            labs, t0 = [], time.time()
            for k in (0, 1):
                p = {}
                for n in parts:
                    tuned, orc = union_params[n]
                    p[n] = (tuned[k] if isinstance(tuned, list) else tuned) if not star else orc
                for n in u.parts:
                    p.setdefault(n, {"t": -1} if n == "text_agglo" else {"j": 2, "s": 2} if n == "structure" else {})
                labs.append(u.cluster_grid(M, fidx[k], [p])[0])
            m = metrics(pooled(labs, folds), tr.labels, bs.negatives, all_ids, tr.negatives_only)
            res["union" + star] = dict(
                variant=variant,
                params="components' " + variant + " settings",
                time=time.time() - t0 + sum(M.cost.get(x, 0) for x in u.mods),
                **m,
                _pred=pooled(labs, folds),
                _p=p,
            )
    return res, folds


def run_whole(bs: BenchSet, tr: Truth, M: Mods, methods: dict, engine: Engine, res: dict, idx_of):
    """Reference run on the whole set, no split: engine and untuned baselines as is, tuned baselines with the
    setting tuned for half 0 (so partly in-sample). Shows what splitting costs small sets."""
    ids = [it.id for it in bs.items]
    allidx = np.array([idx_of[i] for i in ids], int)
    out = {}
    for name, r in res.items():
        if name.endswith("*"):
            continue
        t = time.time()
        if "_eng" in r:
            groups, _ = engine.cluster(r["_eng"][0], ids, r["_eng"][1])
            where = {m: n for n, g in enumerate(groups) for m in g}
            pred = {i: where[i] for i in ids}
        elif name in methods and "_p" in r:
            p = r["_pk"][0] if "_pk" in r else r["_p"]
            lab = methods[name].cluster_grid(M, allidx, [p])[0]
            pred = {i: int(lb) for i, lb in zip(ids, lab, strict=True)}
        else:
            continue
        m = metrics(pred, tr.labels, bs.negatives, ids, tr.negatives_only)
        out[name] = dict(variant="whole set", params=r["params"], time=time.time() - t, **m)
    return out


def run_unseen(bs: BenchSet, tr: Truth, M: Mods, methods: dict, engine: Engine, res: dict, folds, idx_of, cap=200):
    """Held-out groups must come back as 'new'; one probe per seen group must attach to it."""
    out = {}
    lab = tr.labels
    plan = []
    for k in (0, 1):
        ref_all = folds[1 - k]
        groups = collections.defaultdict(list)
        for i in ref_all:
            if lab.get(i) is not None:
                groups[lab[i]].append(i)
        probes = sorted(
            (min(g, key=lambda x: h32("p" + x)) for g in groups.values() if len(g) > 1), key=lambda x: h32("q" + x)
        )[:cap]
        new_q = sorted((i for i in folds[k] if lab.get(i) is not None), key=lambda x: h32("n" + x))[:cap]
        ref = [i for i in ref_all if i not in set(probes)]
        plan.append((ref, probes, new_q))
    if sum(len(p[1]) for p in plan) < 3 or sum(len(p[2]) for p in plan) < 3:
        return out

    def tally(decisions):
        c = collections.Counter()
        for truly_new, said_new, ok_attach in decisions:
            c["said_new"] += said_new
            c["tn"] += truly_new and said_new
            c["new_total"] += truly_new
            c["probe"] += not truly_new
            c["attach_ok"] += (not truly_new) and ok_attach
        return dict(
            new_prec=c["tn"] / c["said_new"] if c["said_new"] else None,
            new_rec=c["tn"] / c["new_total"] if c["new_total"] else None,
            attach_acc=c["attach_ok"] / c["probe"] if c["probe"] else None,
            n_new=c["new_total"],
            n_probe=c["probe"],
        )

    all_ids = [it.id for it in bs.items]
    for name, r in res.items():
        if "_eng" not in r:
            continue
        key, level = r["_eng"]
        corpus, hits, _ = engine.corpus(key, all_ids)
        dec = []
        for ref, probes, new_q in plan:
            groups, _ = engine_graph(corpus, hits, level, Variant(key), ref)
            for q in probes + new_q:
                d, g = engine_assign(q, groups, corpus, hits, level, Variant(key))
                truly_new = q in new_q
                ok = d != "new" and g is not None and any(lab.get(m) == lab[q] for m in g)
                dec.append((truly_new, d == "new", ok))
        out[name] = tally(dec)
    for name, r in res.items():
        base = name.rstrip("*")
        if base not in methods or "_p" not in r:
            continue
        meth = methods[base]
        dec = []
        for k, (ref, probes, new_q) in enumerate(plan):
            p = r["_pk"][k] if "_pk" in r else r["_p"]
            if base == "union" and not name.endswith("*"):
                p = r["_p"]
            ri = np.array([idx_of[i] for i in ref], int)
            qs = probes + new_q
            qi = np.array([idx_of[i] for i in qs], int)
            ref_lab = meth.cluster_grid(M, ri, [p])[0]
            link = meth.link(M, qi, ri, p)
            sc = np.where(link, meth.score(M, qi, ri, p), -1.0)
            for n, q in enumerate(qs):
                truly_new = q in new_q
                if not link[n].any():
                    dec.append((truly_new, True, False))
                    continue
                j = int(np.argmax(sc[n]))
                members = [ref[x] for x in np.flatnonzero(ref_lab == ref_lab[j])]
                dec.append((truly_new, False, any(lab.get(m) == lab[q] for m in members)))
        out[name] = tally(dec)
    return out


# ================================================================ examples


def example_pairs(bs, tr, res, ref="ours_default", limit=3):
    """True pairs a baseline groups and our engine does not, and false pairs the reverse."""
    if ref not in res:
        return []
    ours = res[ref]["_pred"]
    byid = {it.id: it for it in bs.items}
    lab = tr.labels
    L = [i for i in ours if lab.get(i) is not None]
    out = []
    for name, r in res.items():
        if "_eng" in r or name.endswith("*") or "_pred" not in r:
            continue
        pr = r["_pred"]
        gained, false = [], 0
        bym = collections.defaultdict(list)
        for i in L:
            bym[pr[i]].append(i)
        for g in bym.values():
            for a, b in itertools.combinations(sorted(g), 2):
                if ours[a] == ours[b]:
                    continue
                if lab[a] == lab[b]:
                    gained.append((a, b))
                else:
                    false += 1
        if gained or false:
            ex = []
            for a, b in sorted(gained, key=lambda x: h32(x[0] + x[1]))[:limit]:
                ia, ib = byid[a], byid[b]
                ex.append(
                    f"`{a}` ({ia.domain or '-'}, “{ia.title[:40]}”) + `{b}` ({ib.domain or '-'}, “{ib.title[:40]}”)"
                )
            out.append((name, len(gained), false, ex))
    return out


# ================================================================ report

COLS = [
    ("pP", "pair P"),
    ("pR", "pair R"),
    ("pF", "pair F1"),
    ("bP", "B³ P"),
    ("bR", "B³ R"),
    ("bF", "B³ F1"),
    ("ari", "ARI"),
]


def f2(x):
    return "–" if x is None else f"{x:.2f}"


def truth_table(res):
    L = [
        "| method | variant | "
        + " | ".join(c for _, c in COLS)
        + " | groups (multi) / true (multi) | singletons alone | mix | s | setting |",
        "|---|---|" + "---|" * len(COLS) + "---|---|---|---|---|",
    ]
    for name, r in res.items():
        if "n" not in r or "pP" not in r:
            continue
        L.append(
            f"| {name} | {r['variant']} | "
            + " | ".join(f2(r.get(k)) for k, _ in COLS)
            + f" | {r['groups']} ({r['groups_multi']}) / {r['true_groups']} ({r['true_multi']}) | "
            f"{f2(r.get('single_alone'))} | {r.get('mix', '–')} | {r['time']:.1f} | {r['params']} |"
        )
    return L


def unseen_table(u):
    L = [
        "| method | 'new' precision | 'new' recall | probe attach accuracy | unseen materials / probes |",
        "|---|---|---|---|---|",
    ]
    for name, r in u.items():
        L.append(
            f"| {name} | {f2(r['new_prec'])} | {f2(r['new_rec'])} | {f2(r['attach_acc'])} | {r['n_new']} / {r['n_probe']} |"
        )
    return L


def write_report(path, sets, results, methods, args, elapsed):
    head = [k for k in results if results[k]["headline"]]
    L = [
        "# Benchmark: campaign clustering, our engine vs baselines",
        "",
        f"Generated by `eval/benchmark.py` on {dt.datetime.now().astimezone():%Y-%m-%d %H:%M} ({elapsed:.0f} s). Re-run: "
        f"`.venv/bin/python -I eval/benchmark.py --out eval/benchmark_report.md` (new `data/eval/<source>/` folders are "
        f"picked up automatically). The discussion at the end comes from `eval/benchmark_discussion.md` and was written "
        f"for the run it names; re-check it after a re-run.",
        "",
        "Protocol: 2-fold split by whole label groups; every method groups each half alone; thresholds tuned on the "
        'other half ("tuned") or picked on the evaluation itself ("oracle", marked `*`, an upper bound). Metrics on '
        "the pooled halves. `mix` = groups mixing materials that must stay apart (phishing / genuine pages in ext, synthetic "
        "non-scam in Purino, phishing vs benign in PhreshPhish). `s` = seconds (clustering both halves; baselines also "
        "include building their similarity matrices on the whole set; the engine includes corpus and pair evidence).",
        "",
        "## Methods",
        "",
        "| method | what it does |",
        "|---|---|",
        "| ours_default | engine, `config/relations.toml` (15 families), at the truth column's level |",
        "| ours_full | engine, `config/relations_full.toml` (43 families) |",
    ]
    L += [f"| {m.name} | {m.desc} |" for m in methods.values()]
    L += [
        "",
        "Libraries added for this benchmark: scikit-learn 1.9.1 (BSD-3-Clause) with its dependencies joblib "
        "(BSD-3-Clause), threadpoolctl (BSD-3-Clause), narwhals (MIT). Already present: numpy (BSD-3-Clause), scipy "
        "(BSD-3-Clause), py-tlsh (Apache-2.0).",
        "",
        "## Datasets and where the labels come from",
        "",
        "| dataset | domain | materials | truth column → level | label source | circular for | in headline |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results.values():
        bs, tr = sets[r["set"]], r["truth"]
        circ = "; ".join(f"{m} ({why})" for m, why in tr.circular.items()) or "none detected"
        L.append(
            f"| {bs.name}{' (synthetic)' if bs.synthetic else ''} | {bs.domain} | {len(bs.items)} | "
            f"{tr.key} → {tr.level} | {tr.source}{(' ' + tr.note) if tr.note else ''} | {circ} | "
            f"{'yes' if r['headline'] else 'no'} |"
        )
    L += ["", "Dataset notes: " + "; ".join(f"**{b.name}**: {b.note}" for b in sets.values()), ""]
    # headline
    L += [
        "## Headline: relevant datasets, non-circular labels",
        "",
        "Cells: pairwise F1 / B³ F1, 2-fold, tuned baselines only (oracle rows are in the per-dataset tables). "
        "Collation columns show pair recall / pair precision instead: Meta's collation groups only identical "
        "creatives, so a method that groups a whole campaign is penalised in precision for being right; there "
        "precision is a lower bound and recall is the informative number. The mean covers real (non-synthetic), "
        "non-collation columns.",
        "",
    ]
    if head:
        names = []
        for k in head:
            for n in results[k]["res"]:
                if not n.endswith("*") and n not in names:
                    names.append(n)
        hdr = [
            k
            + (" (synthetic)" if sets[results[k]["set"]].synthetic else "")
            + (" R / P≥" if results[k]["truth"].key == "collation" else "")
            for k in head
        ]
        L.append("| method | " + " | ".join(hdr) + " | mean pair F1 (real) |")
        L.append("|---|" + "---|" * (len(head) + 1))
        for n in names:
            cells, fs = [], []
            for k in head:
                r = results[k]["res"].get(n)
                coll = results[k]["truth"].key == "collation"
                if r and r.get("pF") is not None:
                    cells.append(f"{r['pR']:.2f} / {r['pP']:.2f}" if coll else f"{r['pF']:.2f} / {r['bF']:.2f}")
                    if not coll and not sets[results[k]["set"]].synthetic:
                        fs.append(r["pF"])
                else:
                    cells.append("–")
            L.append(f"| {n} | " + " | ".join(cells) + (f" | {np.mean(fs):.2f} |" if fs else " | – |"))
    L.append("")
    sections = [
        ("Relevant datasets, non-circular labels: details", lambda r: r["headline"]),
        (
            "Relevant datasets, circular labels (not in the headline)",
            lambda r: sets[r["set"]].domain == "relevant" and not r["headline"],
        ),
        ("Off-domain datasets (robustness checks only)", lambda r: sets[r["set"]].domain != "relevant"),
    ]
    for title, pred in sections:
        keys = [k for k, r in results.items() if pred(r)]
        if not keys:
            continue
        L += [f"## {title}", ""]
        for k in keys:
            r = results[k]
            tr = r["truth"]
            L += [
                f"### {k}",
                "",
                f"Labels: {tr.source}."
                + (f" Circular for: {', '.join(tr.circular)}." if tr.circular else "")
                + (" Negatives-only: recall, F1 and ARI are not meaningful." if tr.negatives_only else ""),
                "",
            ]
            L += [*truth_table(r["res"]), ""]
            if r.get("whole"):
                L += [
                    "Whole set, no split (reference; tuned baselines reuse the half-0 setting, so they are partly "
                    "in-sample):",
                    "",
                    "| method | pair P | pair R | pair F1 | B³ F1 | ARI | groups (multi) | mix |",
                    "|---|---|---|---|---|---|---|---|",
                ]
                for n, w in r["whole"].items():
                    if "pP" in w:
                        L.append(
                            f"| {n} | {f2(w['pP'])} | {f2(w.get('pR'))} | {f2(w.get('pF'))} | {f2(w.get('bF'))} | "
                            f"{f2(w.get('ari'))} | {w['groups']} ({w['groups_multi']}) | {w.get('mix', '–')} |"
                        )
                L.append("")
            if r.get("unseen"):
                L += [
                    "Unseen-campaign test (held-out groups must come back as new):",
                    "",
                    *unseen_table(r["unseen"]),
                    "",
                ]
            if r.get("examples"):
                L += [
                    "Pairs of materials a baseline groups correctly that ours_default leaves apart (count, false pairs it adds that "
                    "ours avoids, examples):",
                    "",
                ]
                for name, gained, false, ex in r["examples"]:
                    L.append(
                        f"- **{name}**: {gained} true pairs ours misses, {false} false pairs ours avoids"
                        + (". e.g. " + "; ".join(ex) if ex else "")
                    )
                L.append("")
    disc = os.path.join(ROOT, "eval", "benchmark_discussion.md")
    if os.path.exists(disc):
        L += [Path(disc).read_text(encoding="utf-8").rstrip(), ""]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")


# ================================================================ main


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--datasets", default="all", help="comma list of built-ins and data/eval folder names, or 'all'")
    ap.add_argument("--methods", default="all")
    ap.add_argument("--out", default=os.path.join(ROOT, "eval", "benchmark_report.md"))
    ap.add_argument("--json")
    ap.add_argument(
        "--scratch",
        default=os.environ.get("FTF_SCRATCH"),
        help="old-layout scratch folder (merged_feats/, external/, infra/, synth/, ds/); default: $FTF_EVAL_DATA layout",
    )
    ap.add_argument("--organizer-data", default=os.path.join(os.path.dirname(ROOT), "do_udostępnienia"))
    ap.add_argument(
        "--eval-root",
        default=os.path.join(ROOT, "data", "eval"),
        help="folder of <source>/features + <source>/labels.json datasets",
    )
    ap.add_argument("--max-items", type=int, default=6000)
    ap.add_argument("--no-unseen", action="store_true")
    a = ap.parse_args()
    t_start = time.time()
    folders = discover_folders(a.eval_root)
    avail = list(BUILTIN) + list(folders)
    want_ds = avail if a.datasets == "all" else a.datasets.split(",")
    methods = build_methods()
    all_methods = list(CFG_PATHS) + list(methods)
    want_m = all_methods if a.methods == "all" else a.methods.split(",")
    cfgs = {k: Config.load(p) for k, p in CFG_PATHS.items() if k in want_m}
    data_root = a.organizer_data if os.path.isdir(a.organizer_data) else None
    sets, results = {}, {}
    for name in want_ds:
        t = time.time()
        try:
            if name in BUILTIN:
                bs = BUILTIN[name](a.scratch, data_root)
            elif name in folders:
                bs = load_folder(folders[name], name)
            else:
                log(f"unknown dataset {name}; available: {', '.join(avail)}")
                continue
        except FileNotFoundError as exc:
            log(f"skip {name}: {exc}")
            continue
        cap_items(bs, a.max_items)
        detect_circular(bs, {**{k: Config.load(p) for k, p in CFG_PATHS.items()}})
        sets[name] = bs
        log(f"{name}: {len(bs.items)} items, {bs.domain}, loaded in {time.time() - t:.0f}s")
        for tr in bs.truths:
            log(f"  labels {tr.key} -> {tr.level}: {tr.source[:150]}")
            if tr.circular:
                log(f"  CIRCULAR for {', '.join(f'{m} ({w})' for m, w in tr.circular.items())}")
        M = Mods(bs.items)
        idx_of = {i: n for n, i in enumerate(M.ids)}
        engine = Engine(bs, cfgs)
        for tr in bs.truths:
            t = time.time()
            res, folds = run_truth(bs, tr, M, methods, engine, want_m, idx_of)
            key = f"{name} · {tr.key}"
            headline = bs.domain == "relevant" and not tr.circular and not tr.negatives_only
            unseen = {}
            if not a.no_unseen and not tr.negatives_only:
                unseen = run_unseen(bs, tr, M, methods, engine, res, folds, idx_of)
            whole = run_whole(bs, tr, M, methods, engine, res, idx_of)
            results[key] = dict(
                set=name,
                truth=tr,
                res=res,
                headline=headline,
                unseen=unseen,
                whole=whole,
                examples=example_pairs(bs, tr, res) if headline else [],
            )
            log(
                f"  {key}: {time.time() - t:.0f}s  "
                + "  ".join(f"{n} {r['pF']:.2f}" for n, r in res.items() if r.get("pF") is not None)
            )
    elapsed = time.time() - t_start
    write_report(a.out, sets, results, methods, a, elapsed)
    log(f"report: {a.out}")
    if a.json:
        clean = {
            k: dict(
                dataset=r["set"],
                truth=r["truth"].key,
                level=r["truth"].level,
                headline=r["headline"],
                circular=r["truth"].circular,
                label_source=r["truth"].source,
                methods={n: {x: y for x, y in m.items() if not x.startswith("_")} for n, m in r["res"].items()},
                unseen=r["unseen"],
                whole=r["whole"],
            )
            for k, r in results.items()
        }
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
