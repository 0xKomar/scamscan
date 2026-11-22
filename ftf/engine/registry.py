"""Stable campaign ids across runs: a new group keeps a stored id when enough of its members carry over."""

from __future__ import annotations


def match_registry(
    groups: list[list[str]], previous: dict[str, list[str]], jaccard_min: float, prefix: str
) -> tuple[dict[str, list[str]], list[str]]:
    """Keep campaign ids stable across runs; report created, grown, merged and split groups.

    A new group keeps a stored id when enough of the stored members are still in
    it (containment), so a campaign that grows from 11 to 24 ads keeps its id.
    """
    out, events, used = {}, [], set()
    counter = max([int(k.split("-")[-1]) for k in previous if k.split("-")[-1].isdigit()] or [0])
    for g in groups:
        if len(g) < 2:
            continue
        scores = sorted(((len(set(g) & set(m)) / len(set(m)), cid) for cid, m in previous.items() if m), reverse=True)
        overlapping = [cid for j, cid in scores if j > 0]
        best_j, best_id = scores[0] if scores else (0.0, None)
        if best_id and best_j >= jaccard_min and best_id not in used:
            cid = best_id
            if set(g) != set(previous[cid]):
                events.append(f"{cid}: members changed {sorted(previous[cid])} -> {g}")
        else:
            counter += 1
            cid = f"{prefix}-{counter:03d}"
            events.append(f"{cid}: new group {g}")
        if len(overlapping) > 1:
            events.append(f"{cid}: merges previous groups {overlapping}")
        used.add(cid)
        out[cid] = g
    for cid, m in previous.items():
        if cid not in used:
            events.append(f"{cid}: no longer a group (was {m})")
    return out, events
