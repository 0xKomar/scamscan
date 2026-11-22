"""Adapter: public urlscan.io result page (HTML, anonymous view) + search record + screenshot -> prototype feature record.

What an anonymous urlscan capture gives: task URL, final URL + redirect chain, title, per-request URL/status/mime/IP/ASN/
response headers/SHA-256 of response body, window-variable names, cookies, console messages, detected technologies,
outgoing links, screenshot.  What it does NOT give (DOM and bodies need an account): visible text, css classes,
forms/hidden fields, inline scripts, window.aio JSON, headline, meta description, fuzzy hashes of html/css/js.

Feature names and normalisation follow extract.py (functions imported from the copied prototype) so values are comparable:
asset_sha256 = sha256(body)[:20] on both sides (urlscan 'Resource Hash' is sha256 of the response body).

usage: python -I adapt_urlscan.py <ext_root> <manifest.json> <out_features_dir>
"""
import sys, os, re, json, html as htmlmod, collections
from urllib.parse import urlparse, parse_qsl, unquote
sys.argv_saved = list(sys.argv)
HERE = os.path.dirname(os.path.abspath(__file__))

# --- reuse prototype helpers without running its main (extract.py reads argv at import: give it dummies)
_argv = sys.argv; sys.argv = ['extract.py', '/nonexistent', '/nonexistent']
sys.path.insert(0, HERE)
import extract as X   # copied prototype extractor (code/extract.py), unchanged
sys.argv = _argv
import imagehash
from PIL import Image

def T(s): return htmlmod.unescape(re.sub(r'<[^>]+>', ' ', s or '')).strip()
def norm_ws(s): return re.sub(r'\s+', ' ', s or '').strip()

def parse_result_html(h):
    out = dict(requests=[], window_vars=[], cookies=[], console=[], technologies=[], outgoing=[], title=None, redirect_chain=[])
    m = re.search(r'<h4 class="top20">Page Title</h4>\s*<i>(.*?)</i>', h, re.S)
    if m: out['title'] = norm_ws(T(m.group(1)))
    # requests
    starts = [m.start() for m in re.finditer(r'<tr class="request', h)]
    starts.append(h.find('Failed requests') if h.find('Failed requests') > 0 else len(h))
    for a, b in zip(starts, starts[1:]):
        s = h[a:b]
        r = {}
        mm = re.search(r'<td class="d-none d-sm-table-cell">\s*(\d{3})?', s); r['status'] = mm.group(1) if mm and mm.group(1) else None
        r['primary'] = 'Primary Request' in s[:3000]
        mm = re.search(r'<dt><b>Full URL</b></dt><dd>(.*?)</dd>', s, re.S); r['url'] = htmlmod.unescape(mm.group(1).strip()) if mm else None
        mm = re.search(r'<td><span class="">([^<]*)</span>\s*<br/><small[^>]*>([^<]*)</small>', s); r['rtype'], r['mime'] = (mm.group(1).strip(), mm.group(2).strip()) if mm else (None, None)
        mm = re.search(r'<td class="text-nowrap">\s*<small>\s*([\d.]+)\s*(B|kB|KB|MB)<br/>', s)
        r['size'] = float(mm.group(1)) * {'B': 1, 'kB': 1000, 'KB': 1000, 'MB': 1e6}[mm.group(2)] if mm else None
        mm = re.search(r'href="/ip/([^"]+)"', s); r['ip'] = mm.group(1) if mm else None
        mm = re.search(r'href="/asn/as(\d+)"', s); r['asn'] = mm.group(1) if mm else None
        mm = re.search(r'Resource Hash</b></dt><dd><tt><a[^>]*>([0-9a-f]{64})', s); r['sha256'] = mm.group(1) if mm else None
        rh = {}
        i = s.find('<h4>Response headers</h4>')
        if i > 0:
            for k, v in re.findall(r'<dt><b>([^<]+)</b></dt><dd>(.*?)</dd>', s[i:i + 20000], re.S): rh[k.strip().lower()] = htmlmod.unescape(v.strip())
        r['resp_headers'] = rh
        if r['primary']:
            ch = re.search(r'Redirect Chain</b>\s*<ul class="condensed">(.*?)</ul>', s, re.S)
            if ch: out['redirect_chain'] = [norm_ws(T(x)) for x in re.findall(r'<li>(.*?)</li>', ch.group(1), re.S)]
        if r['url']: out['requests'].append(r)
    i = h.find('JavaScript Window variables')
    if i > 0:
        seg = h[i:h.find('Cookies', i + 100)]
        out['window_vars'] = [(t, htmlmod.unescape(n).strip()) for t, n in re.findall(r'<span class="simpletag"><span class="text-success label-muted">([^<]*)</span><span class="text-muted">\|</span>&nbsp;([^<]*)</span>', seg)]
    for dom, name, val in re.findall(r'<td class="text-end">([^<]*)</td>.*?<b>Name</b>:\s*([^<]*)<br/>\s*<b>Value</b>:\s*<small>([^<]*)</small>', h, re.S):
        out['cookies'].append((dom.strip(), htmlmod.unescape(name.strip()), htmlmod.unescape(val.strip())))
    for t in re.findall(r'data-bs-target="#collapse-wappa-([^"]+)"', h): out['technologies'].append(t.replace('_', ' '))
    out['technologies'] = sorted(set(out['technologies']))
    i = h.find('Outgoing links')
    if i > 0:
        seg = h[i:h.find('Page URL History', i)]
        out['outgoing'] = [norm_ws(T(x)).replace(' ', '') for x in re.findall(r'<b>URL</b>\s*:\s*(.*?)<br', seg, re.S)]
    i = h.find('Console Messages')
    if i > 0:
        seg = h[i:h.find('Indicators', i)]
        out['console'] = [norm_ws(T(x))[:300] for x in re.findall(r'<b>Message</b>\s*:(.*?)</td>', seg, re.S)][:30]
    return out

def phash(path):
    try:
        im = Image.open(path)
        im = im.convert('L')
        return str(imagehash.phash(im))
    except Exception: return None

NOISE_WINDOW = re.compile(r'^(\d+|on\w+|google\w*|_?gaq|dataLayer|gtag|fbq|_fbq|ga|__\w+__|closure_\w+|_F_\w+|default_\w+|_DumpException|jQuery\w*|\$|webpack\w*|__core-js\w*|regeneratorRuntime|grecaptcha|___grecaptcha\w*|__cf\w*|Tawk\w*)$')
MARKER_WINDOW = re.compile(r'(binom|keitaro|aio|vitback|clickid|subid|lander|cloak|fingerprint|^lp_|kt_|ktrk|tracker|pixel|ttq|ym$|_tmr|VK|pushpigeon|onesignal)', re.I)

def features_from_capture(item, cap, shot_path):
    F = collections.defaultdict(set)
    add = lambda t, v: F[t].add(str(v)) if v not in (None, '', 'None') else None
    info = dict(id=item['id'], parent=item['id'], sources={'urlscan_uuid': item['uuid']}, errors=[], notes=[], collector={},
                bucket=item['bucket'], provenance=item.get('provenance'))
    rec = item.get('search_record') or {}
    title = cap['title'] if cap['title'] is not None else (rec.get('page', {}).get('title') or '')
    add('title', title); info['title'] = title
    lang = rec.get('page', {}).get('language')
    add('language', lang)
    page_urls = [u for u in (rec.get('task', {}).get('url'), rec.get('page', {}).get('url')) if u]
    prim = [r for r in cap['requests'] if r['primary']]
    if prim: page_urls.append(prim[0]['url'])
    page_urls = list(dict.fromkeys(page_urls))
    fp_domains = {X.reg_domain(urlparse(u).netloc) for u in page_urls}
    css_text = js_text = None
    hosts = collections.defaultdict(lambda: dict(ips=set(), server=set(), paths=set()))
    for r in cap['requests']:
        pu = urlparse(r['url']); host = pu.netloc.lower()
        if not host: continue
        hh = hosts[host]
        if r.get('ip'): hh['ips'].add(r['ip'])
        for k in ('server', 'x-powered-by', 'via'):
            if r['resp_headers'].get(k): hh['server'].add(f"{k}={r['resp_headers'][k]}")
        hh['paths'].add(pu.path)
        # tracker ids visible in request URLs (same patterns as prototype, applied to URLs)
        for t, pats in X.TRACK_PATTERNS.items():
            for pat in pats:
                for mm in re.finditer(pat, r['url']): add(t, mm.group(1))
        mm = re.search(r'[?&]id=((?:G|GT|AW|GTM|UA)-[A-Z0-9-]{4,14})', r['url'])
        if mm:
            v = mm.group(1); add({'G': 'ga4_id', 'GT': 'ga4_id', 'AW': 'google_ads_id', 'GTM': 'gtm_id', 'UA': 'ua_id'}[v.split('-')[0]], v)
        m = re.search(r'/pagead/(?:1p-)?conversion/(\d{9,12})', pu.path)
        if m: add('google_ads_id', 'AW-' + m.group(1))
        m = re.search(r'/signals/config/(\d{12,17})', pu.path)
        if m: add('fb_pixel', m.group(1))
        if 'facebook.com' in host and pu.path.startswith('/tr'):
            q = dict(parse_qsl(pu.query))
            if q.get('id', '').isdigit(): add('fb_pixel', q['id'])
        q = dict(parse_qsl(pu.query))
        for k in ('land_id', '_camp_id', 'user_id', 'trafficsource', '_trk'):
            if q.get(k): add(f'binom_{k.strip("_")}', q[k])
        # assets
        h = r.get('sha256')
        nb = X.norm_asset_name(pu.path.rsplit('/', 1)[-1] or 'index')
        if h and (h.startswith('e3b0c44298fc') or (r.get('size') is not None and r['size'] < 64)): h = None   # empty / tiny body: prototype skips len<64
        if h and not r['primary'] and (r.get('rtype') or '') != 'Document':
            if X.is_library(nb, None, host): add('asset_sha256_library', h[:20])
            else:
                add('asset_sha256', h[:20])
                if re.search(r'favicon|\.ico$', nb.lower()): add('favicon_sha256', h[:20])
        if r.get('rtype') == 'Script' and not X.is_library(nb, None, host): add('script_name', nb)
        if r.get('rtype') == 'Stylesheet' and nb.endswith('.css') and not X.is_library(nb, None, host): add('css_name', nb)
        if r.get('rtype') == 'Image':
            stem = re.sub(r'[_\-\d]+', ' ', os.path.splitext(nb)[0]).strip()
            for tok in stem.split():
                if len(tok) >= 5 and tok.isalpha(): add('asset_name_token', tok.lower()[:6])
        if r['primary'] and r['resp_headers']: info['primary_headers'] = {k: v for k, v in r['resp_headers'].items() if k in ('server', 'via', 'x-powered-by', 'content-type')}
        if h and r['primary']: info['primary_document_sha256'] = h
    for host, hh in hosts.items():
        if not X.is_public_host(host):
            add('har_host', host); add('referenced_host', host)
            for ip in hh['ips']: add('server_ip_shared_infra' if X.is_shared_infra_ip(ip) else 'server_ip', ip)
            for sv in hh['server']:
                if sv not in ('server=cloudflare',): add('server_header', sv)
            if X.reg_domain(host) not in fp_domains: add('third_party_host', host)
            for p in hh['paths']:
                pp = X.path_pattern(p)
                if pp.count('/') >= 2 and not re.search(r'\.(jpe?g|png|webp|gif|svg|ico|woff2?|ttf)$', pp, re.I): add('url_path_pattern', pp[:120])
                mcdn = re.search(r'/_cdn/production/landing-cdn/([^/]+)/([0-9a-f\-]{36})', p)
                if mcdn: add('cdn_tenant', mcdn.group(1)); add('cdn_landing_path', mcdn.group(1) + '/' + mcdn.group(2))
                mpush = re.search(r'/clients/([0-9a-f\-]{36})/', p)
                if mpush: add('push_sdk_client', host + '/' + mpush.group(1))
            bz = re.match(r'(vz-[0-9a-f\-]+)\.b-cdn\.net', host)
            if bz: add('bunny_zone', bz.group(1))
        add('har_host_all', host)
    # page url derived (same rules as extract.py)
    doms, schemas = set(), set()
    for u in page_urls:
        pu = urlparse(u)
        if pu.scheme not in ('http', 'https'): continue
        doms.add(pu.netloc.lower())
        names = [k for k, _ in parse_qsl(pu.query, keep_blank_values=True)]
        if names:
            schemas.add('&'.join(sorted(set(names))))
            for n in names: add('url_param_name', n)
        if pu.path and pu.path != '/': add('landing_path_pattern', X.path_pattern(re.sub(r'/[A-Za-z0-9]{6,}(?=/|$)', '/{tok}', pu.path)))
        q = dict(parse_qsl(pu.query))
        for k in ('pxl', 'fbpx', 'pixel'):
            if q.get(k, '').isdigit(): add('fb_pixel', q[k])
        if q.get('acc'): add('ad_account_tag', re.sub(r'\d+', '#', q['acc'].split('_')[0]))
    for d in doms:
        add('page_domain', d); add('page_reg_domain', X.reg_domain(d)); add('page_tld', d.rsplit('.', 1)[-1])
    for s in schemas: add('url_param_schema', s)
    # behaviour-derived (NEW types, ignored by the untuned scorer because they are not in its weight table)
    for t, n in cap['window_vars']:
        if not NOISE_WINDOW.match(n): add('window_var', n)
        if MARKER_WINDOW.search(n): add('tracker_marker_window', n)
        if re.match(r'^BINOM_', n): add('tracker_marker', n.upper())
    for d, n, v in cap['cookies']:
        add('cookie_name', re.sub(r'[0-9a-f]{12,}', '{hex}', n))
    for t in cap['technologies']: add('technology', t)
    if shot_path and os.path.exists(shot_path):
        ph = phash(shot_path)
        if ph: F['screenshot_phash'].add(ph)
    info['features'] = {k: sorted(v) for k, v in sorted(F.items())}
    info['text'] = ''; info['tags'] = []; info['fuzzy'] = {}
    info['page_urls_redacted'] = sorted({urlparse(u)._replace(query='').geturl() for u in page_urls})
    info['capture_summary'] = dict(n_requests=len(cap['requests']), n_window_vars=len(cap['window_vars']), n_cookies=len(cap['cookies']),
                                   technologies=cap['technologies'], redirect_chain=cap['redirect_chain'], outgoing=cap['outgoing'][:20],
                                   console=cap['console'][:5])
    return info

def main():
    root, man, outd = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(outd, exist_ok=True)
    items = json.load(open(man))
    for it in items:
        if it.get('source') != 'urlscan': continue
        fh = os.path.join(root, 'data', 'result_html', it['uuid'] + '.html')
        if not os.path.exists(fh): print('MISSING', it['id']); continue
        cap = parse_result_html(open(fh, encoding='utf-8', errors='replace').read())
        json.dump(cap, open(os.path.join(root, 'data', 'parsed', it['uuid'] + '.json'), 'w'), indent=1, ensure_ascii=False) if os.path.isdir(os.path.join(root, 'data', 'parsed')) else None
        rec = features_from_capture(it, cap, os.path.join(root, 'data', 'screenshots', it['uuid'] + '.png'))
        json.dump(rec, open(os.path.join(outd, it['id'].replace('/', '__') + '.json'), 'w'), indent=1, ensure_ascii=False)
        print(it['id'], it['bucket'], len(cap['requests']), 'req', len(rec['features']), 'types', (rec['title'] or '')[:50])

if __name__ == '__main__':
    main()
