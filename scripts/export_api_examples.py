"""Write example API responses for front-end work, from the synthetic materials only.

  .venv/bin/python scripts/export_api_examples.py

Runs the pipeline on tests/fixtures/materials into a temporary folder, calls every
read endpoint and saves the responses to frontend/fixtures/. Front-end developers
can build against these files without running the backend. Organizer data is
never used here (it must not end up in the repository).
"""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from ftf import api, pipeline  # noqa: E402

OUT = os.path.join(ROOT, "frontend", "fixtures")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        run = pipeline.new_run(
            tmp,
            dict(
                data=os.path.join(ROOT, "tests", "fixtures", "materials"),
                features=None,
                rdap=None,
                config=pipeline.DEFAULT_CONFIG,
                state=None,
                no_video=True,
                jobs=2,
            ),
        )
        pipeline.execute(run)
        api.RUNS_DIR = tmp
        c = TestClient(api.app)
        rid = run.id
        group_id = c.get(f"/api/runs/{rid}/campaigns").json()["groups"][0]["id"]
        calls = {
            "pipeline.json": "/api/pipeline",
            "relations.json": "/api/relations",
            "runs.json": "/api/runs",
            "run.json": f"/api/runs/{rid}",
            "campaigns.json": f"/api/runs/{rid}/campaigns?level=campaign",
            "campaign_detail.json": f"/api/runs/{rid}/campaigns/{group_id}?level=campaign",
            "graph.json": f"/api/runs/{rid}/graph?level=campaign&linked_only=false",
            "link.json": f"/api/runs/{rid}/links?a=campaign_a_v1&b=campaign_a_v2&level=campaign",
            "items.json": f"/api/runs/{rid}/items",
            "item_trace.json": f"/api/runs/{rid}/items/campaign_a_v1",
            "explain_link.json": f"/api/runs/{rid}/explain/link?a=campaign_a_v1&b=campaign_a_v2&level=campaign",
            "explain_link_unlinked.json": f"/api/runs/{rid}/explain/link?a=campaign_a_v1&b=campaign_b_v1&level=campaign",
            "explain_group.json": f"/api/runs/{rid}/explain/group/{group_id}?level=campaign",
            "explain_item.json": f"/api/runs/{rid}/explain/item/campaign_a_v1",
            "explain_item_alone.json": f"/api/runs/{rid}/explain/item/unrelated_page?level=campaign",
        }
        os.makedirs(OUT, exist_ok=True)
        for name, url in calls.items():
            body = c.get(url).json()
            with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
                json.dump(body, fh, ensure_ascii=False, indent=1)
        page = os.path.join(ROOT, "tests", "fixtures", "materials", "campaign_b_v1", "page.html")
        res = c.post(f"/api/runs/{rid}/assign", files=[("files", ("page.html", Path(page).read_bytes(), "text/html"))])
        with open(os.path.join(OUT, "assign.json"), "w", encoding="utf-8") as fh:
            json.dump(res.json(), fh, ensure_ascii=False, indent=1)
    # strip machine-specific paths
    for name in os.listdir(OUT):
        p = os.path.join(OUT, name)
        text = Path(p).read_text(encoding="utf-8").replace(ROOT, "<project>").replace(tempfile.gettempdir(), "<tmp>")
        Path(p).write_text(text, encoding="utf-8")
    print(f"wrote {len(os.listdir(OUT))} files to {OUT}")


if __name__ == "__main__":
    main()
