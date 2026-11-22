"""Score a built graph against the external test set's expected grouping.

  python eval/external_check.py <graph.json> <expected_grouping.json>

expected_grouping.json: {"items": {id: {"bucket": "known"|1|2|3|4, "campaign": label,
"operator": label, "unsure": bool}}}. Buckets 3 (phishing) and 4 (genuine sites)
must never share a group with scam items. Pairwise precision and recall are
computed on items whose label is not marked unsure.
"""

import collections
import json
import sys


def main(graph_path: str, expected_path: str) -> None:
    with open(graph_path, encoding="utf-8") as fh:
        graph = json.load(fh)
    with open(expected_path, encoding="utf-8") as fh:
        exp = json.load(fh)["items"]

    def bucket(i: str) -> str:
        return str(exp.get(i, {}).get("bucket", "?"))

    for level in ("campaign", "operator", "tooling"):
        lv = graph["levels"][level]
        mixed = [
            g["id"]
            for g in lv["groups"]
            if any(bucket(m) in ("3", "4") for m in g["members"])
            and any(bucket(m) not in ("3", "4") for m in g["members"])
        ]
        print(
            f"{level}: {len(lv['groups'])} groups, {len(lv['singletons'])} singletons, "
            f"{len(lv.get('cut_by_guard', []))} bridges cut, negatives grouped with scams: {mixed or 'none'}"
        )
    for level in ("campaign", "operator"):
        group_of = {m: g["id"] for g in graph["levels"][level]["groups"] for m in g["members"]}
        sure = [i for i, v in exp.items() if not v.get("unsure")]
        counts = collections.Counter()
        for n, a in enumerate(sure):
            for b in sure[n + 1 :]:
                predicted = a in group_of and group_of.get(a) == group_of.get(b)
                expected = exp[a][level] == exp[b][level]
                counts["tp" if predicted and expected else "fp" if predicted else "fn" if expected else "tn"] += 1
        p = counts["tp"] / max(counts["tp"] + counts["fp"], 1)
        r = counts["tp"] / max(counts["tp"] + counts["fn"], 1)
        print(
            f"{level}: pairwise precision {p:.2f}, recall {r:.2f} on {len(sure)} items with sure labels "
            f"(tp {counts['tp']}, fp {counts['fp']}, fn {counts['fn']})"
        )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
