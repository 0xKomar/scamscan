"""Thin HTTP client for the Follow the Fake API (ftf/api.py).

The demo app holds no scoring logic: every number and sentence it shows comes from these calls.
Materials are sent only to our own API (FTF_API_URL); nothing here opens a landing page.
"""

from __future__ import annotations

import os
from urllib.parse import quote

import httpx

DEFAULT_URL = "http://localhost:8000"
LEVELS = {"page": "duplikaty", "campaign": "kampania", "operator": "operator", "tooling": "narzędzia"}
STAGES = ["ingest", "extract", "enrich", "link", "group", "report"]


class ApiError(Exception):
    """An API failure with a short Polish message for the user."""


class Api:
    def __init__(self, base: str | None = None, timeout: float = 30):
        self.base = (base or os.environ.get("FTF_API_URL") or DEFAULT_URL).rstrip("/")
        self.timeout = timeout
        self.s = httpx.Client(follow_redirects=True)

    # ------------------------------------------------------------ transport
    def _call(self, method: str, path: str, *, timeout: float | None = None, raw: bool = False, **kw):
        url = self.base + path
        try:
            r = self.s.request(method, url, timeout=timeout or self.timeout, **kw)
        except httpx.ConnectError as err:
            raise ApiError(f"Brak połączenia z API ({self.base}). Czy backend działa?") from err
        except httpx.TimeoutException as err:
            raise ApiError("API nie odpowiedziało na czas. Spróbuj ponownie.") from err
        except httpx.HTTPError as exc:
            raise ApiError(f"Błąd połączenia z API: {exc}") from exc
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            msg = {
                400: "Błędne zapytanie",
                403: "Brak dostępu do tej ścieżki",
                404: "Nie znaleziono",
                409: "Przebieg jeszcze się nie zakończył",
                413: "Za duże pliki",
                422: "Nie znaleziono materiału do analizy",
            }.get(r.status_code, f"Błąd API ({r.status_code})")
            raise ApiError(f"{msg}: {detail}" if detail else msg)
        if raw:
            return r.content
        try:
            return r.json()
        except ValueError as err:
            raise ApiError("API zwróciło odpowiedź, której nie da się odczytać.") from err

    def get(self, path: str, **params):
        return self._call("GET", path, params={k: v for k, v in params.items() if v is not None})

    def url(self, path: str) -> str:
        return self.base + path

    # ------------------------------------------------------------ endpoints
    def health(self) -> dict:
        return self.get("/api/health")

    def runs(self) -> list[dict]:
        return self.get("/api/runs")

    def run(self, run_id: str) -> dict:
        return self.get(f"/api/runs/{run_id}")

    def start_run(
        self, data: str | None = None, features: str | None = None, no_video: bool = True, keep_registry: bool = False
    ) -> dict:
        body = {
            "data": data or None,
            "features": features or None,
            "no_video": no_video,
            "keep_registry": keep_registry,
        }
        return self._call("POST", "/api/runs", json=body)

    def campaigns(self, run_id: str, level: str) -> dict:
        return self.get(f"/api/runs/{run_id}/campaigns", level=level)

    def campaign(self, run_id: str, group_id: str, level: str) -> dict:
        return self.get(f"/api/runs/{run_id}/campaigns/{quote(group_id, safe='')}", level=level)

    def graph(self, run_id: str, level: str, linked_only: bool = True) -> dict:
        return self.get(f"/api/runs/{run_id}/graph", level=level, linked_only=str(linked_only).lower())

    def items(self, run_id: str) -> list[dict]:
        return self.get(f"/api/runs/{run_id}/items")

    def explain_group(self, run_id: str, group_id: str, level: str) -> dict:
        return self.get(f"/api/runs/{run_id}/explain/group/{quote(group_id, safe='')}", level=level)

    def explain_link(self, run_id: str, a: str, b: str, level: str) -> dict:
        return self._call("GET", f"/api/runs/{run_id}/explain/link", params=dict(a=a, b=b, level=level), timeout=120)

    def assign(
        self,
        run_id: str,
        files: list[tuple[str, bytes]] | None = None,
        urls: str | None = None,
        separate: bool = False,
        no_video: bool = True,
        fetch: bool = False,
    ) -> dict:
        multipart = [("files", (short_name(name), body, "application/octet-stream")) for name, body in files or []]
        data = {"urls": urls} if urls and urls.strip() else {}
        return self._call(
            "POST",
            f"/api/runs/{run_id}/assign",
            files=multipart or None,
            data=data,
            params={
                "separate": str(separate).lower(),
                "no_video": str(no_video).lower(),
                "fetch": str(fetch).lower(),
            },
            timeout=600,
        )

    def start_discover(
        self, keywords: list[str], days: int = 14, max_total: int = 60, no_video: bool = True, country: str = "PL"
    ) -> dict:
        body = dict(keywords=keywords, days=days, max_total=max_total, no_video=no_video, country=country)
        return self._call("POST", "/api/discover", json=body)

    def discover_status(self, job_id: str) -> dict:
        return self.get(f"/api/discover/{job_id}")

    def media(self, path: str) -> bytes:
        """An image the API serves (a path returned by the API, e.g. /api/runs/<id>/media?item=..)."""
        return self._call("GET", path, raw=True)

    def artifact(self, run_id: str, path: str) -> bytes:
        return self._call("GET", f"/api/runs/{run_id}/artifacts/{path}", raw=True, timeout=120)


def short_name(name: str, limit: int = 60) -> str:
    """Shorten a long file name but keep its extension: the API cuts names at 80 characters, and a cut
    extension (e.g. a long Polish article title + `.html`) makes the file unrecognisable."""
    head, _, base = name.rpartition("/")
    stem, dot, ext = base.rpartition(".")
    if not dot or len(base) <= limit:
        return name
    base = stem[: max(1, limit - len(ext) - 1)].rstrip(" .") + "." + ext
    return f"{head}/{base}" if head else base


def attached_section(log: str) -> str:
    """The 'New ads attached …' and 'New … formed' sections of a discovery summary in a job log."""
    i = log.find("## New ads attached")
    if i < 0:
        return ""
    j = log.find("Follow-up advertiser pages", i)
    return log[i : j if j > 0 else None].strip()


def waterfall_rows(steps: list[dict]) -> list[dict]:
    """Start/end of each waterfall bar (running sum of `delta`); unused corroboration does not count."""
    pos, out = 0.0, []
    for k, s in enumerate(steps or []):
        d = float(s.get("delta") or 0)
        counted = s.get("kind") != "corroboration_unused"
        start, end = pos, pos + d
        if counted:
            pos += d
        out.append(
            dict(
                step=f"{k + 1:02d}. {s.get('label') or s.get('family')}",
                kind=s.get("kind"),
                start=round(min(start, end), 4),
                end=round(max(start, end), 4),
                delta=round(d, 4),
            )
        )
    return out
