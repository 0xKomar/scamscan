"""Fetch public urlscan result pages (HTML) and screenshots for given scan uuids. Cached; polite; read-only.
Anonymous access: /api/v1/result/ and /dom/ return 403 "not logged in", so the public HTML result page is used.
usage: python -I us_fetch.py <data_dir> <uuid> [...]   (or --file=uuids.txt)
To complete the external set: python -I eval/external/us_fetch.py data/eval/external/urlscan_cache --file=data/eval/external/missing_uuids.txt
(anonymous quota: 500 retrieves/day per IP)
"""
import sys, os, time, urllib.request, urllib.error, shutil

UA = 'research-client/0.1'
INFRA = os.environ.get('FTF_URLSCAN_HTML_REUSE', '')   # optional folder of already-saved result pages (was a /tmp scratch path)

def get(url):
    for a in range(5):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=60)
            return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 429:
                w = int(e.headers.get('x-rate-limit-reset-after') or 30) + 2
                print('429 sleep', w, file=sys.stderr); time.sleep(min(w, 300)); continue
            return e.code, e.read()
        except Exception as e:
            print('err', e, file=sys.stderr); time.sleep(8)
    return 0, b''

def main():
    D = sys.argv[1]
    ids = []
    for a in sys.argv[2:]:
        if a.startswith('--file='): ids += [l.split()[0] for l in open(a[7:]) if l.strip() and not l.startswith('#')]
        else: ids.append(a)
    os.makedirs(os.path.join(D, 'result_html'), exist_ok=True); os.makedirs(os.path.join(D, 'screenshots'), exist_ok=True)
    for u in ids:
        fh = os.path.join(D, 'result_html', u + '.html')
        if not os.path.exists(fh):
            src = os.path.join(INFRA, u + '.html')
            if os.path.exists(src) and os.path.getsize(src) > 10000:
                shutil.copy(src, fh); print('reused', u)
            else:
                st, b = get(f'https://urlscan.io/result/{u}/')
                if st == 200: open(fh, 'wb').write(b)
                print(st, len(b), u); time.sleep(3)
        fs = os.path.join(D, 'screenshots', u + '.png')
        if not os.path.exists(fs):
            st, b = get(f'https://urlscan.io/screenshots/{u}.png')
            if st == 200: open(fs, 'wb').write(b)
            time.sleep(1.5)

if __name__ == '__main__':
    main()
