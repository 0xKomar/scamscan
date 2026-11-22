"""Run the (copied, unchanged-logic) prototype HTML extractor on directly fetched genuine pages (bucket 4 only).
Each page is wrapped with a '<!-- saved from url=(n)URL -->' line, exactly what a Chrome 'Save page' produces, so the
prototype derives page_domain/url params the same way it does for organizer files. No assets (no _files dir, no HAR).
usage: python -I adapt_direct.py <ext_root> <manifest.json> <out_features_dir>
"""
import sys, os, json
HERE = os.path.dirname(os.path.abspath(__file__))
_argv = sys.argv; sys.argv = ['extract.py', '/nonexistent', '/nonexistent']; sys.path.insert(0, HERE)
import extract as X
sys.argv = _argv

def main():
    root, man, outd = sys.argv[1], sys.argv[2], sys.argv[3]
    prep = os.path.join(root, 'data', 'direct_prepared'); os.makedirs(prep, exist_ok=True); os.makedirs(outd, exist_ok=True)
    X.DATA = prep
    for it in json.load(open(man)):
        if it.get('source') != 'direct': continue
        raw = open(os.path.join(root, it['file']), 'rb').read()
        d = os.path.join(prep, it['id'].replace('/', '__')); os.makedirs(d, exist_ok=True)
        p = os.path.join(d, 'page.html')
        open(p, 'wb').write(f"<!-- saved from url=({len(it['url']):04d}){it['url']} -->\n".encode() + raw)
        rec = X.extract(dict(id=it['id'], parent=it['id'], html=[p], har=[], media=[]), None)
        rec['bucket'] = it['bucket']; rec['provenance'] = it['provenance']
        json.dump(rec, open(os.path.join(outd, it['id'].replace('/', '__') + '.json'), 'w'), indent=1, ensure_ascii=False, default=list)
        print(it['id'], len(rec['features']), 'types', rec.get('title', '')[:60])

if __name__ == '__main__':
    main()
