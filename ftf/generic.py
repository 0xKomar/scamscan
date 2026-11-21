"""Kit-agnostic features: work on any page, whatever tracker or kit it uses.

The tracker-specific extractor (window.aio, Binom) only helps when a page uses a
platform we already know. These features come from the raw HTML and HAR alone,
so an unseen kit still yields something to compare. Ideas, not code, from:

- Lookyloo / har2tree: generic tracking-id and captcha site-key extraction.
- Darla: DOM skeleton hash (layout survives rotated classes and text) and the
  "request shape" of a page (method + templated path of its backend calls).
- Bijmans et al. (USENIX Security 2021): uncommon asset paths as kit fingerprints.
- dnstwist: TLSH of normalised HTML as a graded page similarity.
- Infoblox: algorithmic domain-name shapes.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from urllib.parse import urlparse

try:
    import tlsh  # py-tlsh, Apache-2.0
except ImportError:  # degrade gracefully: the similarity is simply missing
    tlsh = None
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

# ---------------------------------------------------------------- tracking ids (any vendor)
TRACKING_PATTERNS = [
    ("google_tag", re.compile(r"\b((?:G|AW|GT|DC)-[A-Z0-9]{8,12}|GTM-[A-Z0-9]{5,9}|UA-\d{4,10}-\d{1,4})\b")),
    ("fb_pixel", re.compile(r"fbq\(\s*['\"]init['\"]\s*,\s*['\"]?(\d{13,17})")),
    ("fb_pixel", re.compile(r"facebook\.com/tr/?\?id=(\d{13,17})")),
    ("tiktok_pixel", re.compile(r"ttq\.load\(\s*['\"]([A-Z0-9]{15,25})['\"]")),
    ("yandex_metrika", re.compile(r"\bym\(\s*(\d{6,10})\s*,\s*['\"]init")),
    ("clarity", re.compile(r"clarity\.ms/tag/([a-z0-9]{8,12})")),
    ("hotjar", re.compile(r"\bhjid\s*:\s*(\d{5,9})")),
    ("captcha_sitekey", re.compile(r"data-sitekey=['\"]([0-9A-Za-z_\-]{20,60})['\"]")),
    ("keitaro_subid", re.compile(r"name=['\"]_subid['\"][^>]*value=['\"]([^'\"{}]{6,40})['\"]")),
]
FALSE_IDS = {"UA-Compatible"}

STATIC_EXT = re.compile(r"\.(?:css|js|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|eot|mp4|m3u8|ts|map|json)$", re.I)
PUBLIC_HOSTS = re.compile(
    r"(^|\.)(googleapis\.com|gstatic\.com|google\.com|google\.[a-z.]+|googletagmanager\.com|doubleclick\.net|"
    r"facebook\.com|facebook\.net|fbcdn\.net|jsdelivr\.net|cloudflare\.com|cdnjs\.cloudflare\.com|unpkg\.com|"
    r"jquery\.com|bootstrapcdn\.com|unsplash\.com|youtube\.com|ytimg\.com|tiktok\.com|bing\.com|twitter\.com|"
    r"ads-twitter\.com|taboola\.com|clarity\.ms|hotjar\.com|yandex\.ru|er-api\.com|"
    # ad-tech, consent, push and analytics SaaS seen linking unrelated pages in the archive test
    r"googlesyndication\.com|googleadservices\.com|piano\.io|tinypass\.com|pushpushgo\.com|mail\.ru|"
    r"cloudflareinsights\.com|cookiebot\.com|onetrust\.com|ipapi\.co|flagcdn\.com|gemius\.pl|"
    r"jsdelivr\.com|fontawesome\.com|cloudflare-dns\.com)$")
# Multi-tenant hosting: the apex is shared by everyone, a tenant subdomain belongs to one customer.
MULTI_TENANT_APEX = re.compile(r"^(netlify\.app|vercel\.app|pages\.dev|lovable\.app|b-cdn\.net|"
                               r"github\.io|web\.app|firebaseapp\.com|herokuapp\.com)$")


# Anycast/CDN ranges: an address here is shared by millions of sites.
# Cloudflare ranges from https://www.cloudflare.com/ips/ ; Fastly 151.101.0.0/16.
_SHARED_NETS = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
    "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
    "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32",
    "2a06:98c0::/29", "2c0f:f248::/32", "151.101.0.0/16")]


def is_shared_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.strip().strip("[]"))
    except ValueError:
        return False
    return any(ip.version == n.version and ip in n for n in _SHARED_NETS)


def is_shared_host(host: str) -> bool:
    """Public CDN, ad-tech, analytics or bare multi-tenant apex: not evidence of a common operator."""
    host = host.lower().strip(".").split(":")[0]
    return bool(PUBLIC_HOSTS.search(host) or MULTI_TENANT_APEX.match(host))


def _template_path(path: str) -> str:
    """Replace per-visit or per-build parts of a path with placeholders."""
    path = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "{uuid}", path, flags=re.I)
    path = re.sub(r"(?<=[/_.-])[0-9a-f]{16,}(?=$|[/_.-])", "{hex}", path, flags=re.I)
    path = re.sub(r"(?<=/)\d+(?=/|$)", "{n}", path)
    path = re.sub(r"(?<=[_.-])[0-9a-f]{6,15}(?=\.[a-z0-9]+$)", "{h}", path, flags=re.I)  # file.<hash>.js
    return path


def _reg_domain(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def tracking_ids(text: str) -> set[str]:
    out = set()
    for name, rx in TRACKING_PATTERNS:
        for m in rx.finditer(text):
            v = m.group(1)
            if v not in FALSE_IDS:
                out.add(f"{name}:{v}")
    return out


# ---------------------------------------------------------------- DOM skeleton

def dom_skeleton(html: str, max_depth: int = 14) -> str | None:
    """Hash of the set of tag paths (root to element). Ignores text, classes and ids."""
    if BeautifulSoup is None or not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    paths = set()
    for el in soup.find_all(True):
        if el.name in ("script", "style", "noscript", "svg", "path"):
            continue
        chain = [el.name] + [p.name for p in el.parents if p.name and p.name != "[document]"]
        paths.add("/".join(reversed(chain[:max_depth])))
    if len(paths) < 15:
        return None
    return hashlib.sha256("\n".join(sorted(paths)).encode()).hexdigest()[:20]


def normalised_html(html: str) -> str:
    """Strip per-visit tokens so two captures of one template hash alike."""
    s = re.sub(r"<script\b[^>]*>.*?</script>", "", html, flags=re.S | re.I)
    s = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "U", s, flags=re.I)
    s = re.sub(r"\b[0-9a-f]{16,}\b", "H", s, flags=re.I)
    s = re.sub(r"\d", "0", s)
    return re.sub(r"\s+", " ", s)


def html_tlsh(html: str) -> str | None:
    if tlsh is None or not html:
        return None
    h = tlsh.hash(normalised_html(html).encode("utf-8", errors="replace"))
    return None if h in ("", "TNULL") else h


def tlsh_similarity(a: str | None, b: str | None) -> float | None:
    """dnstwist's normalisation: 1 - min(distance, 300) / 300."""
    if tlsh is None or not a or not b:
        return None
    return 1.0 - min(tlsh.diff(a, b), 300) / 300.0


# ---------------------------------------------------------------- HAR: request shape and asset paths

# Values that say nothing about who runs the ad: platform defaults and placeholders.
_GENERIC_PARAM_VALUES = re.compile(
    r"^(fb|facebook|ig|instagram|paid|cpc|cpm|social|an|msg|others|feed|google|youtube|pl|true|false|null|none|"
    r"\{[^}]*\}|replace_if_need|image|video|\d{1,3})$", re.I)
_RANDOMISH = re.compile(r"^(?=.*\d)(?=.*[a-zA-Z])[A-Za-z0-9_-]{16,}$")
_SKIP_KEYS = re.compile(r"^(fbclid|gclid|wbraid|gbraid|dclid|clickid|click_id|utm_visit|access_token|token|key|"
                        r"lpkey|pixel_fb|fbpx|sub\d*_?id|visit|session|uid)$", re.I)


def tracking_parameters(url: str) -> tuple[set[str], set[str]]:
    """Operator fingerprints in an ad click URL.

    Returns (values, templates). `values` are short, non-random parameter values
    such as bid=CK or acc=ab12_tv3: a report by Mozo found four operators running
    one lure that differed only in such a token. `templates` are naming templates
    of ad-set and campaign names with digits masked ("1208_pl_w_..." ->
    "####_pl_w_..."), which reflect one media buyer's naming habit.
    """
    from urllib.parse import parse_qsl
    values, templates = set(), set()
    for k, v in parse_qsl(urlparse(url).query, keep_blank_values=False):
        k, v = k.strip(), v.strip()
        if not v or _SKIP_KEYS.match(k) or _GENERIC_PARAM_VALUES.match(v) or _RANDOMISH.match(v):
            continue
        # per-visit random tokens, e.g. AIO's utm_campaign=5DkJlRt5Wj: mixed case, no separators
        if re.fullmatch(r"[A-Za-z0-9]{8,}", v) and re.search(r"[a-z]", v) and re.search(r"[A-Z]", v):
            continue
        if re.fullmatch(r"\d{6,}", v):          # ad, ad-set and campaign ids are scored elsewhere
            continue
        if len(v) <= 24:
            values.add(f"{k.lower()}={v.lower()}")
        if re.search(r"(name|campaign|adset|acc)", k, re.I) and len(v) >= 8:
            templates.add(f"{k.lower()}~{re.sub(r'[0-9]', '#', v.lower())[:60]}")
    return values, templates


def har_shapes(har_path: str, page_domain: str | None) -> dict[str, set[str]]:
    with open(har_path, encoding="utf-8", errors="replace") as fh:
        har = json.load(fh)
    backend, assets, ids = set(), set(), set()
    param_values, name_templates = set(), set()
    for page in har.get("log", {}).get("pages", []):
        if str(page.get("title", "")).startswith("http"):
            v, t = tracking_parameters(page["title"])
            param_values |= v
            name_templates |= t
    for n, e in enumerate(har.get("log", {}).get("entries", [])):
        # the landing document itself: tagged as a document, or the first request in the capture
        url = e.get("request", {}).get("url", "")
        host = urlparse(url).netloc.lower().split(":")[0]
        if page_domain and _reg_domain(host) == _reg_domain(page_domain) and \
                (e.get("_resourceType") == "document" or n == 0):
            v, t = tracking_parameters(url)
            param_values |= v
            name_templates |= t
        req = e.get("request", {})
        url = req.get("url", "")
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.netloc:
            continue
        host = u.netloc.lower().split(":")[0]
        ids |= tracking_ids(url)
        if is_shared_host(host):
            continue
        first_party = page_domain and _reg_domain(host) == _reg_domain(page_domain)
        templ = _template_path(u.path or "/")
        where = "" if first_party else "3p:"
        if STATIC_EXT.search(u.path or ""):
            if templ.count("/") >= 2:          # a bare /logo.png says nothing
                assets.add(where + templ)
        elif templ not in ("/", ""):
            backend.add(f"{req.get('method', 'GET')} {where}{templ}")
    return {"request_shape": backend, "asset_path": assets, "tracking_id": ids,
            "tracking_param_value": param_values, "ad_naming_template": name_templates}


# ---------------------------------------------------------------- domain shape

_VOWELS = set("aeiouy")


def domain_shape(domain: str | None) -> str | None:
    """Coarse shape of the registered name: length band, alternation, digits, hyphens, TLD."""
    if not domain or "." not in domain:
        return None
    label, tld = domain.rsplit(".", 1)
    label = label.split(".")[-1]
    letters = [c for c in label if c.isalpha()]
    alternation = sum((a in _VOWELS) != (b in _VOWELS) for a, b in zip(letters, letters[1:])) / max(len(letters) - 1, 1)
    style = "syllabic" if alternation >= 0.8 and len(letters) >= 10 else "words"
    band = "long" if len(label) >= 15 else "medium" if len(label) >= 9 else "short"
    marks = ("digit-" if any(c.isdigit() for c in label) else "") + ("hyphen-" if "-" in label else "")
    return f"{style}-{band}-{marks}.{tld}"
