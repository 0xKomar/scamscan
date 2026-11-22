"""Shared helpers: hashing, domain handling, URL templating, secret redaction, the record builder."""

from __future__ import annotations

import collections
import hashlib
import os
import re
from urllib.parse import unquote

# Hosts of public platforms and CDNs: shared by unrelated sites, never evidence of a link.
PUBLIC_HOST_SUFFIX = (
    "facebook.net",
    "facebook.com",
    "fbcdn.net",
    "google.com",
    "google.pl",
    "googleapis.com",
    "gstatic.com",
    "googletagmanager.com",
    "doubleclick.net",
    "google-analytics.com",
    "jsdelivr.net",
    "unpkg.com",
    "cdnjs.cloudflare.com",
    "code.jquery.com",
    "jquery.com",
    "unsplash.com",
    "er-api.com",
    "cloudflare.com",
    "bootstrapcdn.com",
    "fontawesome.com",
    "w3.org",
    "schema.org",
    "ogp.me",
    "apple.com",
    "youtube.com",
    "ytimg.com",
    "vimeo.com",
    "gravatar.com",
)
# Anycast / CDN address ranges (Cloudflare, Fastly, Google, Meta): shared by many unrelated sites.
SHARED_INFRA_PREFIX = (
    "104.16.",
    "104.17.",
    "104.18.",
    "104.19.",
    "104.20.",
    "104.21.",
    "104.22.",
    "104.23.",
    "104.24.",
    "104.25.",
    "104.26.",
    "104.27.",
    "172.64.",
    "172.65.",
    "172.66.",
    "172.67.",
    "172.68.",
    "172.69.",
    "172.70.",
    "172.71.",
    "188.114.96.",
    "188.114.97.",
    "188.114.98.",
    "188.114.99.",
    "162.158.",
    "141.101.",
    "151.101.",
    "142.25",
    "142.250.",
    "172.217.",
    "172.253.",
    "57.144.",
    "146.75.",
)
# Query or object keys whose values are per-visit secrets: kept only as a hash.
SECRET_KEYS = re.compile(
    r"(token|session|fbclid|gclid|glcid|_aio_h|cl_check|cl_clid|key$|^key|lpkey|clickid|hash)", re.I
)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
SAVE_SUFFIX = re.compile(r"\.(pobrane|pobierz)$", re.I)  # Polish browser-locale "save page" suffixes
STATIC_IMAGE_EXT = re.compile(r"\.(jpe?g|png|webp|gif|svg|ico|woff2?|ttf)$", re.I)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def h16(value) -> str:
    """Short stable hash used to store secrets and long strings without their content."""
    return sha256(value if isinstance(value, bytes) else str(value).encode())[:16]


def file_sha256(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def strip_save_suffix(name: str) -> str:
    return SAVE_SUFFIX.sub("", name)


def reg_domain(host: str | None) -> str:
    """Registered domain by the last two labels (three for co.uk-style suffixes)."""
    host = (host or "").lower().split(":")[0].strip(".")
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def is_public_host(host: str | None) -> bool:
    host = (host or "").lower()
    return any(host == s or host.endswith("." + s) for s in PUBLIC_HOST_SUFFIX)


def is_shared_infra_ip(ip: str) -> bool:
    return ip.startswith(SHARED_INFRA_PREFIX)


def path_pattern(path: str) -> str:
    """Template a URL path: UUIDs, numeric segments and long hex segments become placeholders."""
    path = UUID_RE.sub("{uuid}", path)
    path = re.sub(r"/\d+(?=/)", "/{n}", path)
    return re.sub(r"/[0-9a-f]{16,}(?=/|$)", "/{hex}", path)


def norm_asset_name(name: str) -> str:
    """File name of an asset without query, save suffix, capture-tool hash suffix or (n) copy marker."""
    name = os.path.basename(unquote(name.split("?")[0]))
    name = strip_save_suffix(name)
    name = re.sub(r"_[0-9a-f]{8}(\.\w+)$", r"\1", name)
    return re.sub(r"\(\d+\)", "", name)


def redact(key: str, value):
    """Hash values of secret-looking keys and Meta access tokens (EAA...)."""
    if value is None:
        return value
    if SECRET_KEYS.search(key.split(".")[-1]) or (isinstance(value, str) and value.startswith("EAA")):
        return "sha16:" + h16(value)
    return value


def flatten(obj, prefix: str = ""):
    """Yield (dotted.key[index], scalar) pairs of a nested JSON object."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from flatten(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from flatten(v, f"{prefix}[{i}]")
    else:
        yield prefix, obj


def js_unescape(s: str) -> str:
    """Undo JavaScript string escapes (\\uXXXX, \\xXX, \\n ...)."""

    def rep(m):
        t = m.group(1)
        if t[0] in "ux" and len(t) > 1:
            return chr(int(t[1:], 16))
        return {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}.get(t, t)

    return re.sub(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", rep, s, flags=re.S)


class Record:
    """Accumulates one item's typed feature values and descriptive extras."""

    def __init__(self, item_id: str, parent: str):
        self.features: dict[str, set[str]] = collections.defaultdict(set)
        self.info: dict = dict(
            id=item_id,
            parent=parent,
            sources=collections.defaultdict(list),
            errors=[],
            notes=[],
            collector={},
            title="",
            headline=None,
            text="",
            tags=[],
            timestamps=[],
            media=[],
        )
        self.texts: list[str] = []
        self.ocr: list[str] = []  # text read from screenshots, video captions and page images

    def add(self, ftype: str, value) -> None:
        if value not in (None, "", "None"):
            self.features[ftype].add(str(value))

    def error(self, what: str, path: str, exc: Exception) -> None:
        self.info["errors"].append(f"{what} {path}: {type(exc).__name__}: {str(exc)[:160]}")

    def source(self, kind: str, rel: str) -> None:
        if rel not in self.info["sources"][kind]:
            self.info["sources"][kind].append(rel)

    def timestamp(self, label: str, stamp: str | None) -> None:
        if stamp and [label, stamp] not in self.info["timestamps"]:
            self.info["timestamps"].append([label, stamp])

    def to_json(self) -> dict:
        out = dict(self.info)
        out["sources"] = dict(out["sources"])
        # capture times first: graph.load_items takes the first parseable stamp as the observation time
        out["timestamps"] = sorted(out["timestamps"], key=lambda ts: ts[0].startswith("ocr."))
        out["text"] = "\n".join(t for t in self.texts if t)[:40000]
        out["text_len"] = len(out["text"])
        if self.ocr:
            out["ocr_text"] = "\n".join(self.ocr)[:20000]
        out["features"] = {k: sorted(v) for k, v in sorted(self.features.items()) if v}
        return out
