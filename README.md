# Follow the Fake

Narzędzie łączy pojedyncze podejrzane reklamy i strony docelowe w kampanie oszustw na podstawie wspólnych śladów: treści, warstwy wizualnej, kodu strony i publicznych metadanych infrastruktury. Każde połączenie ma rozpisane przesłanki. Projekt powstał na HackNation 2026, zadanie NASK „Kolekcjoner fejków”.

- Metodyka, wyniki i rozpoznane wzorce kampanii (dla jury): [docs/METHODOLOGY.md](docs/METHODOLOGY.md)
- Przepływ danych przez etapy: [docs/DATA_FLOW.md](docs/DATA_FLOW.md)
- API dla interfejsu: [docs/API.md](docs/API.md), interaktywnie pod `/docs` po uruchomieniu
- Miejsce na interfejs i przykładowe odpowiedzi API: [frontend/](frontend/)
- Wagi i rodziny dowodów (jedno miejsce strojenia): [config/relations.toml](config/relations.toml), czyli model domyślny z 15 rodzinami; pełny model z 43 rodzinami jest w [config/relations_full.toml](config/relations_full.toml) (porównanie w `docs/METHODOLOGY.md`, 5.3a)

## Szybki start

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
# OCR i wideo: brew install tesseract tesseract-lang ffmpeg   (Linux: tesseract-ocr tesseract-ocr-pol ffmpeg)

# 1) cała analiza na materiałach (folder tylko do odczytu)
.venv/bin/python -m ftf.pipeline --data /ścieżka/do/materiałów --no-video
#    -> runs/<run_id>/01_ingest ... 06_report, run.json (przepływ danych)

# 2) API i wbudowany interfejs demo
.venv/bin/uvicorn ftf.api:app --reload --port 8000
#    http://localhost:8000/      interfejs: przepływ danych, kampanie, graf, wyjaśnienia, nowy materiał, biblioteka Meta
#    http://localhost:8000/docs  dokumentacja API

# 3) testy na danych syntetycznych
.venv/bin/python -m pytest
```

### Docker

```bash
MATERIALS=/ścieżka/do/materiałów docker compose up --build -d
curl -s localhost:8000/api/health
```

- `api`: API i interfejs na porcie 8000. Materiały są montowane tylko do odczytu pod `/materials`, przebiegi w wolumenie `runs`, baza i wyniki wyszukiwania w wolumenie `data` (`/app/data`).
- `scheduler`: co 6 godzin (`DISCOVER_EVERY`, z losowym przesunięciem) przeszukuje bibliotekę reklam Meta (`python -m ftf.discover.run_once --every 6h`) w headless Chromium z obrazu. Gdy Meta zablokuje sesję, kończy pracę zamiast ponawiać. Znalezione reklamy analizuje się przyciskiem „Analizuj znalezione reklamy” albo przebiegiem na `/app/data/discover/features`.
- Bez harmonogramu: `docker compose up api`.

### Demo dla jury (5 minut)

1. „Dane przykładowe” uruchamia analizę 5 syntetycznych stron; widać przepływ przez 6 etapów (wideo jest domyślnie analizowane, „bez wideo” przyspiesza).
2. Kampanie: kliknięcie kampanii pokazuje materiał reprezentatywny, najsłabsze połączenie, oś czasu (przechwycenia i rejestracja domen), miniatury zrzutów i kreacji oraz to, co łączy członków.
3. „Nowe materiały”: wklej podejrzany adres, domenę albo nazwę produktu (adres **nie jest otwierany**; liczy się domena, ścieżka i parametry), np. `https://zysk-alpha.example/oferta` dla danych przykładowych, albo wgraj folder z kilkoma materiałami. Każdy materiał dostaje decyzję (dołącz / niejednoznaczne / nowa kampania), a nowe materiały powiązane tylko ze sobą wracają jako proponowana nowa kampania z dowodami.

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

## Struktura

```
ftf/
  pipeline.py      etapy analizy i zapis przepływu danych (run.json + artefakty)
  api.py           FastAPI dla frontu
  extract.py       materiały -> rekordy cech (ftf/extractor/: HTML, HAR, MHTML, obrazy, OCR, wideo)
  generic.py       cechy niezależne od kitu: szkielet DOM, kształt żądań, TLSH, identyfikatory, parametry
  models/          modele Pydantic: rekord cech, przebieg, etap, materiał, kampania
  storage/         baza danych: port repozytorium i implementacja SQL (SQLite / Postgres)
  graph.py         graf dowodów: rzadkość, rodziny relacji, konflikty, grupy, przypisanie nowego materiału
  results.py       wspólny format wyników (graph.json, raport)
  run.py           CLI: build / eval / assign
  discover/        wyszukiwanie w bibliotece reklam Meta i cykliczne uruchamianie
  adapters/        konwersja zbiorów publicznych do rekordów (testy na skali)
config/
  relations.toml   rodziny dowodów, wagi, progi
  background/      wartości powszechne na zwykłych stronach (lista tła)
eval/              oceny: prawda, testy zewnętrzne, test syntetycznych wariantów, zbiory publiczne
tests/             testy end-to-end na syntetycznych materiałach
frontend/          interfejs (do zbudowania) + fixtures odpowiedzi API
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
| `python -m ftf.discover.run_once --keyword K --every 6h` | cykliczne wyszukiwanie w bibliotece reklam Meta (wymaga `.[discover]` i `playwright install chromium`) |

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
- Crawler biblioteki Meta nie otwiera stron docelowych reklam. Zapisuje ich adresy jako dane.

## Biblioteki, dane i źródła pomysłów

Biblioteki (licencje):
- beautifulsoup4 (MIT), lxml (BSD-3), py-tlsh (Apache-2.0), ppdeep (Apache-2.0);
- Pillow (MIT-CMU), ImageHash (BSD-2), NumPy (BSD-3), SciPy (BSD-3), PyWavelets (MIT);
- FastAPI (MIT), Uvicorn (BSD-3), python-multipart (Apache-2.0);
- opcjonalnie: Playwright (Apache-2.0), pyarrow (Apache-2.0);
- narzędzia systemowe: Tesseract (Apache-2.0), FFmpeg (LGPL/GPL, wywoływany jako osobny program).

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

Bez kluczy działają: RDAP (rejestry domen), urlscan.io (wyszukiwanie publicznych skanów) i publiczny interfejs biblioteki reklam Meta. Oficjalne Meta Ad Library API wymaga tokenu z potwierdzoną tożsamością (`facebook.com/ads/library/api`). Ani tokenu, ani innych kluczy nie dołączamy do repozytorium.
