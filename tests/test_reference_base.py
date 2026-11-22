"""The reference base shipped in reference/ is complete and every file is attributed."""

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "reference")
OPEN = ("CC0", "Public domain", "CC BY ", "CC BY-SA ")


def _files():
    for top in ("faces", "negatives", "logos"):
        for dp, _, fs in os.walk(os.path.join(REF, top)):
            for f in fs:
                yield os.path.relpath(os.path.join(dp, f), REF)


def test_every_file_has_an_open_licence_and_an_attribution_line():
    with open(os.path.join(REF, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    with open(os.path.join(REF, "ATTRIBUTION.md"), encoding="utf-8") as fh:
        attribution = fh.read()
    files = sorted(_files())
    assert len(files) >= 100
    for rel in files:
        e = manifest[rel]
        assert e["licence"] in OPEN[:2] or e["licence"].startswith(OPEN[2:]), rel
        assert e["page"].startswith("https://commons.wikimedia.org/"), rel
        assert f"`{rel}`" in attribution, rel


def test_people_in_the_base():
    people = os.listdir(os.path.join(REF, "faces"))
    assert {"rafal_brzoska", "robert_lewandowski", "elon_musk"} <= set(people)
