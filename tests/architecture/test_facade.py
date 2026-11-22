"""The ftf.graph facade keeps every name the repo imports from it (the engine moved to ftf/engine/)."""

from __future__ import annotations

import ast
import pathlib
import subprocess

import ftf.graph

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKIP = (".venv", "data", "bot", "runs", "out")


def test_every_import_from_ftf_graph_resolves() -> None:
    missing = []
    tracked = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True)
    for rel_name in tracked.stdout.split():
        rel = pathlib.PurePosixPath(rel_name)
        path = ROOT / rel
        if rel.parts[0] in SKIP or not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "ftf.graph":
                missing += [f"{rel}: {a.name}" for a in node.names if not hasattr(ftf.graph, a.name)]
    assert not missing, f"names imported from ftf.graph that it no longer exports: {missing}"
