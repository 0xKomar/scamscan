"""Cytoscape.js page for the graph section (rendered with streamlit.components.v1.html).

Uses the vendored copy in ftf/web/vendor (works offline); falls back to a pinned cdnjs build.
"""

from __future__ import annotations

import json
import os

VENDORED = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ftf", "web", "vendor", "cytoscape.min.js"
)
CDN = "https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.30.2/cytoscape.min.js"
PALETTE = [
    "#2f5bd3",
    "#1f8a4c",
    "#b7791f",
    "#8e44ad",
    "#c2362b",
    "#0e7c86",
    "#d35400",
    "#5d6d7e",
    "#a93226",
    "#196f3d",
    "#7d3c98",
    "#2e86c1",
]


def _script() -> str:
    if os.path.isfile(VENDORED):
        with open(VENDORED, encoding="utf-8") as fh:
            return "<script>" + fh.read().replace("</script", "<\\/script") + "</script>"
    return f'<script src="{CDN}"></script>'


def elements(graph: dict) -> list[dict]:
    """Cytoscape elements: nodes coloured by group, edges sized by weight, with their top evidence."""
    groups = sorted({n["group"] for n in graph["nodes"] if n.get("group")})
    color = {g: PALETTE[i % len(PALETTE)] for i, g in enumerate(groups)}
    els = [
        dict(
            data=dict(
                id=n["id"],
                label=n["id"],
                title=n.get("label") or "",
                domain=n.get("domain") or "",
                group=n.get("group") or "",
                color=color.get(n.get("group"), "#c0c6cf"),
            )
        )
        for n in graph["nodes"]
    ]
    for i, e in enumerate(graph["edges"]):
        els.append(
            dict(
                data=dict(
                    id=f"e{i}",
                    source=e["source"],
                    target=e["target"],
                    weight=round(e["weight"], 3),
                    w=max(1.0, min(9.0, e["weight"] * 1.6)),
                    families=", ".join(e.get("families") or []),
                    conflict=e.get("conflict") or 0,
                    linked=bool(e.get("linked")),
                )
            )
        )
    return els


def page(graph: dict, height: int = 600, hide_singletons: bool = False) -> str:
    els = elements(graph)
    if hide_singletons:
        used = {e["data"][k] for e in els if "source" in e["data"] for k in ("source", "target")}
        els = [e for e in els if "source" in e["data"] or e["data"]["id"] in used]
    data = json.dumps(els, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<style>
 body {{ margin:0; font:13px system-ui,-apple-system,"Segoe UI",sans-serif; color:#1d2330; background:#fff; }}
 #cy {{ height:{height - 70}px; border:1px solid #e3e6eb; border-radius:6px; }}
 #info {{ min-height:52px; padding:6px 2px; }}
 .muted {{ color:#667085; }}
</style></head><body>
<div id="cy"></div>
<div id="info" class="muted">Najedź albo kliknij węzeł lub krawędź, żeby zobaczyć dowody.</div>
{_script()}
<script>
const els = {data};
function esc(s) {{ return String(s).replace(/[&<>"]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}})[c]); }}
const info = document.getElementById("info");
const cy = cytoscape({{
  container: document.getElementById("cy"), elements: els, wheelSensitivity: 0.2, maxZoom: 2.5,
  layout: {{ name: "cose", animate: false, nodeRepulsion: 9000, idealEdgeLength: 90, padding: 30 }},
  style: [
    {{ selector: "node", style: {{ "background-color": "data(color)", label: "data(label)", "font-size": 9,
       color: "#344054", "text-valign": "bottom", "text-margin-y": 3, width: 18, height: 18 }} }},
    {{ selector: "edge", style: {{ width: "data(w)", "line-color": "#9aa5b5", "curve-style": "bezier", opacity: 0.85 }} }},
    {{ selector: "edge[conflict > 0]", style: {{ "line-color": "#c2362b", "line-style": "dashed" }} }},
    {{ selector: ":selected", style: {{ "border-width": 3, "border-color": "#111", "line-color": "#111" }} }},
  ],
}});
function showEdge(e) {{
  const d = e.data();
  info.innerHTML = `<b>${{esc(d.source)}} ↔ ${{esc(d.target)}}</b> · waga ${{d.weight}}` +
    (d.conflict > 0 ? ` · <span style="color:#c2362b">dowód przeciw ${{d.conflict}}</span>` : "") +
    `<br>Najsilniejsze dowody: ${{esc(d.families || "brak")}}` +
    `<br><span class="muted">Pełne wyjaśnienie: wybierz tę parę pod grafem.</span>`;
}}
function showNode(n) {{
  const d = n.data();
  info.innerHTML = `<b>${{esc(d.id)}}</b> ${{d.group ? "· grupa " + esc(d.group) : "· bez grupy"}}` +
    `<br>${{esc(d.title)}} <span class="muted">${{esc(d.domain)}}</span> · połączeń: ${{n.degree()}}`;
}}
cy.on("mouseover tap", "edge", ev => showEdge(ev.target));
cy.on("mouseover tap", "node", ev => showNode(ev.target));
</script></body></html>"""
