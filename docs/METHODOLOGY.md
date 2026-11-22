# Metodyka: ScamScan

Dokument dla jury NASK (zadanie „Kolekcjoner fejków”). Opisuje, skąd biorą się cechy, jak liczymy podobieństwo i jak grupujemy materiały. Opisuje też, co zmierzyliśmy i czego się dowiedzieliśmy o kampaniach. Tam, gdzie podajemy liczbę, podajemy też zbiór, na którym ją zmierzono. Wyniki pomiarów są oddzielone od naszej interpretacji: interpretacja jest oznaczona jako **ocena**.

Kod: `ftf/` (silnik w `ftf/graph.py`, cechy w `ftf/extractor/` i `ftf/generic.py`). Wszystkie wagi i progi są w jednym pliku, `config/relations.toml`, a każda rodzina dowodów ma tam komentarz z uzasadnieniem. Przepływ danych opisuje [DATA_FLOW.md](DATA_FLOW.md), a API [API.md](API.md).

---

## 1. Problem i podejście

**Zadanie.** Na wejściu są pojedyncze materiały: zrzuty reklam, nagrania ekranu, zapisane strony (HTML, MHTML, HAR), metadane z biblioteki reklam. Trzeba je połączyć w kampanie i dla nowego materiału rozstrzygnąć, czy należy do znanej kampanii.

**Podejście: graf dowodów.** Każdy materiał zamieniamy na zbiór typowanych cech, na przykład identyfikator kampanii w trackerze, domenę, hash pliku, perceptual hash obrazu albo tekst. Dwa materiały porównujemy rodzina po rodzinie cech. Wspólna wartość waży tym więcej, im rzadziej występuje w korpusie. Krawędź powstaje, gdy suma dowodów przekroczy próg. Grupy to spójne składowe grafu.

**Cztery poziomy powiązania.** To samo pytanie „czy to razem?” ma kilka poprawnych odpowiedzi, zależnie od tego, o co pyta analityk:

| Poziom | Znaczenie | Typowy dowód, który może utworzyć krawędź |
|---|---|---|
| `page` | ta sama strona wystawiona drugi raz | ten sam landing w trackerze, identyczne pliki, identyczny tytuł, ten sam szkielet DOM |
| `campaign` | ta sama kampania | ten sam identyfikator kampanii w trackerze, ta sama strona reklamodawcy w Meta, ta sama domena, ten sam tekst w kreacji |
| `operator` | to samo konto operatora | ten sam właściciel w trackerze, piksel, niepubliczny host zaplecza, klucze afiliacyjne |
| `tooling` | ten sam kit lub platforma | szablon strony, kształt żądań do zaplecza, ścieżki plików kitu, słownik klas CSS, ten sam rzadki obraz |

Poziomy są zagnieżdżone: dowód z poziomu niższego (`page`) może utworzyć krawędź na każdym wyższym. Dowód z poziomu wyższego może tylko wzmocnić krawędź, która już istnieje na niższym. Wspólny kit nie robi więc z dwóch materiałów jednej kampanii.

**Dlaczego jawne ważenie, a nie wyuczony model.** Zdecydowały cztery powody:

1. **Brak danych uczących.** Organizator dał 13 materiałów z ręcznymi etykietami. Żaden znany nam publiczny zbiór nie ma etykiet kampanii dla stron oszustw.
2. **Wyjaśnialność jest wymaganiem.** Każda krawędź ma rozpisane przesłanki: która rodzina, jakie wartości, ile ważą, co zostało pominięte jako zbyt powszechne i co przemawia przeciw połączeniu. Analityk może to sprawdzić ręcznie.
3. **Wiedza domenowa jest jawna.** Przykład: jeden piksel bywa pożyczany między kampaniami, a identyfikator kampanii w trackerze nie. Takie reguły zapisujemy w konfiguracji z uzasadnieniem i możemy je przetestować.
4. **Stabilność.** Dodanie materiału nie zmienia wag innych cech w nieprzewidywalny sposób. Zmienia tylko częstości wartości (patrz ograniczenia w sekcji 8).

Pomysł ważenia według rzadkości wartości pochodzi z rachunku Fellegi-Sunter, tak jak go realizuje Splink. Typowane relacje, relacje tylko potwierdzające, premia za różnorodność i stałe identyfikatory kampanii pochodzą z Ledgerhound, a limit nadkorelacji z MISP. Kodu nie kopiowaliśmy (sekcja 9).

```mermaid
flowchart LR
    M[Materiały<br/>HTML, HAR, MHTML,<br/>zrzuty, wideo, info.json] --> E[Ekstrakcja<br/>typowane cechy]
    AL[Biblioteka reklam Meta] --> E
    E --> EN[Wzbogacenie<br/>RDAP, cechy niezależne od kitu,<br/>filtr wspólnej infrastruktury,<br/>łączenie obrazów, lista tła]
    EN --> P[Para materiałów:<br/>rodzina po rodzinie]
    P --> W[Waga krawędzi na poziomie L<br/>główne + potwierdzające + premia − konflikt]
    W --> G[Spójne składowe<br/>+ ochrona przed łańcuchowaniem]
    G --> R[Rejestr: stałe ID kampanii]
    G --> A[Nowy materiał:<br/>attach / ambiguous / new]
```

---

## 2. Wejścia i ekstrakcja cech

### 2.1 Formaty wejściowe

Ekstraktor (`ftf/extractor/`) działa lokalnie. Nie łączy się z siecią, nie używa modeli uczenia maszynowego i niczego z materiałów nie uruchamia ani nie renderuje. Folder materiałów jest tylko czytany.

| Źródło | Co z niego bierzemy | Moduł |
|---|---|---|
| Zapisana strona HTML (z folderem `*_files`) | tytuł, nagłówek, opis, widoczny tekst, klasy CSS, formularze i pola ukryte, skrypty inline, odwołania do hostów, piksele i tagi, obiekt trackera `window.aio`, znaczniki Binom/Keitaro | `page.py`, `assets.py` |
| MHTML | jak HTML, plus części archiwum (RFC 2557) jako pliki strony | `assets.py` |
| HAR | hosty, adresy serwerów, nagłówki `Server`, hosty zewnętrzne, szablony ścieżek, ciała odpowiedzi (pliki strony), parametry linku reklamowego | `har.py`, `generic.py` |
| Katalog przechwycenia (`dom.html`, `page.har`, `resources/`, `manifest.json`) | jak HTML + HAR | `items.py` |
| Zrzuty ekranu reklam | perceptual hash, OCR (Tesseract pol+eng): nazwa reklamodawcy przy „Sponsorowane”, CTA, identyfikator biblioteki, data startu, domena w pasku przeglądarki telefonu i pod kreacją | `media.py`, `ocr.py`, `images.py` |
| Nagrania ekranu i filmy reklam | wycięcie obszaru kreacji (piksele o największej zmienności w czasie), hashe klatek, napisy wypalone w obrazie (OCR) | `video.py` |
| `.info.json` z yt-dlp | identyfikator i nazwa strony reklamodawcy, identyfikator biblioteki | `media.py` |
| Biblioteka reklam Meta (crawler) | identyfikator reklamy i strony, tekst, CTA, domena wyświetlana, adres docelowy (tylko jako dane), kreacje | `ftf/discover/` |
| Zbiory publiczne | rekordy w tym samym formacie | `ftf/adapters/` |

Podział plików na materiały wynika z układu folderów. Jeden folder najwyższego poziomu to jeden przypadek. Podfolder z własną stroną staje się osobnym materiałem z rodzicem, na przykład `61/strona_1`. Zapis tej samej strony w kilku formatach daje osobne materiały (`case/save`, `case/capture`). HAR trafia do strony, której adres zawiera, nawet jeśli leżał w innym folderze.

### 2.2 Rodziny cech

Każdy typ cechy należy do dokładnie jednej rodziny w `config/relations.toml`. Poniżej rodziny pogrupowane według poziomu, z przykładami typów cech.

| Poziom | Rodzina | Rodzaj | Waga | Przykładowe cechy |
|---|---|---|---|---|
| page | `same_landing` | id (identyfikator) | 1.0 | UUID landingu w trackerze, ścieżka landingu na CDN trackera |
| page | `shared_page_assets` | zbiór, min. 2 wspólne | 1.0 | SHA-256 plików strony bez publicznych bibliotek |
| page | `shared_visuals` | zbiór | 0.8 | grupy niemal identycznych obrazów (pHash/dHash) |
| page | `same_copy` | id | 0.7 | tytuł, nagłówek, meta description |
| page | `same_layout` | id | 0.6 | hash szkieletu DOM |
| page | `similar_html` | podobieństwo | 0.7 | TLSH znormalizowanego HTML, od 0.8 |
| page | `near_identical_text` | podobieństwo | 0.8 | cosinus TF-IDF tekstu, od 0.85 |
| campaign | `tracker_campaign` | id, weto | 1.0 | UUID kampanii i przepływu w trackerze, identyfikatory kampanii, zestawu i reklamy Meta i Google, kampania Binom |
| campaign | `ad_page` | id | 1.0 | identyfikator strony reklamodawcy w Meta |
| campaign | `ad_creative` | id | 1.0 | identyfikator reklamy w bibliotece Meta |
| campaign | `shared_domain` | id | 0.9 | domena i domena rejestrowana landingu |
| campaign | `creative_text` | zbiór, min. 3 | 0.9 | 4-gramy słów z OCR kreacji |
| campaign | `shared_inline_scripts` | zbiór | 0.8 | hashe skryptów inline (tracker wstrzykuje w nie konfigurację) |
| campaign | `same_offer` | id, konflikt | 0.6 | nazwa oferty, kampanii, landingu, nazwa strony reklamodawcy |
| operator | `ad_account` | id | 1.0 | piksel Meta, konto Google Ads, klient push SDK, identyfikatory analityki |
| operator | `operator_account` | id, weto | 0.9 | UUID właściciela w trackerze, konfiguracja źródła ruchu, klucz afiliacyjny |
| operator | `shared_backend_host` | id | 0.9 | niepubliczny host zewnętrzny: tracker, cloaker, strefa wideo, IP serwera spoza CDN |
| operator | `affiliate_keys` | id | 0.8 | wartości pól ukrytych, strumień cloakera, instalacja trackera |
| operator | `tracking_vocabulary` | zbiór, min. 2 | 0.7 | krótkie wartości parametrów w linku reklamy, szablon nazw zestawów reklam |
| tooling | `kit_template`, `backend_shape` | zbiór, min. 2 | 0.8 | szablon i typ landingu, sygnatura formularza, znaczniki trackera; metoda + szablon ścieżki żądań do zaplecza |
| tooling | `page_structure` | zbiór | 0.8 | słownik klas CSS ważony rzadkością |
| tooling | `reused_image` | id | 0.9 | ten sam rzadki obraz (także po edycji lub rekompresji) |
| tooling | `kit_paths`, `kit_runtime` | zbiór, min. 2 | 0.6 | rzadkie ścieżki plików kitu; własne zmienne globalne JS i nazwy ciasteczek |

Rodziny **tylko potwierdzające** nigdy nie tworzą krawędzi, mogą ją jedynie wzmocnić. Są to: rejestrator i serwery nazw, czas rejestracji domeny, podobny szkielet DOM, częściowo zbieżna narracja, te same osoby i ceny, kształt nazwy domeny, favicon, nazwy parametrów URL, ogólne nazwy plików, nagłówek serwera i TLD, hosty w kodzie strony, ustawienia źródła ruchu, domena wyświetlana pod reklamą, tekst CTA oraz metadane pochodzenia obrazu (C2PA, oprogramowanie edycyjne).

Cechy niezależne od kitu (`ftf/generic.py`) działają na każdej stronie, także z nieznanym trackerem:

- szkielet DOM, czyli hash zbioru ścieżek tagów od korzenia do elementu, bez tekstu, klas i identyfikatorów (pomysł z Darla);
- kształt żądań: metoda i szablon ścieżki, w którym UUID, długie heksy i liczby zastąpiono znacznikami (Darla);
- rzadkie ścieżki plików (Bijmans i in.);
- TLSH znormalizowanego HTML, z podobieństwem `1 − min(d, 300)/300` (normalizacja z dnstwist);
- identyfikatory dowolnych dostawców analityki i reklam (wzorce w stylu Lookyloo/har2tree);
- kształt nazwy domeny (styl sylabiczny lub słowny, długość, cyfry, myślniki; pomysł z Infoblox);
- parametry linku reklamy: krótkie, nielosowe wartości i szablon nazw z zamaskowanymi cyframi (pomysł z raportu Mozo).

**Wizerunki osób i logotypy na obrazach** (`ftf/extractor/identify.py`, cechy `person_face` i `brand_logo`). Działa na zrzutach, obrazach zapisanych ze stroną i 12 klatkach z każdego wideo. Używamy wyłącznie klasycznego widzenia komputerowego z OpenCV, bez sieci neuronowych:

- twarze: detektor kaskadowy Haara (twarz, para oczu do wyrównania), wyrównany wycinek 112×112, histogramy LBP (LBPH) i najbliższy sąsiad. Oprócz osób z bazy model zna klasę tła: 64 zdjęcia 16 innych osób publicznych. Twarz dostaje nazwisko tylko wtedy, gdy jest najbliżej osoby z bazy, wyraźnie bliżej niż do każdej innej osoby i do tła (`wynik = 1 − d₁/d₂ ≥ 0,08`), a sama odległość jest mała (`d₁ ≤ 65`);
- logotypy: punkty SIFT logo (także w wersji odwróconej, na kolorowe tło), test Lowe’a na wszystkich logo naraz, homografia RANSAC i kontrola rzutu (wypukły czworokąt, bez silnej perspektywy, co najmniej 12 zgodnych punktów rozłożonych na szerokości logo).

Baza referencyjna (`reference/` w repozytorium i obrazie Dockera, autorzy i licencje w `reference/ATTRIBUTION.md`; `scripts/build_reference.py` odtwarza ją do `data/reference/`): 9 osób z `[persons]` w `config/narrative_pl.toml` (1–6 zdjęć na osobę) i 12 marek z `[brands]` (18 plików). Wszystkie pliki pochodzą z Wikimedia Commons na wolnych licencjach (CC BY, CC BY-SA, CC0, domena publiczna); adres, autor i licencja każdego są w `manifest.json`. Zdjęcia przejrzeliśmy ręcznie i usunęliśmy błędne: zdjęcie innej osoby z tej samej kategorii, plakat, zdjęcie z lat 80. Klucze są te same co w warstwie narracji, więc `person_face` i `person_ref` (lub `brand_logo` i `brand_impersonated`) mówią o tym samym. Obie cechy tylko potwierdzają (`narrative_layer`, `brand_impersonation`): tej samej twarzy i tego samego logo używa wielu niezależnych operatorów. Rekord zapisuje w `identities` wynik, plik źródłowy i ramkę, żeby wyjaśnienie mogło podać np. „twarz podobna do: Rafał Brzoska (wynik 0,11)”.

Pomiar (`eval/identify_eval.py`): twarze, zdjęcia odłożone (13) P = 1,00, R = 0,15; leave-one-out na bazie (37) P = 1,00, R = 0,27; 0 z 63 twarzy innych osób nazwanych (tło bez badanej osoby). Progi dobrano na tych samych zdjęciach, więc to górna granica. Na 2913 reklamach z biblioteki Meta żadna twarz nie przeszła progu; przed dodaniem klasy tła jedna przeszła i była błędna (dziecko jako Monika Olejnik). Twarze w tych reklamach to głównie generowane lub nieznane osoby. Logo: 46 reklam (17 różnych obrazów: XTB, PKO BP, InPost, Orlen), wszystkie 17 obrazów sprawdzone ręcznie i poprawne; 54% z 231 sztucznych kompozycji (logo wklejone w zdjęcie, obrót, JPEG), 0 błędnych marek, 0 trafień na 77 zdjęciach bez logo. **Ocena:** LBPH na zdjęciach z reklam daje rzadkie trafienia i nie zastąpi rozpoznania po nazwisku w tekście; logo działa dobrze dla marek z wyrazistym znakiem graficznym.

Pozostałości kitu i odbiorcy leadów (`ftf/extractor/kit.py`) czytamy statycznie z kodu strony, własnych plików JS (także tych nazwanych jak biblioteka, ale bez jej nagłówka) i żądań z HAR. Niczego nie pobieramy ani nie uruchamiamy. Tokeny, klucze, identyfikatory botów i czatów Telegrama, numery WhatsApp, nazwy użytkowników ze ścieżek budowania i adresy map źródeł zapisujemy tylko jako skrót `sha16:` (SHA-256).

- `cdn_repo`, `cdn_repo_pin`: repozytorium GitHuba ładowane przez publiczny CDN (`cdn.jsdelivr.net/gh/<user>/<repo>@<ref>`, raw.githubusercontent, githack). Host CDN dalej jest publiczny; zachowujemy tylko repozytorium i przypiętą wersję.
- `intl_tel_config`: konfiguracja intl-tel-input (`preferredCountries`, `initialCountry`, `onlyCountries`, `utilsScript`, dostawca `geoIpLookup`); domyślne opcje z pliku biblioteki są pomijane.
- `geoip_service` (host, szablon ścieżki, nazwy parametrów) i `geoip_key` (skrót klucza API) usług geolokalizacji IP (ipapi.co, ip-api.com, ipinfo.io …).
- `cloaker_marker` (hideclick, adspect, kclient, keitaro, binom, palladium, magicchecker, trafficarmor, cloakit, imklo), `cloaker_token` (skrót tokenu KClient, `click_api`, strumienia lub klucza cloakera) i `keitaro_tracker` (host trackera).
- `source_map`, `build_user`: skrót `sourceMappingURL` własnego kodu i nazwy użytkownika ze ścieżki budowania (`/Users/<n>/`, `/home/<n>/`, `C:\Users\<n>\`); nazwy CI i ścieżki `file://` osoby zapisującej stronę są pomijane.
- `lead_sink`: zewnętrzny adres, który przyjmuje dane z formularza (`<form action>`, fetch/XHR/`$.ajax`/axios w kodzie, żądania POST w HAR, dowolny publiczny `IP:port/ścieżka` w kodzie), jako host[:port] i szablon ścieżki; hosty publiczne, CDN, analityka i własna domena strony są pomijane.
- `telegram_bot`, `telegram_chat`, `messenger_contact` (`t.me/<nazwa>` jawnie, zaproszenia i numery WhatsApp jako skrót), `crypto_wallet` (BTC i TRON z kontrolą sumy base58check/bech32, ETH) z widocznego tekstu i atrybutów.
- Do `tracking_id` (`ftf/generic.py`) doszły: AdSense `ca-pub-…`, licznik Yandex Metrica (`ym(N, …)`, `mc.yandex.ru/watch/N`, `yaCounterN`) i piksel TikTok z `events.js?sdkid=`. Ekstraktor zapisuje teraz `tracking_id` także dla MHTML i stron wziętych z HAR.

### 2.3 Prywatność

- Wartości kluczy wyglądających na sekrety (token, session, fbclid, gclid, clickid, klucze trackera, hashe) oraz tokeny dostępu Meta (`EAA…`) zapisujemy tylko jako skrót `sha16:` (`ftf/extractor/common.py`, `redact`).
- Obiekt trackera opisuje także odwiedzającego, czyli osobę, która zapisała stronę. Pola `visit.*` o odwiedzającym (IP, lokalizacja, user agent, fingerprint, sesja, zapytanie) nie są cechami. Te, które zostają w opisie materiału, są hashowane. Jawnie zostają tylko ogólne pola, takie jak kraj, język czy system (`page.py`, `COLLECTOR_KEYS`).
- Materiały organizatora, pobrane zbiory i wyniki przebiegów są w katalogach wykluczonych z repozytorium.
- Crawler biblioteki Meta nie otwiera stron docelowych reklam. Zapisuje ich adresy jako dane, a kreacje tylko dekoduje.

---

## 3. Podobieństwo

Wszystkie wzory poniżej odpowiadają implementacji w `ftf/graph.py` i wartościom z `config/relations.toml` na dzień 2026-11-21. Oznaczenia: `n` to liczba materiałów w korpusie, `df(v)` to liczba materiałów z wartością `v`.

### 3.1 Wartości powszechne

Wartość jest **powszechna** i nie jest punktowana, choć pokazujemy ją w wyjaśnieniu jako „pominiętą”, gdy spełnia jeden z warunków:

```
df(v) ≥ limit,   limit = min( max(4, ⌈0.4·n⌉), 25 )
```

albo gdy jest na **liście tła** (`config/background/common_values.json`). Lista tła zawiera 9 467 wartości z 17 typów cech, które występują na co najmniej 10 z 1 960 niezłośliwych stron PhreshPhish, na przykład klasy narzędziowe Tailwind i Bootstrap, nazwy hostów ad-tech, domyślne pola wtyczek formularzy i fałszywe „nazwiska” w rodzaju „about our”. Do listy nie trafiają identyfikatory. Identyfikator analityki na 20 stronach phishingowych to raczej jeden operator niż wartość ogólna.

Wyjątki od tej reguły:

- Rodziny oznaczone `identifier = true` (`same_landing`, `tracker_campaign`, `ad_account`, `ad_page`, `operator_account`, `ad_creative`) nigdy nie są powszechne i zawsze mają pełną siłę. Strona reklamodawcy z 200 reklamami oznacza jednego płodnego właściciela, a nie wartość ogólną.
- `reused_image` i `creative_text` też są wyłączone z limitu (`exempt_from_common`), bo masowe użycie jednej kreacji na wielu jednorazowych stronach jest właśnie sygnałem.

Limit 25 pochodzi z MISP, który ma limit nadkorelacji 20.

### 3.2 Rzadkość wartości (pomysł TF / Fellegi-Sunter)

```
r(v) = clip( log(n / df(v)) / log(n / 2),  0, 1 )
```

Wartość wspólna dla dokładnie dwóch materiałów ma `r = 1`. Im więcej materiałów ją dzieli, tym mniej waży, aż do zera przy `df = n`. Dla identyfikatorów i dla `n ≤ 2` przyjmujemy `r = 1`. To uproszczona waga zgodności w duchu Fellegi-Sunter: zgodność na rzadkiej wartości jest mało prawdopodobna u niepowiązanych par, więc niesie więcej informacji.

### 3.3 Siła rodziny dla pary

Dla każdej rodziny `F` z wagą `w_F` liczymy siłę `s_F ∈ [0, 1]`. Wkład rodziny do krawędzi wynosi `w_F · s_F`.

- **Rodzaj `id`:** `s_F` to rzadkość najrzadszej wspólnej, niepowszechnej wartości (maksimum po typach cech rodziny).
- **Rodzaj `set`** (dla każdego typu cechy osobno, potem maksimum): `S` to wspólne wartości niepowszechne, a `U` to suma zbiorów obu materiałów bez wartości powszechnych.

  ```
  s = min(1, 2 · Σ_{v∈S} r(v) / Σ_{v∈U} r(v)) · min(1, |S| / min_shared)
  ```

  Pierwszy czynnik to ważony rzadkością Jaccard pomnożony przez 2 i obcięty do 1. Drugi czynnik karze rodziny, w których jedna wspólna wartość może być przypadkiem. Na przykład jedna ogólna ścieżka `/click` nie może połączyć dwóch kitów, dlatego `min_shared = 2`.
- **Rodzaj `similarity`:** ciągła miara `x` z progiem dolnym `f` i opcjonalnym górnym `c`:

  ```
  pomiń, gdy x < f   albo   (c < 1 i x ≥ c)      # wyższy zakres obsługuje silniejsza rodzina
  s = max(0.05, min(1, (min(x, c) − f) / (c' − f))),   c' = 1 gdy c ≥ 1, inaczej c
  ```

  Miary podobieństwa:
  - tekst: cosinus wektorów TF-IDF ze słów (co najmniej 3 znaki) i bigramów, z tf `1 + ln c` oraz idf `ln((1+N)/(1+df)) + 1`, liczony tylko dla tekstów dłuższych niż 50 znaków;
  - struktura: Jaccard 8-elementowych gontów (shingles) sekwencji tagów;
  - HTML: TLSH jak wyżej;
  - rejestracja domen: 1.0, gdy różnica czasów rejestracji jest najwyżej godzinę, 0.5, gdy najwyżej dobę, inaczej 0 (tylko dla różnych domen).

**Obrazy.** Obrazy łączymy w grupy niemal-duplikatów przed porównaniem par (`merge_visual_hashes`). Filtr wstępny przepuszcza tylko obrazy, których krótszy bok ma co najmniej 200 px, a entropia jasności co najmniej 3.0 bity. Dwa obrazy są „tym samym”, gdy oba dystanse Hamminga 64-bitowych hashy, pHash i dHash, wynoszą najwyżej 12. Dla starszych rekordów bez dHash próg to pHash ≤ 6. Grupy powstają przez union-find. Identyfikator grupy jest wartością cechy `visual_phash`. Dla nieruchomych obrazów jest też wartością `visual_reuse`: klatki wideo powtarzają się w obrębie jednej reklamy, więc ich nie liczymy.

### 3.4 Dowód główny, potwierdzający, konflikt i weto

Dla pary `(a, b)` na poziomie `L` (rangi: page < campaign < operator < tooling):

```
P  = Σ w_F·s_F   po rodzinach nie-tylko-potwierdzających z tier(F) ≤ L        (dowód główny)
C₀ = Σ w_F·s_F   po pozostałych rodzinach                                     (potwierdzenie)
jeśli P ≤ 0: brak krawędzi
C  = min(C₀, 0.25 · P)                                                        (limit potwierdzeń)
k  = liczba rodzin głównych z wkładem ≥ 0.2
B  = 0.15 · min(max(k − 1, 0), 3)                                             (premia za różnorodność)
K  = Σ conflict_weight_F   po rodzinach z konfliktem, gdy L ≠ page i L ≤ tier(F)
w  = P + C + B − K
krawędź istnieje, gdy brak weta i w ≥ 0.8
```

Szczegóły:

- **Konflikt** to dowód przeciw połączeniu, odpowiednik wagi niezgodności w Fellegi-Sunter. Powstaje, gdy oba materiały mają wartość cechy tożsamościowej i te wartości się różnią. Inny UUID kampanii w trackerze albo inna kampania Binom daje konflikt 2.0 z wetem. Inny właściciel w trackerze albo inny użytkownik Binom daje 2.0 z wetem na poziomach do `operator` włącznie. Inna nazwa oferty odejmuje 0.6. Konflikt nie działa na poziomie `page`, bo ta sama strona może być podpięta pod dwie kampanie.
- **Rodziny infrastrukturalne** (rejestrator i NS, partia rejestracji) liczą się tylko wtedy, gdy oba materiały zaobserwowano w odstępie najwyżej 90 dni.
- **Próg 0.8** jest taki sam na każdym poziomie. Oznacza to, że link może utworzyć jeden identyfikator (1.0), jedna wspólna domena (0.9) albo dwie słabsze rodziny razem. Sam tytuł (`same_copy`, 0.7) nie wystarcza. To świadoma decyzja: krótkie tytuły typu nazwa produktu łączyłyby niepowiązane strony (sekcja 5.3).

### 3.5 Filtrowanie wspólnej infrastruktury

Przed liczeniem częstości (`drop_shared_infrastructure`) usuwamy z cech hostów i adresów IP:

- publiczne CDN, analitykę, ad-tech i usługi zgód (Google, Meta, jsDelivr, Cloudflare, Taboola, Piano, Gemius, PushPushGo, Cookiebot, OneTrust, ipapi, flagcdn i inne, lista w `generic.PUBLIC_HOSTS`);
- domeny główne hostingu wielodostępnego (netlify.app, vercel.app, pages.dev, lovable.app, b-cdn.net, github.io, web.app, firebaseapp.com, herokuapp.com), przy czym subdomena najemcy zostaje, bo należy do jednego klienta;
- adresy z zakresów anycast Cloudflare i Fastly;
- jako „domenę rejestrowaną” także `blogspot.*` i `r2.dev`, bo w PhreshPhish łączyły setki niepowiązanych stron (sekcja 5.4).

Pliki publicznych bibliotek (jQuery, Bootstrap i podobne, rozpoznawane po nazwie, hoście lub treści) nie wchodzą do `shared_page_assets`.

---

## 4. Grupowanie i przypisanie nowego materiału

### 4.1 Grupy

Na każdym poziomie liczymy krawędzie dla wszystkich par. Grupy to spójne składowe grafu krawędzi powyżej progu (union-find). Pewność grupy to suma wag krawędzi wewnątrz podzielona przez liczbę członków: wysoka od 2.0, średnia od 1.0, niska poniżej.

**Ochrona przed łańcuchowaniem.** Spójne składowe łączą łańcuchowo, więc jedna słaba krawędź może scalić dwie prawdziwe kampanie. Szukamy mostów (krawędzi, których usunięcie rozspaja składową, algorytm Tarjana). Most o wadze poniżej 1.5, który łączy dwie części po co najmniej dwa materiały, jest przecinany i raportowany. Powtarzamy, zaczynając od najsłabszego mostu, aż nie zostanie żaden taki most. Ochrona nie działa, gdy jedna strona mostu to pojedynczy materiał (patrz 5.3).

**Podział na społeczności.** Po moście grupy od trzech materiałów dzielimy ważonym algorytmem Louvain (rozdzielczość 0.1, `[guard]` w `config/relations.toml`) i przecinamy krawędzie między społecznościami. Łapie to dwie gęste części trzymane przez kilka słabych połączeń, gdzie żadne nie jest mostem. Rozdzielczość wybrana na dev złotego zbioru: od 0.5 w górę dzielone są prawdziwe kampanie. Przecięte krawędzie mają w wyjaśnieniu status `cut_by_community`. Całość grupowania z wyjaśnialnością każdego kroku: `docs/CLUSTERING.md`.

### 4.2 Stałe identyfikatory kampanii

Rejestr (`state.json`) zachowuje identyfikatory między przebiegami, na przykład `C-014`. Nowa grupa dziedziczy identyfikator, jeśli zawiera co najmniej połowę członków zapisanej grupy (`|g ∩ m| / |m| ≥ 0.5`). Dzięki temu kampania, która urosła z 11 do 24 reklam, zachowuje identyfikator. Rejestr zapisuje zdarzenia: nowa grupa, zmiana składu, scalenie wcześniejszych grup, rozpad grupy (pomysł z Ledgerhound).

### 4.3 Przypisanie nowego materiału

`POST /api/runs/{id}/assign` i `ftf.run assign`: wyciągamy cechy nowego materiału i porównujemy go z grupami opublikowanymi przez przebieg. Grup nie przebudowujemy, więc nowy materiał nie zmienia tego, co już widzi analityk. Dla każdego poziomu:

```
wynik grupy = max po członkach m: w(nowy, m)        (waga już po progu 0.8)
top, drugi  = dwa najlepsze wyniki grup
new         gdy top = 0
ambiguous   gdy drugi > 0 i top − drugi < 0.25
attach      w przeciwnym razie
```

Odpowiedź zawiera dowody dla trzech najlepszych kandydatów i liczbę członków grupy, z którymi nowy materiał ma krawędź.

---

## 5. Ewaluacja

### 5.1 Zbiory i co mogą pokazać

| Zbiór | Rozmiar | Etykiety | Co pokazuje | Czego nie pokazuje |
|---|---|---|---|---|
| Materiały organizatora | 13 materiałów, 8 kampanii | ręczne (`eval/truth.json`, dwie wersje dla kampanii: ręczna i „według identyfikatorów”) | spójność na prawdziwych danych, przypisanie nowego materiału | dokładności: 13 materiałów to za mało |
| Zbiór zewnętrzny | 113 = 13 organizatora + 92 publiczne skany urlscan.io + 8 stron pobranych bezpośrednio | etykiety kampanii i operatora zapisane **przed** liczeniem wyników (`expected_grouping`), 29 niepewnych wyłączonych z P/R | precyzja i czułość par, brak mieszania z phishingiem i prawdziwymi serwisami | niezależności: wagi strojono na tym zbiorze |
| Test syntetyczny | 275 rekordów pochodnych od 13 materiałów | z konstrukcji | odporność na konkretne zaburzenia, fałszywe przypisania | zachowania na prawdziwych wariantach, które zmieniają wszystko naraz |
| Biblioteka reklam Meta (na żywo) | 351 reklam, 139 stron reklamodawców | brak | działanie na skali i na reklamach bez landingów | precyzji: brak etykiet |
| Purino scam-ads | 3 705 reklam (1 010 oszustw, 2 695 syntetycznych „niezłośliwych”) | strona reklamodawcy jako przybliżenie | reklamy bez stron, rozdzielenie etykiet | zachowania na prawdziwych niezłośliwych reklamach (ta połowa jest syntetyczna) |
| PhreshPhish | 7 124 strony (fragment z ok. 666 tys.) | phishing albo nie, marka celu | fałszywe połączenia na skali, lista tła | jakości kampanii: brak etykiet kampanii |
| NetLab UFRJ | 10 582 reklamy z 482 stron | 10 studiów przypadku | ścieżkę tożsamości reklamodawcy na skali | treści: zbiór nie ma tekstu ani obrazów |

Skład zbioru zewnętrznego: 46 stron znalezionych przez pivot od materiałów organizatora, 16 oszustw o podobnej tematyce bez pivotu, 15 stron phishingowych i 23 prawdziwe serwisy, w tym strony, których fałszywe kopie były w danych.

### 5.2 Wyniki (stan na 2026-11-21)

> Inne części systemu (punktacja i wyjaśnienia) są w trakcie zmian. Liczby w tej sekcji pochodzą z raportów w `eval/` z podanej daty. Po zmianie silnika trzeba je odświeżyć poleceniami podanymi w tabeli.

| Zbiór | Miara | Wynik | Źródło i sposób odtworzenia |
|---|---|---|---|
| 13 materiałów organizatora | leave-one-out, kampania (prawda według identyfikatorów) | **13/13** | `ftf.run eval --truth eval/truth.json` |
| 13 materiałów | leave-one-group-out, czyli nieznana kampania musi dostać `new`, kampania | 13/13 | jw. |
| 13 materiałów | leave-one-out, kampania (prawda ręczna) | 12/13: materiał, który ma inny identyfikator kampanii w trackerze, ale tę samą stronę co kampania C, nie jest dołączany | jw. |
| 13 materiałów | leave-one-out, tooling | 13/13 | jw. |
| 113 zewnętrzne | kampania, pary: precyzja / czułość | **1.00 / 0.84** | `eval/external_check.py`, `eval/ablation_report.md` |
| 113 zewnętrzne | operator, pary: precyzja / czułość | **0.97 / 0.89** | jw. |
| 113 zewnętrzne | grupy mieszające oszustwa z phishingiem lub prawdziwymi serwisami | **0** (kampania i operator) | jw. |
| Syntetyczne, 239 oczekiwanych dołączeń | kampania: poprawne dołączenia | **212/239**, **0 błędnych** | `eval/stress_report.md` |
| Syntetyczne, 36 negatywów | kampania: poprawnie `new` | 36/36 | jw. |
| Syntetyczne | tooling: błędne dołączenia | 8 → **0** po trzech zmianach konfiguracji (opisane niżej) | jw. |
| Meta Ad Library, 351 reklam | grupy na poziomie kampanii | 48 grup obejmujących 286 reklam; na poziomie `page` 57 grup / 241 reklam | `ftf.discover.run_once` |

**Kontrola 2026-11-22** (obecny silnik i `config/relations.toml`, cechy `out/features_ocr`, szczegóły w `docs/REQUIREMENTS.md`): leave-one-out kampania 13/13 (według identyfikatorów) i 12/13 (ręczna), nieznana kampania 13/13; tooling 9/13 (było 13/13: materiał 3 dołącza do kitu z 48 i 61 przez ten sam rzadki obraz); test syntetyczny kampania 214/243 dołączeń, 36/36 negatywów, 0 błędnych, tooling 6 błędnych dołączeń (`neg_stock_image`). Wiersze tooling i syntetyczne w tabeli wyżej wymagają odświeżenia po zakończeniu zmian w silniku.

**Uwaga do zbioru zewnętrznego.** Wagi, przesunięcia rodzin między poziomami i filtr infrastruktury dobieraliśmy, patrząc na ten sam zbiór. Przykład z konfiguracji: `shared_backend_host` jako dowód kampanii dawał 5 błędnych połączeń na 100 przechwyceniach, jako dowód operatora żadnego. Wynik 1.00 / 0.84 jest więc wynikiem na zbiorze strojenia, a nie oszacowaniem na danych ukrytych. Etykiety zapisaliśmy przed pierwszym liczeniem i od tego czasu ich nie zmienialiśmy.

**Test syntetyczny (`eval/synth.py`, `eval/stress.py`).** Każdy z 17 operatorów zaburzeń zmienia materiał w jeden kontrolowany sposób: duplikat, rotacja domeny, usunięcie trackera, zmiana hashy plików, parafraza, brak HAR, brak tytułu, szum formatu i inne. Do tego dochodzi 6 typów negatywów (ogólne strony, wspólny szablon, zdjęcie stockowe, krótki tytuł, podobny szkielet, mieszanka cech dwóch grup) oraz 27 „wabików”: kopia kampanii B z jedną rzadką wartością kampanii A. Wynik bazowy dla kampanii: 212/239 dołączeń i 0 błędnych. Brakujące 27 to dwa operatory (patrz 5.3) i jeden materiał bez tekstu. Trzy zmiany przyjęte do konfiguracji po tym teście:

- limit potwierdzeń 0.5 → 0.25;
- `dom_skeleton` tylko potwierdzające;
- piksel (`ad_account`) z poziomu kampanii na poziom operatora, bo jeden pożyczony piksel scalał dwie kampanie.

Po zmianach błędne dołączenia na poziomie tooling spadły z 8 do 0, a wynik kampanii się nie zmienił. Przesunięcie piksela nie zmieniło czułości kampanii na zbiorze 113.

**Pierwszy prototyp** na 13 materiałach używał sumy log-szans bez podziału na rodziny i progów 3.0. Pozwolił ustalić, które cechy w ogóle występują (tabela pokrycia: cecha × materiał). Obecny silnik go zastąpił.

### 5.3 Ablacja: które rodziny niosą wynik

Usuwaliśmy po jednej rodzinie i mierzyliśmy wyniki na zbiorze 113 oraz leave-one-out na 13 materiałach (`eval/ablation_report.md`). **Pomiar:**

| Usunięta rodzina | Kampania P / R | Operator P / R | LOO (13) |
|---|---|---|---|
| (pełny model) | 1.00 / 0.84 | 0.97 / 0.89 | 13 |
| `shared_domain` | 1.00 / 0.71 | 0.87 / 0.79 | 12 |
| `shared_page_assets` | 1.00 / 0.77 | 0.97 / 0.89 | 13 |
| `same_copy` | 1.00 / 0.81 | 0.97 / 0.89 | 13 |
| `shared_visuals` | 1.00 / 0.83 | 0.97 / 0.88 | 13 |
| `shared_backend_host` | 1.00 / 0.84 | 1.00 / 0.76 | 13 |

Usunięcie każdej z 33 pozostałych rodzin nie zmienia żadnej zmierzonej liczby. Model „tylko identyfikatory” ma czułość kampanii 0.03. Model „identyfikatory, własna domena i dokładne kopie” ma 0.76. Dodanie rodzin kitu daje 0.84. Ze 123 połączeń kampanii w zbiorze 113 rodzina rozstrzyga (połączenie znika bez niej) w 11 przypadkach dla `shared_domain`, w 10 dla `shared_page_assets` i po 1 dla `shared_visuals` i `same_copy`. Reszta połączeń ma więcej niż jedno niezależne uzasadnienie.

**Ocena.** Na tym zbiorze wynik niosą cztery proste rodziny: domena, identyczne pliki, obrazy i tytuł. Większość połączeń jest nadmiarowo uzasadniona. Nie znaczy to, że pozostałe rodziny są zbędne. Archiwalne skany urlscan prawie nie mają obiektów trackera, identyfikatorów reklam ani kreacji, więc rodziny na takie wejścia (`tracker_campaign`, `ad_page`, `creative_text`, `reused_image`) nie mają tu na czym działać. Działają na materiałach organizatora i na reklamach z biblioteki Meta. Dla NASK ważny wniosek jest taki: przy przechwyceniach samej strony najbardziej opłaca się zbierać kompletne pliki strony i HAR. Przy reklamach opłaca się zbierać identyfikatory biblioteki i kreacje.

### 5.3a Model domyślny: 15 rodzin zamiast 43

Ablację powtórzyliśmy na wszystkich siedmiu zbiorach: 113 zewnętrznych, 13 organizatora, test syntetycznych wariantów, reklamy z biblioteki Meta, Purino, NetLab, PhreshPhish (`eval/ablation_all.py`, `eval/ablation_all_report.md`). Rodziny, które nigdzie nic nie zmieniały, usunęliśmy. Pokrewne identyfikatory i elementy kitu połączyliśmy w jedną rodzinę każde (`campaign_id`, `operator_id`, `same_kit`). Zostawiliśmy też dwie rodziny szablonu HTML (`similar_html`, `same_layout`), bo materiały z DOM nie mają w naszych danych etykiet, a te rodziny łączą klony phishingu tej samej marki. Pełny model z 43 rodzinami jest w `config/relations_full.toml`.

| Model | 113: kampania P/R · operator P/R | 13: LOO | warianty syntetyczne: kampania · narzędzie (błędne) | PhreshPhish: fałszywe połączenia kampania · operator |
|---|---|---|---|---|
| pełny (43 rodziny) | 1.00/0.84 · 0.97/0.89 | 13/13 | 193+36 (0) · 199+24 (12) | 2/9 · 188/26 |
| domyślny (15 rodzin) | 1.00/0.84 · 0.97/0.90 | 13/13 | 193+36 (0) · 199+30 (6) | 1/2 · 130/9 |

PhreshPhish: liczby to połączenia zwykła strona–inna strona / zwykła strona–phishing. Na reklamach Meta, Purino i NetLab oba modele dają identyczne grupy. Przy okazji wyszedł błąd: identyfikator zastępczy `binom_user_id = "0"` łączył 84 niezwiązane strony, bo identyfikatory nigdy nie są „powszechne”. Silnik odrzuca teraz wartości zastępcze identyfikatorów (`0`, `null`, `{clickid}` itp.).

Sprawdziliśmy też regułę bez wag: „połącz przy jednym mocnym sygnale albo dwóch słabych”. Na poziomie kampanii jest blisko modelu ważonego, ale precyzja operatora spada do 0.84. Dlatego służy jako sposób tłumaczenia połączeń, a nie zamiast wag.

### 5.3b Złoty zbiór par i reguły z deduplikacji ogłoszeń

**Złoty zbiór** (`eval/gold/`): 650 par materiałów (reklamy Meta, strony organizatora, zbiór zewnętrzny), losowanych warstwowo i przypisanych hashem do rund dev (300), walidacja (150) i test (200, odłożony do jednorazowej oceny na końcu). Każdą parę ocenia dwóch niezależnych etykietujących (agenci Claude: A czyta rubrykę `eval/gold/RUBRIC.md`, B listę kontrolną z odwróconymi stronami). Pary sporne, niepewne, z materiałami organizatora i 5% próby losowej rozstrzyga trzeci, silniejszy agent Claude (`reviewed_by = claude-adjudicator`). **Zastrzeżenie:** wszystkie etykiety pochodzą od modeli jednej rodziny, bez przeglądu człowieka; zgodność A/B zawyża rzetelność. Samych etykiet nie ma w repozytorium: każda para zawiera fragmenty treści materiałów (także organizatora), których nie wolno rozpowszechniać. W repozytorium jest kod, który zbiór losuje, etykietuje i ocenia (`eval/gold/`, `eval/harness/gold_score.py`).

Etykiety: ta sama kampania / ten sam operator lub narzędzia / różne / niejasne. Legalny reklamodawca z różnymi promocjami (inny spektakl, inna oferta) to ten sam operator, nie ta sama kampania.

Analiza błędów na dev pokazała trzy wzorce i trzy poprawki (pomysły z silnika deduplikacji ogłoszeń przetargowych, zaimplementowane od nowa):

1. **Mocny klucz wymaga potwierdzenia.** Strona reklamodawcy, domena czy nazwa oferty wspólne dla dwóch reklam z biblioteki Meta łączą kampanię tylko razem z sygnałem treści, kreacji, kitu lub backendu (`[requires.campaign]`); sama strona liczy się w pełni od poziomu operatora (`level_weights`). Zgłoszony post lub strona docelowa z domeną znanej kampanii nadal do niej dołącza.
2. **Powszechność liczona w niezależnych źródłach.** Wartość jest „powszechna”, gdy używa jej wiele różnych stron reklamodawców, a nie wiele reklam: jedna płodna kampania (40 reklam na własnej domenie) nie unieważnia swojej domeny (`source_keys`).
3. **Miękki bliźniak tekstu.** Długie teksty porównujemy też przez zawieranie 5-gramów słów: kopia z dopisanym akapitem pozostaje prawie identyczna, choć kosinus TF-IDF spada do 0,67 (`text_containment_min_words`).

Dodatkowo każda grupa ma reprezentanta (członek najsilniej powiązany z resztą, przy remisie najbogatszy w dane) i najsłabsze ogniwo (najniższa waga połączenia w grupie), a wyjaśnienie pary podaje status „brak potwierdzenia”, gdy zadziałała reguła 1.

| F1 (P/R) | dev: kampania | dev: operator | walidacja: kampania | walidacja: operator |
|---|---|---|---|---|
| przed | 0.86 (0.84/0.88) | 0.93 | 0.83 (0.77/0.89) | 0.94 |
| po | 0.94 (0.95/0.93) | 0.96 | 0.95 (0.92/0.97) | 0.97 |
| Drew & Moore (wagi strojone na tych parach) | 0.96 | 0.90 | 0.95 | 0.93 |

Na 113 zewnętrznych, 13 organizatora i wariantach syntetycznych wyniki bez zmian; grupowanie Meta (collation) F1 0.25 → 0.34. Spadają tylko zbiory, w których etykietą jest sama strona reklamodawcy (Purino, NetLab, „page”): to zamierzone, bo strona nie jest już identyfikatorem kampanii. Próba z domeną jako źródłem skleiła cztery kity w zbiorze syntetycznym (precyzja narzędzi 1.00 → 0.51), więc źródłem jest tylko strona lub konto. Rozstrzyganie par z pogranicza przez LLM (drugi pomysł z deduplikacji) nie jest włączone.

### 5.4 Zbiory publiczne (`eval/datasets_report.md`)

Pomiary wykonano przed wprowadzeniem trzech zmian, które obecna konfiguracja już zawiera: identyfikatorów bez limitu powszechności, rodziny `ad_page` na poziomie kampanii i listy tła. Ich efekt zmierzyliśmy osobno, łatając silnik w skrypcie (`eval/datasets_proposals.md`), i podajemy go w kolumnie „po”.

| Zbiór | Pomiar | Przed | Po |
|---|---|---|---|
| NetLab, do 60 reklam na stronę (4 767 reklam) | operator, względem strony reklamodawcy, P / R | 1.00 / 0.072 | 1.00 / 1.00 |
| NetLab, jw. | kampania, względem studium przypadku | 0 grup | 294 grupy, 4 566 reklam, P 1.00 (4 błędne pary ze stron obecnych w dwóch studiach) |
| Purino, 1 010 reklam oszustw | kampania, względem strony, P / R | 0.76 / 0.14 | 0.94 / 1.00 |
| Purino, cały zbiór | grupy mieszające oszustwa z syntetycznymi niezłośliwymi | 1 grupa z 2 reklam (jedna błędna para obrazów przy pHash 10 / dHash 11) | bez zmian |
| PhreshPhish, połowa ewaluacyjna (3 524 strony) | błędne połączenia na poziomie kampanii: niezłośliwa–inna witryna / niezłośliwa–phishing | 40 / 18 | 32 / 17 (lista tła) |
| PhreshPhish, jw., poziom operatora | jw. | 973 / 200 | 474 / 141 |
| PhreshPhish, jw. | największa grupa kampanii (łańcuch przez Blogger) | 308 stron | 95 (gdy dodano listę platform) |
| Zbiór 113 | kampania i operator po dodaniu listy tła | 1.00 / 0.84, 0.97 / 0.89 | bez zmian, grupy identyczne na 4 poziomach |

Ustalenia z tych zbiorów, które zmieniły silnik:

- **Licznik powszechności nie może dotyczyć identyfikatorów.** W NetLab 84% reklam jest na 62 stronach z co najmniej 25 reklamami. Bez wyjątku dla identyfikatorów żadna kampania nie powstawała.
- **Domeny hostingowe łączą obcych.** `blogspot.<kraj>` i `r2.dev` jako „domena rejestrowana” tworzyły w PhreshPhish łańcuch 308 stron różnych marek.
- **Domyślne wartości wtyczek formularzy nie są kluczami afiliacyjnymi.** Przykład: `gform_submission_method=iframe` dawał 108 błędnych połączeń operatora. Teraz te wartości są na liście tła.
- **Tekst zastępczy Meta usuwamy przed porównaniem.** Meta wstawia ten sam tekst w miejsce usuniętych reklam, więc łączył niepowiązane reklamy.
- **Artefakty budowy zbioru.** Wszystkie obrazy oszustw w Purino mają manifest C2PA z tego samego generatora, co wynika ze sposobu budowy zbioru. Limit powszechności zneutralizował tę cechę, ale w małej partii obrazów przepuszczonych przez jedno narzędzie mogłaby potwierdzać błędne połączenia.

### 5.5 Znane błędy i słabe miejsca

| Przypadek | Co się dzieje | Przyczyna |
|---|---|---|
| Wariant bez tytułu, reszta zmieniona | 0/13 dołączeń (fałszywe `new`) | `same_copy` 0.7 jest poniżej progu 0.8 celowo. Podniesienie wagi do 0.85 naprawiało 7/13, ale dołączało 4/6 negatywów z krótkim tytułem. |
| Sama parafraza tekstu | 0/13 | cosinus do oryginału 0.58–0.73, a `near_identical_text` zaczyna się od 0.85; siła rośnie liniowo od progu, więc parafrazy nie przechodzą |
| Duplikaty w korpusie (**naprawione**) | dawniej dodanie kopii odłączało jednego prawdziwego członka kampanii | częstość liczyła duplikaty (wspólne wartości trackera 3/13 → 6/26, rzadkość 0.78 → 0.57). Teraz ponowne przechwycenia tej samej strony (ta sama domena rejestrowana i tytuł) liczą się jako jedno źródło (`dedup_sources = true` w `config/relations.toml`, `ftf/engine/corpus.py`). Grupowanie oryginałów jest identyczne z kopiami i bez nich; test syntetyczny 2026-11-22: `dup_exact` 13/13, `dup_near` 13/13 dołączeń. |
| Pożyczona rzadka wartość u pojedynczego materiału | scalenie dwóch kampanii przez materiał-most w trybie wsadowym | ochrona przed łańcuchowaniem nie tnie mostu, gdy jedna strona to pojedynczy materiał |
| Para na wspólnej platformie hostingowej | jedna prawdziwa para w zbiorze 113 jest połączona tylko subdomeną netlify | gdy netlify trafi na listę platform, para się rozłącza; brakuje rodziny „ten sam plik aplikacji”, która by ją utrzymała |
| Reklamy z jednej strony reklamodawcy w Purino przed zmianą | czułość 0.14 | identyczny tekst na różnych stronach (**ocena:** ten sam operator) wyglądał jak błąd względem etykiety „strona” |

---

## 6. Rozpoznane wzorce kampanii

Poniższe obserwacje pochodzą z 13 materiałów organizatora, ze zbioru 113 i z pivotów infrastrukturalnych. Opisujemy wzorce, a nie treść materiałów. Każdy punkt ma oznaczony status: **zmierzone** (widoczne bezpośrednio w danych) albo **hipoteza**.

### 6.1 Platforma „all-in-one” (AIO): najemcy, właściciele, wspólny prelander

**Zmierzone.** Cztery materiały organizatora (strony w stylu fałszywego artykułu prasowego) ładują ten sam obiekt trackera `window.aio = JSON.parse('…')`. Obiekt ma hierarchię:

- najemca CDN (`/_cdn/production/landing-cdn/<najemca>/<uuid>`);
- właściciel (`campaign.owner_uuid`);
- kampania;
- landing i szablon landingu;
- źródło ruchu;
- dane wizyty.

W danych są dwa układy:

- dwie strony na **różnych domenach** mają tego samego właściciela, kampanię i landing, czyli jedną kampanię wystawioną pod dwoma adresami;
- dwie strony mają **ten sam szablon i tego samego najemcę CDN**, ale **różnych właścicieli i różne kampanie**, i dzielą identyczne pliki graficzne. Ten sam prelander jest więc używany przez dwa konta w jednej instancji platformy.

Dlatego tożsamość kampanii (UUID kampanii) i tożsamość operatora (UUID właściciela) mają w silniku weto przy niezgodności, a szablon jest dowodem tylko na poziomie `tooling`. W zbiorze zewnętrznym obiekt AIO występuje też na niemieckojęzycznym prelanderze. **Ocena:** to platforma sprzedawana wielu klientom, a nie kit jednej grupy.

### 6.2 Instalacje Binom i podobnych trackerów

**Zmierzone.** Strony z trackerem Binom lub Keitaro zostawiają w kodzie znaczniki (`BINOM_*`, `KEITARO*`) i parametry kliknięcia, z których czytamy identyfikator kampanii trackera, landingu i użytkownika. Para materiałów organizatora w dwóch formatach (zapis strony i przechwycenie) ma wspólną kampanię Binom. Jedna strona ze zbioru zewnętrznego (chorwacki prelander kryptowalutowy) ładuje ten sam niepubliczny host trackera co materiał organizatora. W etykietach zbioru 113 oznaczyliśmy je jako tego samego operatora i inną kampanię. Wspólny host zaplecza jest w silniku dowodem poziomu `operator` (`shared_backend_host`).

### 6.3 Domeny rejestrowane tuż przed użyciem i rejestracje partiami

**Zmierzone (RDAP, Certificate Transparency).** Kilka domen z materiałów organizatora zarejestrowano dzień przed datą zrzutu ekranu albo tego samego dnia. Pierwszy certyfikat TLS wystawiono tego samego dnia co rejestrację. Pivot od jednego materiału (identyczny tytuł strony „Poland Invest Summit”, te same dwa hosty plików na netlify, te same serwery nazw i rejestrator) dał partię 32 domen o sylabicznych nazwach, z których 30 jest w `.life`. Trzydzieści z nich zarejestrowano tego samego dnia w ciągu **41 minut** (11:38–12:19 UTC), a domenę-ziarno minutę wcześniej. Łącznie pivoty od materiałów organizatora dały **86 domen pokrewnych** w 7 klastrach o różnej pewności.

W silniku czas rejestracji (`registration_batch`) i rejestrator z NS (`registrar_ns`) są **tylko potwierdzające**. Rejestracja w tej samej godzinie u popularnego rejestratora może być przypadkiem. Wspólny rejestrator i NS zdarzają się często.

### 6.4 Białe strony cloakera

**Zmierzone na materiałach organizatora.** W jednym zgłoszeniu ta sama domena serwuje trzy różne strony: prelander udający serwis informacyjny, stronę oferty z formularzem oraz neutralny „portal analiz produkcji medialnej”. Trzecia strona nie ma z dwiema pierwszymi nic wspólnego poza domeną: ani tekstu, ani struktury, ani identyfikatorów trackera. Silnik łączy ją z kampanią wyłącznie przez wspólną domenę (`shared_domain`) i tak to opisuje w wyjaśnieniu.

**Zmierzone na zbiorze zewnętrznym.** Pivot po hoście plików rodziny „Poland Invest Summit” dał 18 innych domen, które w skanach urlscan pokazują angielski blog podróżniczy o identycznym tytule. Te strony mają ten sam host plików na netlify i ten sam schemat ciasteczek (identyfikator kliknięcia trackera) co strony oszustwa, ale inne serwery nazw. Obiekt trackera AIO ma też pola domeny i strumienia cloakera (`cl_domain`, `cl_sid`), które zapisujemy jako cechy operatora. **Hipoteza:** to „białe strony”, czyli wersje pokazywane ruchowi, który cloaker uznał za niechciany, z tej samej konfiguracji cloakera. W zbiorze 113 oznaczyliśmy ten związek jako niepewny. Nie sprawdziliśmy, czy te same domeny w innym czasie lub dla innego odwiedzającego serwowały oszustwo.

### 6.5 Ta sama kreacja na jednorazowych stronach reklamodawców

**Zmierzone (Meta Ad Library, 351 reklam, 139 stron).** Ta sama kreacja (identyczny tekst w obrazie, niemal identyczny obraz) pojawia się na wielu stronach reklamodawców, które mają po 1–3 reklamy. 88 ze 139 stron ma jedną reklamę w próbce. 4 nazwy stron mieszają w jednej nazwie litery łacińskie i cyrylicę. To typowy zabieg z homoglifami, który utrudnia wyszukiwanie po nazwie. W Purino ten sam wzorzec widać jako identyczny tekst na wielu stronach z kolejnymi numerami w nazwie. Dlatego `creative_text` (4-gramy słów z OCR kreacji, co najmniej 3 wspólne) i `reused_image` są wyłączone z limitu powszechności: masowe ponowne użycie jest sygnałem. W przebiegu na żywo `creative_text` połączył strony jednej przynęty „porad giełdowych”, nie łącząc ich z prawdziwą stroną brokera, pod którą się podszywały (**ocena** na podstawie przeglądu przykładów).

### 6.6 Klony serwisów informacyjnych

**Zmierzone.** Fałszywe artykuły kopiują favicon, a często także style CSS i obrazy serwisu, pod który się podszywają. W zbiorze zewnętrznym jest rodzina 9 stron udających serwis telewizji informacyjnej, zbudowanych jako ta sama aplikacja (pliki budowy o tym samym schemacie nazw) na domenach `.eu`, na adresach IP tych samych dostawców hostingu. Jest też para stron z „bramką wieku” podszywającą się pod portal informacyjny. Wspólny favicon mówi więc „imituje tę samą markę”, a nie „ten sam kit”, i dlatego `brand_favicon` jest tylko potwierdzający. Prawdziwe strony tych serwisów są w zbiorze 113 jako negatywy i żadna nie trafiła do grupy z oszustwem.

### 6.7 Edytowane „dowody wypłaty” używane w różnych kampaniach

**Zmierzone.** Ten sam zrzut ekranu „wypłaty” z aplikacji bankowej, z drobnymi zmianami (pHash 6, dHash 2), występuje na stronach dwóch różnych kampanii organizatora. Takie obrazy wskazują na wspólne zaplecze produkcji treści, nawet gdy reszta się różni. Służy temu rodzina `reused_image` (poziom `tooling`, waga 0.9). Na 717 kandydujących parach obrazów z różnych materiałów organizatora, z 19 parami prawdziwymi oznaczonymi ręcznie, filtr rozmiaru i entropii z regułą pHash ≤ 12 i dHash ≤ 12 dał 18/19 trafień i 0 fałszywych. Dodanie dopasowania punktów ORB (co najmniej 40 zgodnych) dało 19/19 i 0 fałszywych, ale tego wariantu nie ma w silniku. Bez filtra większość fałszywych dopasowań dawały małe awatary i płaskie banery.

### 6.8 Ścieżka zaplecza `/api/v1/trigger/field/{uuid}/` (trop, nie ustalenie)

**Zmierzone:** strony z platformą AIO wywołują ścieżkę `/api/v1/trigger/field/<uuid>/` wraz z zasobami `aio-static/sdk/`. **Hipoteza do weryfikacji:** ścieżka przypomina wskaźnik opublikowany przez Infoblox. Nie potwierdziliśmy tożsamości infrastruktury. Traktujemy to wyłącznie jako trop dla analityka, a w silniku jest to zwykła cecha kształtu żądań (`backend_shape`, poziom `tooling`).

### 6.9 Inne obserwacje z pivotów

**Zmierzone.**

- Fałszywe strony sklepu z aplikacjami z grami hazardowymi (PWA) na wspólnym CDN; dwie z nich mają ten sam piksel Meta.
- Sklepy z suplementami na wspólnym zapleczu zamówień (21 domen w jednym klastrze).
- Rodzina polskojęzycznych stron rejestracji „platformy tradingowej z AI” o tym samym zestawie funkcji JS i schemacie ciasteczek `<marka>_cid`, z anglojęzycznymi odpowiednikami na wspólnym adresie IP.

**Ocena:** wspólne zaplecze zamówień to raczej sieć CPA niż jeden operator, dlatego w zbiorze 113 ma etykietę niepewną.

---

## 7. Przydatne źródła metadanych

| Źródło | Co daje | Co działało | Co nie działało lub ograniczenia |
|---|---|---|---|
| RDAP | data rejestracji, rejestrator, NS, statusy | serwer rejestru wybierany bezpośrednio z pliku bootstrap IANA (`data.iana.org/rdap/dns.json`): 16/16 odpowiedzi 200 na próbce domen. Pośrednik `rdap.org` przy pierwszej próbie odrzucił 5 z 16 zapytań błędem limitu (Cloudflare 1015) | część rejestrów ogranicza częstotliwość zapytań (429), co wymaga odczekania; niektóre TLD nie mają RDAP |
| Certificate Transparency: crt.sh | pierwszy certyfikat, nazwy w certyfikatach (subdomeny); **wspólny certyfikat** (kilka naszych domen w jednym SAN) i **partia wystawień** (ten sam wystawca w oknie 10 minut) | czas pierwszego certyfikatu potwierdzał „rejestrację tuż przed użyciem”; `ftf/enrich/ct.py` daje cechy `cert_san_shared` (identyfikator operatora) i `cert_batch` (tylko potwierdza), włączane `python -m ftf.run … --ct-live` (wysyłane są tylko domeny rejestrowane, odpowiedzi w `data/ct_cache.json`) | bez klucza (`crt.sh/?q=…&output=json`), ale wolne i często 502 pod obciążeniem; zapasowo Cert Spotter (SSLMate, 100 zapytań/h bez opłat). Pułapka: certyfikaty Cloudflare Universal SSL i hostingu wspólnego mają w SAN obcych klientów, więc je odfiltrowujemy |
| urlscan.io (wyszukiwanie publiczne) | archiwalne skany: DOM, żądania, IP, tytuł | wyszukiwanie po tytule strony i po hoście plików dało większość zbioru zewnętrznego i klaster 32 domen | **od 2026-05-04 API wyników (`/api/v1/result/`, `/dom/`, `/responses/`) wymaga klucza API**; darmowe konto daje 1000 wyszukiwań i 5000 publicznych skanów dziennie, wyszukiwanie podobieństwa jest płatne. Bez konta wyszukiwanie obejmuje tylko ok. 30 ostatnich dni: 21.11.2026 domeny z materiałów zebranych przed ok. 22.10 już się nie wyszukiwały; publiczna strona wyniku (`/result/<id>/`) jest dostępna i zawiera listę żądań. Wyszukiwanie z symbolami wieloznacznymi w `page.url` jest blokowane. Z kluczem warto dodać pivoty `hash:` po SHA-256 plików kitu, które już liczymy (`asset_sha256`) |
| Lista ostrzeżeń CERT Polska (`hole.cert.pl/domains/v2/domains.json`) | domeny uznane za oszustwa, data wpisu (`InsertDate`) i usunięcia | bez klucza; z niej zbudowaliśmy polski korpus skanów urlscan (`eval/collect_urlscan_pl.py`, `eval/datasets_urlscan.md`: 126 630 wpisów) | od 2025-06-01 działa tylko wersja v2: retencja 6 miesięcy, pola `RegisterPositionId, DomainAddress, InsertDate, DeleteDate`, bez kategorii i adresu URL. Domeny dodane w tej samej minucie często pochodzą z jednego zgłoszenia, więc lista nadaje się też do szukania rodzeństwa domen o tym samym rdzeniu |
| DNS (resolver publiczny) | A, NS, MX, TXT, SOA | serwery nazw jako cecha potwierdzająca | adresy za Cloudflare nic nie mówią (filtrujemy zakresy anycast) |
| Pasywny DNS (opcje, niewdrożone) | historia adresów IP domeny i domeny widziane na jednym IP: z martwej domeny robi rodzeństwo hostowane razem | mnemonic (`api.mnemonic.no/pdns/v3/<nazwa-lub-IP>`) odpowiada bez klucza (sprawdzone, dane TLP:WHITE); RIPEstat (`stat.ripe.net`, bez klucza) daje ASN i prefiks adresu serwera | mnemonic: dzienny limit dla zapytań anonimowych, użycie niekomercyjne/badawcze; CIRCL pDNS wymaga zweryfikowanego konta (kilka dni); Validin: bardzo mały darmowy limit i warunki komercyjne. Rekomendacja: cecha tylko potwierdzająca (wspólny niepubliczny IP w oknie ±14 dni), z filtrem dużych hostingów |
| Wayback Machine (CDX) | historia adresów domeny | pomocnicze | krótko żyjące domeny oszustw zwykle nie mają kopii |
| Biblioteka reklam Meta, interfejs WWW | identyfikator reklamy i strony, tekst, CTA, adres docelowy, kreacje | czytamy JSON osadzony w stronie i odpowiedzi GraphQL paginacji w przeglądarce bez logowania (Playwright); 2 przebiegi, 26 zapytań, PL, 351 reklam | zwykłe zapytanie HTTP dostaje 403 z wyzwaniem JS; adresy kreacji na CDN wygasają po kilku dniach, więc media trzeba pobrać w tym samym przebiegu |
| Oficjalne Meta Ad Library API | metadane reklam | – | wymaga tokenu dewelopera z potwierdzoną tożsamością i akceptacją warunków Ad Library API (token bez tego kroku dostaje błąd uprawnień, kod 10 / 2332002). Według dokumentacji nie zwraca adresu docelowego ani mediów, więc nie zastępuje interfejsu WWW, ale jest drogą zgodną z regulaminem Meta i daje pola beneficjenta i płatnika dla reklam w UE |
| Odwrotne wyszukiwanie pikseli i identyfikatorów analityki | wszystkie domeny z tym samym pikselem | – | nie znaleźliśmy darmowego źródła; pivot po pikselu działa tylko w obrębie własnego korpusu |
| Metadane plików (C2PA, EXIF, XMP) | generator AI, oprogramowanie edycyjne | cecha potwierdzająca | zbiory publiczne mogą mieć artefakty z własnego potoku przetwarzania (Purino) |

---

## 8. Ograniczenia i dalsze kroki

**Ograniczenia.**

- **Mało danych z etykietami.** Wynik na 113 materiałach to wynik na zbiorze strojenia. Na 13 materiałach mierzymy spójność, a nie dokładność.
- **Próg jest jeden dla wszystkich poziomów i dobrany ręcznie.** Nie jest skalibrowany jako prawdopodobieństwo. Waga 0.8 oznacza „wystarczający dowód według naszych reguł”, a nie „80% pewności”.
- **Rzadkość zależy od korpusu.** Dodanie duplikatów obniża wagę wspólnych wartości (5.5). Na bardzo małym korpusie każda wartość wspólna dla dwóch materiałów ma pełną rzadkość.
- **Parafrazy tekstu i reklamy bez tytułu nie są łączone,** jeśli nie ma innych dowodów.
- **Pojedynczy materiał z pożyczonym identyfikatorem** może połączyć dwie kampanie w trybie wsadowym. Ochrona przed łańcuchowaniem tego nie łapie.
- **Kreacje wideo i OCR są wolne.** Przebieg z `--no-video` pomija analizę wideo.
- **Spójne składowe są przechodnie.** Grupa może zawierać pary, które nie mają bezpośredniej krawędzi. Raport pokazuje każdą krawędź osobno, żeby to było widać.
- **Lista tła pochodzi z anglojęzycznych stron PhreshPhish.** Polskie serwisy mają inne powszechne wartości.

**Dalsze kroki, uszeregowane według spodziewanej wartości.**

1. Etykiety kampanii od NASK na większym zbiorze (SFERA), żeby skalibrować próg i wagi, na przykład metodą EM jak w Splink, zamiast ręcznie.
2. Częstość liczona po klastrach duplikatów stron, a nie po materiałach.
3. Siła podobieństwa tekstu jako funkcja schodkowa powyżej progu, żeby parafrazy z cosinusem 0.65–0.85 mogły wzmacniać połączenie. Niepowiązane pary w próbce sięgają cosinusa 0.14, więc jest margines.
4. Lista tła z polskich niezłośliwych stron.
5. Rodzina „ten sam plik aplikacji JS” (hash po normalizacji) dla stron na hostingu wielodostępnym.
6. Okresowe przebiegi biblioteki reklam (`--every 6h`) z rejestrem kampanii jako źródło sygnałów o nowych reklamach znanych kampanii.

---

## 9. Biblioteki, zbiory, usługi i źródła pomysłów

### 9.1 Biblioteki

| Biblioteka | Licencja | Do czego |
|---|---|---|
| beautifulsoup4 | MIT | parsowanie HTML |
| lxml | BSD-3-Clause | parser dla BeautifulSoup |
| py-tlsh | Apache-2.0 | TLSH znormalizowanego HTML |
| ppdeep | Apache-2.0 | ssdeep (hash rozmyty) HTML, CSS i JS |
| Pillow | MIT-CMU (HPND) | dekodowanie obrazów |
| ImageHash | BSD-2-Clause | pHash, dHash |
| NumPy | BSD-3-Clause | obliczenia na obrazach i klatkach |
| SciPy | BSD-3-Clause | DCT w pHash |
| PyWavelets | MIT | zależność ImageHash |
| FastAPI | MIT | API |
| Uvicorn | BSD-3-Clause | serwer API |
| python-multipart | Apache-2.0 | przesyłanie plików w API |
| Pydantic | MIT | modele danych (`ftf/models/`) |
| SQLAlchemy | MIT | baza materiałów i przebiegów (SQLite domyślnie) |
| psycopg[binary] (opcjonalnie, `.[postgres]`) | LGPL-3.0 | wspólna baza Postgres/Supabase |
| Playwright (opcjonalnie, `.[discover]`) | Apache-2.0; przeglądarka Chromium pobierana przez `playwright install chromium` ma licencję BSD-3-Clause z komponentami na innych wolnych licencjach | headless Chromium tylko do interfejsu biblioteki reklam Meta; strony docelowe reklam nie są nim otwierane |
| pyarrow (opcjonalnie, `.[datasets]`) | Apache-2.0 | odczyt zbiorów parquet |
| opencv-contrib-python-headless (opcjonalnie, `.[vision]`) | Apache-2.0 (kaskady Haara z pakietu: Intel License Agreement, BSD-podobna) | twarze (Haar, LBPH) i logotypy (SIFT, RANSAC); bez sieci neuronowych |
| Streamlit (opcjonalnie, `.[demo]`) | Apache-2.0 | interfejs demo dla jury (`app/`) |
| httpx | BSD-3-Clause | klient API w interfejsie Streamlit, testy |
| Cytoscape.js (dołączony plik `ftf/web/vendor/cytoscape.min.js`) | MIT | graf w interfejsie wbudowanym, działa bez sieci |
| pytest, ruff, import-linter, ty, pre-commit (`.[dev]`) | MIT / Apache-2.0 / BSD-2-Clause | testy i bramki jakości |
| scikit-learn (tylko `eval/benchmark.py`, nie jest zależnością pakietu) | BSD-3-Clause | metody bazowe w porównaniu (aglomeracja tekstu, Drew & Moore) |
| Tesseract (program) | Apache-2.0 | OCR pol+eng |
| Modele Tesseract `pol`, `eng` (`tesseract-lang` / `tesseract-ocr-pol`, z repozytorium tessdata) | Apache-2.0 | modele LSTM rozpoznawania znaków; jedyne wytrenowane modele w ścieżce domyślnej, działają lokalnie |
| FFmpeg (program) | LGPL-2.1+ / GPL | dekodowanie wideo i audio, uruchamiany jako osobny proces |
| Chromaprint `fpcalc` (program) | LGPL-2.1+ (biblioteka), program `fpcalc` MIT | odcisk dźwięku ścieżek audio reklam (`ftf/extractor/audio.py`); bez niego audio jest pomijane |
| librsvg `rsvg-convert` (program) | LGPL-2.1+ | rasteryzacja SVG (logotypy) do pHash; zapasowo cairosvg (LGPL-3.0), inaczej SVG pominięte |
| pystempel | licencja niestandardowa (PyPI: „Other/Proprietary”) | **odrzucony**: stemming polski nie zmienił wyników na żadnym zbiorze, a licencja jest niejasna; zostało własne obcinanie końcówek `ftf/narrative.stem`, wyłączone (`text_stemming = false`) |

Ścieżka domyślna nie używa sieci neuronowych ani zdalnych modeli językowych: cechy liczy kod klasyczny, a podobieństwo jawne wagi. Dwie zdalne funkcje są **opcjonalne i domyślnie wyłączone** (sekcja 9.3a).

### 9.2 Zbiory danych (nie są dołączone do repozytorium)

| Zbiór | Licencja lub warunki | Użycie |
|---|---|---|
| PhreshPhish (`phreshphish-anon/phreshphish`, arXiv 2507.10854) | CC BY 4.0, do badań nad phishingiem | lista tła (strony niezłośliwe), pomiar fałszywych połączeń |
| Purino scam-ads-detection-dataset | MIT | reklamy bez stron docelowych |
| NetLab UFRJ, bazy oszukańczych reklam | bez licencji SPDX; README pozwala na niekomercyjne użycie w nauczaniu i badaniach | tożsamość reklamodawcy na skali |
| Phishpedia, DynaPD, kolekcje kitów phishingowych | – | **nie użyte**: 18 GB albo działające kity do kradzieży danych logowania |
| Baza referencyjna osób i marek (`reference/`, w repozytorium; 120 plików używanych przy rozpoznawaniu) | zdjęcia i logotypy z Wikimedia Commons; autor i licencja **każdego pliku osobno** w `reference/ATTRIBUTION.md` i `reference/manifest.json` (adres, autor, licencja, adres licencji). Stan 2026-11-22: 133 pliki (115 zdjęć osób, 18 logotypów): domena publiczna 34, CC BY-SA 4.0 26, CC BY 4.0 20, CC BY 2.0 13, CC BY 3.0 PL 11, CC BY-SA 2.0 10, CC BY-SA 3.0 7, CC BY 3.0 4, CC0 4, pozostałe CC BY / CC BY-SA 4 | identyfikacja osób i logotypów (`ftf/extractor/identify.py`); odtwarzana skryptem `scripts/build_reference.py`. Logotypy są znakami towarowymi właścicieli: używamy ich wyłącznie do rozpoznania podszywania się |
| Lista ostrzeżeń CERT Polska | „może być używana przez każdego użytkownika w dowolnym celu” (cert.pl/en/warning-list) | źródło domen do polskiego korpusu skanów urlscan (`eval/datasets_urlscan.md`) |

### 9.3 Usługi zewnętrzne

Wszystkie usługi poniżej są opcjonalne: analiza materiałów z dysku, grupowanie, wyjaśnienia, przypisanie nowego materiału i interfejs działają **bez sieci i bez żadnych kluczy** (testy `pytest` przechodzą offline). Kluczy nie dołączamy do repozytorium; trzymamy je w `.env`.

| Usługa | Klucz | Jak włączyć | Co wysyłamy | Ograniczenia |
|---|---|---|---|---|
| RDAP (rejestry domen, bootstrap IANA) | nie | `ftf.pipeline --rdap-live` (cache `data/rdap_cache.json`), `--rdap-offline` tylko z cache | tylko domeny rejestrowane | limity częstotliwości części rejestrów (429), część TLD bez RDAP |
| crt.sh (Certificate Transparency), zapasowo Cert Spotter | nie | `ftf.run build/assign … --ct-live` (cache `data/ct_cache.json`), `--ct-offline` | tylko domeny rejestrowane | wolne, 502 pod obciążeniem; Cert Spotter 100 zapytań/h |
| urlscan.io | wyszukiwanie publiczne bez klucza; **API wyników od 2026-05-04 tylko z kluczem** (darmowe konto) | skrypty zbierania zbiorów w `eval/` | zapytania o tytuł, host, domenę | bez konta ok. 30 dni wstecz; darmowe konto 1000 wyszukiwań/dzień |
| Lista ostrzeżeń CERT Polska v2 | nie | `eval/collect_urlscan_pl.py` | nic (pobranie pliku) | retencja 6 miesięcy |
| Biblioteka reklam Meta, interfejs WWW | nie | `.[discover]` + `playwright install chromium`; `python -m ftf.discover.run_once`, `POST /api/discover`, przycisk w interfejsie | słowa kluczowe wyszukiwania | Meta może zablokować sesję (wtedy przebieg kończy się bez ponawiania); adresy kreacji wygasają po kilku dniach; automatyczne odczytywanie należy przed wdrożeniem uzgodnić z warunkami Meta. Oficjalne Ad Library API wymaga tokenu z potwierdzoną tożsamością i nie zwraca adresów docelowych |
| Publiczny resolver DNS, Wayback Machine CDX | nie | analizy pomocnicze | domeny | Wayback: blokady przy intensywnym użyciu |

### 9.3a Zdalne modele: sprawdzone i odrzucone

Narzędzie działa w całości lokalnie, bez kluczy i bez wysyłania materiałów. Dwie funkcje oparte na zdalnym modelu (OpenAI Decisions API) zbudowaliśmy, zmierzyliśmy i usunęliśmy:

- **Druga opinia dla par granicznych.** Model dostawał tylko „ustalone fakty” silnika (nazwy, tytuły, domeny, wspólne dowody) dla par kampanii o wadze w strefie granicznej i mógł jedynie dodać połączenie. Na publicznych parach złotego zbioru F1 kampanii 0,951 → 0,961 (dev) i 0,962 → 0,972 (walidacja), czyli 1–2 pary; etykiety złotego zbioru też tworzył model językowy, więc zysk jest raczej zawyżony.
- **Nazwanie twarzy zdalnym modelem wizyjnym** (weryfikacja osoby wymienionej w tekście): precyzja 1,00 i pełność 0,71 na zdjęciach testowych, ale otwarta identyfikacja myliła znane osoby (np. Zełenski jako Duda z p = 1,00).

Powód odrzucenia: jury ma uruchamiać narzędzie bez kluczy, a materiały organizatora nie powinny opuszczać komputera; zysk nie uzasadnia tej zależności. Osoby rozpoznajemy po nazwisku w tekście i OCR oraz lokalnie, klasycznymi metodami (`ftf/extractor/face_match.py`).

### 9.4 Źródła pomysłów (bez kopiowania kodu)

| Źródło | Co przejęliśmy |
|---|---|
| Fellegi i Sunter (1969), *A Theory for Record Linkage*; Splink (UK Ministry of Justice) | wagi zgodności zależne od częstości wartości, waga niezgodności jako dowód przeciw |
| Ledgerhound | typowane relacje z wagami, relacje tylko potwierdzające, premia za różnorodność, pewność grupy jako waga na członka, stałe identyfikatory kampanii między przebiegami |
| MISP | limit nadkorelacji (wartość w zbyt wielu zdarzeniach nie koreluje) |
| Lookyloo / har2tree (CIRCL) | wyciąganie identyfikatorów analityki i kluczy captcha z HAR i HTML |
| Darla | szkielet DOM odporny na rotację klas i tekstu, „kształt żądań” strony |
| dnstwist | normalizacja odległości TLSH do podobieństwa |
| Bijmans i in., *Catching Phishers by Their Bait*, USENIX Security 2021 | rzadkie ścieżki plików jako odcisk kitu |
| Meta ThreatExchange PDQ | porównywanie obrazów hashem percepcyjnym z progiem Hamminga i filtrem jakości obrazu |
| Infoblox (raporty o algorytmicznie generowanych domenach i systemach dystrybucji ruchu) | kształt nazwy domeny jako cecha |
| Mozo (2026) | wartości parametrów śledzących w linku reklamy jako odcisk operatora |
| Silnik deduplikacji ogłoszeń przetargowych (Asystent AI, wcześniejsza praca autora) | mocny klucz liczy się tylko z niezależnym potwierdzeniem, „miękki bliźniak” tekstu, reprezentant grupy, najsłabsze ogniwo, zapis powodu odrzucenia pary; złoty zbiór par z dwoma etykietującymi i rundami dev/walidacja/test |

Wszystkie powyższe są źródłami idei. Licencje ich kodu nie mają zastosowania, bo nic z niego nie przenieśliśmy.
