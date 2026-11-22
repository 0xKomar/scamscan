"""The ftf.graph facade keeps every name the repo imports from it (the engine moved to ftf/engine/)."""

from __future__ import annotations

import ast
import pathlib

import ftf.graph

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKIP = (".venv", "data", "bot", "runs", "out")


def test_every_import_from_ftf_graph_resolves() -> None:
    missing = []
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if rel.parts[0] in SKIP:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "ftf.graph":
                missing += [f"{rel}: {a.name}" for a in node.names if not hasattr(ftf.graph, a.name)]
    assert not missing, f"names imported from ftf.graph that it no longer exports: {missing}"
