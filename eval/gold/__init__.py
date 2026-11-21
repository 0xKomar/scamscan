"""Gold-set evaluation of the campaign-linking engine: labelled pairs of materials.

Flow: pool.py (candidate pairs) -> sample.py (rounds + stratified draw) -> labelling.py (labellers A and B)
-> review.py (human review of contested pairs) -> score.py (precision-first metrics per method and stratum).
Data lives in data/gold/ (gitignored). The rubric is eval/gold/RUBRIC.md, generated from gold.RUBRIC.
"""
