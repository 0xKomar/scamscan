"""Group the files under a data root into items.

Rules (relying only on folder layout and file names):

- Every top-level folder is a case; its id is the folder name. Loose files at the
  root form one item named after the root folder.
- A sub-folder that holds its own page (HTML, MHTML or HAR) is a separate item
  ``case/sub`` with ``parent = case`` (e.g. ``61/strona_1``). A sub-folder with only
  screenshots or videos is merged into its folder's item.
- A page-capture directory (``manifest.json`` or ``dom.html``, with ``page.har``,
  ``resources/``, ``screenshot.png``) may be wrapped in single-child folders.
- One folder holding captures of a page in several formats (browser "save page"
  HTML, MHTML, page-capture) yields one item per format: ``case/save``,
  ``case/mhtml``, ``case/capture``. Several capture directories in one folder are
  separate items named after their directories.
- Loose HARs, screenshots, videos and yt-dlp ``.info.json`` files go to the folder's
  item (the first format item when split; the first sub-item when the folder has
  no page of its own). HARs are re-routed later by page URL (see extract.route_hars).
- Browser save suffixes ``.pobrane`` / ``.pobierz`` are ignored when classifying.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from ftf.extractor.common import strip_save_suffix

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".ts")
HTML_EXT = (".html", ".htm", ".xhtml")
MHTML_EXT = (".mhtml", ".mht")
JUNK = {".DS_Store", "Thumbs.db", "desktop.ini"}
ASSET_DIR_SUFFIX = ("_files", "-Dateien", "_pliki")
CAPTURE_MARKERS = ("manifest.json", "dom.html")
FORMAT_ORDER = ("save", "mhtml", "capture")


@dataclass
class Item:
    id: str
    parent: str
    html: list[str] = field(default_factory=list)
    mhtml: list[str] = field(default_factory=list)
    har: list[str] = field(default_factory=list)
    media: list[str] = field(default_factory=list)  # screenshots and recordings of the ad / page
    info: list[str] = field(default_factory=list)  # yt-dlp .info.json
    manifest: str | None = None
    asset_dirs: list[str] = field(default_factory=list)  # saved *_files dirs, capture resources/
    other: list[str] = field(
        default_factory=list
    )  # files of no known page/media type: only scanned (ftf.extractor.safety)
    notes: list[str] = field(default_factory=list)

    def has_content(self) -> bool:
        return bool(self.html or self.mhtml or self.har or self.media or self.info or self.manifest or self.other)


def file_kind(name: str) -> str | None:
    """Classify a file by name: html, mhtml, har, info, image, video, or None (ignored)."""
    low = strip_save_suffix(name).lower()
    if low.endswith(".info.json"):
        return "info"
    if low.endswith(".har"):
        return "har"
    for kind, ext in (("html", HTML_EXT), ("mhtml", MHTML_EXT), ("image", IMAGE_EXT), ("video", VIDEO_EXT)):
        if low.endswith(ext):
            return kind
    return None


def _listdir(folder: str) -> tuple[list[str], list[str]]:
    files, dirs = [], []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return files, dirs
    for n in names:
        if n in JUNK or n.startswith("._"):
            continue
        p = os.path.join(folder, n)
        if os.path.islink(p):
            continue  # never follow links out of the data root
        (dirs if os.path.isdir(p) else files).append(p)
    return files, dirs


def _is_asset_dir(path: str) -> bool:
    return os.path.basename(path).endswith(ASSET_DIR_SUFFIX)


def find_capture(folder: str) -> str | None:
    """The page-capture directory at or below `folder` through single-child wrappers."""
    files, dirs = _listdir(folder)
    if any(os.path.basename(f) in CAPTURE_MARKERS for f in files):
        return folder
    if not files and len(dirs) == 1:
        return find_capture(dirs[0])
    return None


def _has_page(folder: str) -> bool:
    """True when the folder (outside asset dirs) contains an HTML, MHTML or HAR file or a capture."""
    if find_capture(folder):
        return True
    files, dirs = _listdir(folder)
    if any(file_kind(os.path.basename(f)) in ("html", "mhtml", "har") for f in files):
        return True
    return any(_has_page(d) for d in dirs if not _is_asset_dir(d))


def _media_files(folder: str) -> list[str]:
    """All files (screenshots, recordings, info.json, others) anywhere below a media-only folder."""
    out = []
    for dp, dn, fn in os.walk(folder):
        dn[:] = sorted(d for d in dn if not _is_asset_dir(os.path.join(dp, d)))
        out += [os.path.join(dp, f) for f in sorted(fn) if f not in JUNK and not f.startswith("._")]
    return out


def capture_item(cap: str, item_id: str, parent: str) -> Item:
    """Item for a page-capture directory (dom.html / page.mhtml, page.har, manifest.json, resources/)."""
    it = Item(item_id, parent)
    files, dirs = _listdir(cap)
    for f in files:
        base, kind = os.path.basename(f), file_kind(os.path.basename(f))
        if base == "manifest.json":
            it.manifest = f
        elif kind in ("html", "har", "mhtml", "info"):
            getattr(it, kind).append(f)
        elif kind in ("image", "video"):
            it.media.append(f)
        else:
            it.other.append(f)
    if it.html:
        it.mhtml = []  # the MHTML is a second copy of the same DOM; use it only when dom.html is missing
    it.asset_dirs += dirs
    return it


def _add_loose(it: Item, loose: dict[str, list[str]]) -> None:
    it.html += loose["html"]
    it.mhtml += loose["mhtml"]
    it.har += loose["har"]
    it.media += loose["image"] + loose["video"]
    it.info += loose["info"]
    it.other += loose["other"]


def collect(folder: str, item_id: str, parent: str) -> list[Item]:
    """Items for one folder and its sub-folders (see module docstring for the rules)."""
    files, dirs = _listdir(folder)
    loose = {k: [] for k in ("html", "mhtml", "har", "image", "video", "info", "other")}
    for f in files:
        loose[file_kind(os.path.basename(f)) or "other"].append(f)
    asset_dirs, captures, subfolders = [], [], []
    for d in dirs:
        if _is_asset_dir(d):
            asset_dirs.append(d)
        elif cap := find_capture(d):
            captures.append(cap)
        elif _has_page(d):
            subfolders.append(d)
        else:
            for m in _media_files(d):
                loose[file_kind(os.path.basename(m)) or "other"].append(m)

    formats: dict[str, Item] = {}
    if loose["html"] or asset_dirs:
        formats["save"] = Item(item_id, parent, html=loose["html"], asset_dirs=asset_dirs)
    if loose["mhtml"]:
        formats["mhtml"] = Item(item_id, parent, mhtml=loose["mhtml"])
    if len(captures) == 1:
        formats["capture"] = capture_item(captures[0], item_id, parent)
    loose["html"], loose["mhtml"] = [], []

    items: list[Item] = []
    if len(formats) > 1:
        for name in FORMAT_ORDER:
            if name in formats:
                formats[name].id = f"{item_id}/{name}"
                items.append(formats[name])
    else:
        items += list(formats.values())
    if len(captures) > 1:
        items += [capture_item(c, f"{item_id}/{os.path.basename(c)}", parent) for c in captures]
    sub_items = []
    for d in subfolders:
        sub_items += collect(d, f"{item_id}/{os.path.basename(d)}", parent)

    if items:
        _add_loose(items[0], loose)
    elif sub_items and any(loose.values()):
        _add_loose(sub_items[0], loose)
        sub_items[0].notes.append(f"files of folder {item_id} attached (the folder has no page of its own)")
    elif any(loose.values()):
        own = Item(item_id, parent)
        _add_loose(own, loose)
        items.append(own)
    return [it for it in items + sub_items if it.has_content() or it.asset_dirs]


def discover(root: str) -> list[Item]:
    """All items under a data root, sorted by id."""
    root = os.path.abspath(root)
    files, dirs = _listdir(root)
    items = []
    if any(file_kind(os.path.basename(f)) for f in files):
        name = os.path.basename(root.rstrip(os.sep)) or "root"
        items += collect_files_only(root, name)
    for d in dirs:
        name = os.path.basename(d)
        items += collect(d, name, name)
    return sorted(items, key=lambda it: it.id)


def collect_files_only(root: str, name: str) -> list[Item]:
    """Loose files directly at the data root: one item; sub-folders are handled as cases."""
    files, _ = _listdir(root)
    it = Item(name, name)
    for f in files:
        kind = file_kind(os.path.basename(f))
        if kind in ("image", "video"):
            it.media.append(f)
        elif kind:
            getattr(it, kind).append(f)
        else:
            it.other.append(f)
    return [it] if it.has_content() else []
