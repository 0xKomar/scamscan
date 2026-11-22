"""Architecture rules that import contracts cannot express, checked on the source tree.

Each test states one rule from CLAUDE.md. They read files only (AST and text); nothing is imported or run.
"""

from __future__ import annotations

import ast
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
FTF = ROOT / "ftf"

# Modules that must work offline: they read files on disk and score; they never open a connection.
OFFLINE = [
    FTF / "extract.py",
    *sorted((FTF / "extractor").glob("*.py")),
    FTF / "graph.py",
    *sorted((FTF / "engine").glob("*.py")),
    FTF / "explain.py",
    FTF / "results.py",
    FTF / "generic.py",
    FTF / "narrative.py",
]
NETWORK_MODULES = {"urllib.request", "http.client", "requests", "httpx", "socket", "aiohttp", "playwright"}


def _imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


@pytest.mark.parametrize("path", OFFLINE, ids=lambda p: str(p.relative_to(ROOT)))
def test_offline_modules_open_no_connections(path: pathlib.Path) -> None:
    """Landing pages are never opened, and extraction and scoring never reach the network."""
    bad = {m for m in _imports(path) if m in NETWORK_MODULES or m.split(".")[0] in {"requests", "httpx", "aiohttp"}}
    assert not bad, f"{path.relative_to(ROOT)} imports network modules: {sorted(bad)}"


def test_network_calls_live_only_in_named_modules() -> None:
    """Outbound HTTP is allowed only where it is documented: enrichment (RDAP, CT), the ad library,
    the X intake and the API itself."""
    allowed = {
        "ftf/enrich/rdap.py",
        "ftf/enrich/ct.py",
        "ftf/discover/meta_ads.py",
        "ftf/discover/to_records.py",  # downloads ad creatives from the Ad Library CDN, never landing pages
        "ftf/intake/xposts.py",
        "ftf/api.py",
        # opens a URL a person pasted, only on an explicit `fetch=true` (public hosts, no downloads);
        # nothing in the pipeline imports it (test_capture_only_from_the_api)
        "ftf/capture.py",
    }
    offenders = []
    for path in FTF.rglob("*.py"):
        rel = str(path.relative_to(ROOT))
        if rel in allowed:
            continue
        mods = _imports(path)
        if mods & NETWORK_MODULES or any(m.startswith(("requests", "httpx", "playwright")) for m in mods):
            offenders.append(rel)
    assert not offenders, f"network access outside the allowed modules: {offenders}"


def test_capture_only_from_the_api() -> None:
    """Landing pages are never opened by the pipeline: only the API (per-request opt-in) imports ftf.capture."""
    users = [
        str(p.relative_to(ROOT))
        for p in FTF.rglob("*.py")
        if str(p.relative_to(ROOT)) not in ("ftf/api.py", "ftf/capture.py") and "ftf.capture" in _imports(p)
    ]
    assert not users, f"ftf.capture imported outside the API: {users}"


def test_no_secrets_in_tracked_config() -> None:
    """Keys stay in .env: config and docs never carry API keys."""
    import re

    pattern = re.compile(r"(sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|EAA[A-Za-z0-9]{40,})")
    hits = []
    for path in [*ROOT.glob("config/**/*.toml"), *ROOT.glob("docs/**/*.md"), ROOT / "README.md"]:
        if pattern.search(path.read_text(encoding="utf-8", errors="ignore")):
            hits.append(str(path.relative_to(ROOT)))
    assert not hits, f"possible secrets in {hits}"


def test_import_contracts_hold() -> None:
    """The layering in .importlinter (the CLAUDE.md "Where code goes" table) is kept."""
    exe = str(pathlib.Path(sys.executable).with_name("lint-imports"))
    if not pathlib.Path(exe).exists():
        exe = shutil.which("lint-imports") or exe
    if not pathlib.Path(exe).exists():
        pytest.skip("import-linter not installed (pip install -e '.[dev]')")
    res = subprocess.run([exe], cwd=ROOT, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stdout[-3000:]
