# Follow the Fake

Narzędzie łączy pojedyncze podejrzane reklamy i strony docelowe w kampanie oszustw na podstawie wspólnych śladów: treści, warstwy wizualnej, kodu strony i publicznych metadanych infrastruktury. Każde połączenie ma rozpisane przesłanki. Projekt powstał na HackNation 2026, zadanie NASK „Kolekcjoner fejków”.

- Metodyka, wyniki i rozpoznane wzorce kampanii (dla jury): [docs/METHODOLOGY.md](docs/METHODOLOGY.md)
- Przepływ danych przez etapy: [docs/DATA_FLOW.md](docs/DATA_FLOW.md)
- API dla interfejsu: [docs/API.md](docs/API.md), interaktywnie pod `/docs` po uruchomieniu
- Interfejsy: wbudowany w API ([ftf/web/](ftf/web/), pod `/`) i Streamlit ([app/](app/)); przykładowe odpowiedzi API: [frontend/fixtures/](frontend/fixtures/)
- Wagi i rodziny dowodów (jedno miejsce strojenia): [config/relations.toml](config/relations.toml), czyli model domyślny z 33 rodzinami; pełny model z 40 rodzinami jest w [config/relations_full.toml](config/relations_full.toml) (porównanie w `docs/METHODOLOGY.md`, 5.3a)

- Lista wymagań zadania z dowodem spełnienia każdego: [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)
- Grupowanie krok po kroku: [docs/CLUSTERING.md](docs/CLUSTERING.md), scenariusz pokazu: [docs/DEMO.md](docs/DEMO.md)

## Instalacja

Wymagania: Python 3.11+ (testowane na 3.13), macOS lub Linux. Bez kluczy API i bez sieci działa wszystko poza wyszukiwaniem w bibliotece reklam Meta, opcjonalnym wzbogacaniem (RDAP, crt.sh) i opcjonalnym otwarciem wklejonego adresu (`fetch=true`).

### 1. Środowisko i pakiet

```bash
# z uv (zalecane)
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -c requirements.lock -e ".[dev,demo]"

# albo zwykłym pip
python3 -m venv .venv
.venv/bin/pip install -c requirements.lock -e ".[dev,demo]"
```

Dodatki (`extras`) instaluje się tak samo, np. `-e ".[dev,demo,vision,discover]"`:

| Dodatek | Co włącza | Bez niego |
|---|---|---|
| *(rdzeń)* | ekstrakcja, graf dowodów, wyjaśnienia, API i wbudowany interfejs pod `/` | – |
| `dev` | pytest, httpx, ruff, import-linter, ty, pre-commit | brak testów i bramek jakości |
| `demo` | Streamlit 1.54.0 (`app/streamlit_app.py`) | zostaje wbudowany interfejs pod `http://localhost:8000/` |
| `vision` | OpenCV contrib: twarze i logotypy z bazy referencyjnej | cechy `person_face`, `brand_logo` nie powstają |
| `discover` | Playwright: wyszukiwanie w bibliotece reklam Meta | brak wyszukiwania i harmonogramu |
| `datasets` | pyarrow: adaptery zbiorów publicznych (parquet) | brak `ftf/adapters` na parquet |
| `postgres` | psycopg: wspólna baza Postgres/Supabase | baza SQLite w `data/ftf.db` |

`requirements.lock` zawiera dokładne, przetestowane wersje wszystkich zależności (instalacja z `-c requirements.lock`). Nie instaluj `opencv-python-headless` obok `opencv-contrib-python-headless`: oba nadpisują moduł `cv2`.

Bez dostępu do PyPI: `uv pip install --offline …` instaluje z lokalnej pamięci podręcznej uv, a obraz Dockera przyjmuje lustro (`PIP_INDEX_URL`) albo lokalny `wheelhouse/` (`OFFLINE_WHEELS=1`, niżej w sekcji Docker).

### 2. Programy systemowe

| Program | Do czego | macOS (Homebrew) | Debian/Ubuntu |
|---|---|---|---|
| Tesseract + modele `pol`, `eng` | OCR zrzutów, kreacji i napisów w wideo | `brew install tesseract tesseract-lang` | `apt install tesseract-ocr tesseract-ocr-pol tesseract-ocr-eng` |
| FFmpeg | klatki i dźwięk z wideo | `brew install ffmpeg` | `apt install ffmpeg` |
| Chromaprint (`fpcalc`) | odcisk dźwięku reklam wideo | `brew install chromaprint` | `apt install libchromaprint-tools` |
| librsvg (`rsvg-convert`) | rasteryzacja logotypów SVG | `brew install librsvg` | `apt install librsvg2-bin` |
| Chromium dla Playwright (tylko `discover`) | biblioteka reklam Meta | `.venv/bin/python -m playwright install chromium` | `.venv/bin/python -m playwright install --with-deps chromium` |

Każdy z nich jest opcjonalny: gdy go brak, odpowiednia cecha jest pomijana, a analiza idzie dalej (`--no-video` wyłącza wideo jawnie). Baza referencyjna osób i marek jest w repozytorium i w obrazie Dockera (`reference/`: 38 zdjęć 9 osób, 64 zdjęcia innych osób publicznych jako tło, 18 logotypów; autor i licencja każdego pliku w `reference/ATTRIBUTION.md`). `.venv/bin/python scripts/build_reference.py` odtwarza ją od nowa z Wikimedia Commons do `data/reference/`, która ma wtedy pierwszeństwo.

### 3. Sprawdzenie

```bash
.venv/bin/python -m pytest -q          # ok. 200 testów na syntetycznych materiałach, offline
.venv/bin/python -m ftf.pipeline --data tests/fixtures/materials --database none --no-video
```

### 4. Konfiguracja

- `config/relations.toml`: rodziny dowodów, wagi, progi (jedno miejsce strojenia).
- Zmienne środowiskowe: `FTF_RUNS_DIR` (przebiegi, domyślnie `./runs`), `FTF_ALLOWED_ROOTS` (foldery, z których API może czytać), `FTF_DATABASE_URL` (Postgres zamiast SQLite), `FTF_API_URL` (adres API dla Streamlit). Żadne klucze API nie są potrzebne.

## Uruchomienie

```bash
# 1) cała analiza na materiałach (folder tylko do odczytu)
.venv/bin/python -m ftf.pipeline --data /ścieżka/do/materiałów --no-video
#    -> runs/<run_id>/01_ingest ... 06_report, run.json (przepływ danych)

# 2) API i wbudowany interfejs demo
.venv/bin/uvicorn ftf.api:app --reload --port 8000
#    http://localhost:8000/      interfejs: przepływ danych, kampanie, graf, wyjaśnienia, nowy materiał, biblioteka Meta
#    http://localhost:8000/docs  dokumentacja API

# 3) interfejs demo dla jury (Streamlit, cienki klient API z punktu 2)
FTF_API_URL=http://localhost:8000 .venv/bin/streamlit run app/streamlit_app.py
#    http://localhost:8501   scenariusz: docs/DEMO.md
```

### Ocena na nowym zbiorze (dla jury)

Jedno polecenie: baza (materiały już przeanalizowane, np. zbiór przykładowy) i folder nowych materiałów w tym samym układzie co materiały organizatora (każdy folder najwyższego poziomu to materiał; folder z kilkoma zapisami stron daje kilka materiałów).

```bash
.venv/bin/python -I -m ftf.assess --base /ścieżka/do/materiałów_bazowych --new /ścieżka/do/nowych_materiałów \
    --out out/assess --level campaign --no-video
# gotowe rekordy cech zamiast surowych materiałów:
.venv/bin/python -I -m ftf.assess --base-features out/features --new-features DIR --out out/assess
```

- Każdy nowy materiał dostaje decyzję względem kampanii bazy: `attach` (dołącz do kampanii), `ambiguous` (dwie kampanie zbyt blisko siebie, decyzja analityka) albo `new` (nie łączyć z żadną).
- Decyzja dla każdego materiału zapada w korpusie „baza + ten jeden materiał”, więc wynik nie zależy od tego, ile nowych materiałów przyszło naraz (to samo co tryb pojedynczy `eval/stress.py`).
- Nowe materiały powiązane tylko ze sobą wracają jako jedna proponowana grupa (`NEW-01`, …); do tego jednego kroku służy korpus „baza + wszystkie nowe”.
- Pusty, nieczytelny lub uszkodzony materiał nie zatrzymuje oceny: wraca jako `new` z opisem błędu. Dokładne duplikaty są oznaczone w kolumnie `duplicate_of`.
- Wyniki w `--out`: `results.csv` i `results.jsonl` (materiał, decyzja, id kampanii, wynik, wynik drugiej kampanii, proponowana grupa, 3 najważniejsze rodziny dowodów z wartościami, zdanie wyjaśnienia po polsku), `summary.md` (liczby, tabela per kampania, materiały uznane za nowe), `base/graph.json` i `base/report.md` (kampanie bazy). `--level all` ocenia na wszystkich poziomach powiązań.
- Kontrola na zbiorze przykładowym (podział 8 baza / 5 nowe, oczekiwania z `eval/truth.json`): `.venv/bin/python -I eval/assess_split.py --features out/features`; na wariantach syntetycznych: `--synth <wynik eval/synth.py> --variant by_identifiers`.

### Odtworzenie naszych wyników (na materiałach organizatora)

Materiałów organizatora nie ma w repozytorium (regulamin zabrania ich rozpowszechniania), ale jury je ma. Cztery polecenia, ok. 1 minuty, bez sieci i bez kluczy:

```bash
M=/ścieżka/do/do_udostępnienia; W=/tmp/ftf-check
# 1) cechy z surowych materiałów (folder jest tylko czytany)
.venv/bin/python -I -m ftf.extract --data $M --out $W/features --jobs 4 --no-video
# 2) leave-one-out: każdy materiał po kolei usunięty i przypisany z powrotem
.venv/bin/python -I -m ftf.run eval --features $W/features --truth eval/truth.json --rdap-offline --out $W/sample --state $W/state.json
# 3) zbiór syntetyczny: zmienione kopie materiałów z zapisanym oczekiwanym wynikiem (dołącz / nowy)
.venv/bin/python -I eval/synth.py --features $W/features --out $W/synth --seed 7
# 4) test przypisania na tych kopiach
.venv/bin/python -I eval/stress.py --features $W/features --synth $W/synth --variants base --no-batch
```

Oczekiwany wynik (sprawdzone 22.11.2026 na czystych cechach):

| test | wynik |
|---|---|
| leave-one-out, kampania (prawda według identyfikatorów) | 13/13 |
| leave-one-out, kampania (prawda ręczna, `eval/truth.json`) | 12/13; nieznana kampania rozpoznana jako nowa 13/13 |
| zbiór syntetyczny, kampania | 212/240 kopii dołączonych do właściwej kampanii, 36/36 negatywów osobno, **0 błędnych dołączeń** |

Kopie syntetyczne powstają z operacji, które sami wybraliśmy (zmiana domeny, przepisany tekst, usunięte identyfikatory, kopia bez tytułu, przynęty z cudzą wartością). Nie mówią, jak narzędzie zachowa się na zmianach, których nie przewidzieliśmy; dlatego oceniamy też na zbiorze zewnętrznym i na złotym zbiorze par (`docs/METHODOLOGY.md` 5.2–5.3b). Szczegóły metody grupowania: `docs/CLUSTERING.md`.

### Docker

Wymagany Docker z Compose v2 (Docker Desktop albo Docker Engine z BuildKit). Materiały organizatora nie trafiają do obrazu ani do repozytorium: montuje się je w czasie uruchomienia, tylko do odczytu, pod `/materials`.

```bash
# 1) budowa obrazu (jednorazowo; ok. 15 min przy wolnym łączu, obraz ok. 3,9 GB z Chromium, potrzeba ok. 10 GB wolnego miejsca)
#    usługi demo i scheduler używają tego samego obrazu follow-the-fake
docker compose build api

# 2) API + interfejs Streamlit na materiałach organizatora (bez MATERIALS: syntetyczne tests/fixtures/materials)
MATERIALS=/ścieżka/do/materiałów docker compose up -d api demo
curl -s localhost:8000/api/health

# 3) analiza: folder materiałów w kontenerze to zawsze /materials
curl -s -X POST localhost:8000/api/runs -H 'content-type: application/json' -d '{"data":"/materials"}'
#    -> {"id":"<run_id>", ...}; status: curl -s localhost:8000/api/runs/<run_id>
curl -s localhost:8000/api/runs/<run_id>/campaigns
curl -s -X POST localhost:8000/api/runs/<run_id>/assign --form-string 'urls=https://przyklad.example/oferta'

# interfejsy:  http://localhost:8000/ (wbudowany), http://localhost:8501 (Streamlit), http://localhost:8000/docs (API)
docker compose down        # wolumeny runs i data zostają; down -v je usuwa
```

- `api`: API i wbudowany interfejs na porcie 8000. Materiały tylko do odczytu pod `/materials`, przebiegi w wolumenie `runs`, baza i wyniki wyszukiwania w wolumenie `data` (`/app/data`).
- `demo`: interfejs Streamlit na porcie 8501, cienki klient API (`FTF_API_URL=http://api:8000`).
- `scheduler`: co 6 godzin (`DISCOVER_EVERY`, z losowym przesunięciem) przeszukuje bibliotekę reklam Meta (`python -m ftf.discover.run_once --every 6h`) w headless Chromium z obrazu. Gdy Meta zablokuje sesję, kończy pracę zamiast ponawiać. Uruchamia go `docker compose up -d` (wszystkie usługi); znalezione reklamy analizuje się przyciskiem „Analizuj znalezione reklamy” albo przebiegiem na `/app/data/discover/features`.
- Obraz (`python:3.13-slim`, linux/arm64 lub amd64 zależnie od hosta) zawiera rdzeń oraz dodatki `dev`, `discover` (z Chromium), `vision` (`opencv-contrib-python-headless`) i `demo` (Streamlit), bazę referencyjną twarzy i logotypów (`reference/`), a z programów: Tesseract `pol`+`eng`, FFmpeg, `fpcalc` (Chromaprint) i `rsvg-convert`.
- Testy w obrazie: `docker run --rm follow-the-fake python -m pytest -q`.

Parametry budowy (zmienne środowiskowe dla `docker compose build`):

| Zmienna | Domyślnie | Do czego |
|---|---|---|
| `DEBIAN_MIRROR` | `deb.debian.org` | inne lustro Debiana, np. `ftp.de.debian.org`, gdy domyślne (Fastly) jest nieosiągalne |
| `PIP_INDEX_URL` | pypi.org | lustro PyPI (np. firmowe) |
| `OFFLINE_WHEELS` | `0` | `1`: pakiety Pythona tylko z lokalnego `wheelhouse/`, bez sieci |
| `INSTALL_CHROMIUM` | `1` | `0`: bez pobierania Chromium (cdn.playwright.dev); nie działa wtedy tylko wyszukiwanie w bibliotece Meta |

Wariant bez dostępu do PyPI (offline): koła (`wheels`) dla Linuksa buduje się raz, na maszynie z dostępem do PyPI, w tym samym obrazie bazowym co Dockerfile (koła z macOS/Windows nie działają w kontenerze), i przenosi katalog `wheelhouse/` (poza gitem) razem z repozytorium:

```bash
./scripts/build_wheelhouse.sh                        # -> wheelhouse/*.whl dla architektury hosta
PLATFORM=linux/amd64 ./scripts/build_wheelhouse.sh   # koła dla innej architektury
OFFLINE_WHEELS=1 docker compose build api            # pip install --no-index --find-links /wheelhouse
OFFLINE_WHEELS=1 INSTALL_CHROMIUM=0 DEBIAN_MIRROR=ftp.de.debian.org docker compose build api
```

Pakiety systemowe (apt) nadal wymagają lustra Debiana; bez żadnej sieci obraz zbuduje się tylko z warstwą apt już w pamięci podręcznej Dockera.

Stan weryfikacji (22.11.2026, macOS arm64, Docker Desktop 28.5): sprawdzone `docker compose build api` (ścieżka online, PyPI i deb.debian.org), 203 testy w obrazie (z bazą referencyjną pod `/app/reference`), obecność `tesseract` (pol, eng), `ffmpeg`, `fpcalc`, `rsvg-convert`, `cv2.face`, `docker compose up -d api demo`, `/api/health`, przebieg na `tests/fixtures/materials` (oczekiwane kampanie A i B, strona niezwiązana osobno), `/campaigns`, przypisanie URL przez `/assign`, `/ui/` i Streamlit (`/_stcore/health`). Wariant offline: `./scripts/build_wheelhouse.sh` (85 kół, 291 MB, linux/arm64), potem `OFFLINE_WHEELS=1 INSTALL_CHROMIUM=0 docker compose build api` instaluje wszystkie pakiety z `wheelhouse/` bez żadnego pobrania (obraz 2,7 GB), a testy przechodzą w kontenerze z `--network none`; warstwa apt pochodziła wtedy z pamięci podręcznej. Niesprawdzone: obraz linux/amd64, usługa `scheduler` (wymaga sesji w bibliotece Meta) i analiza pełnych materiałów organizatora w kontenerze.

### Demo dla jury (5 minut)

1. „Dane przykładowe” uruchamia analizę 5 syntetycznych stron; widać przepływ przez 6 etapów (wideo jest domyślnie analizowane, „bez wideo” przyspiesza).
2. Kampanie: kliknięcie kampanii pokazuje materiał reprezentatywny, najsłabsze połączenie, oś czasu (przechwycenia i rejestracja domen), miniatury zrzutów i kreacji oraz to, co łączy członków.
3. „Nowe materiały”: wklej podejrzany adres, domenę albo nazwę produktu (domyślnie adres **nie jest otwierany**: liczy się domena, ścieżka i parametry; zaznaczenie „otwórz stronę pod adresem” otwiera go raz w przeglądarce bez interfejsu i zapisuje HTML, HAR i zrzut ekranu), np. `https://zysk-alpha.example/oferta` dla danych przykładowych, albo wgraj folder z kilkoma materiałami. Każdy materiał dostaje decyzję (dołącz / niejednoznaczne / nowa kampania), a nowe materiały powiązane tylko ze sobą wracają jako proponowana nowa kampania z dowodami.

To samo z linii poleceń (`RUN` to identyfikator przebiegu z `GET /api/runs`):

```bash
curl -s -XPOST localhost:8000/api/runs -H 'content-type: application/json' \
     -d '{"data": "/app/tests/fixtures/materials", "keep_registry": false}'
curl -s -XPOST "localhost:8000/api/runs/$RUN/assign" \
     --form-string 'urls=https://zysk-alpha.example/oferta
nowa-domena.example'
curl -s -XPOST "localhost:8000/api/runs/$RUN/assign" \
     -F 'files=@a/page.html;filename=a/page.html' -F 'files=@b/page.html;filename=b/page.html'
```

## Jak grupujemy i jak to wyjaśniamy

Materiały łączy krawędź tylko wtedy, gdy mają konkretne wspólne dowody (identyfikator kampanii, domena, obraz, tekst, kit strony), ważone rzadkością; sprzeczne identyfikatory blokują połączenie (weto). Grupy to spójne składowe grafu. Słabe połączenia, które skleiłyby dwie kampanie, są przecinane: najpierw słabe mosty (Tarjan), potem podział na społeczności (Louvain, rozdzielczość 0.1). Każde połączenie, brak połączenia i przecięcie ma w interfejsie i w `graph.json` status i powód po polsku („dlaczego połączone” / „dlaczego nie”). Złoty zbiór par: F1 kampanii 0.94 (dev) / 0.96 (walidacja), operatora 0.97 / 0.99.

Opis krok po kroku, statusy wyjaśnień i parametry: [docs/CLUSTERING.md](docs/CLUSTERING.md).

## Struktura

```
ftf/
  pipeline.py      etapy analizy i zapis przepływu danych (run.json + artefakty)
  api.py           FastAPI: przebiegi, kampanie, graf, wyjaśnienia, nowe materiały, biblioteka Meta
  web/             wbudowany interfejs (HTML + JS, bez budowania), pod /
  extract.py       materiały -> rekordy cech (ftf/extractor/: HTML, HAR, MHTML, obrazy, OCR, wideo, dźwięk,
                   twarze i logotypy, APK, bezpieczne przyjmowanie plików)
  generic.py       cechy niezależne od kitu: szkielet DOM, kształt żądań, TLSH, identyfikatory, parametry
  graph.py         fasada silnika grafu; kod w engine/: konfiguracja, rzadkość, dowody, grupowanie, przypisanie
  explain.py       wyjaśnienia po polsku: dlaczego połączone, dlaczego nie, co pominięto
  narrative.py     warstwa narracji: kategorie oszustw, techniki perswazji, podszywane marki i osoby
  results.py       wspólny format wyników (graph.json, raport, dataset.csv)
  assess.py        ocena folderu nowych materiałów względem bazy
  capture.py       otwarcie wklejonego adresu na żądanie (tylko z fetch=true)
  run.py           CLI: build / eval / assign
  models/          modele Pydantic: rekord cech, przebieg, etap, materiał, kampania
  storage/         baza danych: port repozytorium i implementacja SQL (SQLite / Postgres)
  enrich/          RDAP i certyfikaty (crt.sh)
  discover/        wyszukiwanie w bibliotece reklam Meta i cykliczne uruchamianie
  intake/          zgłoszenia z X (bot)
  adapters/        konwersja zbiorów publicznych do rekordów (testy na skali)
app/               interfejs Streamlit (cienki klient API)
config/
  relations.toml   rodziny dowodów, wagi, progi
  labels_pl.toml   polskie nazwy rodzin i cech w wyjaśnieniach
  background/      wartości powszechne na zwykłych stronach (lista tła)
reference/         baza referencyjna twarzy i logotypów (Wikimedia Commons, licencje w ATTRIBUTION.md)
eval/              oceny: prawda, złoty zbiór par, testy zewnętrzne, warianty syntetyczne, zbiory publiczne
tests/             testy na syntetycznych materiałach (.example)
frontend/fixtures/ przykładowe odpowiedzi API
```

## Linia poleceń

| Polecenie | Co robi |
|---|---|
| `python -m ftf.pipeline --data DIR [--rdap FILE]` | pełna analiza z zapisem etapów |
| `python -m ftf.pipeline --features DIR` | analiza gotowych rekordów (np. z crawlera) |
| `python -m ftf.extract --data DIR --out FEATURES` | tylko ekstrakcja cech |
| `python -m ftf.run build --features FEATURES --out OUT` | tylko graf i grupy |
| `python -m ftf.run eval --features FEATURES --truth eval/truth.json` | ocena: wyjmowanie po jednym materiale i po całej kampanii |
| `python -m ftf.run assign --features FEATURES --item ID` | przypisanie jednego materiału względem reszty |
| `python -I -m ftf.assess --base DIR --new DIR --out OUT` | ocena folderu nowych materiałów względem bazy (sekcja „Ocena na nowym zbiorze”) |
| `python -I -m ftf.capture URL OUT_DIR` | otwiera jeden adres w Chromium bez interfejsu i zapisuje HTML, HAR i zrzut ekranu jako zwykły materiał (tylko publiczne adresy, bez pobierania plików) |
| `python -m ftf.discover.run_once --keyword K --every 6h [--base-features DIR]` | cykliczne wyszukiwanie w bibliotece reklam Meta (wymaga `.[discover]` i `playwright install chromium`); z `--base-features` nowe reklamy są porównywane z już przeanalizowanym korpusem i raport wymienia te, które dołączyły do znanych kampanii |

## Baza danych

Każdy przebieg zapisuje do bazy materiały (z pełnym rekordem cech i źródłem: `organizer`, `meta_ad`, `x_post`, `upload`), sam przebieg z etapami oraz grupy, które opublikował na każdym poziomie. Materiał widziany w wielu przebiegach to jeden wiersz z historią kampanii, więc kampanie zbierają się w czasie.

- **Lokalnie:** SQLite w `data/ftf.db`, tworzona automatycznie.
- **Wspólnie (Supabase/Postgres):** `FTF_DATABASE_URL=postgresql+psycopg://…` oraz `pip install -e ".[postgres]"`. Schemat jest w `ftf/storage/schema.sql` (wygenerowany z `ftf/storage/sql.py`); nakłada go człowiek po przeglądzie.
- **Wyłączenie:** `--database none` w `ftf.pipeline`.
- **API:** `GET /api/materials` (materiały ze źródłami), `GET /api/materials/{id}/history` (kampania materiału w każdym przebiegu).

Kod: port `ftf/storage/repository.py` (ABC) i implementacja `ftf/storage/sql.py` (SQLAlchemy Core). Modele danych są w `ftf/models/` (Pydantic).

## Zgłoszenia z X (bot)

Bot (`bot/`, uruchamiany co 10 minut w GitHub Actions) zapisuje w swojej bazie każdy post, pod którym ktoś go oznaczy. Most `ftf/intake/xposts.py` domyka pętlę:

1. czyta posty jeszcze nieprzeanalizowane (`analyzed_at` puste),
2. robi z nich rekordy cech: tekst, domeny z linków, obrazy i tekst z obrazów, konto publikujące,
3. uruchamia analizę razem z resztą materiałów (`--base-features`), więc post może dołączyć do znanej kampanii albo utworzyć nową z innymi zgłoszeniami,
4. zapisuje wynik w wierszu posta (`campaign_id`, `campaign_decision`, `campaign_summary`, `analysis`, `analyzed_at`). E-mail bota dołącza ten wynik, jeśli analiza już przeszła.

```bash
# lokalna baza bota
.venv/bin/python -m ftf.intake.xposts --sqlite bot/xbot.db --base-features out/features --every 10m
# Supabase (SUPABASE_URL, SUPABASE_SECRET_KEY w środowisku albo .env); najpierw dodaj kolumny z bot/schema.sql
.venv/bin/python -m ftf.intake.xposts --supabase --base-features out/features --base-features data/discover/features
```

Linki z postów są zapisywane jako dane i nigdy nie są otwierane. Media pobieramy tylko z CDN mediów X.

## Dane i prywatność

- Materiały organizatora, pobrane zbiory, wyniki crawlera i przebiegi trafiają do katalogów wykluczonych z repozytorium (`data/`, `runs/`, `out/`, `state/`). Regulamin zabrania rozpowszechniania materiałów, a zawierają one cudze tokeny dostępu i adresy IP odwiedzających.
- Ekstraktor zapisuje tokeny, identyfikatory sesji i dane odwiedzającego wyłącznie jako hashe.
- Folder materiałów jest tylko czytany. Nic z niego nie jest uruchamiane ani renderowane.
- Crawler biblioteki Meta nie otwiera stron docelowych reklam. Zapisuje ich adresy jako dane. Jedyny wyjątek to adres wklejony przez użytkownika z wyraźnym `fetch=true` (`ftf/capture.py`): otwierany raz, tylko publiczne adresy, bez pobierania plików i bez service workerów.
- Pliki wgrane przez użytkownika przechodzą bezpieczne przyjęcie (`ftf/extractor/safety.py`): typ rozpoznawany po zawartości, nie po rozszerzeniu, limity rozmiaru i liczby plików w archiwach, ochrona przed wyjściem poza folder, flagi ryzyka (pliki wykonywalne, makra, APK) i opcjonalnie skan ClamAV.

## Biblioteki, dane i źródła pomysłów

Pełna lista bibliotek, modeli, zbiorów i usług z licencjami i ograniczeniami: [docs/METHODOLOGY.md, sekcja 9](docs/METHODOLOGY.md#9-biblioteki-zbiory-usługi-i-źródła-pomysłów). W skrócie:
- beautifulsoup4 (MIT), lxml (BSD-3), py-tlsh (Apache-2.0), ppdeep (Apache-2.0), Pydantic (MIT), SQLAlchemy (MIT);
- Pillow (MIT-CMU), ImageHash (BSD-2), NumPy (BSD-3), SciPy (BSD-3), PyWavelets (MIT);
- FastAPI (MIT), Uvicorn (BSD-3), python-multipart (Apache-2.0), Cytoscape.js (MIT, dołączony);
- opcjonalnie: Streamlit (Apache-2.0), OpenCV contrib (Apache-2.0), Playwright + Chromium (Apache-2.0 / BSD-3), pyarrow (Apache-2.0), psycopg (LGPL-3.0);
- programy: Tesseract z modelami LSTM `pol`/`eng` (Apache-2.0), FFmpeg (LGPL/GPL), Chromaprint `fpcalc` (LGPL-2.1+), librsvg `rsvg-convert` (LGPL-2.1+), wszystkie wywoływane jako osobne procesy;
- baza referencyjna: zdjęcia i logotypy z Wikimedia Commons, autor i licencja każdego pliku w `reference/ATTRIBUTION.md` (i `reference/manifest.json`).

Zbiory użyte do testów, nie dołączone do repozytorium:
- PhreshPhish (CC BY 4.0): z jego niezłośliwych stron powstała lista tła w `config/background/`;
- Purino scam-ads-detection-dataset (MIT);
- NetLab UFRJ, bazy oszukańczych reklam (do badań niekomercyjnych);
- publiczne wyniki urlscan.io i rejestry RDAP.

Pomysły zapożyczone bez kopiowania kodu, opisane w komentarzach `config/relations.toml`:
- Splink (Fellegi-Sunter, wagi zależne od rzadkości);
- Ledgerhound (relacje tylko potwierdzające, premia za różnorodność, stałe identyfikatory kampanii);
- MISP (limit nadkorelacji);
- Lookyloo / har2tree (identyfikatory z HAR);
- Darla (szkielet DOM, kształt żądań);
- dnstwist (normalizacja TLSH);
- Bijmans i in., USENIX Security 2021 (ścieżki plików kitu);
- Meta ThreatExchange PDQ (porównywanie obrazów);
- Infoblox i Mozo (parametry śledzące i nazwy domen jako odcisk operatora).

## Zewnętrzne usługi

**Narzędzie działa w pełni bez żadnych kluczy.** Analiza, grupowanie, wyjaśnienia, przypisanie nowego materiału i oba interfejsy działają lokalnie, także bez sieci.

Bez kluczy, z siecią, działają: RDAP (`--rdap-live`), crt.sh (`ftf.run … --ct-live`), wyszukiwanie publiczne urlscan.io, lista ostrzeżeń CERT Polska i publiczny interfejs biblioteki reklam Meta (`.[discover]`). Od 2026-05-04 API wyników urlscan wymaga darmowego klucza. Oficjalne Meta Ad Library API wymaga tokenu z potwierdzoną tożsamością (`facebook.com/ads/library/api`).

Narzędzie nie korzysta z żadnych zdalnych modeli ani kluczy API. Sprawdziliśmy drugą opinię modelu językowego (OpenAI Decisions) dla par granicznych i zdalne rozpoznawanie twarzy: zysk to 1–2 pary na złotym zbiorze, a wymagałyby klucza i wysyłania materiałów na zewnątrz, więc je usunęliśmy (`docs/METHODOLOGY.md`, 9.3a).
