"""Strata: known hard patterns, used only to decide how many pairs of each kind to draw.

A stratum is a sampling device, never a label: a pair in "identical title on different domains" may well be
the same campaign or not; the stratum only guarantees that enough such pairs are labelled to measure them.
A pair can match several strata; `primary_stratum` picks the rarest (the first in DRAW_ORDER).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Stratum(StrEnum):
    title_cross_domain = "title_cross_domain"            # identical long title on different domains
    vetoed_template = "vetoed_template"                  # same page/template but conflicting tracker campaign id
    image_only = "image_only"                            # a shared image is the only evidence
    backend_host_only = "backend_host_only"              # a shared third-party / backend host is the only evidence
    page_name_diff_id = "page_name_diff_id"              # same advertiser page name, different page id
    corroboration_only = "corroboration_only"            # person / brand / category / narrative only
    bridge_cut = "bridge_cut"                            # edge cut by the chaining guard
    ad_vs_landing = "ad_vs_landing"                      # a Meta ad and a landing page (across sources)
    same_text_diff_creative = "same_text_diff_creative"  # same text, different creative
    # general candidate kinds, so every pool pair has a stratum
    engine_linked = "engine_linked"                      # the engine links it (campaign level), none of the above
    near_threshold = "near_threshold"                    # campaign weight in [0.3, 1.2], none of the above
    baseline_only = "baseline_only"                      # a baseline links it, the engine does not
    other_shared = "other_shared"                        # some shared evidence, none of the above
    random_background = "random_background"              # random pair with no shared evidence


# rarest / most specific first: a pair is drawn for the first stratum it matches
DRAW_ORDER = [Stratum.vetoed_template, Stratum.bridge_cut, Stratum.ad_vs_landing, Stratum.title_cross_domain,
              Stratum.page_name_diff_id, Stratum.backend_host_only, Stratum.image_only,
              Stratum.same_text_diff_creative, Stratum.corroboration_only, Stratum.baseline_only,
              Stratum.near_threshold, Stratum.engine_linked, Stratum.other_shared, Stratum.random_background]

# family names of config/relations_full.toml and config/relations.toml
IMAGE_FAMILIES = {"shared_visuals", "reused_image"}   # same names in both configs
HOST_FAMILIES = {"shared_backend_host", "referenced_hosts"}
TEMPLATE_FAMILIES = {"same_landing", "shared_page_assets", "same_layout", "similar_html", "kit_template",
                     "page_structure", "kit_paths", "kit_runtime", "backend_shape", "same_copy", "near_identical_text",
                     "shared_inline_scripts", "dom_skeleton", "shared_domain", "same_kit"}
MIN_TITLE_LEN = 30


@dataclass
class PairFacts:
    """Everything the strata need about a pair; computed by pool.py from the raw records and the engine."""
    sources: tuple[str, str]
    families: set[str] = field(default_factory=set)        # positive-contribution families (full config)
    primary_families: set[str] = field(default_factory=set)  # of those, the ones that can create a link
    vetoed: bool = False                                    # a conflict veto fired (tracker campaign / owner id)
    title_a: str = ""
    title_b: str = ""
    domains_a: set[str] = field(default_factory=set)
    domains_b: set[str] = field(default_factory=set)
    page_ids_a: set[str] = field(default_factory=set)
    page_ids_b: set[str] = field(default_factory=set)
    page_names_a: set[str] = field(default_factory=set)
    page_names_b: set[str] = field(default_factory=set)
    text_cosine: float = 0.0
    visual_a: bool = False                                  # has any image hash
    visual_b: bool = False
    shared_visual: bool = False                             # shares a near-duplicate image group
    bridge_cut: bool = False                                # cut by the chaining guard (campaign, default config)
    engine_linked: bool = False                             # campaign edge or same campaign group (default config)
    campaign_raw: float = 0.0                               # campaign weight before threshold (default config)
    baseline_linked: bool = False
    random: bool = False


def _norm(t: str) -> str:
    return " ".join(t.lower().split())


def strata_of(f: PairFacts) -> list[Stratum]:
    out = []
    if f.vetoed and f.families & TEMPLATE_FAMILIES:
        out.append(Stratum.vetoed_template)
    if f.bridge_cut:
        out.append(Stratum.bridge_cut)
    kinds = set(f.sources)
    if "meta_ad" in kinds and kinds & {"external", "organizer"}:
        out.append(Stratum.ad_vs_landing)
    ta, tb = _norm(f.title_a), _norm(f.title_b)
    if ta and ta == tb and len(ta) >= MIN_TITLE_LEN and f.domains_a and f.domains_b \
            and not (f.domains_a & f.domains_b):
        out.append(Stratum.title_cross_domain)
    if f.page_names_a & f.page_names_b and f.page_ids_a and f.page_ids_b and not (f.page_ids_a & f.page_ids_b):
        out.append(Stratum.page_name_diff_id)
    if f.primary_families and f.primary_families <= HOST_FAMILIES:
        out.append(Stratum.backend_host_only)
    if (f.primary_families and f.primary_families <= IMAGE_FAMILIES) or (f.shared_visual and not f.primary_families):
        out.append(Stratum.image_only)
    if f.text_cosine >= 0.9 and f.visual_a and f.visual_b and not f.shared_visual:
        out.append(Stratum.same_text_diff_creative)
    if f.families and not f.primary_families:
        out.append(Stratum.corroboration_only)
    if f.baseline_linked and not f.engine_linked:
        out.append(Stratum.baseline_only)
    if 0.3 <= f.campaign_raw <= 1.2:
        out.append(Stratum.near_threshold)
    if f.engine_linked:
        out.append(Stratum.engine_linked)
    if f.families and not out:
        out.append(Stratum.other_shared)
    if f.random and not f.families and not f.baseline_linked:
        out.append(Stratum.random_background)
    return out


def primary_stratum(strata: list[str]) -> str:
    for s in DRAW_ORDER:
        if s in strata:
            return s.value
    return Stratum.other_shared.value
