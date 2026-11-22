"""Optional second opinion for borderline pairs: OpenAI Decisions API (calibrated yes/no).

Off by default. When enabled (`--judge` / run param `judge`), before grouping we ask one
question for each pair at the campaign level whose evidence weight lies in the
borderline zone (config [judge] zone) and which the engine did not link and did not veto.
The model sees only what the engine already established (page names, titles, domains and
the shared evidence with its strengths: "computed facts"), not the full texts. A "yes"
(probability >= threshold) adds an `llm_judge` piece of evidence that lifts the edge to the
threshold; it can never remove a link the engine made.

Measured on the public pairs of the gold set (eval/gold, dev 192 / validation 92 pairs):
campaign F1 0.951 -> 0.961 (dev, mean over thresholds 0.10..0.60, never below the engine)
and 0.962 -> 0.972 (validation). The gold labels come from language models too, so the gain
may be overstated. Format chosen among 6 variants by dev only (scratch experiment, METHODOLOGY).

Data: by default only public materials (Meta Ad Library ads, URL inputs, urlscan captures)
are sent; `judge_all` sends any material (do this only with a zero-data-retention account).
Verdicts are cached per pair and payload (data/judge_cache.json), so a pair is asked once.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import urllib.request

from ftf.graph import Corpus, edge_at, pair_hits

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(HERE, "data", "judge_cache.json")
ENDPOINT = "https://api.openai.com/v1/decisions"
MODEL = "gpt-6-luna"
QUESTION = (
    "Material A and material B are suspicious online ads or landing pages. Are they part of the SAME fraud "
    "CAMPAIGN: the same promotion run by the same actor (same lure/offer and creative or text, possibly rotated "
    "across advertiser pages or domains)? Answer false when they only share a theme, a celebrity, a generic host, "
    "or when they are different promotions of the same advertiser. Trust computed_facts for what the two "
    "materials share."
)


def is_public(item) -> bool:
    src = item.sources or {}
    return bool(
        src.get("ad_library")
        or src.get("urlscan_uuid")
        or src.get("url_input")
        or "ad_library_page_id" in item.features
    )


def _side(item) -> dict:
    return {
        "advertiser_page": sorted(item.features.get("ad_library_page_name", ()))[:1] or None,
        "title": (item.title or "")[:200],
        "domains": sorted(item.features.get("page_reg_domain", ()))[:5],
    }


def _facts(a, b, corpus: Corpus, hits) -> dict:
    return {
        "shared_evidence": [
            {"family": h.family, "strength": round(h.strength, 2), "values": [v[:60] for v in h.values[:3]]}
            for h in hits
            if h.contribution > 0
        ],
        "conflicting_identifiers": [v for h in hits if h.conflict for v in h.conflict_values][:3],
        "same_advertiser_page": bool(
            set(a.features.get("ad_library_page_id", ())) & set(b.features.get("ad_library_page_id", ()))
        ),
        "text_similarity_tfidf": round(corpus.sim.text(a.id, b.id) or 0.0, 2),
    }


def borderline_pairs(corpus: Corpus, level: str = "campaign", include_private: bool = False) -> list[tuple]:
    from ftf.graph import candidate_pairs

    lo, hi = corpus.cfg.judge.get("zone", [0.3, 1.5])
    out = []
    for x, y in candidate_pairs(corpus, list(corpus.items)):
        a, b = corpus.items[x], corpus.items[y]
        if not include_private and not (is_public(a) and is_public(b)):
            continue
        hits = pair_hits(a, b, corpus)
        e = edge_at(a, b, level, corpus, hits)
        raw = e.primary + e.corroboration + e.bonus - e.conflict if e.primary > 0 else 0.0
        if e.weight == 0 and lo <= raw < hi and not any(h.veto for h in hits):
            out.append((x, y, hits))
    return out


def _ask(payload: dict, key: str) -> float | None:
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    for _ in range(3):
        try:
            d = json.load(urllib.request.urlopen(req, timeout=60))
            return float(d["answers"][0]["probability"])
        except Exception:  # noqa: BLE001 - retried, then the pair stays unjudged
            continue
    return None


def judge(
    corpus: Corpus, include_private: bool = False, api_key: str | None = None, cache_path: str = CACHE, workers: int = 8
) -> dict:
    """Fill corpus.judged {(a, b): probability} for borderline pairs; returns a small report."""
    key = api_key or os.environ.get("OPENAI_API_KEY")
    if not key:
        return {"enabled": False, "reason": "no OPENAI_API_KEY"}
    cache = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as fh:
            cache = json.load(fh)
    todo, judged = [], {}
    pairs = borderline_pairs(corpus, include_private=include_private)
    for x, y, hits in pairs:
        a, b = corpus.items[x], corpus.items[y]
        payload = {
            "model": MODEL,
            "questions": [{"type": "predicate", "name": "same_campaign", "instructions": QUESTION}],
            "input": json.dumps(
                {"material_A": _side(a), "material_B": _side(b), "computed_facts": _facts(a, b, corpus, hits)},
                ensure_ascii=False,
            ),
        }
        h = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]
        if h in cache:
            judged[(x, y)] = cache[h]
        else:
            todo.append(((x, y), h, payload))
    with cf.ThreadPoolExecutor(workers) as ex:
        for (pair, h, _), p in zip(todo, ex.map(lambda t: _ask(t[2], key), todo)):
            if p is not None:
                cache[h] = p
                judged[pair] = p
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, "w", encoding="utf-8") as fh:
        json.dump(cache, fh)
    corpus.judged = judged
    thr = corpus.cfg.judge.get("threshold", 0.5)
    return {
        "enabled": True,
        "borderline_pairs": len(pairs),
        "asked": len(todo),
        "from_cache": len(pairs) - len(todo),
        "yes": sum(p >= thr for p in judged.values()),
    }
