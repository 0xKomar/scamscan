"""Extractor media features on synthetic inputs: creative-text shingles from OCR, page-image selection,
SVG visual hashes, favicon pHash, HLS playlists treated as one video."""

import base64
import io
import shutil
import subprocess

import pytest
from PIL import Image, ImageDraw

from ftf import extract
from ftf.discover.to_records import creative_shingles
from ftf.extractor import assets, images, media, ocr
from ftf.extractor.common import Record
from ftf.extractor.page import parse_html

LOGO_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="300" height="80" viewBox="0 0 300 80">
<rect width="300" height="80" fill="#ffffff"/><circle cx="40" cy="40" r="30" fill="#d2232a"/>
<rect x="85" y="15" width="60" height="50" fill="#1d4f91"/><rect x="160" y="25" width="120" height="12" fill="#555"/>
<polygon points="160,50 280,50 270,70 170,70" fill="#f5a623"/></svg>"""
ICON_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><rect x="4" y="11" width="16" height="2"
fill="#000"/></svg>"""


def _rec() -> Record:
    return Record("t", "t")


def _png(im: Image.Image, fmt: str = "PNG", **kw) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _pattern(size: int) -> Image.Image:
    im = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, size // 2, size // 2], fill="red")
    d.ellipse([size // 3, size // 3, size - 2, size - 2], fill="navy")
    d.line([0, size - 1, size - 1, 0], fill="green", width=max(1, size // 10))
    return im


def test_ocr_text_gives_the_same_shingles_as_ad_library_records_without_platform_chrome():
    rec = _rec()
    lure = ["Zamieniła 100 zł na 4 000 000 zł w aplikacji", "Sweet Bonanza od Cristiano Ronaldo już dziś"]
    chrome = [
        "Identyfikator biblioteki: 123456789012345",
        "Data zamieszczenia: 3 lis 2026 · Kilka wersji",
        "Zobacz szczegóły reklamy",
    ]
    media.add_ocr_text(rec, lure + chrome)
    assert rec.features["ocr_shingle"] == set(creative_shingles("\n".join(lure)))
    assert rec.features["ocr_shingle"]
    assert "Identyfikator biblioteki" in rec.to_json()["ocr_text"]  # the text itself is kept


def test_ocr_chrome_filter_keeps_lure_text():
    assert ocr.creative_lines(["Platforma inwestycyjna daje 5000 zł dziennie", "Sponsorowane"]) == [
        "Platforma inwestycyjna daje 5000 zł dziennie"
    ]


def test_page_images_are_the_largest_distinct_ones_above_the_size_floor(tmp_path):
    files = []
    for n, (w, h) in enumerate([(120, 600), (800, 400)] + [(300 + 10 * k, 250) for k in range(10)]):
        p = tmp_path / f"img{n}.png"
        p.write_bytes(_png(Image.new("RGB", (w, h), (n * 20 % 255, 80, 160))))
        files.append(assets.Asset(p.name, p.read_bytes(), None, "files", str(p)))
    files.append(assets.Asset("copy.png", files[1].body, None, "files", str(tmp_path / "copy.png")))
    picked = media.page_image_candidates(files)
    assert len(picked) == media.PAGE_IMAGE_MAX
    assert picked[0][0].endswith("img1.png")  # 800x400 first
    assert not any(p.endswith(("img0.png", "copy.png")) for p, _ in picked)  # short side 120; duplicate


needs_svg = pytest.mark.skipif(not images.RSVG and not shutil.which("cairosvg"), reason="no SVG rasterizer")


@needs_svg
def test_svg_logo_gets_a_visual_hash_and_a_flat_icon_does_not():
    rec = _rec()
    assets.svg_asset(rec, LOGO_SVG, "logo.svg")
    assert len(rec.features["image_phash"]) == 1
    assert rec.info["visual_hashes"][0]["kind"] == "image"
    rec2 = _rec()
    assets.svg_asset(rec2, ICON_SVG, "icon.svg")
    assert not rec2.features.get("image_phash")


@needs_svg
def test_asset_features_routes_svg_files_to_the_rasterizer():
    rec = _rec()
    assets.asset_features(rec, [assets.Asset("logo.svg", LOGO_SVG, None, "files", None)], lambda p: p)
    assert rec.features["image_phash"]


def test_re_encoded_favicons_share_the_phash_but_not_the_file_hash():
    icon = _pattern(32)
    png, ico = _png(icon), _png(icon, "ICO", sizes=[(32, 32)])
    a, b = _rec(), _rec()
    assets.asset_features(a, [assets.Asset("favicon.png", png, None, "files", None)], lambda p: p)
    assets.asset_features(b, [assets.Asset("site.ico", ico, None, "files", None)], lambda p: p)
    assert a.features["favicon_sha256"] != b.features["favicon_sha256"]
    assert a.features["favicon_phash"] == b.features["favicon_phash"]


def test_icons_declared_by_the_page_are_found_by_name_and_inline():
    png = _png(_pattern(48))
    uri = "data:image/png;base64," + base64.b64encode(png).decode()
    page = parse_html(
        f'<html><head><link rel="shortcut icon" href="./x_files/prods.png?v=2">'
        f'<link rel="icon" href="{uri}"></head><body></body></html>'.encode(),
        "p.html",
    )
    assert extract.icon_names([page]) == {"prods.png"}
    rec = _rec()
    assets.asset_features(
        rec, [assets.Asset("prods.png", png, None, "files", None)], lambda p: p, extract.icon_names([page])
    )
    extract.inline_icons(rec, [page])
    assert len(rec.features["favicon_phash"]) == 1  # same pixels: one pHash
    assert len(rec.features["favicon_sha256"]) == 1


def test_playlist_segments_form_one_unit_in_play_order(tmp_path):
    (tmp_path / "out_0128ef29.m3u8").write_text(
        "#EXTM3U\n#EXTINF:2,\nout_000.ts\n#EXTINF:2,\nout_001.ts\n#EXTINF:2,\nout_002.ts\n#EXT-X-ENDLIST\n"
    )
    seg1, seg0 = tmp_path / "out_001_8bb40416.ts", tmp_path / "out_000_93a14741.ts"
    other = tmp_path / "clip.mp4"
    for p in (seg0, seg1, other):
        p.write_bytes(b"\x47" * 188)
    units = media.group_playlists([str(other), str(seg1), str(seg0)])
    assert units == [(str(other), [str(other)]), (str(tmp_path / "out_0128ef29.m3u8"), [str(seg0), str(seg1)])]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="no ffmpeg")
def test_playlist_is_analysed_as_one_video(tmp_path):
    data, cache = tmp_path / "data", tmp_path / "cache"
    data.mkdir()
    for n in range(2):
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc=size=320x240:rate=5:duration=2:decimals={n}",
                "-c:v",
                "mpeg2video",
                "-f",
                "mpegts",
                str(data / f"seg_{n:03d}.ts"),
            ],
            check=True,
            timeout=60,
        )
    (data / "seg.m3u8").write_text("#EXTM3U\nseg_000.ts\nseg_001.ts\n")
    segs = [str(data / "seg_000.ts"), str(data / "seg_001.ts")]
    [(label, parts)] = media.group_playlists(segs)
    rec = _rec()
    media.playlist_features(rec, label, parts, lambda p: p.rsplit("/", 1)[-1], str(cache), [], True)
    [entry] = rec.info["media"]
    assert entry["file"] == "seg.m3u8" and entry["segments"] == 2
    assert entry["duration"] >= 3.5
    assert not list(cache.glob("*.ts"))  # the joined temporary file is removed
