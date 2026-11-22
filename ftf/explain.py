"""Polish explanations of links, groups, items and new-material assignments.

Everything here is derived from the evidence the scorer already produced
(`ftf.graph.pair_hits` / `edge_at`) and from corpus counts. Nothing is scored
again differently: the only extra computation is counterfactual, i.e. the same
`edge_at` called with one family's evidence removed, to tell which families
the link could not exist without ("decisive").

Shapes (stable contract for the API and the front end, see docs/API.md):

link:       {a, b, level, status, linked, strength, weight, raw_weight, threshold, sentence,
             decisive[], supporting[], ignored_common[], against[], waterfall[], reason, missing,
             other_levels{}}
group:      {id, level, size, members, confidence, score, sentence, common[], ignored_common[],
             decided_by[], spanning_links[], nearest_other}
item:       {id, level, group, size, sentence, links[], nearest[]}
assignment: {decision, group_id, score, runner_up, margin, ambiguity_margin, threshold, sentence,
             best_link, runner_up_group}

A "part" (one entry of decisive/supporting/against) is
  {family, label, describe, tier, role, contribution, strength, text, brief, values[], n_shared,
   ignored_common[], detail, conflict, veto, sufficient_alone}
and a "value" is
  {type, value, text, items, of, rarity, common, background}.
"""

from __future__ import annotations

import collections
import hashlib
import math
import os
import re
import tomllib

from ftf.engine.evidence import stand_in_values
from ftf.graph import (
    LEVEL_RANK,
    LEVELS,
    Corpus,
    Edge,
    Hit,
    Item,
    edge_at,
    edges_inside_groups,
    needs_backing,
    spanning_edges,
)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABELS_PATH = os.path.join(HERE, "config", "labels_pl.toml")

VETO_NOTE = " (dwa różne identyfikatory tego rodzaju oznaczają dwie różne kampanie lub konta, więc to weto)"
LEVEL_PL = {"page": "strona", "campaign": "kampania", "operator": "operator", "tooling": "narzędzie"}
CONFIDENCE_PL = {"high": "wysoka", "medium": "średnia", "low": "niska", "-": "brak"}
# Link strength label from the final edge weight (thresholds documented in docs/API.md).
STRENGTH_SURE, STRENGTH_STRONG = 2.0, 1.4
TEXT_TYPES = {
    "title",
    "headline",
    "meta_description",
    "offer_name",
    "aio_campaign_name",
    "fb_campaign_name",
    "aio_landing_name",
    "ad_library_page_name",
    "person_name",
    "price",
    "ocr_shingle",
    "cta_text",
    "aio_source_name",
    "ad_naming_template",
}
VISUAL_FEATURES = {"visual_phash", "visual_reuse"}
KIND_PL = {
    "image": "obraz",
    "screenshot": "zrzut ekranu",
    "video": "klatka wideo",
    "video_frame": "klatka wideo",
    "page": "klatka wideo",
}
# values stored as a hash or fingerprint: shown as "skrót …", never quoted as if they were text
HASH_TYPES = {
    "ocr_shingle",
    "inline_script_hash",
    "dom_skeleton_hash",
    "audio_segment",
    "favicon_phash",
    "source_map",
    "build_user",
    "telegram_bot",
    "telegram_chat",
    "cloaker_token",
    "geoip_key",
}
# enumerated values with Polish names in labels_pl.toml [values.<group>]
VALUE_GROUPS = {
    "scam_category": "scam_category",
    "persuasion_technique": "persuasion_technique",
    "person_ref": "person",
    "person_face": "person",
    "brand_impersonated": "brand",
    "brand_logo": "brand",
}
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


# Warning signals shown next to a material, without a verdict: what it sells, how it pressures,
# whom it impersonates. Text-based values and the visual matches (face, logo) share one list.
SIGNAL_TYPES = {
    "scam_category": ("scam_category",),
    "persuasion_technique": ("persuasion_technique",),
    "brand_impersonated": ("brand_impersonated", "brand_logo"),
    "person_ref": ("person_ref", "person_face"),
}
SIGNAL_KEYWORDS = 8


def signals(
    title: str, text: str, features: dict | None = None, registered: str | None = None, labels: dict | None = None
) -> dict:
    """Warning signals of one material with Polish labels.

    `features` are the material's features (after enrichment when available); the narrative values
    are also derived from the title and text here, so a feature record that was never enriched
    gives the same answer. Keywords keep their frequency order.
    """
    from ftf.narrative import narrative_features

    features = features or {}
    derived = narrative_features(title or "", text or "")
    values = (labels if labels is not None else _labels()).get("values", {})
    out: dict = {}
    for key, types in SIGNAL_TYPES.items():
        found = set(derived.get(key, set()))
        for t in types:
            found |= set(features.get(t) or ())
        group = VALUE_GROUPS[key]
        out[key] = [{"value": v, "label": values.get(group, {}).get(v) or v.replace("_", " ")} for v in sorted(found)]
    kw = _readable_keywords(f"{title or ''}\n{text or ''}")
    if not kw:
        kw = sorted(features.get("keyword") or ())[:SIGNAL_KEYWORDS]
    out["keyword"] = kw
    out["registered"] = registered
    return out


def _readable_keywords(text: str) -> list[str]:
    """ftf.narrative.keywords shown as words: each stem as its most frequent lower-case form in the text."""
    from ftf.narrative import fold, keywords, stem

    forms: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for w in re.findall(r"\w{5,}", text.lower()):
        if w.isalpha():
            forms[stem(fold(w))][w] += 1
    return [forms[s].most_common(1)[0][0] if forms.get(s) else s for s in keywords(fold(text), SIGNAL_KEYWORDS)]


_LABELS_CACHE: dict = {}


def _labels() -> dict:
    if not _LABELS_CACHE:
        _LABELS_CACHE.update(load_labels())
    return _LABELS_CACHE


def load_labels(path: str = LABELS_PATH) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def num(x: float) -> str:
    s = f"{x:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",") if s else "0"


def plural(n: int, one: str, few: str, many: str) -> str:
    if n == 1:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def short(v: str, n: int = 80) -> str:
    v = " ".join(str(v).split())
    return v if len(v) <= n else v[: n - 1] + "…"


def abbrev(v: str, n: int = 14) -> str:
    return v if len(v) <= n else v[:10] + "…"


def join_pl(parts: list[str]) -> str:
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " i " + parts[-1]


def mat(i: str) -> str:
    """Material id as it reads in a sentence (bare numbers like "48" alone are unclear)."""
    return f"materiał {i}"


def raw_weight(e: Edge) -> float:
    """Edge weight before the threshold, veto and chaining guard (0 when there is no primary evidence)."""
    return round(e.primary + e.corroboration + e.bonus - e.conflict, 3) if e.primary > 0 else 0.0


def file_name_index(data_root: str | None, items: list[Item]) -> dict[str, str]:
    """sha256[:20] -> file name, by hashing the files in each item's source folders (same digest as the extractor)."""
    out: dict[str, str] = {}
    if not data_root or not os.path.isdir(data_root):
        return out
    dirs = set()
    for it in items:
        for paths in (it.sources or {}).values():
            for rel in paths or []:
                rel = re.sub(r"\s+\[[^\]]+\]$", "", rel)
                d = os.path.dirname(rel)
                if d:
                    dirs.add(d)
    for d in sorted(dirs):
        for root, _, files in os.walk(os.path.join(data_root, d)):
            for f in files:
                p = os.path.join(root, f)
                try:
                    if os.path.getsize(p) > 50 * 1024 * 1024:
                        continue
                    h = hashlib.sha256()
                    with open(p, "rb") as fh:
                        for chunk in iter(lambda: fh.read(1 << 20), b""):
                            h.update(chunk)
                except OSError:
                    continue
                out.setdefault(h.hexdigest()[:20], f)
    return out


class LevelView:
    """One link level of a built graph: edges by item, group of each item."""

    def __init__(self, level: str, edges: list[Edge], named: dict[str, list[str]], all_ids: list[str]):
        self.level = level
        self.edges = edges
        self.named = named
        self.group_of = {m: gid for gid, ms in named.items() for m in ms}
        self.by_item: dict[str, list[Edge]] = collections.defaultdict(list)
        for e in edges:
            self.by_item[e.a].append(e)
            self.by_item[e.b].append(e)
        self.inside = edges_inside_groups(named, edges)  # linked edges within each group, edge order kept
        self.ids = all_ids

    def edge(self, a: str, b: str) -> Edge | None:
        return next((e for e in self.by_item.get(a, ()) if {e.a, e.b} == {a, b}), None)


class Explainer:
    def __init__(self, corpus: Corpus, data_root: str | None = None, labels: dict | None = None):
        self.corpus = corpus
        self.cfg = corpus.cfg
        self.labels = labels or load_labels()
        self.data_root = data_root
        self._names: dict[str, str] | None = None
        # link explanations of known edges, reused by groups, items and the links section
        self._link_memo: dict[tuple[str, str, str, int], dict] = {}

    # ------------------------------------------------------------ labels and values

    @property
    def names(self) -> dict[str, str]:
        if self._names is None:
            self._names = file_name_index(self.data_root, list(self.corpus.items.values()))
        return self._names

    def fam_label(self, fam: str) -> str:
        return self.labels.get("families", {}).get(fam, {}).get("label", fam)

    def fam_describe(self, fam: str) -> str:
        return self.labels.get("families", {}).get(fam, {}).get("describe") or self.cfg.families[fam].describe

    def type_label(self, t: str) -> str:
        return self.labels.get("features", {}).get(t, t)

    def value_name(self, t: str, v: str) -> str:
        """Polish name of an enumerated value (scam category, technique, person, brand)."""
        group = VALUE_GROUPS.get(t)
        if not group:
            return v
        return self.labels.get("values", {}).get(group, {}).get(v) or v.replace("_", " ")

    def render(self, t: str, v: str) -> str:
        label = self.type_label(t)
        if t in ("asset_sha256", "media_sha256", "favicon_sha256"):
            name = self.names.get(v)
            return f"{label} „{name}”" if name else f"{label} o skrócie SHA-256 {v[:10]}…"
        if t in VISUAL_FEATURES:
            m = re.search(r"\((\w+)\)", v)
            kind = KIND_PL.get(m.group(1), m.group(1)) if m else "obraz"
            return label if kind == "obraz" else f"{label} ({kind})"
        if t in ("page_domain", "page_reg_domain"):
            return f"domena {v}"
        if t in HASH_TYPES:
            h = v.split(":", 1)[-1]
            return f"{label} (skrót {h[:12]}{'…' if len(h) > 12 else ''})"
        if t == "cert_batch":
            issuer, _, when = v.partition(" @ ")
            day = when.endswith("(day)")
            when = when.replace(" (day)", "").lstrip("~").replace("T", " ")
            span = "ten sam dzień" if day else "to samo okno 10 minut"
            return f"{label}: {issuer}, {when} ({span})"
        if t in VALUE_GROUPS:
            return f"{label}: {self.value_name(t, v)}"
        if t in TEXT_TYPES:
            return f"{label} „{short(v, 90)}”"
        if UUID_RE.fullmatch(v):
            return f"{label} {v[:8]}…"
        return f"{label} {short(v, 48)}"

    def value(self, t: str, v: str) -> dict:
        # frequency is counted in independent sources (one advertiser page or posting account counts once),
        # which equals materials when the config sets no source keys
        df, n = self.corpus.df[t][v], getattr(self.corpus, "n_sources", self.corpus.n)
        background = v in self.corpus.background.get(t, ())
        common = self.corpus.is_common(t, v)
        if n == self.corpus.n:
            rarity = f"występuje w {df} z {n} {plural(n, 'materiału', 'materiałów', 'materiałów')}"
        else:
            rarity = f"występuje u {df} z {n} reklamodawców lub stron"
        if background:
            rarity += " i na liście wartości typowych dla zwykłych stron"
        return dict(
            type=t, value=v, text=self.render(t, v), items=df, of=n, rarity=rarity, common=common, background=background
        )

    def _visual_pairs(self, a: Item, b: Item) -> list[str]:
        """Near-duplicate image pairs between two items (same test as ftf.graph.merge_visual_hashes)."""
        pmax = self.cfg.scoring.get("visual_pair_max_distance", 12)
        out, used = [], set()
        for va in a.visual_hashes:
            for vb in b.visual_hashes:
                if not (va.dhash and vb.dhash):
                    continue
                if (int(va.phash, 16) ^ int(vb.phash, 16)).bit_count() <= pmax and (
                    int(va.dhash, 16) ^ int(vb.dhash, 16)
                ).bit_count() <= pmax:
                    na, nb = os.path.basename(va.source or "?"), os.path.basename(vb.source or "?")
                    if na in used:
                        continue
                    used.add(na)
                    out.append(f"„{na}”" if na == nb else f"„{na}” ≈ „{nb}”")
        return out

    # ------------------------------------------------------------ one family on one pair

    def part(self, h: Hit, a: Item, b: Item, level: str, role: str) -> dict:
        fam = self.cfg.families[h.family]
        label = self.fam_label(h.family)
        values, ignored = [], []
        for t in fam.features:
            shared = a.features.get(t, set()) & b.features.get(t, set())
            for v in shared:
                (ignored if self.corpus.is_common(t, v) else values).append(self.value(t, v))
        for ta, tb, v in stand_in_values(fam, a, b):
            common = self.corpus.is_common(ta, v) or self.corpus.is_common(tb, v)
            (ignored if common else values).append(self.value(ta, v))
        values.sort(key=self._value_order)
        seen, uniq = set(), []
        for v in values:  # page_domain and page_reg_domain often carry the same domain
            if v["text"] not in seen:
                seen.add(v["text"])
                uniq.append(v)
        values = uniq
        pairs = self._visual_pairs(a, b) if any(v["type"] in VISUAL_FEATURES for v in values) else []
        ignored.sort(key=lambda x: (-x["items"], x["text"]))
        detail = ""
        if fam.kind == "similarity" and h.detail:
            s = float(h.detail.rsplit(" ", 1)[-1])
            detail = {
                "text": f"widoczny tekst zgodny w {round(s * 100)}%",
                "tlsh": f"kod HTML zgodny w {round(s * 100)}% (miara TLSH)",
                "structure": f"kolejność znaczników HTML zgodna w {round(s * 100)}%",
                "registration": "domeny zarejestrowane w odstępie do godziny"
                if s >= 1.0
                else "domeny zarejestrowane w odstępie do doby",
            }.get(fam.source, h.detail)
        if role == "against":
            text = "; ".join(self._conflict_text(c) for c in h.conflict_values)
            text += VETO_NOTE if h.veto else f" (odejmuje {num(h.conflict)} od wagi)"
        elif detail:
            text = f"{label}: {detail}"
        elif values:
            if any(v["type"] in VISUAL_FEATURES for v in values):
                ex = f"np. {join_pl(pairs[:2])}" if pairs else values[0]["text"]
                text = (
                    f"{label}: {len(values)} {plural(len(values), 'wspólny obraz', 'wspólne obrazy', 'wspólnych obrazów')}"
                    f", {ex} ({values[0]['rarity']})"
                )
            elif len(values) == 1 or fam.kind == "id":
                v0 = values[0]
                shown = v0["value"] if v0["type"] in ("page_domain", "page_reg_domain") else v0["text"]
                text = f"{label}: {shown} ({v0['rarity']})"
            else:
                ex = "; ".join(f"{v['text']} ({v['rarity']})" for v in values[:2])
                n = len(values)
                text = (
                    f"{label}: {n} {plural(n, 'wspólna wartość', 'wspólne wartości', 'wspólnych wartości')}, np. {ex}"
                )
        else:
            text = label
        return dict(
            family=h.family,
            label=label,
            describe=self.fam_describe(h.family),
            tier=h.tier,
            role=role,
            contribution=round(h.contribution * fam.scale_at(level), 3),
            strength=h.strength,
            text=text,
            values=values[:10],
            n_shared=len(values),
            ignored_common=ignored[:10],
            detail=detail,
            conflict=h.conflict,
            veto=h.veto,
            sufficient_alone=False,
            brief=self._brief(label, values, detail, pairs),
        )

    @staticmethod
    def _brief(label: str, values: list[dict], detail: str, pairs: list[str]) -> str:
        if detail:
            return f"{label}: {detail}"
        if values and values[0]["type"] not in VISUAL_FEATURES:
            k = len(values) - 1
            if not k:
                return f"{label}: {values[0]['text']}"
            return f"{label}: {k + 1} {plural(k + 1, 'wspólna wartość', 'wspólne wartości', 'wspólnych wartości')}, np. {values[0]['text']}"
        if values:
            ex = f", np. {pairs[0]}" if pairs else ""
            return f"{label}: {len(values)} {plural(len(values), 'wspólny obraz', 'wspólne obrazy', 'wspólnych obrazów')}{ex}"
        return label

    @staticmethod
    def _value_order(x: dict):
        """Rarest first; within that, what a reader recognises: domains, then named files, then the rest."""
        return (
            x["items"],
            0 if x["type"] in ("page_domain", "page_reg_domain") else 1,
            1 if "skrót" in x["text"] else 0,
            x["text"],
        )

    def _conflict_text(self, c: str) -> str:
        t, _, rest = c.partition(": ")
        va, _, vb = rest.partition(" vs ")
        return f"{self.type_label(t)} się różni: {abbrev(va)} u jednego, {abbrev(vb)} u drugiego"

    # ------------------------------------------------------------ link

    def link(self, a_id: str, b_id: str, level: str, edge: Edge | None = None, cut: bool | str | None = None) -> dict:
        """Explanation of one pair; `cut` marks a recomputed edge as cut (a str gives the cut reason)."""
        if edge is not None:
            key = (a_id, b_id, level, id(edge))
            if key not in self._link_memo:
                self._link_memo[key] = self._link(a_id, b_id, level, edge, cut)
            return self._link_memo[key]
        return self._link(a_id, b_id, level, edge, cut)

    def _link(self, a_id: str, b_id: str, level: str, edge: Edge | None = None, cut: bool | str | None = None) -> dict:
        c, cfg = self.corpus, self.cfg
        a, b = c.items[a_id], c.items[b_id]
        if edge is None:
            edge = edge_at(a, b, level, c)
            if cut:
                edge.cut = True
                edge.cut_reason = cut if isinstance(cut, str) else "bridge"
        rank, thr = LEVEL_RANK[level], cfg.thresholds[level]
        hits = edge.hits
        exists = edge.weight > 0
        linked = exists and not edge.cut
        is_primary = {h.family: not h.corroboration_only and LEVEL_RANK[h.tier] <= rank for h in hits}
        against_h = [h for h in hits if h.conflict and level != "page" and rank <= LEVEL_RANK[h.tier]]
        positive = [h for h in hits if h.contribution > 0]
        decisive_h = []
        if exists:
            decisive_h.extend(
                h for h in positive if edge_at(a, b, level, c, [x for x in hits if x is not h]).weight == 0
            )
        dec_names = {h.family for h in decisive_h}
        decisive = [self.part(h, a, b, level, "decisive") for h in decisive_h]
        supporting = [
            self.part(h, a, b, level, "supporting" if is_primary[h.family] else "corroborating")
            for h in positive
            if h.family not in dec_names
        ]
        supporting.sort(key=lambda p: (p["role"] != "supporting", -p["contribution"]))
        for p in decisive + supporting:
            # would this family alone (with no other evidence) create the link?
            only = [h for h in hits if h.family == p["family"]]
            p["sufficient_alone"] = p["role"] != "corroborating" and edge_at(a, b, level, c, only).weight > 0
        against = [self.part(h, a, b, level, "against") for h in against_h]
        ignored = []
        for h in hits:
            fam = cfg.families[h.family]
            ignored.extend(
                dict(self.value(t, v), family=h.family, label=self.fam_label(h.family))
                for t in fam.features
                for v in a.features.get(t, set()) & b.features.get(t, set())
                if c.is_common(t, v)
            )
        ignored.sort(key=lambda x: -x["items"])
        raw = raw_weight(edge)
        # waterfall: primary contributions, corroboration (with cap), diversity bonus, conflict
        scale = {h.family: cfg.families[h.family].scale_at(level) for h in hits}
        steps = [
            dict(
                kind="decisive" if h.family in dec_names else "primary",
                family=h.family,
                label=self.fam_label(h.family),
                delta=round(h.contribution * scale[h.family], 3),
            )
            for h in positive
            if is_primary[h.family]
        ]
        steps.sort(key=lambda s: (s["kind"] != "decisive", -s["delta"]))
        corr_steps = [
            dict(
                kind="decisive" if h.family in dec_names else "corroboration",
                family=h.family,
                label=self.fam_label(h.family),
                delta=round(h.contribution * scale[h.family], 3),
            )
            for h in positive
            if not is_primary[h.family]
        ]
        if edge.primary > 0:
            steps += corr_steps
            corr_raw = sum(s["delta"] for s in corr_steps)
            if corr_raw - edge.corroboration > 1e-6:
                steps.append(
                    dict(
                        kind="cap",
                        family=None,
                        label="limit dowodów potwierdzających",
                        delta=round(edge.corroboration - corr_raw, 3),
                    )
                )
            if edge.bonus:
                steps.append(dict(kind="bonus", family=None, label="premia za różnorodność rodzin", delta=edge.bonus))
            for h in against_h:
                steps.append(
                    dict(
                        kind="conflict", family=h.family, label=self.fam_label(h.family), delta=-h.conflict, veto=h.veto
                    )
                )
        else:
            steps += [dict(s, delta=s["delta"], kind="corroboration_unused") for s in corr_steps]
        other_levels = {}
        for lv in LEVELS:
            e2 = edge if lv == level else edge_at(a, b, lv, c, hits)
            other_levels[lv] = e2.weight
        # status, reason, missing piece
        vetoed = any(h.veto for h in against_h)
        if linked:
            status = "linked"
            reason, missing = "", ""
        elif exists and edge.cut_reason == "community":
            status = "cut_by_community"
            reason = (
                f"dowody przekraczają próg (waga {num(edge.weight)}), ale grupa rozpada się na dwie zwarte części "
                f"połączone tylko słabymi powiązaniami (podział na społeczności, rozdzielczość "
                f"{num(cfg.guard.get('resolution', 1.0))}); to połączenie biegnie między tymi częściami"
            )
            missing = "silniejszych powiązań między tymi dwiema częściami grupy"
        elif exists:
            status = "cut_by_guard"
            bridge = cfg.guard.get("bridge_min_weight", 0)
            reason = (
                f"dowody przekraczają próg (waga {num(edge.weight)}), ale to jedyne połączenie między dwiema "
                f"większymi grupami, a jedno słabe ogniwo mogłoby skleić niezwiązane kampanie; takie połączenie "
                f"(most) musi mieć wagę co najmniej {num(bridge)}"
            )
            missing = (
                f"brakuje {num(bridge - edge.weight)} do wagi wymaganej dla mostu albo drugiego połączenia "
                f"między tymi grupami"
            )
        elif vetoed:
            status = "veto"
            prim = [p for p in supporting + decisive if p["role"] == "supporting"]
            reason = (
                "mają różne identyfikatory, które w jednej kampanii lub na jednym koncie są zawsze takie same (weto): "
                + "; ".join(p["text"].replace(VETO_NOTE, "") for p in against if p["veto"])
                + (". Weto ma pierwszeństwo, choć łączy je " + "; ".join(p["brief"] for p in prim[:2]) if prim else "")
            )
            missing = (
                "połączenie zablokowane, dopóki identyfikatory się różnią: to ślady dwóch różnych kampanii lub kont"
            )
        elif raw >= thr and needs_backing(a, b, level, cfg, hits):
            status = "unbacked"
            backing = cfg.requires[level]["any_of"]
            need = sorted({self.fam_label(f) for f in backing})[:6]
            need = ", ".join(need[:-1]) + " lub " + need[-1] if len(need) > 1 else "".join(need)
            keys = join_pl([p["label"] for p in decisive + supporting if p["role"] != "corroborating"][:3])
            reason = (
                f"waga {num(raw)} przekracza próg {num(thr)}, ale łączy je tylko {keys}. Obie reklamy są z "
                f"Biblioteki reklam Meta, gdzie jeden reklamodawca prowadzi różne promocje pod tą samą stroną, "
                f"domeną i marką, więc na poziomie „{LEVEL_PL[level]}” połączenie musi potwierdzić wspólna treść "
                f"strony, te same obrazy, kit strony lub serwer; tutaj tego brak"
            )
            missing = f"potrzebny jeszcze jeden z tych dowodów: {need}"
        elif edge.primary <= 0 and edge.corroboration > 0:
            status = "corroboration_only"
            reason = (
                "wspólne są tylko dowody, które same nie tworzą połączenia, a jedynie wzmacniają istniejące "
                f"(na poziomie „{LEVEL_PL[level]}”): " + join_pl(sorted({self.fam_label(h.family) for h in positive}))
            )
            missing = f"potrzebny dowód, który sam tworzy połączenie, np. {self._could_link(level, hits)}"
        elif edge.primary <= 0:
            status = "common_only" if ignored else "no_evidence"
            if ignored:
                ex = "; ".join(f"{v['text']} ({v['rarity']})" for v in ignored[:2])
                reason = f"wspólne są tylko wartości zbyt powszechne, żeby coś znaczyć, np. {ex}"
            else:
                reason = "brak wspólnych dowodów"
            missing = f"potrzebna wspólna rzadka wartość, np. {self._could_link(level, hits)}"
        elif against_h and raw + edge.conflict >= thr:
            status = "conflict"
            reason = f"bez dowodu przeciw waga wyniosłaby {num(raw + edge.conflict)}, ale " + "; ".join(
                p["text"] for p in against
            )
            missing = f"brakuje {num(thr - raw)} do progu {num(thr)}"
        else:
            status = "below_threshold"
            prim = [p for p in supporting + decisive if p["role"] == "supporting"]
            reason = f"waga {num(raw)} jest poniżej progu {num(thr)}" + (
                "; łączy je tylko " + "; ".join(p["brief"] for p in prim[:2]) if prim else ""
            )
            missing = (
                f"brakuje {num(thr - raw)} do progu {num(thr)}; wystarczyłby jeszcze jeden niezależny dowód, "
                f"np. {self._could_link(level, hits)}"
            )
        strength = self.strength(edge.weight if exists else 0.0, decisive + supporting, level)
        sentence = self._link_sentence(
            a_id, b_id, level, status, strength, edge, decisive, supporting, ignored, reason, other_levels, against
        )
        return dict(
            a=a_id,
            b=b_id,
            level=level,
            status=status,
            linked=linked,
            strength=strength,
            weight=edge.weight,
            raw_weight=raw,
            threshold=thr,
            sentence=sentence,
            decisive=decisive,
            supporting=supporting,
            ignored_common=ignored[:12],
            against=against,
            waterfall=steps,
            reason=reason,
            missing=missing,
            other_levels=other_levels,
        )

    def _could_link(self, level: str, hits: list[Hit]) -> str:
        """Examples of families that could create a link at this level and are not already shared (wording only)."""
        rank, have = LEVEL_RANK[level], {h.family for h in hits}
        fams = [
            f
            for f in self.cfg.families.values()
            if not f.corroboration_only and LEVEL_RANK[f.tier] <= rank and f.name not in have
        ]
        fams.sort(key=lambda f: -f.weight)
        names = [self.fam_label(f.name) for f in fams[:3]]
        if not names:
            return "inny wspólny dowód"
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " lub " + names[-1]

    def strength(self, weight: float, parts: list[dict], level: str) -> str:
        if weight <= 0:
            return "brak"
        ident = any(
            self.cfg.families[p["family"]].identifier and p["role"] in ("decisive", "supporting") for p in parts
        )
        if weight >= STRENGTH_SURE or ident:
            return "pewne"
        if weight >= STRENGTH_STRONG:
            return "mocne"
        return "umiarkowane"

    def _link_sentence(
        self, a, b, level, status, strength, edge, decisive, supporting, ignored, reason, other_levels, against
    ) -> str:
        head = f"Materiały {a} i {b}"
        if status in ("linked", "cut_by_guard", "cut_by_community"):
            s = (
                f"{head}: połączenie {strength} na poziomie „{LEVEL_PL[level]}” ({self._level_gloss(level, ';')}"
                f"waga dowodów {num(edge.weight)} przy progu {num(self.cfg.thresholds[level])}). "
            )
            primary = [p for p in supporting if p["role"] == "supporting"]
            corrob = [p for p in supporting if p["role"] == "corroborating"]
            if decisive:
                k = len(decisive)
                s += (
                    "Rozstrzyga "
                    + "; ".join(p["text"] for p in decisive)
                    + f". Bez {plural(k, 'tego dowodu', 'tych dowodów', 'tych dowodów')} połączenia by nie było. "
                )
                if primary:
                    s += "Łączy je też: " + join_pl([p["label"] for p in primary[:3]]) + ". "
            else:
                top = primary[:3]
                s += "Łączą je przede wszystkim: " + "; ".join(p["brief"] for p in top)
                rest = len(primary) - len(top)
                s += (
                    f" (oraz {rest} {plural(rest, 'inna rodzina', 'inne rodziny', 'innych rodzin')} dowodów)"
                    if rest > 0
                    else ""
                ) + ". "
                alone = [p for p in primary if p["sufficient_alone"]]
                if len(alone) >= 2:
                    s += (
                        f"Żaden dowód nie jest konieczny: {len(alone)} z nich "
                        f"{'wystarczyłyby' if len(alone) < 5 else 'wystarczyłoby'} osobno. "
                    )
                else:
                    s += "Żaden pojedynczy dowód nie jest konieczny, decyduje ich suma. "
            if corrob:
                s += "Potwierdzają: " + join_pl([p["label"] for p in corrob[:3]])
                s += (
                    f" (i {len(corrob) - 3} {plural(len(corrob) - 3, 'inny dowód', 'inne dowody', 'innych dowodów')})"
                    if len(corrob) > 3
                    else ""
                )
                s += "; te dowody same nie tworzą połączenia, tylko je wzmacniają. "
            if against:
                s += "Przeciw: " + "; ".join(p["text"] for p in against) + ". "
            if ignored:
                k = len(ignored)
                s += (
                    f"Pominięto {k} {plural(k, 'wspólną wartość', 'wspólne wartości', 'wspólnych wartości')}"
                    f" jako zbyt powszechne, żeby coś znaczyć, np. {ignored[0]['text']} ({ignored[0]['rarity']}). "
                )
            if status in ("cut_by_guard", "cut_by_community"):
                s += "Połączenie jednak przecięto: " + reason + "."
            return s.strip()
        s = f"{head}: brak połączenia na poziomie „{LEVEL_PL[level]}”{self._level_gloss(level)}, bo {reason}."
        higher = [lv for lv in LEVELS if LEVEL_RANK[lv] > LEVEL_RANK[level] and other_levels.get(lv, 0) > 0]
        if higher:
            s += f" Na poziomie „{LEVEL_PL[higher[0]]}” te materiały są połączone."
        return s

    def _level_gloss(self, level: str, sep: str = "") -> str:
        """What a level claims, for the levels whose one-word name is not self-explanatory.
        sep="" gives " (gloss)", sep=";" gives "gloss; " to open a parenthesis that continues."""
        g = self.labels.get("levels", {}).get(level) if level != "campaign" else None
        if not g:
            return ""
        return f"{g}{sep} " if sep else f" ({g})"

    # ------------------------------------------------------------ nearest misses

    def _near_key(self, e: Edge):
        # evidence in favour (before conflicts), so a vetoed near-duplicate still counts as the nearest
        return (
            e.weight if e.cut else (e.primary + e.corroboration + e.bonus if e.primary > 0 else 0.0),
            e.primary,
            e.corroboration,
        )

    # ------------------------------------------------------------ group

    def group(self, gid: str, members: list[str], view: LevelView, score: float, confidence: str) -> dict:
        c, level = self.corpus, view.level
        ms = set(members)
        size = len(members)
        need = max(2, math.ceil(size / 2))
        common, ignored = [], []
        count: dict[tuple[str, str], int] = collections.Counter()
        for m in members:
            for t, vals in c.items[m].features.items():
                if t in self.cfg.type_to_family:
                    for v in vals:
                        count[(t, v)] += 1
        per_type = collections.Counter()
        rank = LEVEL_RANK[level]
        for (t, v), k in sorted(count.items(), key=lambda kv: (-kv[1], c.df[kv[0][0]][kv[0][1]], kv[0])):
            if k < need:
                continue
            fam = self.cfg.families[self.cfg.type_to_family[t]]
            val = dict(
                self.value(t, v),
                members=k,
                size=size,
                family=fam.name,
                label=self.fam_label(fam.name),
                primary=not fam.corroboration_only and LEVEL_RANK[fam.tier] <= rank,
            )
            if val["common"]:
                ignored.append(val)
                continue
            if per_type[t] >= 2 or any(x["text"] == val["text"] for x in common):
                continue
            per_type[t] += 1
            common.append(val)
        common.sort(key=lambda x: (not x["primary"], -x["members"], x["items"], -self.cfg.families[x["family"]].weight))
        # maximum spanning tree of the linked edges inside the group
        tree = spanning_edges(members, view.inside.get(gid, []))
        spanning = [self.link(e.a, e.b, level, e) for e in tree]
        decided = collections.Counter(p["family"] for s in spanning for p in s["decisive"])
        redundant = sum(1 for s in spanning if not s["decisive"])
        decided_by = [
            dict(family=f, label=self.fam_label(f), links=n, of=len(spanning)) for f, n in decided.most_common()
        ]
        # nearest item outside the group
        outside = [e for m in members for e in view.by_item.get(m, ()) if (e.a in ms) != (e.b in ms)]
        nearest = None
        if outside:
            e = max(outside, key=self._near_key)
            other = e.b if e.a in ms else e.a
            ex = self.link(e.a, e.b, level, e)
            nearest = dict(
                item=other,
                group=view.group_of.get(other),
                member=e.a if e.a in ms else e.b,
                status=ex["status"],
                raw_weight=ex["raw_weight"],
                reason=ex["reason"],
                missing=ex["missing"],
                sentence=ex["sentence"],
            )
        s = (
            f"Grupa {gid} ({size} {plural(size, 'materiał', 'materiały', 'materiałów')}, pewność "
            f"{CONFIDENCE_PL.get(confidence, confidence)}, poziom „{LEVEL_PL[level]}”"
            + (f": {self._level_gloss(level, ';')[:-2]}" if self._level_gloss(level) else "")
            + "). "
        )
        if common:
            top = common[:3]
            s += "Wspólne: " + "; ".join(f"{v['text']} (u {v['members']} z {size})" for v in top) + ". "
        n_sp = len(spanning)
        if decided_by:
            s += (
                f"Grupę {plural(n_sp, 'spaja', 'spajają', 'spaja')} {n_sp} "
                f"{plural(n_sp, 'połączenie', 'połączenia', 'połączeń')}. Dowody, bez których część z nich "
                "by zniknęła: " + join_pl([f"{d['label']} (w {d['links']} z {d['of']})" for d in decided_by[:3]]) + ". "
            )
        if redundant:
            weight = collections.Counter()
            for sp in spanning:
                if not sp["decisive"]:
                    for p in sp["supporting"]:
                        if p["role"] == "supporting":
                            weight[p["label"]] += p["contribution"]
            if n_sp == 1:
                lead = "Połączenie spajające grupę przetrwałoby"
            elif redundant == n_sp:
                lead = f"Każde z {n_sp} połączeń spajających grupę przetrwałoby"
            else:
                lead = f"{redundant} z {n_sp} połączeń spajających grupę przetrwałoby"
            s += (
                f"{lead} utratę dowolnego pojedynczego dowodu; najwięcej wnoszą: "
                + join_pl([k for k, _ in weight.most_common(3)])
                + ". "
            )
        if nearest:
            where = f"z grupy {nearest['group']}" if nearest["group"] else "bez grupy"
            s += f"Najbliżej z zewnątrz jest {mat(nearest['item'])} ({where}); nie dołącza, bo {nearest['reason']}."
        else:
            s += "Żaden materiał spoza grupy nie dzieli z nią dowodów."
        return dict(
            id=gid,
            level=level,
            size=size,
            members=members,
            confidence=confidence,
            score=score,
            sentence=s.strip(),
            common=common[:10],
            ignored_common=ignored[:10],
            decided_by=decided_by,
            spanning_links=spanning,
            nearest_other=nearest,
        )

    # ------------------------------------------------------------ item

    def item(self, item_id: str, view: LevelView) -> dict:
        out = self._item(item_id, view)
        it = self.corpus.items.get(item_id)
        risk = sorted(it.features.get("risk_flag", ())) if it else []
        if risk:  # safe-intake findings (ftf.extractor.safety): shown, never used for linking
            out["risk_flags"] = risk
            out["sentence"] += f" Uwaga, pliki ryzykowne: {'; '.join(risk)}."
        return out

    def _item(self, item_id: str, view: LevelView) -> dict:
        level = view.level
        gid = view.group_of.get(item_id)
        edges = view.by_item.get(item_id, [])
        size = len(view.named[gid]) if gid else 1
        if gid:
            linked = sorted((e for e in edges if e.linked), key=lambda e: -e.weight)
            links = [self.link(e.a, e.b, level, e) for e in linked[:3]]
            best = links[0]
            other = best["b"] if best["a"] == item_id else best["a"]
            if best["decisive"]:
                why = "; ".join(p["text"] for p in best["decisive"])
            else:
                labels = [p["label"] for p in best["supporting"]]
                rest = len(labels) - 3
                why = (
                    ", ".join(labels[:3]) + f" i {rest} {plural(rest, 'inny dowód', 'inne dowody', 'innych dowodów')}"
                    if rest > 0
                    else join_pl(labels)
                )
            s = (
                f"Materiał {item_id} należy do grupy {gid} ({size} {plural(size, 'materiał', 'materiały', 'materiałów')}"
                f", poziom „{LEVEL_PL[level]}”). "
                f"Najsilniej łączy go z materiałem {other}: {why} (waga dowodów {num(best['weight'])})."
            )
            if len(linked) == 1:
                s += " W grupie trzyma go tylko to jedno połączenie."
            else:
                s += f" Ma {len(linked)} {plural(len(linked), 'połączenie', 'połączenia', 'połączeń')} w grupie."
            return dict(id=item_id, level=level, group=gid, size=size, sentence=s, links=links, nearest=[])
        near = sorted(edges, key=self._near_key, reverse=True)[:3]
        nearest = []
        for e in near:
            other = e.b if e.a == item_id else e.a
            ex = self.link(e.a, e.b, level, e)
            nearest.append(
                dict(
                    item=other,
                    group=view.group_of.get(other),
                    status=ex["status"],
                    raw_weight=ex["raw_weight"],
                    weight=ex["weight"],
                    reason=ex["reason"],
                    missing=ex["missing"],
                    sentence=ex["sentence"],
                )
            )
        if nearest:
            n0 = nearest[0]
            where = f" (grupa {n0['group']})" if n0["group"] else ""
            s = (
                f"Materiał {item_id} nie ma grupy na poziomie „{LEVEL_PL[level]}”{self._level_gloss(level)}. "
                f"Najbliżej jest {mat(n0['item'])}{where}, ale {n0['reason']}. "
                f"{n0['missing'][:1].upper()}{n0['missing'][1:]}."
            )
        else:
            s = (
                f"Materiał {item_id} nie ma grupy na poziomie „{LEVEL_PL[level]}”{self._level_gloss(level)}: "
                f"nie dzieli z żadnym materiałem rzadkiej wartości ani podobieństwa."
            )
        return dict(id=item_id, level=level, group=None, size=1, sentence=s, links=[], nearest=nearest)

    # ------------------------------------------------------------ new material

    def assignment(self, a, groups: list[list[str]], group_ids: dict[tuple, str]) -> dict:
        """Explain an ftf.graph.Assignment made against `groups` (published groups and singletons)."""
        c, level = self.corpus, a.level
        thr, amb = self.cfg.thresholds[level], self.cfg.thresholds["ambiguity_margin"]
        new = c.items[a.item]
        best_edge, best_group = None, None
        for g in groups:
            for m in g:
                e = edge_at(new, c.items[m], level, c)
                if best_edge is None or self._near_key(e) > self._near_key(best_edge):
                    best_edge, best_group = e, g
        best = self.link(best_edge.a, best_edge.b, level, best_edge) if best_edge else None

        def gname(g: list[str] | None) -> str | None:
            if not g:
                return None
            return group_ids.get(tuple(g)) or (f"materiał {g[0]}" if len(g) == 1 else "grupa bez id")

        margin = round(a.score - a.runner_up, 3)
        runner = next((cnd for cnd in a.candidates[1:2]), None)
        runner_id = gname(runner["group"]) if runner else None
        if a.decision == "attach":
            s = f"Przypisanie: {gname(a.group)}. Najlepsze połączenie waży {num(a.score)} (próg {num(thr)}). "
            if best and best["decisive"]:
                s += "Rozstrzyga " + "; ".join(p["text"] for p in best["decisive"]) + ". "
            if a.runner_up > 0:
                s += f"Druga grupa ({runner_id}) ma {num(a.runner_up)}, przewaga {num(margin)} ≥ {num(amb)}."
            else:
                s += "Żadna inna grupa nie przekracza progu."
        elif a.decision == "ambiguous":
            s = (
                f"Niejednoznaczne: {gname(a.group)} ma {num(a.score)}, a {runner_id} {num(a.runner_up)}; "
                f"różnica {num(margin)} jest mniejsza niż {num(amb)}, więc potrzebna decyzja analityka."
            )
        else:
            if best and best_edge.hits:
                s = (
                    f"Nowa grupa: żaden opublikowany materiał nie przekracza progu {num(thr)}. "
                    f"Najbliżej jest {mat(best['b'] if best['a'] == a.item else best['a'])}"
                    f" ({gname(best_group)}), ale {best['reason']}."
                )
            else:
                s = "Nowa grupa: materiał nie dzieli dowodów z żadnym opublikowanym materiałem."
        return dict(
            decision=a.decision,
            group_id=gname(a.group) if a.group else None,
            score=a.score,
            runner_up=a.runner_up,
            runner_up_group=runner_id if a.runner_up > 0 else None,
            margin=margin,
            ambiguity_margin=amb,
            threshold=thr,
            sentence=s.strip(),
            best_link=best,
        )


def build_explanations(
    corpus: Corpus, views: dict[str, LevelView], groups_out: dict[str, list[dict]], data_root: str | None = None
) -> dict:
    """Precompute explanations for every group, every item and the links that matter.

    Links: the edges that hold each group together (maximum spanning forest: n-1 per group of n,
    the strongest first) and every link the chaining guard cut. A large campaign has close to
    n*(n-1)/2 linked pairs; the others are explained on request (API /explain/link computes them
    with the same Explainer.link, so the answer is the same).
    """
    ex = Explainer(corpus, data_root)
    out = {"n_items": corpus.n, "common_limit": corpus.common_limit, "levels": {}}
    for level, view in views.items():
        chosen = [e for gid, ms in view.named.items() for e in spanning_edges(ms, view.inside[gid])]
        chosen += [e for e in view.edges if e.cut and e.weight > 0]
        links = {f"{e.a}|{e.b}": ex.link(e.a, e.b, level, e) for e in chosen}
        groups = {
            g["id"]: ex.group(g["id"], g["members"], view, g["score"], g["confidence"]) for g in groups_out[level]
        }
        items = {i: ex.item(i, view) for i in view.ids}
        # groups and items refer to their links by key ("a|b"); each link is stored once (resolve_links)
        for g in groups.values():
            g["spanning_links"] = _refs(g["spanning_links"], links)
        for it in items.values():
            it["links"] = _refs(it["links"], links)
        out["levels"][level] = dict(links=links, groups=groups, items=items)
    return out


def _refs(objs: list[dict], links: dict[str, dict]) -> list[str]:
    keys = []
    for o in objs:
        k = f"{o['a']}|{o['b']}"
        links.setdefault(k, o)
        keys.append(k)
    return keys


def resolve_links(entry: dict, links: dict[str, dict]) -> dict:
    """A stored group or item explanation with its link keys replaced by the link explanations."""
    out = dict(entry)
    for field_name in ("spanning_links", "links"):
        if field_name in out and out[field_name] and isinstance(out[field_name][0], str):
            out[field_name] = [links[k] for k in out[field_name]]
    return out
