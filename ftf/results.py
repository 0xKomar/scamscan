"""Turn an evidence graph into the outputs the CLI, the pipeline and the API share.

`build_outputs` runs every link level once and returns:
- `export`: the JSON written to graph.json (nodes, per-level groups, edges with
  their evidence, chaining-guard cuts, registry events),
- `report`: a Markdown explanation of the groups and of every campaign-level link,
- `state`: the campaign registry to store for the next run,
- `stats`: per-level counts used to show how data flows through the linking stage.
"""

from __future__ import annotations

from ftf.graph import (
    LEVELS,
    Assignment,
    Corpus,
    build_graph,
    confidence_label,
    edges_inside_groups,
    group_shape,
    match_registry,
    score_group,
)

PREFIX = {"page": "P", "campaign": "C", "operator": "O", "tooling": "T"}


def hit_json(h) -> dict:
    return dict(
        family=h.family,
        tier=h.tier,
        corroboration_only=h.corroboration_only,
        strength=h.strength,
        contribution=h.contribution,
        values=h.values,
        common_ignored=h.common_ignored,
        detail=h.detail,
        conflict=h.conflict,
        conflict_values=h.conflict_values,
    )


def edge_json(e) -> dict:
    return dict(
        a=e.a,
        b=e.b,
        weight=e.weight,
        primary=e.primary,
        corroboration=e.corroboration,
        bonus=e.bonus,
        conflict=e.conflict,
        linked=e.linked,
        hits=[hit_json(h) for h in e.hits],
    )


def node_json(it) -> dict:
    return dict(
        id=it.id,
        parent=it.parent,
        title=it.title[:120],
        domain=it.domain,
        observed=it.observed.isoformat() if it.observed else None,
        n_features=sum(len(v) for v in it.features.values()),
        feature_types=sorted(it.features),
    )


def assignment_json(a: Assignment) -> dict:
    return dict(
        item=a.item,
        level=a.level,
        decision=a.decision,
        group=a.group,
        score=a.score,
        runner_up=a.runner_up,
        candidates=[
            dict(
                group=c["group"],
                score=c["score"],
                linked_members=c["linked_members"],
                evidence=[hit_json(h) for h in c["evidence"]],
            )
            for c in a.candidates
        ],
    )


NEAR_MISS_SHARE = 0.5  # graph.json keeps unlinked pairs whose evidence reaches half the threshold


def _kept(e, near: float) -> bool:
    raw = e.primary + e.corroboration + e.bonus - e.conflict if e.primary > 0 else 0.0
    return e.linked or e.cut or raw >= near


def build_outputs(corpus: Corpus, state: dict, data_root: str | None = None) -> tuple[dict, list[str], dict, dict]:
    """`export["explanations"]` holds the Polish explanations (see ftf.explain); the pipeline writes
    them to 06_report/explanations.json and leaves graph.json in its original shape."""
    from ftf.explain import LevelView, build_explanations

    cache: dict = {}
    views: dict = {}
    groups_by_level: dict = {}
    export = dict(nodes=[node_json(it) for it in corpus.items.values()], levels={})
    stats: dict = {}
    new_state = {}
    for level in LEVELS:
        g = build_graph(corpus, level, hit_cache=cache)
        named, events = match_registry(
            g.groups, state.get(level, {}), corpus.cfg.registry["same_campaign_jaccard"], PREFIX[level]
        )
        new_state[level] = named
        groups_out = []
        near = NEAR_MISS_SHARE * corpus.cfg.thresholds[level]
        inside = edges_inside_groups(named, g.edges)
        for cid, members in named.items():
            score, fams = score_group(members, inside[cid])
            groups_out.append(
                dict(
                    id=cid,
                    members=members,
                    score=score,
                    confidence=confidence_label(score),
                    families=fams,
                    **group_shape(members, inside[cid], corpus),
                )
            )
        groups_out.sort(key=lambda x: (-len(x["members"]), -x["score"]))
        singletons = [m[0] for m in g.groups if len(m) == 1]
        views[level] = LevelView(level, g.edges, named, list(corpus.items))
        groups_by_level[level] = groups_out
        export["levels"][level] = dict(
            groups=groups_out,
            singletons=singletons,
            # pairs that link, were cut, or come within half of the threshold ("near misses"); the many
            # weaker pairs are omitted here and computed on request (API /links)
            edges=[edge_json(e) for e in g.edges if _kept(e, near)],
            edges_omitted=sum(1 for e in g.edges if not _kept(e, near)),
            events=events,
            cut_by_guard=[dict(a=e.a, b=e.b, weight=e.weight, reason=e.cut_reason or "bridge") for e in g.cut_edges],
        )
        stats[level] = dict(
            pairs_with_evidence=len(g.edges),
            linked=sum(e.linked for e in g.edges),
            blocked_by_conflict=sum(1 for e in g.edges if not e.linked and e.conflict and e.primary),
            corroboration_only=sum(1 for e in g.edges if not e.primary and e.corroboration),
            cut_by_guard=len(g.cut_edges),
            groups=len(groups_out),
            items_in_groups=sum(len(x["members"]) for x in groups_out),
            singletons=len(singletons),
            registry_events=len(events),
        )
    export["explanations"] = build_explanations(corpus, views, groups_by_level, data_root)
    lines = analyst_note(corpus, export, stats)
    return export, lines, new_state, stats


def _event_pl(e: str) -> str:
    for en, pl in (
        (": new group ", ": nowa grupa "),
        (": members changed ", ": zmiana składu "),
        (": merges previous groups ", ": łączy wcześniejsze grupy "),
        (": no longer a group (was ", ": nie jest już grupą (było "),
    ):
        e = e.replace(en, pl)
    return e


def analyst_note(corpus: Corpus, export: dict, stats: dict, max_links: int = 60, max_alone: int = 40) -> list[str]:
    """report.md: an analyst's note in Polish, built only from the stored explanations."""
    from ftf.explain import LEVEL_PL, plural

    ex = export["explanations"]["levels"]
    camp = ex["campaign"]
    st = stats["campaign"]
    n = corpus.n
    lines = [
        "# Notatka analityczna: powiązania materiałów",
        "",
        f"Przeanalizowano {n} {plural(n, 'materiał', 'materiały', 'materiałów')}. "
        f"Na poziomie kampanii powstało {st['groups']} {plural(st['groups'], 'grupa', 'grupy', 'grup')} "
        f"obejmujących {st['items_in_groups']} materiałów; {st['singletons']} "
        f"{plural(st['singletons'], 'materiał pozostał', 'materiały pozostały', 'materiałów pozostało')} bez grupy. "
        f"Wartość uznajemy za zbyt powszechną, gdy występuje w co najmniej {corpus.common_limit} materiałach "
        f"albo jest na liście wartości typowych dla zwykłych stron; takie wartości pokazujemy, ale nie liczymy.",
        "",
        "**Jak czytać:** dowód *rozstrzygający* to taki, bez którego połączenie by nie powstało (sprawdzamy to, "
        "licząc wagę ponownie bez tej rodziny dowodów). *Wspierające* dowody tylko podnoszą wagę. "
        "*Przeciw* to sprzeczne identyfikatory, które odejmują wagę albo blokują połączenie.",
        "",
    ]
    import collections

    decided = collections.Counter()
    linked = [lk for lk in camp["links"].values() if lk["linked"]]
    for lk in linked:
        for p in lk["decisive"]:
            decided[p["label"]] += 1
    redundant = sum(1 for lk in linked if not lk["decisive"])
    if linked:
        lines += ["## Co rozstrzyga o połączeniach (poziom kampanii)", ""]
        for lab, k in decided.most_common(8):
            lines.append(
                f"- {lab}: rozstrzyga {k} z {len(linked)} wyjaśnionych połączeń (trzymających grupy i najsilniejszych dla materiałów)"
            )
        if redundant:
            lines.append(
                f"- {redundant} z {len(linked)} połączeń ma nadmiarowe dowody (żaden pojedynczy nie jest konieczny)"
            )
        lines.append("")
    for level in ("campaign", "operator", "page", "tooling"):
        lv = ex[level]
        groups = sorted(lv["groups"].values(), key=lambda g: (-g["size"], -g["score"]))
        lines += [f"## Grupy na poziomie: {LEVEL_PL[level]}", ""]
        if not groups:
            lines += ["Brak grup.", ""]
        for g in groups:
            lines.append(f"### {g['id']}: {', '.join(g['members'])}")
            lines.append("")
            lines.append(g["sentence"])
            if level == "campaign":
                if g["common"]:
                    lines.append("")
                    lines.append("Wspólne wartości:")
                    for v in g["common"][:6]:
                        lines.append(f"- {v['text']}: w {v['members']} z {g['size']} członków grupy, {v['rarity']}")
                if g["ignored_common"]:
                    lines.append(
                        "- pominięte jako powszechne: "
                        + "; ".join(f"~~{v['text']}~~ ({v['rarity']})" for v in g["ignored_common"][:3])
                    )
            lines.append("")
        events = export["levels"][level]["events"]
        if events:
            lines += [
                "Zmiany od poprzedniego przebiegu (rejestr kampanii):",
                *[f"- {_event_pl(e)}" for e in events],
                "",
            ]
        cut = export["levels"][level]["cut_by_guard"]
        if cut:
            lines += [
                "Połączenia przecięte przez zabezpieczenie przed łańcuchowaniem:",
                *[
                    f"- {lv['links'].get(c['a'] + '|' + c['b'], {}).get('sentence', c['a'] + ' — ' + c['b'])}"
                    for c in cut
                ],
                "",
            ]
    alone = [i for i in camp["items"].values() if not i["group"]]
    if alone:
        lines += ["## Materiały bez kampanii: dlaczego zostały same", ""]
        for i in alone[:max_alone]:
            lines.append(f"- {i['sentence']}")
        if len(alone) > max_alone:
            lines.append(f"- … i {len(alone) - max_alone} kolejnych (pełna lista w explanations.json)")
        lines.append("")
    if linked:
        lines += ["## Uzasadnienie połączeń (poziom kampanii, najsilniejsze najpierw)", ""]
        for lk in sorted(linked, key=lambda x: -x["weight"])[:max_links]:
            lines.append(f"- {lk['sentence']}")
            for p in lk["against"]:
                lines.append(f"  - przeciw: {p['text']}")
        if len(linked) > max_links:
            lines.append(f"- … i {len(linked) - max_links} kolejnych (pełna lista w explanations.json)")
        lines.append("")
    if corpus.unmapped:
        lines += [f"Typy cech nieprzypisane do żadnej rodziny (nie liczą się): {', '.join(corpus.unmapped)}", ""]
    return lines


# ---------------------------------------------------------------- enriched dataset (one row per material)

DATASET_FEATURES = {
    "persons": ["person_ref", "person_face"],
    "brands": ["brand_impersonated", "brand_logo"],
    "scam_category": ["scam_category"],
    "techniques": ["persuasion_technique"],
    "keywords": ["keyword"],
    "domains": ["page_domain"],
    "registered_domains": ["page_reg_domain"],
    "redirect_hosts": ["redirect_host"],
    "backend_hosts": ["har_host", "third_party_host"],
    "registrar": ["registrar"],
    "registration_day": ["registration_day"],
    "nameservers": ["nameserver_set"],
    "advertiser_page": ["ad_library_page_name"],
    "advertiser_page_id": ["ad_library_page_id"],
    "posting_account": ["social_account"],
    "tracker_ids": [
        "aio_campaign_uuid",
        "aio_owner_uuid",
        "fb_pixel",
        "google_ads_id",
        "fb_campaign_id",
        "binom_trk_camp",
        "tracking_id",
    ],
    # Polish labels from the safe-intake scan (ftf.extractor.safety): programs, APK, macros, archive bombs
    "risk_flags": ["risk_flag"],
}


def dataset_rows(corpus: Corpus, export: dict) -> list[dict]:
    """The enriched, ordered dataset: per material its main features and its group at every level.
    `duplicate_of` names the representative of the material's page-level group (re-captures, copies)."""
    group_of, rep_of = {}, {}
    for level, body in export["levels"].items():
        for g in body["groups"]:
            for m in g["members"]:
                group_of[(level, m)] = g["id"]
                rep_of[(level, m)] = g.get("representative")
    rows = []
    for it in sorted(corpus.items.values(), key=lambda x: x.id):
        row = dict(
            id=it.id,
            parent=it.parent,
            title=it.title[:200],
            domain=it.domain,
            observed=it.observed.isoformat() if it.observed else None,
            registered=it.registered.isoformat() if it.registered else None,
        )
        for col, types in DATASET_FEATURES.items():
            row[col] = sorted({v for t in types for v in it.features.get(t, ())})[:25]
        for level in LEVELS:
            row[f"{level}_group"] = group_of.get((level, it.id))
        rep = rep_of.get(("page", it.id))
        row["duplicate_of"] = rep if rep and rep != it.id else None
        row["n_feature_types"] = len(it.features)
        rows.append(row)
    return rows


def write_dataset(rows: list[dict], out_dir: str) -> list[str]:
    """dataset.jsonl (lists kept) and dataset.csv (lists joined with ' | ')."""
    import csv
    import json
    import os

    os.makedirs(out_dir, exist_ok=True)
    jl, cs = os.path.join(out_dir, "dataset.jsonl"), os.path.join(out_dir, "dataset.csv")
    with open(jl, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    if rows:
        with open(cs, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            for r in rows:
                w.writerow({k: " | ".join(v) if isinstance(v, list) else v for k, v in r.items()})
    return [jl, cs]
