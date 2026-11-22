"""Evidence graph: typed relations between items, link levels, campaigns.

Each item is a set of typed feature values. Two items are compared family by
family (see config/relations.toml). A shared value counts in proportion to
how rare it is in the corpus; values that occur in too many items are listed
as "common, ignored" and never scored.

Edges follow a primary/corroboration split: at a given link level only
families of that tier or lower can create an edge. Everything else, and all
families marked corroboration_only, can only strengthen an edge that primary
evidence has already created, and by at most `corroboration_cap` times the
primary weight. A group of items is a connected component of linked edges.
Group confidence = total edge weight / member count, plus a bonus when more
than one relation family supports it.

Design ideas taken from Ledgerhound (typed weighted relations, corroboration-only
relations, diversity bonus, stable campaign ids across runs) and MISP
(over-correlation cap). Only ideas were reused, no code.

The engine lives in ftf/engine/ (config, items, similarity, corpus, evidence, grouping,
assignment, registry); this module re-exports it, so `from ftf.graph import ...` keeps working.
"""

from __future__ import annotations

from ftf.engine.assignment import (  # noqa: F401  re-exported
    Assignment,
    GroupCandidate,
    assign,
)
from ftf.engine.config import (  # noqa: F401  re-exported
    LEVEL_RANK,
    LEVELS,
    VISUAL_TYPES,
    Config,
    Family,
)
from ftf.engine.corpus import (  # noqa: F401  re-exported
    Corpus,
)
from ftf.engine.evidence import (  # noqa: F401  re-exported
    Edge,
    Hit,
    edge_at,
    needs_backing,
    pair_hits,
)
from ftf.engine.grouping import (  # noqa: F401  re-exported
    TEXT_TERMS_PER_ITEM,
    Graph,
    apply_chaining_guard,
    build_graph,
    candidate_pairs,
    components,
    confidence_label,
    cut_edges,
    edges_inside_groups,
    group_shape,
    score_group,
    spanning_edges,
    split_communities,
)
from ftf.engine.items import (  # noqa: F401  re-exported
    HOST_TYPES,
    Item,
    drop_shared_infrastructure,
    enrich_generic,
    enrich_with_rdap,
    load_items,
    merge_visual_hashes,
)
from ftf.engine.registry import (  # noqa: F401  re-exported
    match_registry,
)
from ftf.engine.similarity import (  # noqa: F401  re-exported
    Similarities,
    tag_shingles,
)
