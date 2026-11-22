"""Where the evaluation data lives (all of it gitignored, under data/).

Default root: <repo>/data/eval, or $FTF_EVAL_DATA.  Layout:
  external/features/             113-item external set (13 organizer + 100 external feature records)
  external/expected_grouping.json  hand-written campaign/operator labels for that set
  external/rdap_summary.json     RDAP summary for the sample + external domains
  synth/                         eval/synth.py output (manifest.json + records/)
  ds/                            converted public datasets (purino_feats, netlab60, pp_eval)

A scratch folder in the old session layout (merged_feats/, external/, infra/, synth/, ds/) can still be
used through $FTF_SCRATCH or an explicit --scratch argument.  Never point these at /tmp: the OS wipes it.
"""

import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def eval_root() -> str:
    return os.environ.get("FTF_EVAL_DATA") or os.path.join(ROOT, "data", "eval")


def eval_paths(scratch: str | None = None) -> dict:
    scratch = scratch or os.environ.get("FTF_SCRATCH")
    if scratch:
        return {
            "ext": os.path.join(scratch, "merged_feats"),
            "expected": os.path.join(scratch, "external", "expected_grouping.json"),
            "rdap": os.path.join(scratch, "infra", "rdap_summary.json"),
            "synth": os.path.join(scratch, "synth"),
            "ds": os.path.join(scratch, "ds"),
        }
    e = eval_root()
    return {
        "ext": os.path.join(e, "external", "features"),
        "expected": os.path.join(e, "external", "expected_grouping.json"),
        "rdap": os.path.join(e, "external", "rdap_summary.json"),
        "synth": os.path.join(e, "synth"),
        "ds": os.path.join(e, "ds"),
    }
