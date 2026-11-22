"""usage: python -I eval/harness/errors.py <config> <round> <campaign|operator> [fp|fn]   (run from the repo root)"""
import collections, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'gold'))
import pool
from gold import load_entries, final_label, Label
cfgp, rnd, lvl, kind = sys.argv[1], sys.argv[2], sys.argv[3], (sys.argv[4] if len(sys.argv) > 4 else 'fp')
pos = {Label.same_campaign} if lvl == 'campaign' else {Label.same_campaign, Label.same_operator_or_tooling}
mats = pool.Materials(); pool.CONFIGS[cfgp] = cfgp; run = pool.EngineRun(mats, cfgp)
nm = lambda r: ((r.get('ad') or {}).get('page_name') or r.get('title') or '')[:22]
for e in load_entries():
    if e.round.value != rnd or final_label(e) in (None, Label.unclear) or e.a not in mats.byid or e.b not in mats.byid:
        continue
    g = final_label(e) in pos; v = run.verdict(e.a, e.b, lvl)
    if (kind == 'fp' and v['group'] and not g) or (kind == 'fn' and g and not v['group']):
        hits = [(h.family, round(h.contribution, 2)) for h in run.hits_of(e.a, e.b) if h.contribution > 0 or h.conflict]
        print(f"edge={int(v['edge'])} {nm(mats.record(e.a))} || {nm(mats.record(e.b))} | {hits} | {(e.human_note or e.labeller_a.note)[:70]}")
