"""Landing-page corpus from the CERT Polska warning list + stored urlscan.io scans (eval/datasets_urlscan.md).

Read-only on urlscan: only search queries and GETs of public result pages and screenshots. No scan is
submitted and no landing page is ever opened. Anonymous access: /api/v1/result/ and /dom/ answer 403
"not logged in", so the public HTML result page is parsed instead (same as the earlier 113-item set).

usage: .venv/bin/python -I eval/collect_urlscan_pl.py <step> [...]
  cert      filter the CERT list to the window          -> _cache/cert_window.json
  search N  urlscan search for a random sample of N CERT domains (100 per query) + kit queries
  select M  pick one scan per page domain (at most M)    -> _cache/selection.json
  fetch     result page (gzipped) + screenshot per selected scan, cached
  convert   features/ + labels.json
  background  commonness summary -> background_proposals.json
"""

import collections
import gzip
import hashlib
import html as htmlmod
import itertools
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ftf.extractor.assets import is_library  # noqa: E402
from ftf.extractor.common import is_public_host, is_shared_infra_ip, norm_asset_name, path_pattern, reg_domain  # noqa: E402
from ftf.extractor.page import TRACK_PATTERNS  # noqa: E402

D = os.path.join(ROOT, "data", "eval", "urlscan_pl")
C = os.path.join(D, "_cache")
UA = "research-client/0.1"
WINDOW_DAYS = 90
SEED = 20261122

KIT_QUERIES = {  # METHODOLOGY section 6; kit name -> urlscan query
    "poland_invest_summit": 'page.title:"Poland Invest Summit"',
    "pis_assets_netlify": "domain:fast-assets.netlify.app",
    "ai_trading_pl_1": 'page.title:"Platforma tradingowa z AI"',
    "ai_trading_pl_2": 'page.title:"Zaufana platforma handlowa AI"',
    "ai_trading_pl_3": 'page.title:"Platforma AI do zarządzania ryzykiem"',
    "ai_trading_pl_4": 'page.title:"Platforma tradingowa AI"',
    "legal_invest_pl": 'page.title:"Legalna platforma inwestycyjna"',
    "fake_tvn24": 'page.title:"TVN24" AND NOT page.domain:tvn24.pl',
    "fake_onet": 'page.title:"Onet" AND NOT page.domain:onet.pl',
    "fake_business_insider": 'page.title:"Business Insider Polska" AND NOT page.domain:businessinsider.com.pl',
    "fake_wyborcza": 'page.title:"Wyborcza" AND NOT page.domain:wyborcza.pl',
    "fake_interia": 'page.title:"Interia" AND NOT page.domain:interia.pl',
    "fake_money": 'page.title:"money.pl" AND NOT page.domain:money.pl',
    "fake_fakt": 'page.title:"Fakt24" AND NOT page.domain:fakt.pl',
    "fake_polsat": 'page.title:"Polsat News" AND NOT page.domain:polsatnews.pl',
    "fake_rp": 'page.title:"Rzeczpospolita" AND NOT page.domain:rp.pl',
    "aio_sdk": 'filename:"aio-static"',
    "back_spt": 'filename:"back-spt.js"',
}


def get(url, tries=6):
    for _ in range(tries):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=90)
            return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 429:
                w = int(e.headers.get("x-rate-limit-reset-after") or 30) + 2
                print("429 sleep", w, file=sys.stderr, flush=True)
                time.sleep(min(w, 600))
                continue
            return e.code, e.read()
        except Exception as e:  # network hiccup
            print("err", e, file=sys.stderr, flush=True)
            time.sleep(10)
    return 0, b""


def jload(p, default=None):
    return json.load(open(p)) if os.path.exists(p) else default


# ------------------------------------------------------------------ CERT list
def step_cert():
    d = json.loads(Path(os.path.join(C, "certpl", "domains_v2.json")).read_text())
    newest = max(x["InsertDate"] for x in d)
    cut = (datetime.fromisoformat(newest) - timedelta(days=WINDOW_DAYS)).isoformat()
    w = {
        x["DomainAddress"].lower(): {
            "insert": x["InsertDate"],
            "delete": x.get("DeleteDate"),
            "register_id": x.get("RegisterPositionId"),
        }
        for x in d
        if x["InsertDate"] >= cut
    }
    Path(os.path.join(C, "cert_window.json")).write_text(json.dumps({"newest": newest, "cut": cut, "domains": w}))
    print(len(d), "listed;", len(w), "inserted since", cut)


# ------------------------------------------------------------------ urlscan search
def search(q, tag):
    os.makedirs(os.path.join(C, "search"), exist_ok=True)
    fn = os.path.join(C, "search", f"{tag}_{hashlib.sha1(q.encode()).hexdigest()[:12]}.json")
    if os.path.exists(fn):
        return json.load(open(fn)), True
    st, body = get("https://urlscan.io/api/v1/search/?" + urllib.parse.urlencode({"q": q, "size": 1000}))
    try:
        j = json.loads(body)
    except Exception:
        j = {"error": body[:300].decode("utf-8", "replace")}
    j["_query"], j["_tag"], j["_status"] = q, tag, st
    if st == 200:
        Path(fn).write_text(json.dumps(j))
    time.sleep(2.5)
    return j, False


def step_search(n):
    w = jload(os.path.join(C, "cert_window.json"))["domains"]
    doms = sorted(w)
    random.Random(SEED).shuffle(doms)
    doms = doms[:n]
    for i in range(0, len(doms), 100):
        b = doms[i : i + 100]
        j, cached = search("page.domain:(" + " OR ".join(b) + ")", "cert")
        print(
            "cert",
            i,
            "cached" if cached else j["_status"],
            len(j.get("results", [])),
            len({r["page"].get("domain") for r in j.get("results", [])}),
            flush=True,
        )
    for k, q in KIT_QUERIES.items():
        j, cached = search(q, "kit_" + k)
        print("kit", k, "cached" if cached else j["_status"], j.get("total"), len(j.get("results", [])), flush=True)


# ------------------------------------------------------------------ selection
def step_select(m):
    w = jload(os.path.join(C, "cert_window.json"))["domains"]
    by_dom = {}
    for fn in sorted(os.listdir(os.path.join(C, "search"))):
        j = json.loads(Path(os.path.join(C, "search", fn)).read_text())
        tag = j["_tag"]
        for r in j.get("results", []):
            pd = (r["page"].get("domain") or "").lower()
            if not pd:
                continue
            cert = w.get(pd) or w.get((r["task"].get("domain") or "").lower())
            if tag == "cert" and not cert:
                continue
            ok = r["page"].get("status") == "200" and (r.get("stats", {}).get("requests") or 0) >= 5
            key = (ok, r["task"]["time"])
            cur = by_dom.get(pd)
            entry = {
                "uuid": r["_id"],
                "page_domain": pd,
                "key": key,
                "record": r,
                "kits": set(cur["kits"]) if cur else set(),
                "cert": cert,
            }
            if tag.startswith("kit_"):
                entry["kits"].add(tag[4:])
            if cur is None or key > cur["key"]:
                by_dom[pd] = entry
            else:
                cur["kits"] |= entry["kits"]
    good = [e for e in by_dom.values() if e["key"][0]]
    print(len(by_dom), "page domains with a scan;", len(good), "with HTTP 200 and >=5 requests")
    kit_first = sorted(good, key=lambda e: (not e["kits"], e["page_domain"]))
    kits = [e for e in kit_first if e["kits"]]
    rest = [e for e in kit_first if not e["kits"]]
    random.Random(SEED).shuffle(rest)
    sel = (kits + rest)[:m]
    out = [
        {
            "uuid": e["uuid"],
            "page_domain": e["page_domain"],
            "kits": sorted(e["kits"]),
            "cert": e["cert"],
            "search_record": e["record"],
        }
        for e in sel
    ]
    Path(os.path.join(C, "selection.json")).write_text(json.dumps(out, ensure_ascii=False))
    print(
        len(out),
        "selected;",
        sum(1 for e in out if e["kits"]),
        "via kit queries;",
        sum(1 for e in out if e["cert"]),
        "on the CERT list",
    )


# ------------------------------------------------------------------ fetch
def step_fetch():
    sel = json.loads(Path(os.path.join(C, "selection.json")).read_text())
    os.makedirs(os.path.join(C, "result_html"), exist_ok=True)
    os.makedirs(os.path.join(C, "screenshots"), exist_ok=True)
    for i, e in enumerate(sel):
        u = e["uuid"]
        fh = os.path.join(C, "result_html", u + ".html.gz")
        if not os.path.exists(fh):
            st, b = get(f"https://urlscan.io/result/{u}/")
            if st == 200:
                with gzip.open(fh, "wb") as f:
                    f.write(b)
            print(i, st, len(b), u, flush=True)
            time.sleep(2.5)
        fs = os.path.join(C, "screenshots", u + ".png")
        if not os.path.exists(fs) and not os.path.exists(fs + ".missing"):
            st, b = get(f"https://urlscan.io/screenshots/{u}.png")
            Path(fs if st == 200 else fs + ".missing").write_bytes(b if st == 200 else b"")
            time.sleep(1.0)


# ------------------------------------------------------------------ result page -> capture (from the earlier adapter)
def T(s):
    return htmlmod.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def norm_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def parse_result_html(h):
    out = dict(
        requests=[],
        window_vars=[],
        cookies=[],
        console=[],
        technologies=[],
        outgoing=[],
        title=None,
        redirect_chain=[],
        verdict=None,
        brands=[],
        tags=[],
    )
    m = re.search(r'<h4 class="top20">Page Title</h4>\s*<i>(.*?)</i>', h, re.S)
    if m:
        out["title"] = norm_ws(T(m.group(1)))
    m = re.search(r"Verdict:\s*<span[^>]*>(.*?)<", h, re.S)
    if m:
        out["verdict"] = norm_ws(T(m.group(1))) or None
    i = h.find("Targeting these brands:")
    if i > 0:
        seg = h[i : h.find("</div>", i)]
        out["brands"] = [
            norm_ws(T(x)) for x in re.findall(r'<span class="simpletag[^"]*">(.*?)</span>\s*</span>', seg, re.S)
        ]
    for t in re.findall(r'href="/search/#tags?:([^"]+)"', h):
        out["tags"].append(urllib.parse.unquote(t).strip('"'))
    out["tags"] = sorted(set(out["tags"]))
    starts = [m.start() for m in re.finditer(r'<tr class="request', h)]
    starts.append(h.find("Failed requests") if h.find("Failed requests") > 0 else len(h))
    for a, b in itertools.pairwise(starts):
        s = h[a:b]
        r = {}
        mm = re.search(r'<td class="d-none d-sm-table-cell">\s*(\d{3})?', s)
        r["status"] = mm.group(1) if mm and mm.group(1) else None
        r["primary"] = "Primary Request" in s[:3000]
        mm = re.search(r"<dt><b>Full URL</b></dt><dd>(.*?)</dd>", s, re.S)
        r["url"] = htmlmod.unescape(mm.group(1).strip()) if mm else None
        mm = re.search(r'<td><span class="">([^<]*)</span>\s*<br/><small[^>]*>([^<]*)</small>', s)
        r["rtype"], r["mime"] = (mm.group(1).strip(), mm.group(2).strip()) if mm else (None, None)
        mm = re.search(r'<td class="text-nowrap">\s*<small>\s*([\d.]+)\s*(B|kB|KB|MB)<br/>', s)
        r["size"] = float(mm.group(1)) * {"B": 1, "kB": 1000, "KB": 1000, "MB": 1e6}[mm.group(2)] if mm else None
        mm = re.search(r'href="/ip/([^"]+)"', s)
        r["ip"] = mm.group(1) if mm else None
        mm = re.search(r'href="/asn/as(\d+)"', s)
        r["asn"] = mm.group(1) if mm else None
        mm = re.search(r"Resource Hash</b></dt><dd><tt><a[^>]*>([0-9a-f]{64})", s)
        r["sha256"] = mm.group(1) if mm else None
        rh = {}
        j = s.find("<h4>Response headers</h4>")
        if j > 0:
            for k, v in re.findall(r"<dt><b>([^<]+)</b></dt><dd>(.*?)</dd>", s[j : j + 20000], re.S):
                rh[k.strip().lower()] = htmlmod.unescape(v.strip())
        r["resp_headers"] = rh
        if r["primary"]:
            ch = re.search(r'Redirect Chain</b>\s*<ul class="condensed">(.*?)</ul>', s, re.S)
            if ch:
                out["redirect_chain"] = [norm_ws(T(x)) for x in re.findall(r"<li>(.*?)</li>", ch.group(1), re.S)]
        if r["url"]:
            out["requests"].append(r)
    i = h.find("JavaScript Window variables")
    if i > 0:
        seg = h[i : h.find("Cookies", i + 100)]
        out["window_vars"] = [
            (t, htmlmod.unescape(n).strip())
            for t, n in re.findall(
                r'<span class="simpletag"><span class="text-success label-muted">([^<]*)</span><span class="text-muted">\|</span>&nbsp;([^<]*)</span>',
                seg,
            )
        ]
    for dom, name, val in re.findall(
        r'<td class="text-end">([^<]*)</td>.*?<b>Name</b>:\s*([^<]*)<br/>\s*<b>Value</b>:\s*<small>([^<]*)</small>',
        h,
        re.S,
    ):
        out["cookies"].append(
            (dom.strip(), htmlmod.unescape(name.strip()), "sha16:" + hashlib.sha256(val.encode()).hexdigest()[:16])
        )
    for t in re.findall(r'data-bs-target="#collapse-wappa-([^"]+)"', h):
        out["technologies"].append(t.replace("_", " "))
    out["technologies"] = sorted(set(out["technologies"]))
    i = h.find("Outgoing links")
    if i > 0:
        seg = h[i : h.find("Page URL History", i)]
        out["outgoing"] = [norm_ws(T(x)).replace(" ", "") for x in re.findall(r"<b>URL</b>\s*:\s*(.*?)<br", seg, re.S)]
    i = h.find("Console Messages")
    if i > 0:
        seg = h[i : h.find("Indicators", i)]
        out["console"] = [norm_ws(T(x))[:300] for x in re.findall(r"<b>Message</b>\s*:(.*?)</td>", seg, re.S)][:30]
    return out


def phash(path):
    try:
        import imagehash
        from PIL import Image

        return str(imagehash.phash(Image.open(path).convert("L")))
    except Exception:
        return None


NOISE_WINDOW = re.compile(
    r"^(\d+|on\w+|google\w*|_?gaq|dataLayer|gtag|fbq|_fbq|ga|__\w+__|closure_\w+|_F_\w+|default_\w+|_DumpException|jQuery\w*|\$|webpack\w*|__core-js\w*|regeneratorRuntime|grecaptcha|___grecaptcha\w*|__cf\w*|Tawk\w*)$"
)
MARKER_WINDOW = re.compile(
    r"(binom|keitaro|aio|vitback|clickid|subid|lander|cloak|fingerprint|^lp_|kt_|ktrk|tracker|pixel|ttq|ym$|_tmr|VK|pushpigeon|onesignal)",
    re.I,
)


def features_from_capture(item, cap, shot_path):
    """Same feature names and normalisation as the earlier adapter (external set of 113)."""
    F = collections.defaultdict(set)

    def add(t, v):
        if v not in (None, "", "None"):
            F[t].add(str(v))

    info = dict(
        id=item["id"],
        parent=item["id"],
        sources={"urlscan_uuid": item["uuid"]},
        errors=[],
        notes=[],
        collector={},
        bucket=item["bucket"],
        provenance=item.get("provenance"),
    )
    rec = item.get("search_record") or {}
    title = cap["title"] if cap["title"] is not None else (rec.get("page", {}).get("title") or "")
    add("title", title)
    info["title"] = title
    add("language", rec.get("page", {}).get("language"))
    page_urls = [u for u in (rec.get("task", {}).get("url"), rec.get("page", {}).get("url")) if u]
    prim = [r for r in cap["requests"] if r["primary"]]
    if prim:
        page_urls.append(prim[0]["url"])
    page_urls = list(dict.fromkeys(page_urls))
    fp_domains = {reg_domain(urlparse(u).netloc) for u in page_urls}
    hosts = collections.defaultdict(lambda: dict(ips=set(), server=set(), paths=set()))
    for r in cap["requests"]:
        pu = urlparse(r["url"])
        host = pu.netloc.lower()
        if not host:
            continue
        hh = hosts[host]
        if r.get("ip"):
            hh["ips"].add(r["ip"])
        for k in ("server", "x-powered-by", "via"):
            if r["resp_headers"].get(k):
                hh["server"].add(f"{k}={r['resp_headers'][k]}")
        hh["paths"].add(pu.path)
        for t, pats in TRACK_PATTERNS.items():
            for pat in pats:
                for mm in re.finditer(pat, r["url"]):
                    add(t, mm.group(1))
        mm = re.search(r"[?&]id=((?:G|GT|AW|GTM|UA)-[A-Z0-9-]{4,14})", r["url"])
        if mm:
            v = mm.group(1)
            add(
                {"G": "ga4_id", "GT": "ga4_id", "AW": "google_ads_id", "GTM": "gtm_id", "UA": "ua_id"}[v.split("-")[0]],
                v,
            )
        m = re.search(r"/pagead/(?:1p-)?conversion/(\d{9,12})", pu.path)
        if m:
            add("google_ads_id", "AW-" + m.group(1))
        m = re.search(r"/signals/config/(\d{12,17})", pu.path)
        if m:
            add("fb_pixel", m.group(1))
        q = dict(parse_qsl(pu.query))
        if "facebook.com" in host and pu.path.startswith("/tr") and q.get("id", "").isdigit():
            add("fb_pixel", q["id"])
        for k in ("land_id", "_camp_id", "user_id", "trafficsource", "_trk"):
            if q.get(k):
                add(f"binom_{k.strip('_')}", q[k])
        h = r.get("sha256")
        nb = norm_asset_name(pu.path.rsplit("/", 1)[-1] or "index")
        if h and (h.startswith("e3b0c44298fc") or (r.get("size") is not None and r["size"] < 64)):
            h = None
        if h and not r["primary"] and (r.get("rtype") or "") != "Document":
            if is_library(nb, None, host):
                add("asset_sha256_library", h[:20])
            else:
                add("asset_sha256", h[:20])
                if re.search(r"favicon|\.ico$", nb.lower()):
                    add("favicon_sha256", h[:20])
        if r.get("rtype") == "Script" and not is_library(nb, None, host):
            add("script_name", nb)
        if r.get("rtype") == "Stylesheet" and nb.endswith(".css") and not is_library(nb, None, host):
            add("css_name", nb)
        if r.get("rtype") == "Image":
            stem = re.sub(r"[_\-\d]+", " ", os.path.splitext(nb)[0]).strip()
            for tok in stem.split():
                if len(tok) >= 5 and tok.isalpha():
                    add("asset_name_token", tok.lower()[:6])
        if r["primary"] and r["resp_headers"]:
            info["primary_headers"] = {
                k: v for k, v in r["resp_headers"].items() if k in ("server", "via", "x-powered-by", "content-type")
            }
        if h and r["primary"]:
            info["primary_document_sha256"] = h
    for host, hh in hosts.items():
        if not is_public_host(host):
            add("har_host", host)
            add("referenced_host", host)
            for ip in hh["ips"]:
                add("server_ip_shared_infra" if is_shared_infra_ip(ip) else "server_ip", ip)
            for sv in hh["server"]:
                if sv != "server=cloudflare":
                    add("server_header", sv)
            if reg_domain(host) not in fp_domains:
                add("third_party_host", host)
            for p in hh["paths"]:
                pp = path_pattern(p)
                if pp.count("/") >= 2 and not re.search(r"\.(jpe?g|png|webp|gif|svg|ico|woff2?|ttf)$", pp, re.I):
                    add("url_path_pattern", pp[:120])
                mcdn = re.search(r"/_cdn/production/landing-cdn/([^/]+)/([0-9a-f\-]{36})", p)
                if mcdn:
                    add("cdn_tenant", mcdn.group(1))
                    add("cdn_landing_path", mcdn.group(1) + "/" + mcdn.group(2))
                mpush = re.search(r"/clients/([0-9a-f\-]{36})/", p)
                if mpush:
                    add("push_sdk_client", host + "/" + mpush.group(1))
            bz = re.match(r"(vz-[0-9a-f\-]+)\.b-cdn\.net", host)
            if bz:
                add("bunny_zone", bz.group(1))
        add("har_host_all", host)
    doms, schemas = set(), set()
    for u in page_urls:
        pu = urlparse(u)
        if pu.scheme not in ("http", "https"):
            continue
        doms.add(pu.netloc.lower())
        names = [k for k, _ in parse_qsl(pu.query, keep_blank_values=True)]
        if names:
            schemas.add("&".join(sorted(set(names))))
            for n in names:
                add("url_param_name", n)
        if pu.path and pu.path != "/":
            add("landing_path_pattern", path_pattern(re.sub(r"/[A-Za-z0-9]{6,}(?=/|$)", "/{tok}", pu.path)))
        q = dict(parse_qsl(pu.query))
        for k in ("pxl", "fbpx", "pixel"):
            if q.get(k, "").isdigit():
                add("fb_pixel", q[k])
        if q.get("acc"):
            add("ad_account_tag", re.sub(r"\d+", "#", q["acc"].split("_")[0]))
    for d in doms:
        add("page_domain", d)
        add("page_reg_domain", reg_domain(d))
        add("page_tld", d.rsplit(".", 1)[-1])
    for s in schemas:
        add("url_param_schema", s)
    for _t, n in cap["window_vars"]:
        if not NOISE_WINDOW.match(n):
            add("window_var", n)
        if MARKER_WINDOW.search(n):
            add("tracker_marker_window", n)
        if re.match(r"^BINOM_", n):
            add("tracker_marker", n.upper())
    for _d, n, _v in cap["cookies"]:
        add("cookie_name", re.sub(r"[0-9a-f]{12,}", "{hex}", n))
    for t in cap["technologies"]:
        add("technology", t)
    if shot_path and os.path.exists(shot_path):
        ph = phash(shot_path)
        if ph:
            F["screenshot_phash"].add(ph)
    info["features"] = {k: sorted(v) for k, v in sorted(F.items())}
    info["text"] = ""
    info["tags"] = []
    info["fuzzy"] = {}
    info["page_urls_redacted"] = sorted({urlparse(u)._replace(query="").geturl() for u in page_urls})
    info["capture_summary"] = dict(
        n_requests=len(cap["requests"]),
        n_window_vars=len(cap["window_vars"]),
        n_cookies=len(cap["cookies"]),
        technologies=cap["technologies"],
        redirect_chain=cap["redirect_chain"],
        outgoing=cap["outgoing"][:20],
        console=cap["console"][:5],
    )
    return info


def weak_kit(tags):
    """Coarse scam type from submitter tags on urlscan (not a kit or campaign id)."""
    t = {x.lower() for x in tags}
    if t & {"investment-fraud", "investment-scam-sweep", "trading", "crypto", "cryptoscam"}:
        return "investment"
    if t & {"phishing", "phishdestroy", "phish_report", "@phish_report"}:
        return "phishing"
    if t & {"scam", "threat", "possiblethreat"}:
        return "scam"
    return None


def item_id(e):
    return "us/" + re.sub(r"[^a-z0-9.\-]", "_", e["page_domain"])[:80]


def step_convert():
    sel = json.loads(Path(os.path.join(C, "selection.json")).read_text())
    fd = os.path.join(D, "features")
    os.makedirs(fd, exist_ok=True)
    os.makedirs(os.path.join(C, "parsed"), exist_ok=True)
    labels = {}
    n_missing = 0
    for e in sel:
        fh = os.path.join(C, "result_html", e["uuid"] + ".html.gz")
        if not os.path.exists(fh):
            n_missing += 1
            continue
        with gzip.open(fh, "rt", encoding="utf-8", errors="replace") as gz:
            cap = parse_result_html(gz.read())
        if not cap["requests"]:
            n_missing += 1
            continue
        Path(os.path.join(C, "parsed", e["uuid"] + ".json")).write_text(json.dumps(cap, ensure_ascii=False))
        iid = item_id(e)
        prov = "CERT Polska list + urlscan page.domain" + ("; kit query: " + ",".join(e["kits"]) if e["kits"] else "")
        item = dict(id=iid, uuid=e["uuid"], bucket="urlscan_pl", provenance=prov, search_record=e["search_record"])
        rec = features_from_capture(item, cap, os.path.join(C, "screenshots", e["uuid"] + ".png"))
        Path(os.path.join(fd, iid.replace("/", "__") + ".json")).write_text(
            json.dumps(rec, indent=1, ensure_ascii=False)
        )
        sr = e["search_record"]
        labels[iid] = {
            "urlscan_uuid": e["uuid"],
            "scan_time": sr["task"]["time"],
            "cert_listed": (e["cert"] or {}).get("insert"),
            "cert_deleted": (e["cert"] or {}).get("delete"),
            "urlscan_verdict": cap["verdict"],
            "urlscan_brands": cap["brands"],
            "urlscan_tags": sorted(set(cap["tags"]) | set(sr["task"].get("tags") or [])),
            "kit_from_tags": weak_kit(set(cap["tags"]) | set(sr["task"].get("tags") or [])),
            "title": rec["title"],
            "reg_domain": reg_domain(e["page_domain"]),
            "apex_domain_urlscan": sr["page"].get("apexDomain"),
            "kit_query": e["kits"] or None,
            "language": sr["page"].get("language"),
            "asn": sr["page"].get("asn"),
        }
    meta = {
        "campaign_labels": None,
        "note": "NO campaign labels. Every field is metadata from CERT Polska or urlscan.io, not a ground-truth "
        "grouping. cert_listed = InsertDate on hole.cert.pl (null for scans found only by kit queries). "
        "urlscan_verdict/urlscan_brands/urlscan_tags = what the anonymous result page shows. title and "
        "reg_domain are also features of the records (circular if used as a label). kit_query = which "
        "METHODOLOGY section 6 query found the scan; title-based kit queries are circular with the title "
        "feature, filename/domain ones with asset/host features. Treat all as weak hints only.",
        "cert_list": "https://hole.cert.pl/domains/v2/domains.json",
        "window_days": WINDOW_DAYS,
        "collected": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    Path(os.path.join(D, "labels.json")).write_text(
        json.dumps({"label_source": meta, "items": labels}, indent=1, ensure_ascii=False)
    )
    print(len(labels), "records;", n_missing, "without a usable result page")


# ------------------------------------------------------------------ background commonness
BG_TYPES = (
    "har_host",
    "third_party_host",
    "script_name",
    "css_name",
    "asset_sha256",
    "asset_sha256_library",
    "favicon_sha256",
    "url_path_pattern",
    "window_var",
    "cookie_name",
    "server_header",
    "technology",
    "server_ip",
    "fb_pixel",
    "gtm_id",
    "ga4_id",
)


def step_background(min_domains=10):
    fd = os.path.join(D, "features")
    seen = collections.defaultdict(lambda: collections.defaultdict(set))
    n = 0
    for fn in os.listdir(fd):
        r = json.loads(Path(os.path.join(fd, fn)).read_text())
        n += 1
        rd = (r["features"].get("page_reg_domain") or [r["id"]])[0]
        for t in BG_TYPES:
            for v in r["features"].get(t, []):
                seen[t][v].add(rd)
    cur = jload(os.path.join(ROOT, "config", "background", "common_values.json"), {})
    cur_vals = collections.defaultdict(set)
    if isinstance(cur, dict):
        for k, v in cur.items():
            if isinstance(v, list):
                cur_vals[k] |= {str(x) for x in v}
            elif isinstance(v, dict):
                cur_vals[k] |= set(map(str, v))
    out = {
        "source": "data/eval/urlscan_pl/features",
        "n_records": n,
        "min_distinct_reg_domains": min_domains,
        "note": "Proposal only; config/background/common_values.json is unchanged. Values seen on at least "
        "min_distinct_reg_domains distinct registered domains. A value common inside one scam kit is "
        "NOT background: check the examples before adding (e.g. a kit asset on 40 kit domains).",
        "types": {},
    }
    for t, vals in seen.items():
        rows = sorted(((v, len(ds)) for v, ds in vals.items() if len(ds) >= min_domains), key=lambda x: -x[1])
        if rows:
            out["types"][t] = [
                {
                    "value": v,
                    "reg_domains": c,
                    "already_in_config": v in cur_vals.get(t, set()),
                    "examples": sorted(vals[v])[:5],
                }
                for v, c in rows
            ]
    Path(os.path.join(D, "background_proposals.json")).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    for t, rows in out["types"].items():
        print(t, len(rows), [(r["value"][:40], r["reg_domains"]) for r in rows[:6]])


if __name__ == "__main__":
    os.makedirs(C, exist_ok=True)
    step, args = sys.argv[1], sys.argv[2:]
    {
        "cert": step_cert,
        "search": lambda: step_search(int(args[0])),
        "select": lambda: step_select(int(args[0])),
        "fetch": step_fetch,
        "convert": step_convert,
        "background": step_background,
    }[step]()
