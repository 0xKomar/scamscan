"""Safe intake (ftf/extractor/safety.py) on synthetic files built in tmp_path: the EICAR test string,
a zip bomb, a path-traversal zip, a PDF with JavaScript, a fake APK, an SVG with a script, a program
named .jpg. Nothing here is real malware; nothing is executed."""

import hashlib
import io
import struct
import zipfile

import pytest

from ftf.extract import Context, extract_item
from ftf.extractor import safety
from ftf.extractor.items import Item, discover

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
PE_HEAD = b"MZ" + b"\x00" * 58 + struct.pack("<I", 64) + b"PE\x00\x00" + b"\x00" * 200


def scan(path, monkeypatch=None):
    intake = safety.Intake()
    fs = safety.scan_file(intake, str(path), path.name)
    return intake, fs


@pytest.fixture(autouse=True)
def no_clamav(monkeypatch):
    monkeypatch.setenv("FTF_CLAMAV", "0")


# ---------------------------------------------------------------- synthetic builders


def axml(package: str, permissions=()) -> bytes:
    """A minimal binary AndroidManifest.xml (UTF-16 string pool, <manifest package=...>, <uses-permission>)."""
    strings = ["manifest", "package", "uses-permission", "name", package, *permissions]
    offs, data = [], b""
    for s in strings:
        offs.append(len(data))
        data += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\x00\x00"
    data += b"\x00" * (-len(data) % 4)
    hsize = 28
    start = hsize + 4 * len(strings)
    pool_body = struct.pack("<IIIII", len(strings), 0, 0, start, 0) + b"".join(struct.pack("<I", o) for o in offs)
    pool = struct.pack("<HHI", 1, hsize, 8 + len(pool_body) + len(data)) + pool_body + data

    def element(name_idx, attrs):
        ext = struct.pack("<IIHHHHHH", 0xFFFFFFFF, name_idx, 20, 20, len(attrs), 0, 0, 0)
        body = b"".join(struct.pack("<IIIHBBI", 0xFFFFFFFF, a, v, 8, 0, 3, v) for a, v in attrs)
        chunk = struct.pack("<II", 1, 0xFFFFFFFF) + ext + body
        return struct.pack("<HHI", 0x0102, 16, 8 + len(chunk)) + chunk

    chunks = element(0, [(1, 4)]) + b"".join(element(2, [(3, 5 + k)]) for k in range(len(permissions)))
    body = pool + chunks
    return struct.pack("<HHI", 3, 8, 8 + len(body)) + body


def der(tag: int, content: bytes) -> bytes:
    n = len(content)
    ln = bytes([n]) if n < 128 else bytes([0x80 | 2]) + n.to_bytes(2, "big")
    return bytes([tag]) + ln + content


FAKE_CERT = der(0x30, der(0x30, der(0x02, b"\x05") + der(0x0C, b"synthetic signer")))


def pkcs7(cert: bytes) -> bytes:
    oid_signed = der(0x06, bytes.fromhex("2a864886f70d010702"))
    oid_data = der(0x06, bytes.fromhex("2a864886f70d010701"))
    signed = der(0x30, der(0x02, b"\x01") + der(0x31, b"") + der(0x30, oid_data) + der(0xA0, cert) + der(0x31, b""))
    return der(0x30, oid_signed + der(0xA0, signed))


def make_apk(path, package="pl.example.fakebank", v2_cert: bytes | None = None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("AndroidManifest.xml", axml(package, ["android.permission.RECEIVE_SMS"]))
        zf.writestr("classes.dex", b"dex\n035\x00" + b"\x00" * 100)
        zf.writestr("META-INF/CERT.RSA", pkcs7(FAKE_CERT))
    raw = buf.getvalue()
    if v2_cert is not None:  # splice an APK Signing Block (v2) in front of the central directory
        e = raw.rfind(b"PK\x05\x06")
        cd_off = struct.unpack_from("<I", raw, e + 16)[0]
        lp = lambda b: struct.pack("<I", len(b)) + b  # noqa: E731
        signed_data = lp(b"") + lp(lp(v2_cert)) + lp(b"")
        signer = lp(signed_data) + lp(b"") + lp(b"")
        value = lp(lp(signer))
        pair = struct.pack("<Q", 4 + len(value)) + struct.pack("<I", 0x7109871A) + value
        size = len(pair) + 24
        block = struct.pack("<Q", size) + pair + struct.pack("<Q", size) + b"APK Sig Block 42"
        eocd = bytearray(raw[e:])
        struct.pack_into("<I", eocd, 16, cd_off + len(block))
        raw = raw[:cd_off] + block + raw[cd_off:e] + bytes(eocd)
    path.write_bytes(raw)
    return path


# ---------------------------------------------------------------- typing


def test_program_named_jpg_is_flagged_and_kept_from_decoders(tmp_path):
    p = tmp_path / "photo.jpg"
    p.write_bytes(PE_HEAD)
    intake, fs = scan(p)
    assert (fs.kind, fs.subtype, fs.mismatch) == ("executable", "PE", True)
    assert str(p) in intake.blocked
    assert fs.sha256 == hashlib.sha256(PE_HEAD).hexdigest()
    assert "plik wykonywalny (PE)" in intake.flags
    assert any(f.startswith("niezgodne rozszerzenie (.jpg") for f in intake.flags)
    assert intake.features["executable_present"] == {"PE"}


@pytest.mark.parametrize(
    "head,name,kind",
    [
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, "a.webp", "image"),  # wrong but harmless extension
        (b"\x7fELF\x02\x01", "x", "executable"),
        (b"\xcf\xfa\xed\xfe" + b"\x00" * 8, "x.png", "executable"),
        (b"%PDF-1.7\n", "x.pdf", "pdf"),
        (b"<!DOCTYPE html><html>", "x.js", "html"),
        (b'{"log": {"entries": []}}', "x.har", "har"),
        (b"\x00\x00\x00\x18ftypisom", "x.mp4", "video"),
        (b"#!/bin/sh\nrm -rf /\n", "x.txt", "script"),
        (b"7z\xbc\xaf\x27\x1c\x00\x04", "x.7z", "archive"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "x.doc", "office"),
    ],
)
def test_sniff_by_content(head, name, kind):
    assert safety.sniff(head, name)[0] == kind


def test_benign_mismatch_is_not_a_risk(tmp_path):
    p = tmp_path / "a.js"
    p.write_bytes(b"<!DOCTYPE html><html><body>404</body></html>")
    intake, fs = scan(p)
    assert fs.kind == "html" and not intake.flags and not intake.blocked


# ---------------------------------------------------------------- antivirus


def test_eicar_is_detected_without_clamav(tmp_path):
    p = tmp_path / "eicar.com.txt"
    p.write_bytes(EICAR)
    intake, _fs = scan(p)
    assert intake.features["av_detection"] == {"EICAR-Test-File"}
    assert "wykryto sygnaturę testową EICAR" in intake.flags


def test_clamav_absent_degrades(tmp_path, monkeypatch):
    monkeypatch.setenv("FTF_CLAMAV", "1")
    monkeypatch.setenv("FTF_CLAMSCAN", str(tmp_path / "no-such-clamscan"))
    hits, status = safety.clamav_scan([str(tmp_path)])
    assert hits == {} and "błąd" in status


# ---------------------------------------------------------------- archives


def test_zip_bomb_is_rejected_and_not_unpacked(tmp_path):
    p = tmp_path / "bomb.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.bin", b"\x00" * (20 << 20))
    assert p.stat().st_size < 100_000
    intake, _fs = scan(p)
    assert "archiwum odrzucone (bomba)" in intake.flags
    rep = safety.safe_unpack(str(p), str(tmp_path / "out"))
    assert rep["rejected"] and not rep["extracted"]
    assert not (tmp_path / "out").exists()


def test_path_traversal_and_symlink_zip_is_rejected(tmp_path):
    p = tmp_path / "evil.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("../../escape.html", b"<html></html>")
        link = zipfile.ZipInfo("link")
        link.external_attr = 0o120777 << 16
        zf.writestr(link, "/etc/passwd")
    intake, fs = scan(p)
    assert any(f.startswith("archiwum odrzucone") for f in intake.flags)
    assert any("ścieżka" in r for r in fs.details["rejected"])
    assert any("dowiązanie" in r for r in fs.details["rejected"])
    assert safety.safe_unpack(str(p), str(tmp_path / "out"))["rejected"]
    assert not (tmp_path.parent / "escape.html").exists()


def test_safe_zip_unpacks_only_page_and_media(tmp_path):
    p = tmp_path / "page.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("page.html", b"<!DOCTYPE html><html><title>x</title></html>")
        zf.writestr("img/a.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)
        zf.writestr("setup.exe", PE_HEAD)
    intake, _fs = scan(p)
    assert any("plik wykonywalny" in f for f in intake.flags)
    rep = safety.safe_unpack(str(p), str(tmp_path / "out"))
    assert sorted(rep["extracted"]) == ["img/a.png", "page.html"] and rep["skipped"] == ["setup.exe"]


# ---------------------------------------------------------------- PDF, Office, SVG, HTML


def test_pdf_with_javascript(tmp_path):
    p = tmp_path / "invoice.pdf"
    p.write_bytes(
        b"%PDF-1.4\n1 0 obj << /Type /Catalog /OpenAction 2 0 R >> endobj\n"
        b"2 0 obj << /S /J#61vaScript /JS (app.alert(1)) >> endobj\n%%EOF"
    )
    intake, _fs = scan(p)
    assert {"PDF z JavaScript", "PDF z automatyczną akcją (/OpenAction)"} <= set(intake.flags)


def test_pdf_javascript_hidden_in_flate_stream():
    import zlib

    body = b"%PDF-1.5\n3 0 obj << /Filter /FlateDecode >> stream\n" + zlib.compress(b"<< /Launch /F (cmd) >>")
    assert "Launch" in safety.pdf_risks(body + b"\nendstream\n")


def test_office_macros(tmp_path):
    p = tmp_path / "faktura.docm"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("word/vbaProject.bin", b"\xd0\xcf\x11\xe0")
    intake, fs = scan(p)
    assert fs.kind == "office" and "makra" in intake.flags


def test_svg_with_script(tmp_path):
    p = tmp_path / "logo.svg"
    p.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" onload="go()"><script>alert(1)</script></svg>')
    intake, _fs = scan(p)
    assert {"script_in_svg", "svg_event_handler"} <= intake.features["page_risk"]
    assert "skrypt w SVG" in intake.flags


def test_html_download_tricks_but_not_ordinary_scripts(tmp_path):
    p = tmp_path / "page.html"
    p.write_bytes(
        b"<!DOCTYPE html><html><body onload='x()'><script>var a=1</script>"
        b"<a href='javascript:void(0)'>menu</a><a href='https://dl.example/app-release.apk'>Pobierz</a>"
        b"<iframe src='data:text/html;base64,PHNjcmlwdD4='></iframe>"
        b"<script>location.href = 'https://dl.example/update.exe';</script></body></html>"
    )
    intake, _fs = scan(p)
    assert intake.features["page_risk"] == {"download_executable", "iframe_data_url", "auto_download"}
    q = tmp_path / "plain.html"
    q.write_bytes(b"<!DOCTYPE html><html><body onclick='x()'><script>f()</script><a href='javascript:;'>x</a></html>")
    intake2, _ = scan(q)
    assert not intake2.flags


# ---------------------------------------------------------------- APK


def test_apk_package_and_v1_signer(tmp_path):
    p = make_apk(tmp_path / "bank.apk")
    intake, fs = scan(p)
    assert fs.kind == "apk"
    assert intake.features["apk_package"] == {"pl.example.fakebank"}
    assert intake.features["apk_signer"] == {hashlib.sha256(FAKE_CERT).hexdigest()}
    assert fs.details["apk"]["permissions"] == ["android.permission.RECEIVE_SMS"]
    assert "APK" in intake.flags and "APK: pl.example.fakebank" in intake.flags


def test_apk_v2_signing_block(tmp_path):
    other = der(0x30, der(0x0C, b"v2 signer"))
    p = make_apk(tmp_path / "bank2.apk", v2_cert=other)
    with zipfile.ZipFile(p) as zf:
        assert zf.testzip() is None
    intake, _ = scan(p)
    assert intake.features["apk_signer"] == {hashlib.sha256(c).hexdigest() for c in (FAKE_CERT, other)}


# ---------------------------------------------------------------- end to end


def test_material_with_only_risky_files_becomes_a_flagged_record(tmp_path):
    case = tmp_path / "data" / "upload1"
    case.mkdir(parents=True)
    make_apk(case / "bank.apk")
    (case / "screenshot.jpg").write_bytes(PE_HEAD)
    (case / "eicar.txt").write_bytes(EICAR)
    items = discover(str(tmp_path / "data"))
    assert [it.id for it in items] == ["upload1"]
    rec = extract_item(items[0], [], [], Context(str(tmp_path / "data"), str(tmp_path / "out"), run_video=False))
    assert not rec["errors"]
    assert rec["features"]["apk_package"] == ["pl.example.fakebank"]
    assert rec["features"]["executable_present"] == ["PE"]
    assert "plik wykonywalny (PE)" in rec["risk_flags"]
    assert set(rec["risk_flags"]) == set(rec["features"]["risk_flag"])
    kinds = rec["intake"]["file_kinds"]
    assert kinds == {"apk": 1, "executable": 1, "text": 1}
    assert "upload1/screenshot.jpg" not in (rec.get("sources", {}).get("media") or [])


def test_expand_archives_for_uploads(tmp_path):
    d = tmp_path / "input" / "new"
    d.mkdir(parents=True)
    with zipfile.ZipFile(d / "saved.zip", "w") as zf:
        zf.writestr("saved/page.html", b"<!DOCTYPE html><html><title>t</title></html>")
    rep = safety.expand_archives(str(tmp_path / "input"))
    assert rep[0]["extracted"] == ["saved/page.html"]
    assert (d / "saved_unpacked" / "saved" / "page.html").is_file()


def test_record_shape_on_plain_item(tmp_path):
    d = tmp_path / "case"
    d.mkdir()
    (d / "page.html").write_bytes(b"<!DOCTYPE html><html><title>t</title><body>x</body></html>")
    rec = extract_item(
        Item("case", "case", html=[str(d / "page.html")]), [], [], Context(str(tmp_path), str(tmp_path / "o"), False)
    )
    assert rec["risk_flags"] == [] and rec["intake"]["file_kinds"] == {"html": 1}
    assert "risk_flag" not in rec["features"]
