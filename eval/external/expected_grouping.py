"""PRIOR expected grouping, written from reading the captures (capture_digest*.txt, titles, hosts, cookies, window vars)
BEFORE running the scorer.  campaign = same campaign/offer; operator = same operator/tooling/kit (may be a shared platform).
unsure=True: links involving this item are neither counted correct nor false.
expect_known: known items this external item should link to, per level.
Writes expected_grouping.json + expected_grouping.md
"""
import json, os, sys
E = sys.argv[1]
KNOWN = {'1': ('A', 'A'), '2': ('A', 'A'), '3': ('B', 'A'), '48': ('C', 'C'), '61/strona_1': ('C', 'C'), '61/strona_2': ('C', 'C'),
         '61/strona_3': ('C', 'C'), '14/save': ('D', 'D'), '14/capture': ('D', 'D'), '5': ('E', 'E'), '47': ('F', 'F'), '10': ('G', 'G'), '36': ('H', 'H')}
G = {}   # id -> dict
def add(ids, bucket, campaign, operator, reason, unsure=False, known=None):
    for i in ids:
        G[i] = dict(bucket=bucket, campaign=campaign, operator=operator, unsure=unsure, reason=reason, expect_known_link=known or {})
pis = ['kamozazaxive', 'kavovuvakaxerurure', 'kenunonarotazaxome', 'kifazoxurofalovinuva', 'xakozimofizipuxizole', 'nordavoxly', 'lentomiraviro', 'votopuxukunuti']
add([f'b1/pis/{x}' for x in pis], '1', 'H', 'H', 'identical title to known 36, same two netlify asset hosts, same bc132/bcid/uclick cookies', known={'campaign': ['36'], 'operator': ['36']})
add(['b1/royal/draxeasdlyn', 'b1/royal/oietalvexin'], '1', 'ROYAL', 'H', 'English travel "white page"; same fast-assets.netlify.app host and bcid/uclick cookie scheme as the 36 family -> probably same cloaker setup; relation unsure', unsure=True)
add(['b1/crimson/matyobulletin'], '1', 'UDJ', 'A', 'Croatian crypto lander loading crimsonbase.pro (tracker host of known 3), BINOM_CLICKID, via Caddy -> same operator as 3', known={'operator': ['3']})
add(['b1/adop/7fortune55', 'b1/adop/market100quest'], '1', 'ADOP1', 'G', 'fake App Store gambling PWA on cdn.adop.team like known 10; both share FB pixel 1132818326383754', known={'operator': ['10']})
add(['b1/adop/maorihouse'], '1', 'ADOP2', 'G', 'same adop PWA kit (back-nav.js, VitBackHandler) as known 10, different pixel; adop may be a shared SaaS -> operator-level only', known={'operator': ['10']})
platf = ['switowinzyskarnia.live', 'prezna-mnozownia', 'inpost-capital', 'wrostum', 'tulong-grow', 'polkavirexuno', 'pjlska-bitradex']
add([f'b1/platf/{x}' for x in platf], '1', 'PLATF', 'PLATKIT', 'Polish "Platforma tradingowa z AI" registration pages: cdnedge.io, <brand>_cid + ogc cookies, same JS function set; brand Świtowin Zyskarnia is promoted by known 1/2 (narrative tie only)', unsure=True)
add(['b1/platf/switowinzyskarnia.org'], '1', 'SWORG', 'SWORG', 'same brand as known 1/2 promote but different kit (tradingview widgets, random js names)', unsure=True)
add(['b1/risk/trwalydzialunek'], '1', 'C', 'C', 'brand "Trwały Działunek" = title of known 61/strona_2 (platform page of campaign C); different host (flagcdn/ipapi kit)', unsure=True, known={'operator': ['61/strona_2']})
add(['b1/risk/trwalaliczbownica'], '1', 'RISK', 'C', 'same kit as trwalydzialunek.com (app.js/forms.js/geo.js, ipapi, PHPSESSID+init_lang)', unsure=True)
add(['b1/risk/sterygadochodnica', 'b1/trusted/polanverix', 'b1/trusted/pjlskabitradex', 'b1/trusted/czelorys'], '1', 'TRUSTED', 'TRUSTKIT', 'Express kit with __dcl*/__isSms* window vars, connect.sid; Polish AI-trading brands', unsure=False)
add(['b1/vsl/cinnano'], '1', 'CYSTO', 'D', 'loads eu-vi-stream.org video host + back-spt.js + vsl_video_shaka like known 14 -> same VSL kit/operator, different product', known={'operator': ['14/capture', '14/save']})
add(['b1/vsl/livenfermstizzy'], '1', 'LIVEN', 'D', 'back-spt.js + same /includes/js layout as 14 but push-pigeon instead of eu-vi-stream', unsure=True)
add(['b1/oa/prostatelifeenergy', 'b1/oa/katoriboard', 'b1/oa/healthjoints'], '1', 'OA', 'OA', 'nutra shops on order-assistant.org backend (also used by cinnano) -> shared shop platform', unsure=True)
add(['b1/uromexil/healthdaily-hu', 'b1/uromexil/healthdaily-hu2'], '1', 'HD', 'HD', 'healthdaily.info everad pages for same product as known 47; different seller kit, no shared host', unsure=True)
add(['b1/uromexil/pagesdev-sk'], '1', 'UROSK', 'UROSK', 'pages.dev review page for same product; 2 requests only', unsure=True)
add(['b1/gazetagate/wfeltiqand', 'b1/gazetagate/rtepateaster'], '1', 'GGATE', 'GGATE', 'lovable.app "age confirmation — Gazeta.pl" gates; same build; relation to 1/2 unknown', unsure=True)
tvn = ['zoo-wroclaw24h', 'park-zoo-wroclaw', 'zoo-wroclaw', 'kanal-zero-informacje', 'top-info24h', 'tvn24-wypadek', 'swiat-wodny-suntago', 'centrumenergylandia24', 'icewave24']
add([f'b2/tvn/{x}' for x in tvn], '2', 'TVN', 'TVN', 'fake TVN24 vite app on .eu domains, same IONOS/home.pl IPs, same index-*.js builds')
add([f'b2/aitp/{x}' for x in ['wasserfallinvesttra', 'shielddorf-ai', 'verinbitberrak', 'syntezos-ai', 'streamwyck-capital']], '2', 'AITP', 'PLATKIT',
    '"<Brand> | AI trading platform for financial markets": same IP 172.86.71.141, vespera_lang + <brand>_cid + ogc cookies -> same kit as PLATF (Polish) family')
add(['b2/legal/pkoplatform', 'b2/legal/ersteplatform'], '2', 'LEGAL', 'LEGAL', 'netlify "Legalna platforma inwestycyjna" bank-branded pair, same app.js/emailjs')
add(['b4/party-expert'], '4', 'PARTYEXP', 'PARTYEXP', 'genuine-looking Shopify store that also loads a file named back-spt.js')
p2 = os.path.join(E, 'code', 'expected_part2.json')
if os.path.exists(p2):
    for k, v in json.load(open(p2)).items(): G[k] = v
out = dict(known_ids=list(KNOWN), items={**{k: dict(bucket='known', campaign=c, operator=o, unsure=False, reason='organizer manual grouping', expect_known_link={}) for k, (c, o) in KNOWN.items()}, **G})
json.dump(out, open(os.path.join(E, 'expected_grouping.json'), 'w'), indent=1, ensure_ascii=False)
L = ['# Prior expected grouping (written before scoring)', '', 'campaign / operator labels; known items keep the organizer manual labels (A..H). "unsure" items are excluded from false-attach counting.', '']
by = {}
for k, v in G.items(): by.setdefault((v['bucket'], v['campaign'], v['operator'], v['unsure'], v['reason']), []).append(k)
for (b, c, o, u, r), ks in sorted(by.items()):
    L.append(f"- bucket {b} | campaign **{c}** / operator **{o}**{' | UNSURE' if u else ''} | {len(ks)} items: {', '.join(k.split('/')[-1] for k in ks)}\n  - reason: {r}")
open(os.path.join(E, 'expected_grouping.md'), 'w').write('\n'.join(L))
print(len(G), 'external items labelled')
