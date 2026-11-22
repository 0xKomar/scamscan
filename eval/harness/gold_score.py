"""usage: python -I eval/harness/gold_score.py <config> [<config> ...]  -> campaign/operator P R F1 on dev and validation.

Run from the repo root.  Data come from eval/gold/pool.py ($FTF_EVAL_DATA, default <repo>/data/eval).
n = gold pairs scored (both items loaded); fewer than before means items of the external set are missing.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'gold'))
import pool
from gold import load_entries, final_label, Label
mats = pool.Materials()
E = load_entries()
for cfgp in sys.argv[1:]:
    pool.CONFIGS[cfgp] = cfgp
    run = pool.EngineRun(mats, cfgp)
    for rnd in ('dev', 'validation'):
        labelled = [e for e in E if e.round.value == rnd and final_label(e) not in (None, Label.unclear)]
        es = [e for e in labelled if e.a in mats.byid and e.b in mats.byid]
        out = []
        for lvl, pos in (('campaign', {Label.same_campaign}), ('operator', {Label.same_campaign, Label.same_operator_or_tooling})):
            tp = fp = fn = 0
            for e in es:
                g = final_label(e) in pos
                p = run.verdict(e.a, e.b, lvl)['group']
                tp += p and g; fp += p and not g; fn += g and not p
            P = tp / max(1, tp + fp); R = tp / max(1, tp + fn)
            out.append(f"{lvl[:4]} P {P:.2f} R {R:.2f} F1 {2*P*R/max(1e-9,P+R):.2f} fp{fp} fn{fn}")
        print(f"{os.path.basename(cfgp):28} {rnd:10} n{len(es)}/{len(labelled)} " + " | ".join(out), flush=True)
