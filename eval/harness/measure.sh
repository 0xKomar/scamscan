#!/bin/zsh
# usage: eval/harness/measure.sh <config> <tag>      (run from the repo root)
# Sample LOO, external check and stress for one config.  Data: $FTF_EVAL_DATA (default <repo>/data/eval);
# run outputs go to $FTF_EVAL_DATA/runs/<tag>.
REPO=${0:A:h:h:h}
D=${FTF_EVAL_DATA:-$REPO/data/eval}
C=$1; T=$2; O=$D/runs/$T; mkdir -p $O
P=$REPO/.venv/bin/python
FEAT=$REPO/out/features
RDAP=$D/external/rdap_summary.json
echo "== sample"; $P -I -m ftf.run eval --features $FEAT --rdap $RDAP --truth eval/truth.json --config $C --out $O/sample --state $O/state.json 2>&1 | grep -iE "loo|leave|manual|tooling|campaign|operator" | head -12
echo "== external"; $P -I -m ftf.run build --features $D/external/features --rdap $RDAP --config $C --out $O/ext --state $O/state_ext.json >/dev/null 2>&1; $P -I eval/external_check.py $O/ext/graph.json $D/external/expected_grouping.json | tail -8
echo "== stress"; timeout 600 $P -I eval/stress.py --features $FEAT --synth $D/synth --rdap $RDAP --config $C 2>&1 | grep -iE "attach|wrong|campaign|tooling" | head -12
