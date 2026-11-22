"""HTML page features.

Generic features rely only on standard HTML (title, meta, h1, visible text, CSS
classes, forms, hidden inputs, script/link/img references, inline scripts).
Tracker features rely on known kit conventions, each documented at its function:
ad pixels and tags, the ``window.aio`` landing object, and Binom/Keitaro-style
click parameters. Values that identify the visitor rather than the operator are
hashed (session, IP, fingerprint, click ids) and never emitted as features.
"""

from __future__ import annotations

import collections
import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from ftf.extractor import kit
from ftf.extractor.common import (
    SECRET_KEYS,
    STATIC_IMAGE_EXT,
    UUID_RE,
    Record,
    flatten,
    h16,
    is_public_host,
    js_unescape,
    norm_asset_name,
    path_pattern,
    redact,
)
from ftf.extractor.har import add_cdn_and_push_ids

CAPTURE_ARTIFACT_CLASS = re.compile(r"^(VIpgJd|goog-|skiptranslate|translated-)", re.I)  # Google Translate overlay
WIDGET_CLASS = re.compile(r"^iti")  # intl-tel-input country picker: library widget text, not page copy
LIB_RE = re.compile(
    r"(jquery|swiper|sweetalert|fbevents|gtag|hls\.js|hls\.min|shaka-player|lazysizes|embla|"
    r"font-?awesome|all\.min\.css|bootstrap|^css2$|^js$|^js\?|video\.js|video\.min|intl-tel|"
    r"react|webpack|polyfill|bundle\.umd|lucide|svg-help|signals|config\?|^\d{12,}$)",
    re.I,
)


@dataclass
class Page:
    label: str  # relative path of the file the HTML came from
    txt: str  # decoded source
    saved_from: str | None  # Chrome's <!-- saved from url=(N)URL --> comment
    title: str
    lang_attr: str | None
    meta: dict
    h1: list
    text: str
    classes: collections.Counter
    tags: list
    forms: list
    hidden: list
    scripts_src: list
    inline: list
    links: list
    imgs: list
    icons: list = field(default_factory=list)  # href of <link rel=icon / shortcut icon / apple-touch-icon>


# ---------------------------------------------------------------- parsing


def _has_artifact_class(tag) -> bool:
    classes = tag.get("class") or []
    return any(CAPTURE_ARTIFACT_CLASS.match(c) or WIDGET_CLASS.match(c) for c in classes)


def visible_text(soup: BeautifulSoup) -> str:
    """Body text without scripts, styles, translate overlays and widget text."""
    s2 = BeautifulSoup(str(soup), "lxml")
    for t in s2(["script", "style", "noscript", "template", "svg"]):
        t.decompose()
    for t in s2.find_all(_has_artifact_class):
        if t.name not in ("html", "body"):  # Google Translate marks <html> itself
            t.decompose()
    return re.sub(r"\s+", " ", (s2.body or s2).get_text(" ")).strip()


def _forms(soup: BeautifulSoup) -> list[dict]:
    out = []
    for f in soup.find_all("form"):
        if any(CAPTURE_ARTIFACT_CLASS.match(c) for c in (f.get("class") or [])) or (f.get("id") or "").startswith(
            "goog-"
        ):
            continue
        act = f.get("action") or ""
        pu = urlparse(act)
        inputs = [
            (i.get("type") or "text", i.get("name"), i.get("value"))
            for i in f.find_all(["input", "select", "textarea"])
        ]
        out.append(
            dict(
                action_path=pu.path if act else "",
                method=(f.get("method") or "").upper(),
                id=f.get("id"),
                cls=" ".join(f.get("class") or []),
                inputs=inputs,
            )
        )
    return out


def parse_html(raw: bytes, label: str) -> Page:
    txt = raw.decode("utf-8", errors="replace")
    m = re.search(r"<!-- saved from url=\(\d+\)(\S+)", txt[:4000])
    soup = BeautifulSoup(txt, "lxml")
    html_tag = soup.find("html")
    meta = {}
    for mt in soup.find_all("meta"):
        k = mt.get("name") or mt.get("property") or mt.get("http-equiv")
        if k and mt.get("content"):
            meta[k.lower()] = mt.get("content")
    classes, tags = collections.Counter(), []
    for t in (soup.body or soup).find_all(True):
        tags.append(t.name)
        for c in t.get("class") or []:
            if not CAPTURE_ARTIFACT_CLASS.match(c):
                classes[c] += 1
    scripts = soup.find_all("script")
    return Page(
        label=label,
        txt=txt,
        saved_from=m.group(1) if m else None,
        title=(soup.title.get_text() if soup.title else "").strip(),
        lang_attr=html_tag.get("lang") if html_tag else None,
        meta=meta,
        h1=[re.sub(r"\s+", " ", h.get_text(" ")).strip() for h in soup.find_all("h1")],
        text=visible_text(soup),
        classes=classes,
        tags=tags,
        forms=_forms(soup),
        hidden=[(i.get("name"), i.get("value")) for i in soup.find_all("input", attrs={"type": "hidden"})],
        scripts_src=[s.get("src") for s in scripts if s.get("src")],
        inline=[s.string or s.get_text() for s in scripts if not s.get("src")],
        links=[ln.get("href") for ln in soup.find_all("link") if ln.get("href")],
        imgs=[(i.get("src") or i.get("data-src") or "", i.get("alt") or "") for i in soup.find_all("img")],
        icons=[
            ln.get("href")
            for ln in soup.find_all("link")
            if ln.get("href") and "icon" in " ".join(ln.get("rel") or []).lower()
        ],
    )


# ---------------------------------------------------------------- text-level features

PL_STOP = set(
    [
        "i",
        "w",
        "na",
        "nie",
        "się",
        "z",
        "do",
        "że",
        "to",
        "jak",
        "o",
        "co",
        "jest",
        "od",
        "ale",
        "po",
        "za",
        "tak",
        "jego",
        "już",
        "tylko",
        "czy",
        "przez",
        "ten",
        "dla",
        "są",
        "był",
        "by",
    ]
)
EN_STOP = set(
    [
        "the",
        "and",
        "of",
        "to",
        "in",
        "is",
        "that",
        "for",
        "it",
        "with",
        "as",
        "on",
        "was",
        "be",
        "this",
        "are",
        "by",
        "at",
        "from",
        "or",
    ]
)
DE_STOP = set(["und", "der", "die", "das", "ist", "nicht", "mit", "sie", "ich", "ein", "zu", "den", "von"])


def detect_lang(text: str) -> str | None:
    """pl / en / de by stop-word counts; None when fewer than 5 stop words match."""
    words = re.findall(r"[a-ząćęłńóśźż]+", text.lower())
    score = {
        lang: sum(1 for w in words if w in stop) for lang, stop in (("pl", PL_STOP), ("en", EN_STOP), ("de", DE_STOP))
    }
    best = max(score, key=score.get)
    return best if score[best] >= 5 else None


CAP = r"[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]{2,}"
NAME_STOP = set(
    [
        "Polska",
        "Polski",
        "Polsce",
        "Warszawa",
        "Warszawie",
        "Facebook",
        "Instagram",
        "Google",
        "Twitter",
        "Komentarze",
        "Odpowiedz",
        "Lubię",
        "Udostępnij",
        "Czytaj",
        "Więcej",
        "Zobacz",
        "Kliknij",
        "Zarejestruj",
        "Rejestracja",
        "Gazeta",
        "Wyborcza",
        "Onet",
        "Fakty",
        "Wiadomości",
        "Strona",
        "Główna",
        "Pan",
        "Pani",
        "Panie",
        "Premier",
        "Prezes",
        "Prezydent",
        "Minister",
        "Narodowy",
        "Bank",
        "Banku",
        "Unia",
        "Europejska",
        "App",
        "Store",
        "Sweet",
        "Bonanza",
        "Metabo",
        "Uromexil",
        "Forte",
        "Trwały",
        "Działunek",
        "Poland",
        "Invest",
        "Summit",
        "Nagranie",
        "Tak",
        "Nie",
        "Jak",
        "Kiedy",
        "Gdzie",
        "Dlaczego",
        "Dziś",
        "Wczoraj",
        "Teraz",
        "Ten",
        "Ta",
        "To",
        "Te",
        "Ale",
        "Oraz",
        "Więc",
        "Lecz",
        "Jednak",
        "Wtedy",
        "Potem",
        "Ich",
        "Jego",
        "Jej",
        "Mój",
        "Moja",
        "Nasz",
        "Nasza",
        "Wasz",
        "Twój",
        "Kto",
        "Co",
        "Czy",
        "Już",
        "Także",
        "Styczeń",
        "Luty",
        "Marzec",
        "Kwiecień",
        "Maj",
        "Czerwiec",
        "Lipiec",
        "Sierpień",
        "Wrzesień",
        "Październik",
        "Listopad",
        "Grudzień",
        "Poniedziałek",
        "Wtorek",
        "Środa",
        "Czwartek",
        "Piątek",
        "Sobota",
        "Niedziela",
        "TVN",
        "Polsat",
    ]
)


def person_names(text: str) -> set[str]:
    """Pairs of capitalised words, crudely stemmed (first 5 letters each) so Polish inflections match."""
    out = set()
    for m in re.finditer(rf"\b({CAP})\s+({CAP})\b", text):
        a, b = m.group(1), m.group(2)
        if a not in NAME_STOP and b not in NAME_STOP:
            out.add((a[:5] + " " + b[:5]).lower())
    return out


PRICE_RE = re.compile(
    r"(\d{1,3}(?:[  .]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s?(zł|PLN|złotych|EUR|€|USD|\$)", re.I
)
CURRENCY = {"zł": "PLN", "złotych": "PLN", "€": "EUR", "$": "USD"}


def prices(text: str) -> set[str]:
    out = set()
    for m in PRICE_RE.finditer(text):
        n = re.sub(r"[  ]", "", m.group(1)).replace(",", ".")
        if n.count(".") > 1:
            n = n.replace(".", "", n.count(".") - 1)
        cur = m.group(2)
        cur = CURRENCY.get(cur if cur in "€$" else cur.lower(), cur.upper())
        try:
            out.add(f"{float(n):g} {cur}")
        except ValueError:
            pass
    return out


def text_features(rec: Record, p: Page) -> None:
    """Title, description, headlines, language, CSS vocabulary, prices, person names, image-name tokens."""
    rec.add("title", p.title)
    if p.meta.get("description"):
        rec.add("meta_description", p.meta["description"][:300])
    for h in p.h1[:2]:
        rec.add("headline", h[:300])
    rec.add("language", (p.lang_attr or "").split("-")[0].lower() or None)
    info = rec.info
    info["title"] = info["title"] or p.title
    info["headline"] = info["headline"] or (p.h1[0] if p.h1 else None)
    info["lang_attr"] = info.get("lang_attr") or p.lang_attr
    info["lang_detected"] = info.get("lang_detected") or detect_lang(p.text)
    info["tags"] = info["tags"] or p.tags
    info["n_classes"] = info.get("n_classes", 0) + len(p.classes)
    rec.texts.append(p.text)
    for c in p.classes:
        rec.add("css_class", c)
    for pr in prices(p.text):
        rec.add("price", pr)
    names = person_names(p.text)
    for src, alt in p.imgs:
        names |= person_names(alt)
        stem = re.sub(r"[_\-\d]+", " ", os.path.splitext(norm_asset_name(src))[0]).strip()
        for tok in stem.split():
            if len(tok) >= 5 and tok.isalpha():
                rec.add("asset_name_token", tok.lower()[:6])
    for n in names:
        rec.add("person_name", n)


# ---------------------------------------------------------------- ad pixels and tags

TRACK_PATTERNS = {
    "fb_pixel": [
        r"fbq\(\s*['\"]init['\"]\s*,\s*['\"]?(\d{12,17})",
        r"facebook\.com/tr/?\?id=(\d{12,17})",
        r"[?&](?:pxl|fbpx|pixel|fb_pixel|pixel_id)=(\d{12,17})",
        r"name=['\"]fb_pixel['\"][^>]*value=['\"](\d{12,17})",
        r"\"fb_pixel\"\s*:\s*\"(\d{12,17})",
        r"fbevents[^\"']*['\"]\s*,\s*['\"](\d{12,17})",
    ],
    "google_ads_id": [r"\b(AW-\d{8,12})\b"],
    "ga4_id": [r"\b(G-[A-Z0-9]{8,12})\b"],
    "gtm_id": [r"\b(GTM-[A-Z0-9]{5,9})\b"],
    "ua_id": [r"\b(UA-\d{4,10}-\d{1,3})\b"],
    "tiktok_pixel": [r"ttq\.load\(['\"]([A-Z0-9]{15,25})"],
    "yandex_metrika": [r"ym\(\s*(\d{6,10})\s*,\s*['\"]init"],
    "clarity_id": [r"clarity\.ms/tag/([a-z0-9]{8,12})"],
}


def tracker_features(rec: Record, p: Page) -> None:
    """Vendor tag ids in the source; Chrome saves the fbevents config file under the pixel id as its name."""
    for ftype, pats in TRACK_PATTERNS.items():
        for pat in pats:
            for m in re.finditer(pat, p.txt):
                rec.add(ftype, m.group(1))
    for s in p.scripts_src:
        b = os.path.basename(s)
        if re.fullmatch(r"\d{14,17}", b):
            rec.add("fb_pixel", b)


# ---------------------------------------------------------------- window.aio landing object

AIO_KEEP = {
    "landing.uuid": "aio_landing_uuid",
    "landing.name": "aio_landing_name",
    "landing.lander_template_uuid": "aio_template_uuid",
    "landing.lander_type_uuid": "aio_lander_type_uuid",
    "campaign.uuid": "aio_campaign_uuid",
    "campaign.name": "aio_campaign_name",
    "campaign.owner_uuid": "aio_owner_uuid",
    "source.uuid": "aio_source_uuid",
    "source.name": "aio_source_name",
    "handle.key": "aio_handle_key",
    "visit.flow_uuid": "aio_flow_uuid",
    "visit.form_uuid": "aio_form_uuid",
    "visit.domain_uuid": "aio_domain_uuid",
    "visit.campaign_human_id": "aio_campaign_human_id",
    "visit.fields.fb_pixel": "fb_pixel",
    "visit.fields.offer_name": "offer_name",
    "visit.fields.launcher": "aio_launcher",
    "visit.fields.fb_campaign_id": "fb_campaign_id",
    "visit.fields.fb_ad_set_id": "fb_adset_id",
    "visit.fields.fb_ad_id": "fb_ad_id",
    "visit.fields.fb_campaign_name": "fb_campaign_name",
    "visit.fields.showcase_campaign": "aio_showcase_campaign",
    "visit.fields.bridge_buyer_utm": "aio_buyer_tag",
    "visit.fields.cl_domain": "cloaker_domain",
    "visit.fields.cl_sid": "cloaker_sid",
    "visit.fields.gl_gtag_id": "google_ads_id",
    "visit.fields.gl_gtag_conversion_id": "google_ads_id",
    "visit.fields.gl_campaignid": "google_campaign_id",
    "visit.fields.traffic_source": "aio_traffic_source",
    "visit.fields.sub6": "aio_sub6",
}
# visit.* keys describing the visitor (the analyst who captured the page), not the operator
COLLECTOR_KEYS = re.compile(
    r"^visit\.(ip_address|asn_organization|location_|country_code|useragent|os_|device_|client_|"
    r"browser_|language_code|fingerprint|uuid$|session|created_at|maximum_scroll|scroll_|time_|query)",
    re.I,
)
# collector values safe to keep in clear; everything else (IP, session, query, location ...) is hashed
COLLECTOR_CLEAR = re.compile(
    r"^visit\.(country_code|language_code|client_name|os_name|os_version|device_name|"
    r"created_at|asn_organization|browser_time_zone|location_timezone)$"
)


def parse_aio(txt: str) -> dict | None:
    """The tracker's per-visit object: window.aio = JSON.parse('...') (JS-escaped JSON)."""
    m = re.search(r"window\.aio\s*=\s*JSON\.parse\('(.*?)'\)\s*;", txt, re.S)
    return json.loads(js_unescape(m.group(1))) if m else None


def _aio_extra(flat: dict) -> dict:
    return {
        k: redact(k, v)
        for k, v in flat.items()
        if v not in (None, "", [], {})
        and not (isinstance(v, str) and v.startswith("{{aio."))
        and not COLLECTOR_KEYS.match(k)
        and "relations" not in k
        and not k.startswith("form.")
    }


def aio_features(rec: Record, p: Page, page_urls: list[str]) -> None:
    """Landing, campaign, owner, flow and form ids; ad-platform ids the tracker stored in visit.fields."""
    aio = parse_aio(p.txt)
    if not aio:
        return
    flat = dict(flatten(aio))
    rec.info["aio_present"] = True
    rec.info["aio"] = _aio_extra(flat)
    for k, v in flat.items():
        if COLLECTOR_KEYS.match(k) and v not in (None, ""):
            rec.info["collector"][k] = v if COLLECTOR_CLEAR.match(k) else "sha16:" + h16(v)
        if k in AIO_KEEP and v not in (None, "") and not str(v).startswith("{{"):
            rec.add(AIO_KEEP[k], v)
        if re.match(r"visit\.flow_uuids\.(\d+)$", k) and v:
            rec.add("aio_flow_uuid", v)
        if k.startswith("landing.folder") and k.endswith(".name"):
            rec.add("aio_landing_folder", v)
        if k.startswith("visit.fields.") and v not in (None, ""):
            rec.add("aio_field_name", k.split(".", 2)[2])
    if flat.get("visit.domain"):
        page_urls.append("https://" + flat["visit.domain"] + "/")
    if flat.get("visit.created_at"):
        rec.timestamp("aio.visit.created_at", flat["visit.created_at"])
    for k in ("visit.fields.fb_campaign_name", "campaign.name", "landing.name"):
        if flat.get(k):
            rec.info.setdefault("aio_names", []).append(flat[k])


# ---------------------------------------------------------------- Binom / Keitaro-style click parameters

BINOM_KEYS = ["lpkey", "clickid", "land_id", "_camp_id", "user_id", "trafficsource", "_trk", "country_code", "key"]
BINOM_HASHED = ("lpkey", "clickid", "key")


def binom_features(rec: Record, p: Page) -> None:
    """Tracker markers (BINOM_*, KEITARO*, aio-sdk-form ...) and click-parameter values in the page source."""
    found: dict[str, set] = {}
    for k in BINOM_KEYS:
        for m in re.finditer(r"[\"']?" + re.escape(k) + r"[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_\-]{1,64})", p.txt):
            found.setdefault(k, set()).add(m.group(1))
    markers = set(
        re.findall(r"\b(BINOM_[A-Z_]+|KEITARO[A-Z_]*|aio-sdk-form|iti-aio|_aio_h\w*|cloakerson)\b", p.txt, re.I)
    )
    for mk in sorted(markers):
        rec.add("tracker_marker", mk.upper() if mk.upper().startswith("BINOM") else mk.lower())
    if not found:
        return
    rec.info["binom_like"] = {
        k: sorted(v)[:5] if k not in BINOM_HASHED else ["sha16:" + h16(x) for x in sorted(v)][:5]
        for k, v in found.items()
    }
    for k in ("land_id", "_camp_id", "user_id", "trafficsource", "_trk"):
        for v in found.get(k, []):
            rec.add(f"binom_{k.strip('_')}", v)
    for c in found.get("_camp_id", []):
        for t in found.get("_trk", []):
            rec.add("binom_trk_camp", f"{t}/{c}")


# ---------------------------------------------------------------- forms and hidden fields


def form_features(rec: Record, p: Page) -> None:
    """Form action path pattern, method/id/class/input-name signature, hidden field names and stable values."""
    for f in p.forms:
        if f["action_path"]:
            rec.add("form_action_path", path_pattern(f["action_path"]))
        names = ",".join(sorted(str(n) for _, n, _ in f["inputs"] if n))
        rec.add("form_signature", f"{f['method']}|{f['id']}|{f['cls']}|{names}")
    for name, value in p.hidden:
        if not name:
            continue
        key = "{hex32}" if re.fullmatch(r"[0-9a-f]{32}", name) else name
        rec.add("hidden_field_name", key)
        if value and not re.search(r"^\{.*\}$", value) and not SECRET_KEYS.search(name) and len(value) >= 4:
            rec.add("hidden_field_value", f"{key}={value}")


# ---------------------------------------------------------------- referenced URLs, scripts, styles


def _is_library(name: str, host: str | None) -> bool:
    return bool((host and is_public_host(host)) or LIB_RE.search(name))


def reference_features(rec: Record, p: Page) -> None:
    """Hosts and path patterns referenced in the source, landing-CDN ids, script/CSS names, inline-script hashes."""
    urls = re.findall(r"(?:https?:)?//[^\s\"'<>()]+|(?<=[\"'(])/[A-Za-z_][^\s\"'<>()]{3,}", p.txt)
    for u in urls:
        pu = urlparse(u if not u.startswith("//") else "https:" + u)
        host = pu.netloc.lower()
        if host and is_public_host(host):
            continue
        in_cdn = pu.path.startswith("/_cdn/production/landing-cdn/")
        add_cdn_and_push_ids(rec, host, pu.path)
        if len(pu.path) > 1:
            pp = path_pattern(pu.path)
            if (
                (not in_cdn or re.search(r"/landing-cdn/[^/]+/[0-9a-f\-]{36}", pu.path))
                and re.fullmatch(r"/[\w\-.{}/@~%]+", pp)
                and pp.count("/") >= 2
                and not STATIC_IMAGE_EXT.search(pp)
            ):
                rec.add("url_path_pattern", pp[:120])
        if host:
            rec.add("referenced_host", host)
    for s in p.scripts_src:
        name = norm_asset_name(s)
        if not _is_library(name, urlparse(s).netloc):
            rec.add("script_name", name)
    for ln in p.links:
        name = norm_asset_name(ln)
        if name.endswith(".css") and not _is_library(name, urlparse(ln).netloc):
            rec.add("css_name", name)
    for s in p.inline:
        s2 = re.sub(r"\s+", " ", s or "").strip()
        if len(s2) < 200 or "window.aio" in s2:
            continue
        s2 = UUID_RE.sub("U", s2)
        s2 = re.sub(r"\d{6,}", "N", s2)
        s2 = re.sub(r"[0-9a-f]{16,}", "H", s2)
        rec.add("inline_script_hash", h16(s2))


def page_features(rec: Record, p: Page, page_urls: list[str]) -> None:
    """All HTML features of one page; each extractor fails independently."""
    rec.info.setdefault("pages", []).append(p.label)
    if p.saved_from and p.saved_from.startswith("http"):
        page_urls.append(p.saved_from)
    for fn in (text_features, tracker_features, binom_features, form_features, reference_features):
        try:
            fn(rec, p)
        except Exception as exc:  # one broken construct must not lose the rest of the page
            rec.error(fn.__name__, p.label, exc)
    try:
        aio_features(rec, p, page_urls)
    except Exception as exc:
        rec.error("aio decode", p.label, exc)
    try:
        kit.page_kit_features(rec, p.txt, p.text, page_urls, p.saved_from)
    except Exception as exc:
        rec.error("kit features", p.label, exc)
