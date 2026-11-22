"""Kit leftovers and lead-pipeline sinks, read statically from page source, own JS and HAR requests.

Nothing is fetched or executed; every value comes from text already on disk.
Background and sources: Confiant "Opsec Fail Leaks" (2026, Keitaro KClient token,
intl-tel-input residue config, ipapi.co geo lookup, CRM ``IP:5000/integration/send-lead``,
Telegram bot exfiltration, jsDelivr ``gh/<user>/form@<commit>``), Infoblox/Confiant Keitaro
series (HideClick, Adspect inside Keitaro flows), Infoblox investment-scam TTPs (ipinfo /
ipgeolocation / ipapi validation calls), Onescope (source maps and ``/Users/<name>/`` build
paths), DFRLab/Secjuice (AdSense ``ca-pub-``, Yandex Metrica counters; see ftf/generic.py).

Feature types (values in clear unless marked "hashed"; hashes are ``sha16:`` = SHA-256, first 16 hex):

Kit leftovers (tooling level)
- ``cdn_repo``        GitHub repo served through a public CDN: ``gh:<user>/<repo>`` (jsDelivr gh/,
                      raw.githubusercontent.com, githack). The CDN host stays public; only the repo is kept.
- ``cdn_repo_pin``    the same with the pinned ref: ``gh:<user>/<repo>@<sha|tag>``.
- ``intl_tel_config`` intl-tel-input options: ``preferredCountries=pl,ua``, ``initialCountry=pl``,
                      ``onlyCountries=...``, ``utilsScript=<host/path>``, ``geoIpLookup=<geo host>``.
- ``geoip_service``   geo-IP lookup the page calls: ``<host><path template>?<sorted param names>``. Weak.
- ``geoip_key``       (hashed) API key / token passed to that geo-IP service: one account.
- ``cloaker_marker``  hideclick, adspect, kclient, keitaro, binom, palladium, magicchecker,
                      trafficarmor, cloakit, imklo (names found in code or URLs, not in visible text).
- ``cloaker_token``   (hashed) token next to a cloaker marker: KClient token, Keitaro click_api
                      token, Adspect/HideClick stream id or key.
- ``keitaro_tracker`` host[:port] of a Keitaro tracker named by KClient or ``/click_api/v3``.
- ``source_map``      (hashed) sourceMappingURL of own (non-library) code.
- ``build_user``      (hashed) user name in a build path (``/Users/<n>/``, ``/home/<n>/``, ``C:\\Users\\<n>\\``)
                      inside own code or an inline source map; CI and placeholder names are skipped.

Lead sinks (operator level)
- ``lead_sink``       off-site endpoint that receives form data: ``<host[:port]><path template>`` from
                      ``<form action>``, inline JS (fetch / XHR / $.post / axios / ``url:``), HAR POSTs,
                      and any bare public ``IP[:port]/path`` in code.
- ``telegram_bot``    (hashed) Telegram bot id (the part before ``:`` in a bot token). The raw token is never kept.
- ``telegram_chat``   (hashed) chat_id next to a Telegram bot token or api.telegram.org.
- ``messenger_contact`` ``t.me/<handle>`` in clear; private invites ``t.me/+sha16:..`` and WhatsApp numbers
                      ``wa.me/sha16:..`` hashed.
- ``crypto_wallet``   ``btc:``/``eth:``/``trx:`` address in visible text or attributes (BTC and TRON checked
                      with base58check / bech32 checksums).

Public and shared hosts (ftf.generic.is_shared_host, common.is_public_host) never become lead sinks,
tracker hosts or IP sinks.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import re
from urllib.parse import parse_qsl, unquote, urlparse

from ftf.extractor.common import Record, h16, is_public_host, path_pattern, reg_domain
from ftf.generic import is_shared_host, is_shared_ip, tracking_ids

MAX_SCAN = 4 << 20  # characters of one text scanned; larger bundles are cut


def _sha(value: str) -> str:
    return "sha16:" + h16(value)


def _public(host: str) -> bool:
    host = host.lower().split(":")[0].strip("[]")
    return is_public_host(host) or is_shared_host(host) or is_shared_ip(host)


# ---------------------------------------------------------------- pinned GitHub repos on public CDNs

_GH_RE = re.compile(
    r"(?:(?:[a-z0-9-]+\.)?jsdelivr\.net/gh/([\w.-]{1,39})/([\w.-]{1,100})(?:@([\w.\-]{1,64}))?"
    r"|raw\.githubusercontent\.com/([\w.-]{1,39})/([\w.-]{1,100})/([\w.\-]{1,64})/"
    r"|(?:raw|rawcdn)\.githack\.com/([\w.-]{1,39})/([\w.-]{1,100})/([\w.\-]{1,64})/)",
    re.I,
)
# Organisations that publish public libraries through these CDNs; their repos say nothing about a kit.
_LIB_ORGS = {
    "jquery",
    "twbs",
    "npm",
    "google",
    "googlechrome",
    "facebook",
    "microsoft",
    "mozilla",
    "cdnjs",
    "jsdelivr",
    "fortawesome",
    "github",
    "jackocnr",
    "select2",
    "kenwheeler",
    "sweetalert2",
    "alpinejs",
    "vuejs",
    "angular",
    "necolas",
    "fancyapps",
    "nolimits4web",
    "ganlanyuan",
    "mathiasbynens",
    "jshttp",
    "lodash",
    "moment",
    "chartjs",
    "highlightjs",
    "katex",
    "mermaid-js",
    "tailwindlabs",
}


def cdn_repos(rec: Record, text: str) -> None:
    for m in _GH_RE.finditer(text):
        g = [x for x in m.groups() if x is not None]
        user, repo = g[0].lower(), g[1].lower()
        ref = g[2] if len(g) > 2 else None
        if user in _LIB_ORGS:
            continue
        rec.add("cdn_repo", f"gh:{user}/{repo}")
        if ref:
            rec.add("cdn_repo_pin", f"gh:{user}/{repo}@{ref.lower()}")


# ---------------------------------------------------------------- intl-tel-input residue configuration

_ITI_PRESENT = re.compile(r"intlTelInput|intl-tel-input|\biti\b", re.I)
_ITI_LIST = re.compile(r"\b(preferredCountries|onlyCountries|excludeCountries|countryOrder)\s*:\s*\[([^\]]{0,600})\]")
_ITI_INITIAL = re.compile(r"\binitialCountry\s*:\s*['\"`]([A-Za-z]{2}|auto)['\"`]")
_ITI_UTILS = re.compile(r"\b(?:utilsScript|loadUtilsOnInit)\s*:\s*['\"`]([^'\"`\s]{4,300})['\"`]")
_ITI_GEO = re.compile(r"\bgeoIpLookup\s*:")


def intl_tel_config(rec: Record, code: str) -> None:
    if not _ITI_PRESENT.search(code):
        return
    for m in _ITI_LIST.finditer(code):
        cc = [c.lower() for c in re.findall(r"['\"`]([A-Za-z]{2})['\"`]", m.group(2))]
        if cc:
            rec.add("intl_tel_config", f"{m.group(1)}={','.join(cc)}")
    for m in _ITI_INITIAL.finditer(code):
        rec.add("intl_tel_config", f"initialCountry={m.group(1).lower()}")
    for m in _ITI_UTILS.finditer(code):
        u = m.group(1)
        pu = urlparse(u if not u.startswith("//") else "https:" + u)
        rec.add("intl_tel_config", f"utilsScript={(pu.netloc.lower() + pu.path)[:160]}")
    for m in _ITI_GEO.finditer(code):
        window = code[m.end() : m.end() + 800]
        for u in _URL_RE.findall(window):
            host = _host_of(u)
            if host and _GEOIP_HOSTS.search(host):
                rec.add("intl_tel_config", f"geoIpLookup={host}")


# ---------------------------------------------------------------- geo-IP lookup services

_GEOIP_HOSTS = re.compile(
    r"(^|\.)(ipapi\.co|ip-api\.com|ipinfo\.io|ipgeolocation\.io|ipwho\.is|ipwhois\.app|ipwhois\.io|"
    r"freegeoip\.app|freeipapi\.com|geolocation-db\.com|extreme-ip-lookup\.com|country\.is|geojs\.io|ipdata\.co|"
    r"ipregistry\.co|ip2location\.io|db-ip\.com|geoplugin\.net|ipify\.org|bigdatacloud\.net|ipapi\.com|"
    r"ipstack\.com|ip\.sb|ipapi\.is|ipbase\.com|ipgeolocation\.abstractapi\.com|iplocate\.io|ip-api\.io|"
    r"seeip\.org|ipwho\.org|geoip\.maxmind\.com|ipqualityscore\.com|myip\.com|wtfismyip\.com)$",
    re.I,
)
_KEY_PARAMS = re.compile(r"^(token|key|apikey|api_key|apiKey|access_key|api-key|auth)$", re.I)
_URL_RE = re.compile(r"(?:https?:)?//[^\s\"'<>()`\\,;]+")


def _host_of(url: str) -> str:
    pu = urlparse(url if not url.startswith("//") else "https:" + url)
    return pu.netloc.lower()


def geoip_url(rec: Record, url: str) -> bool:
    pu = urlparse(url if not url.startswith("//") else "https:" + url)
    host = pu.netloc.lower().split(":")[0]
    if not host or not _GEOIP_HOSTS.search(host):
        return False
    path = re.sub(r"\$\{[^}]*\}|\{[^}]*\}|\b\d{1,3}(?:\.\d{1,3}){3}\b", "{v}", unquote(pu.path or "/"))
    path = path_pattern(path)
    q = parse_qsl(pu.query, keep_blank_values=True)
    names = sorted({k for k, _ in q if not _KEY_PARAMS.match(k)})
    rec.add("geoip_service", f"{host}{path}" + (f"?{'&'.join(names)}" if names else ""))
    for k, v in q:
        if _KEY_PARAMS.match(k) and len(v) >= 6 and not v.startswith(("{", "$")):
            rec.add("geoip_key", _sha(f"{host}|{v}"))
    return True


# ---------------------------------------------------------------- cloakers and trackers

_CLOAKERS = [
    ("hideclick", r"hide[-_]?click"),
    ("adspect", r"adspect"),
    ("kclient", r"\bkclient\b|kclient\.(?:php|js)"),
    ("keitaro", r"keitaro"),
    ("binom", r"\bbinom(?:\b|_)"),
    ("palladium", r"palladium[-_.]?(?:cloak|track|js|php)"),
    ("magicchecker", r"magicchecker"),
    ("trafficarmor", r"traffic[-_]?armor"),
    ("cloakit", r"cloakit"),
    ("imklo", r"\bimklo\b"),
]
_CLOAKER_RE = [(n, re.compile(p, re.I)) for n, p in _CLOAKERS]
_CLOAKER_TOKEN = re.compile(
    r"\b(sid|stream|stream_?id|campaign_?id|campaign_?token|token|api_?key|hc_?key|key)"
    r"['\"]?\s*[:=]\s*['\"`]([A-Za-z0-9_\-]{8,64})['\"`]",
    re.I,
)
_KCLIENT = re.compile(r"new\s+KClient\(\s*['\"`]([^'\"`]{4,200})['\"`]\s*,\s*['\"`]([A-Za-z0-9_\-]{6,64})['\"`]", re.I)
_CLICK_API = re.compile(
    r"((?:https?:)?//[^\s\"'<>`/]+)/click_api/v\d+\?[^\s\"'<>`]*?\btoken=([A-Za-z0-9_\-]{6,64})", re.I
)


def _tracker_host(rec: Record, url: str) -> None:
    host = _host_of(url)
    if host and not _public(host):
        rec.add("keitaro_tracker", host)


def cloakers(rec: Record, code: str) -> None:
    for name, rx in _CLOAKER_RE:
        for m in rx.finditer(code):
            rec.add("cloaker_marker", name)
            window = code[max(0, m.start() - 300) : m.end() + 300]
            for t in _CLOAKER_TOKEN.finditer(window):
                if not re.fullmatch(r"[a-z_]+", t.group(2)):  # an identifier name, not a token
                    rec.add("cloaker_token", _sha(f"{name}:{t.group(2)}"))
    for m in _KCLIENT.finditer(code):
        rec.add("cloaker_marker", "kclient")
        _tracker_host(rec, m.group(1))
        rec.add("cloaker_token", _sha(f"kclient:{m.group(2)}"))
    for m in _CLICK_API.finditer(code):
        rec.add("cloaker_marker", "keitaro")
        _tracker_host(rec, m.group(1))
        rec.add("cloaker_token", _sha(f"kclient:{m.group(2)}"))


# ---------------------------------------------------------------- source maps and build paths

_SOURCE_MAP = re.compile(r"[#@]\s*sourceMappingURL\s*=\s*([^\s'\"*\\]+)")
_BUILD_USER = re.compile(
    r"(?<![\w/])(?:/Users/|/home/|[A-Za-z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/))"
    r"([A-Za-z0-9._-]{2,32})(?=\\|/)"
)
_GENERIC_USERS = {
    "runner",
    "runneradmin",
    "user",
    "users",
    "admin",
    "administrator",
    "ubuntu",
    "root",
    "travis",
    "circleci",
    "vsts",
    "builder",
    "build",
    "node",
    "jenkins",
    "docker",
    "ec2-user",
    "appveyor",
    "buildbot",
    "vagrant",
    "test",
    "username",
    "name",
    "you",
    "me",
    "default",
    "public",
    "shared",
    "guest",
    "app",
    "www",
    "web",
    "dev",
    "developer",
    "project",
    "projects",
    "work",
    "workspace",
    "src",
    "home",
    "john",
    "johndoe",
    "foo",
    "example",
    "yourname",
    "your-name",
    "xxx",
    "<user>",
}
_MAP_LIB = re.compile(
    r"(jquery|swiper|shaka|hls|bootstrap|bundle\.umd|popper|lodash|moment|video|vue|react|"
    r"angular|gsap|axios|slick|aos|lottie|three|chart|intl-tel|utils)",
    re.I,
)


def build_artefacts(rec: Record, code: str) -> None:
    for m in _SOURCE_MAP.finditer(code):
        url = m.group(1)
        if url.startswith("data:"):
            b64 = re.match(r"data:[^,]*;base64,([A-Za-z0-9+/=]{20,})", code[m.start(1) : m.start(1) + (2 << 20)])
            if b64:
                try:
                    build_users(rec, base64.b64decode(b64.group(1)[: 2 << 20] + "==").decode("utf-8", "replace"))
                except ValueError:
                    pass
            continue
        name = url.split("?")[0].rsplit("/", 1)[-1]
        if not name or _MAP_LIB.search(name):
            continue
        pu = urlparse(url)
        rec.add("source_map", _sha((pu.netloc.lower() + pu.path) if pu.netloc else name))
    build_users(rec, code)


def build_users(rec: Record, code: str) -> None:
    for m in _BUILD_USER.finditer(code):
        before = code[max(0, m.start() - 12) : m.start()].lower()
        if "file:" in before:  # a local file URL of whoever saved the page, not a build path
            continue
        user = m.group(1).lower()
        if user not in _GENERIC_USERS:
            rec.add("build_user", _sha("user:" + user))


# ---------------------------------------------------------------- lead sinks

_SINK_CALL = re.compile(
    r"(?:\bfetch\s*\(|\baxios(?:\.post)?\s*\(|\$\.(?:post|ajax)\s*\(|jQuery\.(?:post|ajax)\s*\(|"
    r"\.open\s*\(\s*['\"`]POST['\"`]\s*,|\bsendBeacon\s*\()"
    r"\s*['\"`]((?:https?:)?//[^'\"`\s]{4,300})['\"`]",
    re.I,
)
# `url: "..."` counts only inside a request call (an ajax/axios/fetch options object), not in JSON-LD or configs.
_SINK_KEY = re.compile(
    r"\b(?:url|endpoint|api_?url|webhook|action)['\"]?\s*[:=]\s*['\"`]((?:https?:)?//[^'\"`\s]{4,300})['\"`]", re.I
)
_REQUEST_CONTEXT = re.compile(
    r"ajax|axios|XMLHttpRequest|fetch\s*\(|method\s*:\s*['\"`]POST|type\s*:\s*['\"`]POST", re.I
)
_FORM_ACTION = re.compile(r"<form\b[^>]*?\baction\s*=\s*['\"]([^'\"]{4,300})['\"]", re.I)
_IP_URL = re.compile(r"(?:https?:)?//(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{2,5}))?(/[^\s\"'<>`\\]*)?")
_STATIC = re.compile(r"\.(?:css|js|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|mp4|m3u8|ts|map|json)$", re.I)
# Telemetry and SaaS collectors that receive POSTs from many unrelated sites.
_SINK_NOISE = re.compile(
    r"(^|\.)(sentry\.io|sentry-cdn\.com|bugsnag\.com|nr-data\.net|newrelic\.com|datadoghq\.(?:com|eu)|"
    r"amplitude\.com|segment\.(?:io|com)|mixpanel\.com|intercom\.io|onesignal\.com|pushwoosh\.com|"
    r"analytics\.tiktok\.com|tiktokw\.us|clarity\.ms|bing\.com|linkedin\.com|licdn\.com|yandex\.(?:ru|com)|"
    r"hotjar\.(?:com|io)|googleapis\.com|firebaseio\.com|doubleclick\.net|criteo\.(?:com|net)|"
    r"cookiebot\.com|cookielaw\.org|onetrust\.com|usercentrics\.eu|trustarc\.com|quantserve\.com|"
    r"scorecardresearch\.com|gemius\.pl|smartlook\.(?:com|cloud)|mouseflow\.com|fullstory\.com|"
    r"recaptcha\.net|hcaptcha\.com|challenges\.cloudflare\.com|cdn-cgi|pinterest\.com|snapchat\.com|"
    r"twitter\.com|x\.com|reddit\.com|tiktok\.com|vk\.com|mail\.ru|wpcomstaging\.com|wordpress\.com|"
    r"gravatar\.com|pushpushgo\.com|getresponse\.com|ipify\.org)$",
    re.I,
)


def _routable(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_global and not is_shared_ip(ip)


def _sink_value(url: str, first_party: set[str]) -> str | None:
    pu = urlparse(url if not url.startswith("//") else "https:" + url)
    if pu.scheme not in ("http", "https") or not pu.netloc or "{" in pu.netloc or "$" in pu.netloc:
        return None
    netloc = pu.netloc.lower().split("@")[-1]
    host = netloc.split(":")[0]
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
        if not _routable(host):
            return None
    elif "." not in host or _public(host) or _SINK_NOISE.search(host) or _GEOIP_HOSTS.search(host):
        return None
    if reg_domain(host) in first_party:
        return None
    if _STATIC.search(pu.path or ""):
        return None
    if netloc.endswith((":443", ":80")):
        netloc = netloc.rsplit(":", 1)[0]
    path = re.sub(r"\$\{[^}]*\}", "{v}", pu.path or "/")
    return (netloc + path_pattern(path))[:160]


def lead_sinks_in_code(rec: Record, code: str, first_party: set[str]) -> None:
    for m in _SINK_CALL.finditer(code):
        v = _sink_value(m.group(1), first_party)
        if v:
            rec.add("lead_sink", v)
    for m in _SINK_KEY.finditer(code):
        if _REQUEST_CONTEXT.search(code[max(0, m.start() - 300) : m.end() + 300]):
            v = _sink_value(m.group(1), first_party)
            if v:
                rec.add("lead_sink", v)
    for m in _IP_URL.finditer(code):
        ip, port, path = m.group(1), m.group(2), m.group(3) or "/"
        if code[max(0, m.start() - 8) : m.start()].lower().endswith("file:"):
            continue
        if _routable(ip) and not _STATIC.search(path):
            rec.add(
                "lead_sink",
                (ip + (f":{port}" if port and port not in ("80", "443") else "") + path_pattern(path))[:160],
            )


def form_sinks(rec: Record, html: str, first_party: set[str]) -> None:
    for m in _FORM_ACTION.finditer(html):
        v = _sink_value(m.group(1), first_party)
        if v:
            rec.add("lead_sink", v)


# ---------------------------------------------------------------- messengers, Telegram bots, wallets

_TG_TOKEN = re.compile(r"(?<![\d])(\d{8,10}):(AA[A-Za-z0-9_-]{33})(?![A-Za-z0-9_-])")
_TG_CHAT = re.compile(r"chat_?id['\"]?\s*[:=]\s*['\"`]?(-?\d{5,16})\b", re.I)
_TME = re.compile(
    r"(?<![\w.])(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(\+[A-Za-z0-9_-]{8,40}|joinchat/[A-Za-z0-9_-]{8,40}|[A-Za-z][A-Za-z0-9_]{3,31})(?![A-Za-z0-9_])",
    re.I,
)
_TME_SKIP = {
    "share",
    "s",
    "iv",
    "addstickers",
    "addemoji",
    "proxy",
    "socks",
    "setlanguage",
    "login",
    "c",
    "joinchat",
    "telegram",
    "durov",
    "bot",
    "addtheme",
    "confirmphone",
    "username",
    "yourusername",
    "your_username",
    "channel",
    "contact",
    "invoice",
    "boost",
    "giftcode",
}
_WA = re.compile(
    r"(?:wa\.me/|whatsapp\.com/send/?\?(?:[^\s\"'<>]*?&(?:amp;)?)?phone=|whatsapp://send\?phone=)\+?(\d{7,15})", re.I
)


def messengers(rec: Record, text: str) -> None:
    for m in _TME.finditer(text):
        h = m.group(1)
        if h.startswith(("+", "joinchat/")):
            rec.add("messenger_contact", "t.me/+" + _sha("tginvite:" + h.split("/")[-1].lstrip("+")))
        elif h.lower() not in _TME_SKIP:
            rec.add("messenger_contact", "t.me/" + h.lower())
    for m in _WA.finditer(text):
        rec.add("messenger_contact", "wa.me/" + _sha("wa:" + m.group(1)))


def telegram(rec: Record, code: str) -> None:
    tokens = list(_TG_TOKEN.finditer(code))
    for m in tokens:
        rec.add("telegram_bot", _sha("tgbot:" + m.group(1)))
    if tokens or "api.telegram.org" in code:
        for m in _TG_CHAT.finditer(code):
            rec.add("telegram_chat", _sha("tgchat:" + m.group(1)))


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BTC_B58 = re.compile(r"(?<![A-Za-z0-9])([13][1-9A-HJ-NP-Za-km-z]{25,34})(?![A-Za-z0-9])")
_BTC_BECH = re.compile(r"(?<![A-Za-z0-9])(bc1[ac-hj-np-z02-9]{11,71})(?![A-Za-z0-9])")
_TRX = re.compile(r"(?<![A-Za-z0-9])(T[1-9A-HJ-NP-Za-km-z]{33})(?![A-Za-z0-9])")
_ETH = re.compile(r"(?<![0-9A-Za-z])(0x[0-9a-fA-F]{40})(?![0-9A-Za-z])")


def _b58check(s: str) -> bytes | None:
    n = 0
    for c in s:
        n = n * 58 + _B58.index(c)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    raw = b"\0" * (len(s) - len(s.lstrip("1"))) + raw
    if len(raw) != 25:
        return None
    body, check = raw[:-4], raw[-4:]
    return body if hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4] == check else None


def _bech32_ok(addr: str) -> bool:
    charset = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    hrp, data = addr[:2], addr[3:]
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp] + [charset.index(c) for c in data]:
        b = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (b >> i) & 1 else 0
    return chk in (1, 0x2BC830A3)  # bech32 (segwit v0) or bech32m (taproot)


def wallets(rec: Record, text: str) -> None:
    for m in _BTC_B58.finditer(text):
        body = _b58check(m.group(1))
        if body and body[0] in (0x00, 0x05):
            rec.add("crypto_wallet", "btc:" + m.group(1))
    for m in _BTC_BECH.finditer(text):
        if _bech32_ok(m.group(1)):
            rec.add("crypto_wallet", "btc:" + m.group(1))
    for m in _TRX.finditer(text):
        body = _b58check(m.group(1))
        if body and body[0] == 0x41:
            rec.add("crypto_wallet", "trx:" + m.group(1))
    for m in _ETH.finditer(text):
        a = m.group(1)
        if len(set(a[2:].lower())) > 4:  # not 0x000..0 / 0xfff..f placeholders
            rec.add("crypto_wallet", "eth:" + a.lower())


# ---------------------------------------------------------------- entry points

_ATTR_VALUES = re.compile(r"\b(?:href|value|data-[\w-]+|title|content)\s*=\s*['\"]([^'\"]{20,200})['\"]", re.I)


def first_party_of(page_urls) -> set[str]:
    return {reg_domain(urlparse(u).netloc) for u in page_urls if u and urlparse(u).netloc}


def code_features(rec: Record, code: str, first_party: set[str], library_named: bool = False) -> None:
    """Everything that is read from code: page source, inline scripts and own JS files. A file named like a
    library (``library_named``) skips the intl-tel-input options, whose defaults live in the library itself."""
    code = code[:MAX_SCAN]
    cdn_repos(rec, code)
    if not library_named:
        intl_tel_config(rec, code)
    for u in _URL_RE.findall(code):
        if "." in u and _GEOIP_HOSTS.search(_host_of(u).split(":")[0] or "-"):
            geoip_url(rec, u)
    cloakers(rec, code)
    build_artefacts(rec, code)
    lead_sinks_in_code(rec, code, first_party)
    telegram(rec, code)
    messengers(rec, code)


def page_kit_features(rec: Record, html: str, visible_text: str, page_urls: list[str], saved_from: str | None) -> None:
    """Kit and lead-sink features of one HTML page (source, inline scripts, forms, visible text)."""
    fp = first_party_of(list(page_urls) + ([saved_from] if saved_from else []))
    code_features(rec, html, fp)
    form_sinks(rec, html, fp)
    for t in tracking_ids(html):
        rec.add("tracking_id", t)
    wallets(rec, visible_text)
    wallets(rec, " ".join(_ATTR_VALUES.findall(html[:MAX_SCAN])))


def js_kit_features(rec: Record, js_texts: list[str], page_urls: list[str], library_named: list[str] = ()) -> None:
    """Own JS files of the page (saved *_files, HAR bodies, MHTML parts) and files that are named like a
    library but carry no library banner (assets.disguised_js); real public libraries are not read."""
    fp = first_party_of(page_urls)
    for js in js_texts:
        code_features(rec, js, fp)
    for js in library_named:
        code_features(rec, js, fp, library_named=True)


def url_kit_features(rec: Record, url: str) -> None:
    """One requested URL (HAR entry, MHTML part location): pinned repos, geo-IP lookups, tracking ids."""
    cdn_repos(rec, url)
    geoip_url(rec, url)
    for t in tracking_ids(url):
        rec.add("tracking_id", t)


def har_kit_features(rec: Record, requests: list[tuple[str, str]], page_urls: list[str]) -> None:
    """HAR requests: URL features of every request, and off-site POST targets as lead sinks."""
    fp = first_party_of(page_urls)
    for method, url in requests:
        if not url.startswith("http"):
            continue
        url_kit_features(rec, url)
        if method.upper() in ("POST", "PUT"):
            v = _sink_value(url, fp)
            if v:
                rec.add("lead_sink", v)


def drop_first_party_sinks(rec: Record, page_urls: list[str]) -> None:
    """Remove lead sinks on the page's own registered domain once all page URLs are known."""
    fp = first_party_of(page_urls)
    if "lead_sink" in rec.features:
        rec.features["lead_sink"] = {
            v for v in rec.features["lead_sink"] if reg_domain(v.split("/")[0].split(":")[0]) not in fp
        }
