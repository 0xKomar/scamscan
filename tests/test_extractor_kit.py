"""Kit leftovers and lead sinks (ftf/extractor/kit.py) on synthetic pages; no real tokens or addresses."""

import json

from ftf.extract import Context, extract_item
from ftf.extractor import kit
from ftf.extractor.common import Record, h16
from ftf.extractor.har import parse_har
from ftf.extractor.items import Item
from ftf.extractor.page import page_features, parse_html
from ftf.generic import tracking_ids

TG_TOKEN = "123456789:AA" + "x" * 33  # shape of a bot token, not a real one

PAGE = f"""<!DOCTYPE html><!-- saved from url=(31)https://landing.example/offer/ -->
<html lang="pl"><head><title>Oferta</title>
<script src="https://cdn.jsdelivr.net/gh/kitdev77/form@3f2a9c1/form.min.js"></script>
<script src="https://cdn.jsdelivr.net/gh/jquery/jquery@3.7.1/dist/jquery.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/intl-tel-input@18.2.1/build/js/intlTelInput.min.js"></script>
<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-1234567890123456"></script>
<script>(function(m,e,t,r,i,k,a){{}})(window, document, "script", "https://mc.yandex.ru/metrika/tag.js", "ym");
ym(98765432, "init", {{clickmap:true}});</script>
<script>ttq.load( 'C1ABCDEFGHIJKLMNOPQR' ); ttq.page();</script>
<script>
const iti = window.intlTelInput(input, {{
  preferredCountries: ["sk", "cz"], initialCountry: "auto",
  utilsScript: "https://cdn.jsdelivr.net/npm/intl-tel-input@18.2.1/build/js/utils.js",
  geoIpLookup: cb => fetch("https://ipapi.co/json").then(r => r.json()).then(d => cb(d.country_code)),
}});
fetch("https://ipinfo.io/json?token=abcdef123456&lang=pl");
var client = new KClient('https://trk.example/', 'secretcampaigntoken01');
fetch('http://45.13.7.9:5000/integration/send-lead', {{method: 'POST', body: data}});
$.ajax({{url: "https://crm-leads.example/api/v2/lead", type: "POST", data: d}});
var tg = "https://api.telegram.org/bot{TG_TOKEN}/sendMessage"; var chat_id = "-1001234567890";
//# sourceMappingURL=app.5f3c9d.js.map
var p = "/Users/kitauthor/projects/form/src/index.js", q = "/home/runner/work/x/y.js";
var local = "file:///C:/Users/analyst/Downloads/page.html";
</script>
<script type="application/ld+json">{{"@type": "Organization", "url": "https://brand-site.example/"}}</script>
</head><body>
<form action="https://lead-sink.example/submit.php" method="post"><input name="phone"></form>
<form action="/local/send.php" method="post"><input name="email"></form>
<a href="https://t.me/fastprofit_support">Telegram</a> <a href="https://t.me/share/url?url=x">share</a>
<a href="https://t.me/+AbCdEfGhIjKl">join</a> <a href="https://wa.me/48500100200">WhatsApp</a>
<p>Wpłać na BTC: 1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2 lub bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq</p>
<p>USDT TRC20: TJCnKsPa7y5okkXvQAidZBzqx3QyQ6sxMW, ETH 0x52908400098527886E0F7030069857D2E4169EE7</p>
<p>Fałszywy: 1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN3</p>
</body></html>"""


def _record(html=PAGE):
    rec = Record("t", "t")
    p = parse_html(html.encode(), "t.html")
    page_features(rec, p, [])
    kit.drop_first_party_sinks(rec, ["https://landing.example/offer/"])
    return rec.features


def test_pinned_repos_kept_libraries_dropped():
    f = _record()
    assert f["cdn_repo"] == {"gh:kitdev77/form"}
    assert f["cdn_repo_pin"] == {"gh:kitdev77/form@3f2a9c1"}


def test_intl_tel_config_and_geoip():
    f = _record()
    assert {
        "preferredCountries=sk,cz",
        "initialCountry=auto",
        "geoIpLookup=ipapi.co",
        "utilsScript=cdn.jsdelivr.net/npm/intl-tel-input@18.2.1/build/js/utils.js",
    } <= f["intl_tel_config"]
    assert {"ipapi.co/json", "ipinfo.io/json?lang"} <= f["geoip_service"]
    assert f["geoip_key"] == {"sha16:" + h16("ipinfo.io|abcdef123456")}


def test_cloaker_markers_and_tokens_are_hashed():
    f = _record()
    assert "kclient" in f["cloaker_marker"]
    assert f["keitaro_tracker"] == {"trk.example"}
    assert "sha16:" + h16("kclient:secretcampaigntoken01") in f["cloaker_token"]
    assert not any("secretcampaigntoken01" in v for vals in f.values() for v in vals)


def test_build_paths_hashed_and_filtered():
    f = _record()
    assert f["build_user"] == {"sha16:" + h16("user:kitauthor")}  # runner (CI) and file:// analyst skipped
    assert f["source_map"] == {"sha16:" + h16("app.5f3c9d.js.map")}


def test_lead_sinks():
    f = _record()
    assert {
        "45.13.7.9:5000/integration/send-lead",
        "crm-leads.example/api/v2/lead",
        "lead-sink.example/submit.php",
    } <= f["lead_sink"]
    assert not any("brand-site" in v or "local/send" in v for v in f["lead_sink"])  # JSON-LD url, relative action
    assert not any("ipapi" in v or "ipinfo" in v or "jsdelivr" in v for v in f["lead_sink"])


def test_telegram_and_messengers_hash_secrets():
    f = _record()
    assert f["telegram_bot"] == {"sha16:" + h16("tgbot:123456789")}
    assert f["telegram_chat"] == {"sha16:" + h16("tgchat:-1001234567890")}
    assert "t.me/fastprofit_support" in f["messenger_contact"]
    assert "t.me/share" not in f["messenger_contact"]
    assert "t.me/+sha16:" + h16("tginvite:AbCdEfGhIjKl") in f["messenger_contact"]
    assert "wa.me/sha16:" + h16("wa:48500100200") in f["messenger_contact"]
    dump = json.dumps({k: sorted(v) for k, v in f.items()})
    assert TG_TOKEN not in dump and "AAxxxx" not in dump and "48500100200" not in dump


def test_wallets_validated():
    f = _record()
    assert f["crypto_wallet"] == {
        "btc:1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2",
        "btc:bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq",
        "trx:TJCnKsPa7y5okkXvQAidZBzqx3QyQ6sxMW",
        "eth:0x52908400098527886e0f7030069857d2e4169ee7",
    }


def test_new_tracking_ids():
    ids = tracking_ids(PAGE)
    assert {"adsense:ca-pub-1234567890123456", "yandex_metrika:98765432", "tiktok_pixel:C1ABCDEFGHIJKLMNOPQR"} <= ids
    assert "yandex_metrika:44556677" in tracking_ids('<img src="https://mc.yandex.ru/watch/44556677" />')
    assert "tiktok_pixel:CABCDEFGHIJ123456789" in tracking_ids(
        "https://analytics.tiktok.com/i18n/pixel/events.js?sdkid=CABCDEFGHIJ123456789&lib=ttq"
    )
    assert "google_tag:GTM-AB12CD3" in tracking_ids("googletagmanager.com/gtm.js?id=GTM-AB12CD3")
    assert "tracking_id" in _record()


def test_har_post_targets_and_requests(tmp_path):
    har = {
        "log": {
            "creator": {"name": "test"},
            "pages": [{"title": "https://landing.example/"}],
            "entries": [
                {
                    "request": {"method": "GET", "url": "https://landing.example/"},
                    "_resourceType": "document",
                    "response": {"status": 200, "content": {"mimeType": "text/html", "text": "<html></html>"}},
                },
                {"request": {"method": "POST", "url": "https://landing.example/api/lead"}, "response": {"status": 200}},
                {
                    "request": {"method": "POST", "url": "https://leads-crm.example/api/v1/lead/12345"},
                    "response": {"status": 200},
                },
                {
                    "request": {"method": "POST", "url": "https://www.google-analytics.com/g/collect?v=2"},
                    "response": {"status": 204},
                },
                {
                    "request": {"method": "POST", "url": "https://o12345.ingest.sentry.io/api/1/envelope/"},
                    "response": {"status": 200},
                },
                {"request": {"method": "POST", "url": "http://104.16.1.1:8080/send"}, "response": {"status": 200}},
                {
                    "request": {"method": "GET", "url": "https://ip-api.com/json/?fields=countryCode,query"},
                    "response": {"status": 200},
                },
                {
                    "request": {"method": "GET", "url": "https://cdn.jsdelivr.net/gh/kitdev77/form@3f2a9c1/form.js"},
                    "response": {"status": 200},
                },
            ],
        }
    }
    path = tmp_path / "page.har"
    path.write_text(json.dumps(har))
    h = parse_har(str(path), "page.har", "x")
    rec = Record("h", "h")
    urls = ["https://landing.example/"]
    kit.har_kit_features(rec, h.requests, urls)
    f = rec.features
    assert f["lead_sink"] == {"leads-crm.example/api/v1/lead/{n}"} or f["lead_sink"] == {
        "leads-crm.example/api/v1/lead/12345"
    }
    assert f["geoip_service"] == {"ip-api.com/json/?fields"}
    assert f["cdn_repo_pin"] == {"gh:kitdev77/form@3f2a9c1"}


def test_extract_item_end_to_end(tmp_path):
    d = tmp_path / "case"
    d.mkdir()
    (d / "page.html").write_text(PAGE, encoding="utf-8")
    item = Item("case", "case", html=[str(d / "page.html")])
    ctx = Context(str(tmp_path), str(tmp_path / "out"), run_video=False)
    out = extract_item(item, [], [], ctx)
    assert "lead-sink.example/submit.php" in out["features"]["lead_sink"]
    assert not out["errors"]


def test_kit_script_disguised_as_library_is_read():
    from ftf.extractor.assets import Asset, disguised_js

    kit_js = (
        b"function f(){var d=document.createElement('div');d.classList.add('binom-analog-overlay');"
        b"fetch('https://cookie-check.example/kei',{method:'GET'});}" + b" " * 64
    )
    real_lib = b"/*! lazysizes - v5.3.2 */ function lazySizes(){}" + b" " * 64
    files = [
        Asset("lazysizes.min.js", kit_js, None, "files", None),
        Asset("lazysizes.min.js", real_lib, None, "files", None),
        Asset("jquery.min.js", kit_js, "code.jquery.com", "har", None),
    ]
    texts = disguised_js(files)
    assert len(texts) == 1
    rec = Record("d", "d")
    kit.js_kit_features(rec, [], ["https://landing.example/"], texts)
    assert rec.features["cloaker_marker"] == {"binom"}
    assert rec.features["lead_sink"] == {"cookie-check.example/kei"}
