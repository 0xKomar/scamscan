"""Safe intake: static typing and risk flags for every input file. Nothing is executed, opened in a browser,
rendered or unpacked unsafely; no network request is made.

- File type from the content (magic bytes), not the extension; mismatches such as a ``.jpg`` that is a
  Windows program are flagged and the file is kept away from the image/video decoders and page parsers.
- Size limits per file (by kind) and per material.
- ZIP archives are only listed: entry count, total uncompressed size and compression ratio (zip bomb),
  ``..`` / absolute paths / symlinks are checked. `safe_unpack` extracts only page and media entries of an
  archive that passed every check (for uploads; the data root itself is never written to). 7z, RAR, gzip,
  tar and CAB are recorded but not unpacked.
- HTML and SVG: static scan for scripts in SVG, event handlers, ``javascript:`` URLs, iframes with ``data:``
  URLs and download tricks (``page_risk``).
- PDF: /JavaScript, /OpenAction, /AA, /Launch, /EmbeddedFile (also inside Flate streams, size capped).
- Office: VBA macros (vbaProject.bin in OOXML, the _VBA_PROJECT stream in OLE files).
- PE / ELF / Mach-O: type, size and SHA-256 (``executable_present``).
- APK: package name from the binary AndroidManifest.xml and SHA-256 of the signing certificate(s) from
  META-INF/*.RSA|DSA|EC (v1) and the APK Signing Block (v2/v3) (``apk_package``, ``apk_signer``).
- ClamAV (``clamscan``, or ``FTF_CLAMSCAN``) when installed and its signature database is present; the
  EICAR test file is recognised without it. ``FTF_CLAMAV=0`` turns the scanner off. No cloud lookups.

Every finding becomes a Polish ``risk_flag`` and is listed under ``intake`` in the record.
"""

from __future__ import annotations

import collections
import hashlib
import html as html_mod
import logging
import os
import re
import shutil
import stat
import struct
import subprocess
import zipfile
import zlib
from dataclasses import dataclass, field

from ftf.extractor.common import Record, strip_save_suffix

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- limits

MAX_FILE_BYTES = {"video": 2 << 30, "audio": 1 << 30}  # larger files are not analysed, only flagged
MAX_FILE_BYTES_DEFAULT = 256 << 20
MAX_MATERIAL_BYTES = 4 << 30  # files beyond this budget (per material) are not decoded
MAX_SCAN_BYTES = 64 << 20  # bytes read for a static content scan (PDF, OLE, HTML, SVG)
ZIP_MAX_ENTRIES = 5000
ZIP_MAX_TOTAL = 1 << 30  # declared uncompressed size of all entries
ZIP_MAX_RATIO = 100  # per entry, for entries larger than ZIP_RATIO_MIN_SIZE
ZIP_RATIO_MIN_SIZE = 1 << 20
ZIP_MAX_ENTRY = 256 << 20
ZIP_HEAD_ENTRIES = 500  # entries whose first bytes are sniffed
APK_MAX_MANIFEST = 4 << 20
APK_MAX_CERT_FILE = 1 << 20
PDF_MAX_INFLATED = 64 << 20

DANGEROUS = {"executable", "apk", "archive", "office", "pdf", "script"}
UNPACK_KINDS = {"image", "video", "audio", "html", "har", "mhtml", "json", "text", "font"}

KIND_PL = {
    "image": "obraz",
    "video": "wideo",
    "audio": "dźwięk",
    "html": "strona HTML",
    "har": "HAR",
    "mhtml": "MHTML",
    "pdf": "PDF",
    "archive": "archiwum",
    "executable": "plik wykonywalny",
    "apk": "APK",
    "office": "dokument Office",
    "script": "skrypt",
    "json": "JSON",
    "text": "tekst",
    "font": "czcionka",
    "unknown": "nieznany typ",
}

EXT_KINDS = {
    "image": "png jpg jpeg webp gif bmp tif tiff ico svg svgz heic avif",
    "video": "mp4 mov m4v webm mkv avi ts flv 3gp",
    "audio": "mp3 m4a aac wav ogg oga opus flac",
    "html": "html htm xhtml",
    "mhtml": "mhtml mht",
    "har": "har",
    "pdf": "pdf",
    "archive": "zip 7z rar gz tgz tar bz2 xz cab iso jar",
    "executable": "exe dll scr com sys elf so dylib bin msi",
    "apk": "apk xapk aab",
    "office": "doc docx docm dot dotm xls xlsx xlsm xlsb ppt pptx pptm rtf odt ods odp",
    "script": "ps1 psm1 vbs vbe bat cmd sh bash hta wsf wsh jse lnk py pl",
    "json": "json",
    "text": "txt css js mjs csv xml m3u8 map md",
    "font": "woff woff2 ttf otf eot",
}
_EXT = {e: k for k, exts in EXT_KINDS.items() for e in exts.split()}
_EXE_EXT = r"exe|apk|scr|msi|dmg|pkg|bat|cmd|ps1|vbs|vbe|hta|jar|iso|xapk|lnk|wsf|jse"


def ext_kind(name: str) -> str | None:
    low = strip_save_suffix(os.path.basename(name)).lower()
    if low.endswith(".info.json"):
        return "json"
    return _EXT.get(low.rsplit(".", 1)[-1]) if "." in low else None


# ---------------------------------------------------------------- content typing


def _zip_kind(names: list[str]) -> str:
    s = set(names)
    if "AndroidManifest.xml" in s and (any(n.endswith(".dex") for n in s) or "resources.arsc" in s):
        return "apk"
    if "[Content_Types].xml" in s or any(n.startswith(("word/", "xl/", "ppt/")) for n in s) or "mimetype" in s:
        return "office" if "mimetype" not in s or any(n == "content.xml" for n in s) else "archive"
    return "archive"


def sniff(head: bytes, name: str = "", path: str | None = None) -> tuple[str, str]:
    """(kind, subtype) from the first bytes; `path` lets a ZIP be told apart (APK / Office / archive)."""
    h = head
    if h[:2] == b"MZ":
        if len(h) >= 64:
            off = struct.unpack_from("<I", h, 60)[0]
            if off + 4 <= len(h) and h[off : off + 4] != b"PE\0\0":
                return "executable", "DOS"
        return "executable", "PE"
    if h[:4] == b"\x7fELF":
        return "executable", "ELF"
    if h[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"):
        return "executable", "Mach-O"
    if h[:4] == b"\xca\xfe\xba\xbe" and 0 < int.from_bytes(h[4:8], "big") < 30:
        return "executable", "Mach-O"
    if h[:8] == b"\x4c\x00\x00\x00\x01\x14\x02\x00":
        return "script", "lnk"
    if h[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        if path:
            try:
                with zipfile.ZipFile(path) as zf:
                    names = zf.namelist()[: ZIP_MAX_ENTRIES + 1]
                return _zip_kind(names), "zip"
            except (zipfile.BadZipFile, OSError, ValueError):
                return "archive", "zip (uszkodzony)"
        return "archive", "zip"
    for magic, sub in (
        (b"7z\xbc\xaf\x27\x1c", "7z"),
        (b"Rar!\x1a\x07", "rar"),
        (b"\x1f\x8b", "gzip"),
        (b"\xfd7zXZ\x00", "xz"),
        (b"MSCF", "cab"),
    ):
        if h.startswith(magic):
            return "archive", sub
    if h[:3] == b"BZh" and h[3:4].isdigit():
        return "archive", "bzip2"
    if h[257:262] == b"ustar":
        return "archive", "tar"
    if b"%PDF-" in h[:1024]:
        return "pdf", "pdf"
    if h[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "office", "ole"
    if h[:5] == b"{\\rtf":
        return "office", "rtf"
    # images
    if h[:8] == b"\x89PNG\r\n\x1a\n":
        return "image", "png"
    if h[:3] == b"\xff\xd8\xff":
        return "image", "jpeg"
    if h[:4] == b"GIF8":
        return "image", "gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "image", "webp"
    if h[:4] == b"RIFF" and h[8:12] == b"AVI ":
        return "video", "avi"
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return "audio", "wav"
    if h[:2] == b"BM" and len(h) > 26 and int.from_bytes(h[14:18], "little") in (12, 40, 52, 56, 108, 124):
        return "image", "bmp"
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "image", "tiff"
    if h[:4] == b"\x00\x00\x01\x00":
        return "image", "ico"
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"avif", b"avis"):
            return "image", brand.decode()
        if brand in (b"M4A ", b"M4B "):
            return "audio", "m4a"
        return "video", "mp4"
    if h[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"):
        return "video", "mov"
    if h[:4] == b"\x1a\x45\xdf\xa3":
        return "video", "matroska"
    if h[:3] == b"FLV":
        return "video", "flv"
    if h[:1] == b"\x47" and len(h) >= 189 and h[188:189] == b"\x47":
        return "video", "mpeg-ts"
    if h[:4] == b"OggS":
        return "audio", "ogg"
    if h[:4] == b"fLaC":
        return "audio", "flac"
    if h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and h[1] != 0xFE and h[1] & 0xE0 == 0xE0 and h[1] & 0x06):
        return "audio", "mp3"
    if h[:4] in (b"wOFF", b"wOF2", b"OTTO", b"\x00\x01\x00\x00"):
        return "font", {b"wOFF": "woff", b"wOF2": "woff2", b"OTTO": "otf"}.get(h[:4], "ttf")
    # text formats
    t = h.lstrip(b"\xef\xbb\xbf\xff\xfe \t\r\n").lower()
    if t.startswith(b"#!"):
        return "script", "shebang"
    if t.startswith(b"<svg") or (t.startswith(b"<?xml") and b"<svg" in t[:1000]):
        return "image", "svg"
    if t.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<script", b"<meta", b"<iframe")) or (
        t.startswith(b"<!--") and b"<html" in t
    ):
        return "html", "html"
    if b"snapshot-content-location:" in t[:2000] or (t.startswith(b"from:") and b"multipart/related" in t[:2000]):
        return "mhtml", "mhtml"
    if (t.startswith((b"mime-version:", b"content-type:"))) and b"multipart/related" in t[:2000]:
        return "mhtml", "mhtml"
    if t.startswith(b"{"):
        return ("har", "har") if re.match(rb'\{\s*"log"\s*:', t) else ("json", "json")
    if t.startswith(b"["):
        return "json", "json"
    if t.startswith(b"#extm3u"):
        return "text", "m3u8"
    ek = ext_kind(name)
    if _looks_text(h):
        if ek == "script" or t.startswith((b"@echo off", b"powershell")):
            return "script", (name.rsplit(".", 1)[-1].lower() if "." in name else "text")
        return "text", "text"
    return "unknown", ""


def _looks_text(h: bytes) -> bool:
    if not h:
        return False
    if b"\x00" in h[:4096]:
        return False
    try:
        h[:4096].decode("utf-8")
        return True
    except UnicodeDecodeError as exc:
        return exc.start > len(h[:4096]) - 4  # a multi-byte character cut at the end


_COMPATIBLE = {
    frozenset(p)
    for p in (
        ("html", "text"),
        ("json", "har"),
        ("json", "text"),
        ("text", "script"),
        ("video", "audio"),
        ("mhtml", "text"),
        ("mhtml", "html"),
        ("archive", "office"),
        ("archive", "apk"),
        ("html", "image"),  # SVG saved with .html and the reverse
    )
}


def mismatch(ek: str | None, kind: str) -> bool:
    """The extension promises one kind and the content is another (unknown content is not a mismatch)."""
    return bool(ek) and kind != "unknown" and ek != kind and frozenset((ek, kind)) not in _COMPATIBLE


# ---------------------------------------------------------------- findings


@dataclass
class FileScan:
    rel: str
    kind: str
    subtype: str
    ext_kind: str | None
    size: int
    mismatch: bool = False
    sha256: str | None = None
    flags: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        out = dict(path=self.rel, file_kind=self.kind, subtype=self.subtype, size=self.size)
        if self.ext_kind:
            out["extension_kind"] = self.ext_kind
        if self.mismatch:
            out["mismatch"] = True
        if self.sha256:
            out["sha256"] = self.sha256
        if self.flags:
            out["risk_flags"] = self.flags
        out.update(self.details)
        return out


class Intake:
    """Findings for one material: per-file entries, risk flags, features, and files kept from the parsers."""

    def __init__(self):
        self.files: list[FileScan] = []
        self.flags: list[str] = []
        self.features: dict[str, set[str]] = collections.defaultdict(set)
        self.blocked: set[str] = set()  # absolute paths not passed to decoders or parsers
        self.kinds: collections.Counter = collections.Counter()
        self.n_files = 0
        self.bytes = 0
        self.antivirus = "wbudowane: EICAR"
        self.notes: list[str] = []

    def flag(self, label: str, scan: FileScan | None = None) -> None:
        if label not in self.flags:
            self.flags.append(label)
        if scan is not None and label not in scan.flags:
            scan.flags.append(label)

    def add(self, ftype: str, value) -> None:
        if value not in (None, ""):
            self.features[ftype].add(str(value))

    def to_json(self) -> dict:
        listed = [f for f in self.files if f.flags or f.mismatch or f.kind in DANGEROUS or f.details]
        return dict(
            n_files=self.n_files,
            bytes=self.bytes,
            file_kinds=dict(sorted(self.kinds.items())),
            files=[f.to_json() for f in listed],
            antivirus=self.antivirus,
            notes=self.notes,
        )

    def apply(self, rec: Record) -> None:
        rec.info["intake"] = self.to_json()
        rec.info["risk_flags"] = list(self.flags)
        for t, vals in self.features.items():
            for v in vals:
                rec.add(t, v)
        for f in self.flags:
            rec.add("risk_flag", f)


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _read_capped(path: str, cap: int = MAX_SCAN_BYTES) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(cap)


EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def scan_file(intake: Intake, path: str, rel: str) -> FileScan:
    """Type, size checks and the static deep scan of one file on disk."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(4096)
    kind, sub = sniff(head, os.path.basename(path), path)
    ek = ext_kind(path)
    fs = FileScan(rel, kind, sub, ek, size, mismatch(ek, kind))
    intake.files.append(fs)
    intake.kinds[kind] += 1
    intake.n_files += 1
    intake.bytes += size
    limit = MAX_FILE_BYTES.get(kind, MAX_FILE_BYTES_DEFAULT)
    if size > limit:
        intake.flag(f"plik za duży, pominięto analizę ({size >> 20} MB)", fs)
        intake.blocked.add(path)
        return fs
    if intake.bytes > MAX_MATERIAL_BYTES:
        intake.flag("materiał za duży, pominięto część plików", fs)
        intake.blocked.add(path)
    if kind in DANGEROUS:
        intake.blocked.add(path)
        fs.sha256 = _file_sha256(path)
    if fs.mismatch and kind in DANGEROUS:
        intake.flag(f"niezgodne rozszerzenie (.{path.rsplit('.', 1)[-1].lower()}, w środku: {KIND_PL[kind]})", fs)
        intake.blocked.add(path)
    if EICAR in head[:256]:
        fs.details["av_detection"] = "EICAR-Test-File"
        intake.add("av_detection", "EICAR-Test-File")
        intake.flag("wykryto sygnaturę testową EICAR", fs)
    try:
        if kind == "executable":
            intake.add("executable_present", sub)
            intake.flag(f"plik wykonywalny ({sub})", fs)
        elif kind == "apk":
            _scan_apk(intake, fs, path)
        elif kind == "archive":
            if sub.startswith("zip"):
                _scan_zip(intake, fs, path)
            else:
                intake.flag(f"archiwum {sub} (nie rozpakowano)", fs)
        elif kind == "office":
            _scan_office(intake, fs, path, sub)
        elif kind == "pdf":
            _scan_pdf(intake, fs, _read_capped(path))
        elif kind == "script":
            intake.flag(f"skrypt ({sub})", fs)
        elif kind in ("html", "image") and (kind == "html" or sub == "svg"):
            body = _read_capped(path)
            markup_risks(intake, body.decode("utf-8", "replace"), svg=sub == "svg", scan=fs)
    except Exception as exc:  # noqa: BLE001  a malformed file must not stop the extraction
        fs.details["scan_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    return fs


# ---------------------------------------------------------------- archives


def check_zip(zf: zipfile.ZipFile) -> tuple[list[str], list[zipfile.ZipInfo]]:
    """(rejection reasons in Polish, entries). An archive with any reason is never unpacked."""
    infos = zf.infolist()
    reasons = []
    if len(infos) > ZIP_MAX_ENTRIES:
        reasons.append(f"bomba: {len(infos)} wpisów")
    total = sum(i.file_size for i in infos)
    if total > ZIP_MAX_TOTAL:
        reasons.append(f"bomba: {total >> 20} MB po rozpakowaniu")
    for i in infos:
        if i.file_size > ZIP_RATIO_MIN_SIZE and i.file_size > ZIP_MAX_RATIO * max(i.compress_size, 1):
            reasons.append(f"bomba: stopień kompresji {i.file_size // max(i.compress_size, 1)}:1")
            break
    for i in infos:
        n = i.filename
        if n.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", n) or ".." in re.split(r"[\\/]+", n):
            reasons.append(f"niebezpieczna ścieżka: {n[:80]}")
            break
    for i in infos:
        if stat.S_ISLNK(i.external_attr >> 16):
            reasons.append(f"dowiązanie symboliczne: {i.filename[:80]}")
            break
    if any(i.flag_bits & 0x1 for i in infos):
        reasons.append("zaszyfrowane wpisy")
    return reasons, infos


def _entry_head(zf: zipfile.ZipFile, info: zipfile.ZipInfo, n: int = 4096) -> bytes:
    with zf.open(info) as fh:
        return fh.read(n)


def _scan_zip(intake: Intake, fs: FileScan, path: str) -> None:
    with zipfile.ZipFile(path) as zf:
        reasons, infos = check_zip(zf)
        fs.details["entries"] = len(infos)
        fs.details["uncompressed_bytes"] = sum(i.file_size for i in infos)
        if reasons:
            fs.details["rejected"] = reasons
            kinds = sorted({r.split(":")[0] for r in reasons})
            what = "bomba" if "bomba" in kinds else ", ".join(kinds)
            intake.flag(f"archiwum odrzucone ({what})", fs)
            return
        inner = collections.Counter()
        for info in infos[:ZIP_HEAD_ENTRIES]:
            if info.is_dir():
                continue
            kind, sub = sniff(_entry_head(zf, info), info.filename)
            inner[kind] += 1
            if kind in ("executable", "apk", "script") or (kind == "archive" and sub != "zip"):
                intake.flag(f"archiwum zawiera: {KIND_PL[kind]} ({os.path.basename(info.filename)[:60]})", fs)
            if kind == "executable":
                intake.add("executable_present", sub)
            elif kind == "archive":
                intake.flag("archiwum w archiwum (nie rozpakowano)", fs)
        fs.details["entry_kinds"] = dict(sorted(inner.items()))


def safe_unpack(path: str, dest: str) -> dict:
    """Extract the page and media entries of a ZIP that passes `check_zip` into `dest` (created).
    Entries are written by their sanitised relative names; executables, scripts, nested archives,
    documents and unknown types are skipped. Returns {"extracted": [...], "skipped": [...], "rejected": [...]}."""
    report = dict(extracted=[], skipped=[], rejected=[])
    with zipfile.ZipFile(path) as zf:
        reasons, infos = check_zip(zf)
        if reasons:
            report["rejected"] = reasons
            return report
        if _zip_kind(zf.namelist()) != "archive":
            report["rejected"] = ["APK lub dokument Office: tylko analiza statyczna"]
            return report
        root = os.path.realpath(dest)
        written = 0
        for info in infos:
            if info.is_dir():
                continue
            parts = [re.sub(r"[^\w.\- ]+", "_", p).strip(" .") or "_" for p in re.split(r"[\\/]+", info.filename) if p]
            target = os.path.realpath(os.path.join(root, *parts))
            if not target.startswith(root + os.sep) or info.file_size > ZIP_MAX_ENTRY:
                report["skipped"].append(info.filename)
                continue
            kind, _ = sniff(_entry_head(zf, info), info.filename)
            if kind not in UNPACK_KINDS or written + info.file_size > ZIP_MAX_TOTAL:
                report["skipped"].append(info.filename)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                left = info.file_size  # never more than the declared size
                while left > 0:
                    block = src.read(min(left, 1 << 20))
                    if not block:
                        break
                    out.write(block)
                    left -= len(block)
            written += info.file_size
            report["extracted"].append("/".join(parts))
    return report


def expand_archives(folder: str) -> list[dict]:
    """For uploads: unpack every safe ZIP under `folder` next to it as `<name>_unpacked/` (see safe_unpack).
    The archive itself stays and is still scanned and flagged."""
    out = []
    for dp, dn, fn in os.walk(folder):
        dn.sort()
        for f in sorted(fn):
            p = os.path.join(dp, f)
            if os.path.islink(p) or os.path.getsize(p) > MAX_FILE_BYTES_DEFAULT:
                continue
            with open(p, "rb") as fh:
                head = fh.read(4096)
            if sniff(head, f, p)[0] != "archive" or head[:2] != b"PK":
                continue
            dest = os.path.join(dp, os.path.splitext(f)[0] + "_unpacked")
            try:
                rep = safe_unpack(p, dest)
            except (zipfile.BadZipFile, OSError, ValueError) as exc:
                rep = dict(extracted=[], skipped=[], rejected=[f"{type(exc).__name__}"])
            out.append(dict(archive=os.path.relpath(p, folder), **rep))
        dn[:] = [d for d in dn if not d.endswith("_unpacked")]
    return out


# ---------------------------------------------------------------- APK


def _string_pool(d: bytes, pos: int, hsize: int, csize: int) -> list[str]:
    count, _styles, flags, start, _ = struct.unpack_from("<IIIII", d, pos + 8)
    count = min(count, 200000)
    utf8 = bool(flags & 0x100)
    base = pos + start
    out = []
    for k in range(count):
        off = base + struct.unpack_from("<I", d, pos + hsize + 4 * k)[0]
        try:
            if utf8:
                n = d[off]
                off += 2 if n & 0x80 else 1  # length in characters
                n = d[off]
                if n & 0x80:
                    n = ((n & 0x7F) << 8) | d[off + 1]
                    off += 1
                off += 1
                out.append(d[off : off + n].decode("utf-8", "replace"))
            else:
                n = struct.unpack_from("<H", d, off)[0]
                off += 2
                if n & 0x8000:
                    n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", d, off)[0]
                    off += 2
                out.append(d[off : off + 2 * n].decode("utf-16-le", "replace"))
        except (IndexError, struct.error):
            out.append("")
    return out


_ATTR_IDS = {0x0101021C: "versionName", 0x0101021B: "versionCode", 0x01010003: "name", 0x01010001: "label"}


def parse_axml(d: bytes) -> dict:
    """package, versionName, versionCode and uses-permission names of a binary AndroidManifest.xml."""
    if len(d) < 8 or struct.unpack_from("<H", d, 0)[0] != 0x0003:
        raise ValueError("not a binary XML file")
    pos = struct.unpack_from("<H", d, 2)[0]
    strings: list[str] = []
    res_ids: list[int] = []
    out: dict = dict(package=None, version_name=None, version_code=None, permissions=[])

    def s(i: int) -> str:
        return strings[i] if 0 <= i < len(strings) else ""

    while pos + 8 <= len(d):
        ctype, hsize, csize = struct.unpack_from("<HHI", d, pos)
        if csize < 8 or pos + csize > len(d):
            break
        if ctype == 0x0001:
            strings = _string_pool(d, pos, hsize, csize)
        elif ctype == 0x0180:
            res_ids = list(struct.unpack_from(f"<{(csize - hsize) // 4}I", d, pos + hsize))
        elif ctype == 0x0102:
            ext = pos + hsize
            _ns, name, a_start, a_size, a_count = struct.unpack_from("<IIHHH", d, ext)
            attrs = {}
            for k in range(min(a_count, 200)):
                a = ext + a_start + k * a_size
                _ans, aname, raw, _vs, _r0, vtype, vdata = struct.unpack_from("<IIIHBBI", d, a)
                key = s(aname) or (_ATTR_IDS.get(res_ids[aname], "") if aname < len(res_ids) else "")
                if raw != 0xFFFFFFFF:
                    val = s(raw)
                elif vtype == 0x03:
                    val = s(vdata)
                elif vtype == 0x12:
                    val = "true" if vdata else "false"
                else:
                    val = str(vdata)
                attrs[key] = val
            tag = s(name)
            if tag == "manifest":
                out["package"] = attrs.get("package")
                out["version_name"] = attrs.get("versionName")
                out["version_code"] = attrs.get("versionCode")
            elif tag in ("uses-permission", "uses-permission-sdk-23") and attrs.get("name"):
                out["permissions"].append(attrs["name"])
        pos += csize
    return out


def _der(buf: bytes, pos: int) -> tuple[int, int, int]:
    """(tag, content start, content length) of the DER element at `pos`."""
    tag, ln = buf[pos], buf[pos + 1]
    pos += 2
    if ln & 0x80:
        n = ln & 0x7F
        if n == 0 or n > 4:
            raise ValueError("unsupported DER length")
        ln = int.from_bytes(buf[pos : pos + n], "big")
        pos += n
    if pos + ln > len(buf):
        raise ValueError("truncated DER")
    return tag, pos, ln


def pkcs7_certificates(der: bytes) -> list[bytes]:
    """DER certificates in a PKCS#7 SignedData (META-INF/*.RSA|DSA|EC of a v1-signed APK)."""
    tag, p, _ = _der(der, 0)
    if tag != 0x30:
        raise ValueError("not a PKCS#7 ContentInfo")
    _, oid_start, oid_len = _der(der, p)
    tag, c, _ = _der(der, oid_start + oid_len)
    if tag != 0xA0:
        raise ValueError("no SignedData")
    tag, sd, sd_len = _der(der, c)
    q, end, certs = sd, sd + sd_len, []
    while q < end:
        tag, c, ln = _der(der, q)
        if tag == 0xA0:
            r = c
            while r < c + ln:
                _, c2, l2 = _der(der, r)
                certs.append(der[r : c2 + l2])
                r = c2 + l2
            break
        q = c + ln
    return certs


def _lp(buf: bytes, pos: int) -> tuple[bytes, int]:
    n = struct.unpack_from("<I", buf, pos)[0]
    if pos + 4 + n > len(buf):
        raise ValueError("truncated length-prefixed block")
    return buf[pos + 4 : pos + 4 + n], pos + 4 + n


def _lp_seq(buf: bytes) -> list[bytes]:
    out, p = [], 0
    while p + 4 <= len(buf):
        item, p = _lp(buf, p)
        out.append(item)
    return out


def apk_block_certificates(path: str) -> list[bytes]:
    """Signer certificates from the APK Signing Block (v2 / v3 / v3.1 schemes)."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - 65557))
        tail = fh.read()
        e = tail.rfind(b"PK\x05\x06")
        if e < 0 or e + 20 > len(tail):
            return []
        cd_off = struct.unpack_from("<I", tail, e + 16)[0]
        if cd_off < 32:
            return []
        fh.seek(cd_off - 24)
        footer = fh.read(24)
        if footer[8:] != b"APK Sig Block 42":
            return []
        block_size = struct.unpack_from("<Q", footer, 0)[0]
        if block_size > 64 << 20 or block_size + 8 > cd_off:
            return []
        fh.seek(cd_off - block_size - 8)
        block = fh.read(block_size + 8)
    p, end, certs = 8, len(block) - 24, []
    while p + 12 <= end:
        ln = struct.unpack_from("<Q", block, p)[0]
        pid = struct.unpack_from("<I", block, p + 8)[0]
        val = block[p + 12 : p + 8 + ln]
        p += 8 + ln
        if pid not in (0x7109871A, 0xF05368C0, 0x1B93AD61):
            continue
        signers, _ = _lp(val, 0)
        for signer in _lp_seq(signers):
            signed_data, _ = _lp(signer, 0)
            _digests, q = _lp(signed_data, 0)
            cert_seq, _ = _lp(signed_data, q)
            certs += _lp_seq(cert_seq)
    return certs


def _scan_apk(intake: Intake, fs: FileScan, path: str) -> None:
    intake.flag("APK", fs)
    with zipfile.ZipFile(path) as zf:
        reasons, infos = check_zip(zf)
        if reasons:
            fs.details["rejected"] = reasons
            intake.flag("archiwum odrzucone (bomba)" if any("bomba" in r for r in reasons) else "APK uszkodzone", fs)
            return
        by_name = {i.filename: i for i in infos}
        man = by_name.get("AndroidManifest.xml")
        if man and man.file_size <= APK_MAX_MANIFEST:
            with zf.open(man) as fh:
                info = parse_axml(fh.read(APK_MAX_MANIFEST))
            fs.details["apk"] = info
            intake.add("apk_package", info["package"])
            if info["package"]:
                intake.flag(f"APK: {info['package']}", fs)
        certs = []
        for n, i in by_name.items():
            if re.match(r"META-INF/[^/]+\.(RSA|DSA|EC)$", n, re.I) and i.file_size <= APK_MAX_CERT_FILE:
                with zf.open(i) as fh:
                    try:
                        certs += pkcs7_certificates(fh.read(APK_MAX_CERT_FILE))
                    except (ValueError, IndexError) as exc:
                        fs.details.setdefault("notes", []).append(f"{n}: {exc}")
    try:
        certs += apk_block_certificates(path)
    except (ValueError, struct.error, OSError) as exc:
        fs.details.setdefault("notes", []).append(f"signing block: {exc}")
    signers = sorted({hashlib.sha256(c).hexdigest() for c in certs})
    fs.details["apk_signers"] = signers
    for s in signers:
        intake.add("apk_signer", s)
    if not signers:
        intake.flag("APK bez podpisu", fs)


# ---------------------------------------------------------------- Office, PDF


_OLE_VBA = re.compile(
    rb"_\x00V\x00B\x00A\x00_\x00P\x00R\x00O\x00J\x00E\x00C\x00T|\x00V\x00B\x00A\x00\x00\x00|vbaProject"
)
_AUTO = re.compile(rb"(Auto_?Open|Document_Open|Workbook_Open|AutoExec)", re.I)


def _scan_office(intake: Intake, fs: FileScan, path: str, sub: str) -> None:
    macros = False
    if sub in ("zip", "zip (uszkodzony)"):
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
        macros = any(n.lower().endswith("vbaproject.bin") for n in names)
        fs.details["ooxml_macros"] = macros
    elif sub == "ole":
        body = _read_capped(path)
        macros = bool(_OLE_VBA.search(body))
        if macros and _AUTO.search(body):
            intake.flag("makra uruchamiane przy otwarciu", fs)
    elif sub == "rtf":
        body = _read_capped(path)
        if re.search(rb"\\objdata|\\objupdate", body):
            intake.flag("RTF z osadzonym obiektem", fs)
    if macros:
        intake.flag("makra", fs)
        intake.add("page_risk", "office_macros")


_PDF_KEYS = {
    "JavaScript": "PDF z JavaScript",
    "JS": "PDF z JavaScript",
    "OpenAction": "PDF z automatyczną akcją (/OpenAction)",
    "AA": "PDF z automatyczną akcją (/AA)",
    "Launch": "PDF uruchamia program (/Launch)",
    "EmbeddedFile": "PDF z osadzonym plikiem",
    "RichMedia": "PDF z osadzonym Flash/RichMedia",
}
_PDF_NAME = re.compile(rb"/([A-Za-z0-9#]+)")


def _pdf_names(body: bytes) -> set[str]:
    out = set()
    for m in _PDF_NAME.finditer(body):
        raw = m.group(1)
        if b"#" in raw:  # /J#61vaScript
            raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda x: bytes([int(x.group(1), 16)]), raw)
        out.add(raw.decode("latin-1"))
    return out


def pdf_risks(body: bytes) -> list[str]:
    """Risky PDF keys in the file and in its Flate streams (inflated output capped at PDF_MAX_INFLATED)."""
    names = _pdf_names(body)
    budget = PDF_MAX_INFLATED
    for m in re.finditer(rb"stream\r?\n", body):
        if budget <= 0:
            break
        d = zlib.decompressobj()
        try:
            chunk = d.decompress(body[m.end() : m.end() + (8 << 20)], min(budget, 8 << 20))
        except zlib.error:
            continue
        budget -= len(chunk)
        names |= _pdf_names(chunk)
    return sorted(k for k in _PDF_KEYS if k in names)


def _scan_pdf(intake: Intake, fs: FileScan, body: bytes) -> None:
    keys = pdf_risks(body)
    fs.details["pdf_keys"] = keys
    for k in keys:
        intake.flag(_PDF_KEYS[k], fs)
        intake.add("page_risk", f"pdf_{k.lower()}")


# ---------------------------------------------------------------- HTML and SVG

_RISK_LABEL = {
    "script_in_svg": "skrypt w SVG",
    "svg_event_handler": "obsługa zdarzeń (on…) w SVG",
    "svg_js_url": "link javascript: w SVG",
    "js_url": "link javascript: na stronie",
    "iframe_data_url": "ramka iframe z data: URL",
    "data_url_payload": "plik ukryty w data: URL",
    "auto_download": "automatyczne pobieranie pliku",
    "download_executable": "strona podaje plik wykonywalny lub APK do pobrania",
}
_BENIGN_JS_URL = r"(?:void\s*\(?\s*0\s*\)?|;|false|return\s+false;?|)\s*[\"'>\s;]"
_JS_URL = re.compile(
    r"""(?:href|src|action|formaction|data)\s*=\s*["']?\s*javascript:(?!""" + _BENIGN_JS_URL + ")", re.I
)
_SVG_HANDLER = re.compile(r"<[a-z][^>]*\son[a-z]+\s*=", re.I)
_IFRAME_DATA = re.compile(r"<(?:iframe|frame|embed|object)\b[^>]*\b(?:src|data)\s*=\s*[\"']?\s*data:", re.I)
_DATA_PAYLOAD = re.compile(
    r"data:application/(?:x-msdownload|x-msdos-program|vnd\.android\.package-archive|octet-stream|"
    r"x-sh|hta|x-ms-shortcut|java-archive|zip|x-zip-compressed)",
    re.I,
)
_AUTO_DL = re.compile(
    r"msSaveOrOpenBlob|msSaveBlob|navigator\.msSave|"
    r"\.download\s*=\s*[^=;]{1,200};[^<]{0,400}?\.click\s*\(|"
    r"<meta[^>]+http-equiv\s*=\s*[\"']?refresh[^>]+url\s*=[^>\"']*\.(?:" + _EXE_EXT + r")\b|"
    r"(?:location(?:\.href)?\s*=|location\.(?:assign|replace)\s*\(|window\.open\s*\()\s*[\"'][^\"']+\.(?:"
    + _EXE_EXT
    + r")(?:\?[^\"']*)?[\"']",
    re.I,
)
_DL_EXE = re.compile(r"""(?:href|src)\s*=\s*["'][^"'\s>]+\.(""" + _EXE_EXT + r""")(?:\?[^"']*)?["']""", re.I)


def markup_risks(intake: Intake, text: str, svg: bool = False, scan: FileScan | None = None) -> set[str]:
    """page_risk codes of an HTML page or SVG image, read statically (nothing is rendered or run).
    In HTML, <script> and on… handlers are normal and not flagged; in an SVG image they are."""
    text = text[:MAX_SCAN_BYTES]
    found = set()
    plain = html_mod.unescape(text) if "&#" in text or "&colon;" in text else text
    if svg:
        if re.search(r"<script\b", plain, re.I):
            found.add("script_in_svg")
        if _SVG_HANDLER.search(plain):
            found.add("svg_event_handler")
        if _JS_URL.search(plain):
            found.add("svg_js_url")
    elif _JS_URL.search(plain):
        found.add("js_url")
    if _IFRAME_DATA.search(plain):
        found.add("iframe_data_url")
    if _DATA_PAYLOAD.search(plain):
        found.add("data_url_payload")
    if _AUTO_DL.search(plain):
        found.add("auto_download")
    for m in _DL_EXE.finditer(plain):
        found.add("download_executable")
        if scan is not None:
            scan.details.setdefault("download_links", [])
            if len(scan.details["download_links"]) < 10:
                scan.details["download_links"].append(m.group(0)[:200])
    for code in sorted(found):
        intake.add("page_risk", code)
        intake.flag(_RISK_LABEL[code], scan)
    if scan is not None and found:
        scan.details["page_risk"] = sorted(found)
    return found


def scan_pages(intake: Intake, pages) -> None:
    """Pages built from HAR documents and MHTML (loose HTML files were scanned as files already)."""
    seen = {f.rel for f in intake.files if f.kind == "html"}
    for p in pages:
        if p.label not in seen:
            markup_risks(intake, p.txt)


def scan_assets(intake: Intake, assets) -> None:
    """In-memory page files (HAR bodies, MHTML parts): SVG markup and dangerous content types."""
    for a in assets:
        if a.path is not None or len(a.body) < 16:
            continue
        kind, sub = sniff(a.body[:4096], a.name)
        label = f"{a.origin}:{a.name}"[:200]
        if sub == "svg":
            markup_risks(intake, a.body.decode("utf-8", "replace"), svg=True)
        elif kind in ("executable", "apk", "script"):
            fs = FileScan(label, kind, sub, ext_kind(a.name), len(a.body), sha256=hashlib.sha256(a.body).hexdigest())
            intake.files.append(fs)
            intake.flag(f"{KIND_PL[kind]} w zasobach strony ({sub})", fs)
            if kind == "executable":
                intake.add("executable_present", sub)
        elif kind == "pdf":
            fs = FileScan(label, kind, sub, ext_kind(a.name), len(a.body))
            intake.files.append(fs)
            _scan_pdf(intake, fs, a.body[:MAX_SCAN_BYTES])


# ---------------------------------------------------------------- antivirus


def clamscan_path() -> str | None:
    if os.environ.get("FTF_CLAMAV", "1") == "0":
        return None
    return os.environ.get("FTF_CLAMSCAN") or shutil.which("clamscan")


def clamav_scan(paths: list[str], timeout: int = 900) -> tuple[dict[str, str], str]:
    """{path: signature name} from a local clamscan run, and a status line. Offline; no-op when absent."""
    exe = clamscan_path()
    if not exe or not paths:
        return {}, "ClamAV niedostępny (zainstaluj clamav i uruchom freshclam)" if not exe else "ClamAV"
    try:
        proc = subprocess.run(
            [
                exe,
                "--no-summary",
                "--infected",
                "--stdout",
                "--max-filesize=512M",
                "--max-scansize=1024M",
                "--",
                *paths,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {}, f"ClamAV błąd: {type(exc).__name__}"
    if proc.returncode not in (0, 1):
        return {}, f"ClamAV błąd (kod {proc.returncode}): {(proc.stderr or proc.stdout).strip()[:160]}"
    hits = {}
    for line in proc.stdout.splitlines():
        m = re.match(r"^(.*): (.+) FOUND$", line)
        if m:
            hits[m.group(1)] = m.group(2)
    return hits, "ClamAV"


# ---------------------------------------------------------------- one material


def item_files(item) -> list[str]:
    """Every file of an item: its own files, then everything in its asset folders."""
    out = item.html + item.mhtml + item.har + item.media + item.info + item.other
    if item.manifest:
        out.append(item.manifest)
    for d in item.asset_dirs:
        for dp, dn, fn in os.walk(d):
            dn.sort()
            out += [os.path.join(dp, f) for f in sorted(fn) if not os.path.islink(os.path.join(dp, f))]
    return out


def scan_item(item, rel) -> Intake:
    """Static intake scan of every file of an item (see module docstring). `rel` maps a path to its label."""
    intake = Intake()
    paths = []
    for path in item_files(item):
        try:
            scan_file(intake, path, rel(path))
            paths.append(path)
        except OSError as exc:
            intake.notes.append(f"{rel(path)}: {type(exc).__name__}")
    if clamscan_path():
        hits, status = clamav_scan([p for p in paths if os.path.getsize(p) <= (512 << 20)])
        intake.antivirus = status
        by_rel = {f.rel: f for f in intake.files}
        for path, name in hits.items():
            fs = by_rel.get(rel(path))
            intake.add("av_detection", name)
            intake.flag(f"wykryto przez ClamAV: {name}", fs)
            if fs is not None:
                fs.details["av_detection"] = name
                intake.blocked.add(path)
    else:
        intake.notes.append("ClamAV niedostępny: skan tylko statyczny (zainstaluj clamav i uruchom freshclam)")
    return intake
