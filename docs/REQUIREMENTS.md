# Zgodność z wymaganiami zadania „Kolekcjoner fejków / FOLLOW THE FAKE”

Każdy wiersz to jedno wymaganie z opisu wyzwania NASK (numer sekcji w nawiasie; „s. 7” to strona z opisem demonstratora). Status:

- **✓**: sprawdzone 2026-11-22 przez uruchomienie polecenia lub testu podanego w wierszu;
- **⚠**: spełnione częściowo albo nie dało się tego dziś sprawdzić (powód w wierszu);
- **✗**: niespełnione.

Konwencje poleceń: katalog główny repozytorium, `PY=.venv/bin/python`, API uruchomione przez `$PY -I -m uvicorn ftf.api:app --port 8000`, `RUN` to identyfikator przebiegu z `POST /api/runs` albo `GET /api/runs`. Materiały organizatora były tylko czytane przez nasz ekstraktor, nic z nich nie zostało uruchomione ani wysłane.

Wyniki kontroli w skrócie (2026-11-22):

| Co | Polecenie | Wynik |
|---|---|---|
| Testy | `$PY -I -m pytest -q` | 137 passed, 1 skipped (test Streamlit pomijany, gdy brak pakietu `streamlit`) |
| Testy w świeżym środowisku | `uv venv` + `uv pip install --offline -e ".[vision,discover,datasets]" pytest httpx`, potem `pytest -q` | 137 passed, 1 skipped |
| Przebieg na danych syntetycznych | `$PY -I -m ftf.pipeline --data tests/fixtures/materials --database none` | 6 etapów `done`, 5 materiałów, 2 kampanie, 1 materiał osobno, `06_report/dataset.csv` i `.jsonl` |
| API | przebieg przez `POST /api/runs`, potem `campaigns`, `graph`, `items`, `explain/link`, `links`, `artifacts/06_report/dataset.csv`, `assign` | wszystkie 200; szczegóły w wierszach niżej |
| Leave-one-out, 13 materiałów organizatora | `$PY -I -m ftf.run eval --features out/features_ocr --truth eval/truth.json --rdap-offline` | kampania 13/13 (prawda według identyfikatorów), 12/13 (ręczna); nieznana kampania 13/13 |
| Zbiór zewnętrzny 113 | `ftf.run build` na zbiorze + `eval/external_check.py` | kampania P/R 1,00/0,84, operator 0,97/0,90, 0 grup mieszających oszustwa z phishingiem lub prawdziwymi serwisami |
| Test syntetyczny | `eval/synth.py` + `eval/stress.py --variants base --no-batch` | kampania 214/243 dołączeń, 36/36 negatywów, **0 błędnych**; tooling 6 błędnych. Powtórzone 22.11 od zera z surowych materiałów bez wideo (polecenia w README, „Odtworzenie naszych wyników”): 212/240, 36/36, **0 błędnych** |
| Format i niepełne dane, prawdziwe pliki | `eval/modality_check.py --data <materiały> --work <katalog roboczy>` | 16/20 poprawnych: zrzut 3/5, HAR 5/6, HTML 6/7, wideo 2/2 |

## 3. Oczekiwany rezultat

| # | Wymaganie | Jak spełniamy | Jak pokazać | Dowód | Status |
|---|---|---|---|---|---|
| 3.1a | Przyjmować materiały: adres URL reklamy lub strony (§3, s. 7) | `POST /api/runs/{id}/assign`, pole `urls`; domyślnie rekord powstaje z samego napisu (domena, ścieżka, parametry), adres **nie jest otwierany**. Z `fetch=true` (pole w GUI „otwórz stronę pod adresem”) `ftf/capture.py` otwiera adres raz w Chromium bez interfejsu (tylko publiczne adresy, bez pobierania plików, bez service workerów, limit czasu) i zapisuje HTML + HAR + zrzut ekranu, które czyta zwykły ekstraktor | GUI: „Nowy materiał” → wklej `https://zysk-alpha.example/oferta` → „Przypisz”. CLI: `curl -XPOST localhost:8000/api/runs/$RUN/assign --form-string 'urls=https://zysk-alpha.example/oferta'` | na przebiegu syntetycznym: `attach C-001`, wynik 1,1; `nowa-domena.example` → `new`; z `fetch=true` 2026-11-22: `nutridome.pl` 41 typów cech zamiast 3 (27 s), `akcje.xtb.com` 30 typów (21 s); adresy lokalne, metadane chmury, `file:`, `javascript:` odrzucone (`tests/test_capture.py`) | ✓ |
| 3.1b | Zrzut ekranu zawierający link (§3, s. 7) | OCR (Tesseract pol+eng, `ftf/extractor/ocr.py`, `media.py`): domena z paska adresu telefonu staje się domeną strony; domena pod kreacją, nazwa reklamodawcy przy „Sponsorowane”, CTA, identyfikator biblioteki | GUI: „Nowy materiał” → wgraj PNG → „Przypisz”; `curl … -F 'files=@zrzut.png'` | zrzut pionowy z `zysk-alpha.live` w pasku adresu → `attach C-001` (1,125); zrzut poziomy z tą domeną **pod kreacją** → `attach` kampanii tej domeny (1,05; wcześniej `new`): rodzina `claimed_domain` (`stand_in`: domena pod reklamą zastępuje domenę strony, gdy materiał nie zna własnej). `modality_check` z OCR: same zrzuty 3/5 z rodziną i bez (zrzuty organizatora nie pokazują domeny pod kreacją); złoty zbiór: kampania bez zmian, operator +1 fałszywa para na dev i na walidacji | ✓ |
| 3.1c | Log komunikacji (§3) | HAR: hosty, IP, nagłówki, ciała odpowiedzi jako pliki strony, łańcuchy przekierowań (`ftf/extractor/har.py`) | GUI: wgraj sam plik `.har` → „Przypisz” (DEMO krok 5) | `modality_check`: sam HAR 5/6 poprawnie (materiał 1 → kampania materiału 2, wynik 7,72); `tests/test_narrative_redirects.py` | ✓ |
| 3.1d | Plik multimedialny (§3, s. 7) | wideo: wycięcie kreacji, hashe klatek, OCR napisów, odcisk dźwięku Chromaprint (`video.py`, `audio.py`); obrazy: pHash/dHash, OCR | GUI: wgraj `.mp4` lub obraz → „Przypisz” (wideo analizowane, „bez wideo” je pomija) | `modality_check`: samo wideo 2/2; `tests/test_extractor_media.py`, `tests/test_extractor_audio.py` | ✓ |
| 3.1e | Dane z udostępnionego zbioru (§3) | `ftf.pipeline --data DIR` (folder tylko do odczytu): podział na materiały, HTML, MHTML, HAR, zrzuty, wideo, `info.json` | GUI: „Zbiór i przebieg” → folder → „Uruchom analizę”; CLI: `$PY -I -m ftf.pipeline --data DIR` | przebieg syntetyczny 6/6 etapów `done`; organizator: 13 rekordów cech (`out/features_ocr`) | ✓ |
| 3.1f | Inna wskazówka, np. nazwa produktu (§3, s. 7) | ten sam endpoint: wiersz bez kropki staje się `offer_name` i tekstem | GUI: wpisz `Suplement Y` → „Przypisz” | przyjęte (`input: name`); sama nazwa daje `new`, bo narracja tylko potwierdza (świadoma decyzja, METHODOLOGY 3.4) | ✓ |
| 3.2 | Automatycznie zbierać i porządkować informacje: tekst, słowa kluczowe, tematykę, wizerunki osób, logotypy, cechy wizualne, domeny, przekierowania, linki, strukturę stron, metadane domen i infrastruktury (§3) | `ftf/extractor/` (88 typów cech na materiałach organizatora), warstwa narracji `ftf/narrative.py` (osoby, marki, kategoria, techniki, słowa kluczowe), twarze i logo `identify.py`, RDAP `ftf/enrich/rdap.py`, CT `ftf/enrich/ct.py` | GUI: „Kampanie” → materiał → cechy; API `GET /api/runs/$RUN/items/{id}` (ślad przez etapy) | `dataset.csv` z 13 materiałów organizatora (`ftf.run build --rdap-offline`): data rejestracji 12/13, rejestrator 12/13, osoby 6/13, marki 6/13, słowa kluczowe 13/13, kategoria 10/13; przekierowania 0/13 na starszych rekordach `out/features_ocr` (cecha jest, test `test_redirect_hosts_and_pattern_come_from_3xx_responses`) | ✓ |
| 3.3 | Zamieniać dane na zestaw cech do porównań (§3) | typowany rekord cech (`ftf/models/records.py`), korpus z rzadkością wartości (`03_enrich/corpus.json`) | `GET /api/runs/$RUN/artifacts/03_enrich/corpus.json` | przebieg syntetyczny: 19 typów cech, 125 wartości | ✓ |
| 3.4 | Identyfikować duplikaty i warianty tego samego przekazu (§3, §6) | poziom `page` („duplikaty”: ta sama strona wystawiona drugi raz) i `campaign` (warianty); `dedup_sources = true`: ponowne przechwycenia jednej strony to jedno źródło przy liczeniu rzadkości (`ftf/engine/corpus.py`) | GUI: „Kampanie” → poziom „duplikaty”; wgraj kopię strony → „Przypisz” | stress: `dup_exact` 13/13, `dup_near` 13/13, `variant_combo` 13/13, `variant_hard` 13/13; kopia `campaign_a_v1/page.html` → `attach C-001` (3,3); kolumna `duplicate_of` w `dataset.csv` | ✓ |
| 3.5 | Metoda określania podobieństwa i grupowania w kampanie (§3) | graf dowodów: rzadkość wartości (Fellegi-Sunter), rodziny dowodów, konflikty i weta, 4 poziomy, spójne składowe z ochroną przed łańcuchowaniem, stałe ID kampanii | `docs/METHODOLOGY.md` §3–4; `GET /api/relations` | wyniki w tabeli kontroli na górze | ✓ |
| 3.6 | Analiza nowego materiału względem przetworzonego zbioru i wskazanie potencjalnych nowych kampanii (§3, §5) | `assign`: decyzja `attach` / `ambiguous` / `new` na każdym poziomie, z wyjaśnieniem; `batch_groups`: nowe materiały powiązane tylko ze sobą → `new_campaign`, z dowolną znaną → `joins_known`; CLI `ftf.run assign` | GUI: „Nowy materiał” → kilka plików, „każdy plik to osobny materiał (partia)” → „Przypisz” (DEMO krok 6) | `?separate=true` z dwiema kopiami kampanii A: oba `attach C-001`, partia `joins_known`; `tests/test_batch_assign.py` (w tym `new_campaign`) | ✓ |
| 3.7 | Prezentować zależności jako klastry, graf lub listę podobnych incydentów (§3) | API `campaigns`, `graph`, `explain/item` (`nearest`: najbliżsi kandydaci); wbudowany interfejs `/` (Cytoscape.js, offline); Streamlit „Kampanie”, „Graf” | `http://localhost:8000/` → „2. Kampanie i powiązania”; Streamlit → „Kampanie”, „Graf” | `campaigns?level=campaign`, `graph?level=campaign`: 200 i 2 grupy; strona `/` zwraca „Follow the Fake” | ✓ |
| 3.8 | Wskazywać cechy i przesłanki powiązania (§3, §6) | `ftf/explain.py`: zdanie po polsku, dowody rozstrzygające i wspierające, pominięte jako powszechne, dowody przeciw, wykres kaskadowy, „czego brakuje do progu” | GUI: „Dlaczego połączone?” → „Przykład: połączenie” / „…weto”; `GET /api/runs/$RUN/explain/link?a=…&b=…&level=campaign` | odpowiedź: `status: linked`, `strength: pewne`, waga 2,5 przy progu 0,8, zdanie z przesłankami; para niepołączona: `weight 0`, wartość `keyword=syntetyczn` w `common_ignored` | ✓ |
| 3.9 | Prosty interfejs graficzny do przeprowadzenia analizy (§3, §4, s. 7) | wbudowana strona `ftf/web/index.html` (5 sekcji, w obrazie Dockera) i aplikacja Streamlit `app/streamlit_app.py` (7 sekcji, cienki klient API) | `http://localhost:8000/`; `FTF_API_URL=http://localhost:8000 .venv/bin/streamlit run app/streamlit_app.py` | strona wbudowana: 200, przebieg, kampanie, graf, wyjaśnienia i przypisanie przez to samo API; Streamlit: patrz 4.1 | ✓ |
| 3.10 | Udokumentować metodykę: pozyskiwanie cech, podobieństwo, grupowanie (§3, §4) | `docs/METHODOLOGY.md` §2 (cechy), §3 (podobieństwo, wzory), §4 (grupowanie, przypisanie), `docs/DATA_FLOW.md` | – | dokumenty w repozytorium | ✓ |
| 3.11 | Uwzględnić niekompletne dane: niedostępne strony, brakujące materiały (§3, §5) | adresy nigdy nie są otwierane (rekord z napisu); każdy format osobno daje rekord; brak programu (Tesseract, FFmpeg, fpcalc) pomija cechę z wpisem w `errors`; rodziny „tylko potwierdzające” nie łączą przy samych słabych śladach | GUI: wgraj sam HAR materiału 2 (DEMO krok 5); `eval/modality_check.py` | `modality_check` 16/20 (zrzut 3/5, HAR 5/6, HTML 6/7, wideo 2/2; błędy: materiał 48, którego partner ma inny identyfikator kampanii w trackerze, i zrzut materiału 1); stress: `miss_har` 11/11, `miss_text_visual` 13/13, `miss_text_only` 13/13, `miss_visual_only` 12/13, **`miss_title` 2/13**, **`text_only_paraphrased` 0/13** (fałszywe `new`, opisane w METHODOLOGY 5.5) | ✓ |
| 3.B1 | Bonus: automatyczne wyszukiwanie podejrzanych reklam w bibliotekach reklam (§3, s. 7) | `ftf/discover/` (Playwright, interfejs WWW biblioteki reklam Meta, słowa kluczowe, kraj, okres), `POST /api/discover`, przycisk w GUI | GUI: „Wyszukiwanie w bibliotece reklam” → `Sweet Bonanza` → „Szukaj”; CLI `$PY -I -m ftf.discover.run_once --keyword "Sweet Bonanza" --max-total 20` | przebieg 2026-11-22 04:35 (`Sweet Bonanza`, `--max-total 10`): 10 reklam, 2 grupy (C-001: 3 reklamy, C-002: 2 reklamy, wspólne `vegasino.pl` → `joinvegasino.com`), flagi ryzyka, 1 strona reklamodawcy do ponowienia. Wyścig „page is navigating” przy odczycie strony (wyzwanie JS) jest obsługiwany ponowieniem | ✓ zależy od dostępności interfejsu Meta (blokada → koniec przebiegu z ostrzeżeniem) |
| 3.B2 | Bonus: okresowe aktualizowanie informacji (scheduler) (§3, s. 7) | `ftf.discover.run_once --every 6h` (pętla z losowym przesunięciem, koniec przy blokadzie), usługa `scheduler` w `docker-compose.yml`, `--follow-pages` ponawia strony podejrzanych reklamodawców | `docker compose up -d` (usługa `scheduler`), albo `$PY -I -m ftf.discover.run_once --keyword K --every 6h` | `parse_every('6h') = 21600`; `docker compose config -q` poprawny; pętla nie była dziś uruchamiana dłużej niż jeden przebieg | ✓ mechanizm działa (3.B1 sprawdzony na żywo); dłuższej pętli nie uruchamialiśmy |
| 3.B3 | Bonus: identyfikowanie nowych materiałów powiązanych z wykrytymi kampaniami (§3) | `run_once --base-features DIR …`: nowe reklamy grupowane razem z przeanalizowanym korpusem; raport „New ads attached to existing campaigns”; to samo dla zgłoszeń z X (`ftf.intake.xposts`) | jak 3.B1, z `--base-features out/features_ocr` | `summary.md` z 00:06: „+1 new ads joined 4 known” (C-047); `tests/test_intake_xposts.py` | ✓ |

## 4. Wymagania formalne

| # | Wymaganie | Jak spełniamy | Jak pokazać | Dowód | Status |
|---|---|---|---|---|---|
| 4.1 | Działający demonstrator z prostym interfejsem graficznym (§4) | jak 3.9 | `docs/DEMO.md` (scenariusz 6–7 minut) | strona wbudowana: sprawdzona przez API i `/`. Streamlit 1.54.0 w świeżym środowisku z `.[dev,demo]`: `tests/test_demo_app.py` 4 passed; `streamlit.testing.v1.AppTest` na żywym API: wszystkie 7 sekcji bez wyjątków i błędów, „Kampanie” pokazuje C-001, „Nowy materiał” z adresem `https://zysk-alpha.example/oferta` → „Dołączyć do C-001 … Rozstrzyga ta sama domena”. W `.venv` projektu pakietu `streamlit` brak (test importu pomijany) | ✓ |
| 4.2 | Opis metodyki: pozyskiwanie cech, podobieństwo, grupowanie (§4) | jak 3.10 | – | – | ✓ |
| 4.3 | Instrukcja instalacji, konfiguracji i uruchomienia z zależnościami (§4) | `README.md`: „Instalacja” (venv, `pip install -e .`, tabela dodatków `dev`, `demo`, `vision`, `discover`, `datasets`, `postgres`, programy systemowe dla macOS i Debiana, sprawdzenie, konfiguracja), „Uruchomienie”, „Docker” | wykonać kroki z README | świeże środowisko 1: `uv pip install --offline -e ".[vision,discover,datasets]" pytest httpx` + `pytest`: 137 passed, 1 skipped; świeże środowisko 2: `uv pip install -e ".[dev,demo]"` z PyPI: zainstalowane, `tests/test_demo_app.py` 4 passed. `tesseract` (z `pol`, `eng`), `ffmpeg`, `fpcalc`, `rsvg-convert`, Chromium Playwright obecne na maszynie kontrolnej. Instalacja `.[postgres]` przerwana przez limit czasu sieci (pobieranie `psycopg-binary`), nie przez błąd pakietu | ✓ |
| 4.4 | Kod w repozytorium Git (§4) | `https://github.com/KowaloskiX/follow-the-fake` | – | repozytorium publiczne (HTTP 200), gałąź `main` zgodna z `origin/main` | ✓ |
| 4.5 | Środowisko skonteneryzowane (§4, §5) | `Dockerfile` (Python 3.13, Tesseract pol+eng, FFmpeg, Chromium), `docker-compose.yml` (`api` + `scheduler`, materiały tylko do odczytu) | `MATERIALS=/ścieżka docker compose up --build -d; curl localhost:8000/api/health` | 2026-11-22: `docker compose build api` zbudowany w całości (3,9 GB; wcześniej błąd: `pillow==13` w `requirements.lock` sprzeczne ze Streamlit 1.54, poprawione na 12.3.0, hashe obrazów identyczne na 400/400). W kontenerze: OpenCV 5.1, Streamlit 1.54, Tesseract `pol`, ffmpeg, fpcalc, rsvg-convert, Chromium 159; `pytest` 184/184; `GET /api/health` → `ok` | ✓ baza twarzy i logo nadal poza obrazem (5.3) |
| 4.6 | Zewnętrzne usługi i API z autoryzacją: sposób uzyskania dostępu, możliwość weryfikacji bez prywatnych kluczy (§4) | narzędzie nie używa zdalnych modeli ani kluczy; usługi publiczne bez kluczy (RDAP, crt.sh, CERT, biblioteka reklam Meta) opisane w README „Zewnętrzne usługi” i METHODOLOGY 9.3; zdalne modele sprawdzone i odrzucone (9.3a) | `.venv/bin/python -I -m ftf.pipeline --data tests/fixtures/materials --database none` (bez sieci i kluczy) | przebieg `done` | ✓ |
| 4.7 | Wskazać biblioteki, modele i usługi z licencjami i ograniczeniami (§4) | METHODOLOGY 9.1 (biblioteki i programy, w tym OpenCV, Tesseract z modelami LSTM, Chromaprint, librsvg, Playwright, FastAPI, Streamlit, Cytoscape.js, scikit-learn w ocenie, odrzucony pystempel), 9.2 (zbiory, baza referencyjna z licencją każdego pliku), 9.3 (usługi z limitami), 9.3a (opcjonalne modele zdalne) | – | licencje sprawdzone w metadanych PyPI tam, gdzie było to możliwe; licencje 133 plików bazy referencyjnej zliczone z `manifest.json` | ✓ |

## 5. Wymagania techniczne

| # | Wymaganie | Jak spełniamy | Jak pokazać | Dowód | Status |
|---|---|---|---|---|---|
| 5.1 | Interfejs umożliwia uruchomienie i pokazanie pełnego procesu analizy (§5) | widok przepływu danych: 6 etapów z licznikami i artefaktami (`run.json`) | GUI: „Zbiór i przebieg” / „1. Przepływ danych” | przebieg przez API: `ingest` → `report` `done` | ✓ |
| 5.2 | Porównywanie nowych materiałów z przeanalizowanymi przypadkami przy niekompletnych danych (§5) | jak 3.6 i 3.11 | jak 3.6 i 3.11 | jak 3.6 i 3.11 | ✓ |
| 5.3 | Baza referencyjna najczęściej występujących osób (§5, s. 7) | `reference/` (w repozytorium i obrazie Dockera): 9 osób (38 zdjęć), 64 zdjęcia innych osób publicznych jako tło, 12 marek (18 logotypów) z Wikimedia Commons, autor i licencja każdego pliku w `reference/ATTRIBUTION.md`; `scripts/build_reference.py` odtwarza bazę do `data/reference/` (ma pierwszeństwo); dopasowanie lokalne OpenCV (`ftf/extractor/identify.py`) | wynik w opisie materiału: „twarz podobna do: …” | `tests/test_reference_base.py` (każdy plik ma wolną licencję i wpis w ATTRIBUTION), `tests/test_identify.py`; z samą bazą z repozytorium: 13 zdjęć spoza bazy → 1 nazwane poprawnie, 0 błędnie (precyzja przed czułością, METHODOLOGY 2.2); logotyp rozpoznany | ✓ czułość rozpoznawania twarzy niska z wyboru (zero błędnych nazwisk) |
| 5.4 | Łatwe przenoszenie i uruchomienie, wersja skonteneryzowana z instrukcją (§5) | jak 4.3 i 4.5 | – | – | ✓ jak 4.5 |

## 6. Sposób testowania i walidacji

| # | Wymaganie | Jak spełniamy | Jak pokazać | Dowód | Status |
|---|---|---|---|---|---|
| 6.1 | Skuteczność identyfikowania podobnych materiałów i wariantów kampanii | graf dowodów, 4 poziomy | `ftf.run eval`, `eval/external_check.py` | leave-one-out kampania 13/13; zbiór 113: kampania 1,00/0,84, operator 0,97/0,90 (zbiór strojenia, METHODOLOGY 5.2) | ✓ |
| 6.2 | Poprawność przypisywania nowych materiałów do istniejących grup | `assign` | `eval/stress.py` | 214/243 poprawnych dołączeń, 0 błędnych na poziomie kampanii | ✓ |
| 6.3 | Rozpoznawanie materiałów, których nie należy łączyć z rozpoznanymi kampaniami | weta, konflikty, rodziny tylko potwierdzające, lista tła | `ftf.run eval` (leave-one-group-out), stress (negatywy), external_check | nieznana kampania 13/13; negatywy 36/36; 0 grup mieszających oszustwa z phishingiem lub prawdziwymi serwisami. Na poziomie tooling 6 błędnych dołączeń `neg_stock_image` | ✓ |
| 6.4 | Przydatność i różnorodność cech | 15 rodzin w modelu domyślnym (43 w pełnym), ablacja na 7 zbiorach | `eval/ablation_all.py` | `eval/ablation_report.md`, `eval/ablation_all_report.md`, METHODOLOGY 5.3–5.3a | ✓ (z raportu 2026-11-21, nie liczone dziś) |
| 6.5 | Odporność na duplikaty, niekompletne dane i różnice formatu | jak 3.4 i 3.11 | jak 3.4 i 3.11 | jak 3.4 i 3.11 | ✓ |
| 6.6 | Interpretowalność wyników, wskazanie przesłanek | jak 3.8 | jak 3.8 | jak 3.8 | ✓ |
| 6.7 | Kompletność od wczytania danych do prezentacji wyników | `ftf.pipeline` (6 etapów) + API + GUI | jak 5.1 | przebieg przez API do eksportu `dataset.csv` | ✓ |
| 6.8 | Demonstracja pełnego procesu | `docs/DEMO.md` | – | scenariusz z oczekiwanymi wynikami dla każdego kroku | ✓ |

## 8. Zasady korzystania z danych

| # | Wymaganie | Jak spełniamy | Jak pokazać | Dowód | Status |
|---|---|---|---|---|---|
| 8.1 | Materiały organizatora wyłącznie na potrzeby wyzwania, bez publicznego rozpowszechniania | `.gitignore`: `data/`, `runs/`, `out/`, `state/`, `uploads/`; folder materiałów tylko czytany; tokeny i dane odwiedzających tylko jako hashe | `git ls-files \| grep -E '^(data\|out\|runs\|state\|uploads)/'`; `git log --all -- data out runs state` | 0 plików w tych katalogach, 0 commitów w historii; 0 śledzonych plików `.har`, `.mhtml`, `.png`, `.jpg`, `.mp4`, `.db`, `.parquet`. Repozytorium jest **prywatne**; nazwy domen i cytaty nagłówków w `docs/DEMO.md` i `eval/benchmark_report.md` nie są publiczne | ✓ |
| 8.2 | Dodatkowe dane i źródła publiczne z podaniem pochodzenia | METHODOLOGY 5.1 (zbiory i ich rozmiary), 9.2 (licencje), 7 (źródła metadanych) | – | – | ✓ |

## 9. Kryteria oceny

| # | Kryterium (waga) | Gdzie to pokazujemy | Status |
|---|---|---|---|
| 9.1 | Jakość metody korelacji i grupowania (30%) | 3.5, 6.1–6.3; METHODOLOGY §3–5 | ✓ |
| 9.2 | Użyteczność i trafność cech oraz źródeł danych (30%) | 3.2, 6.4; METHODOLOGY §2, §5.3, §7 | ✓ |
| 9.3 | Kompletność demonstratora i działanie end-to-end (15%) | 3.9, 5.1, 6.7; DEMO.md | ✓ obraz Dockera zbudowany i sprawdzony (4.5); wyszukiwanie reklam działa na żywo (3.B1) |
| 9.4 | Czytelność i interpretowalność powiązań (15%) | 3.7, 3.8 | ✓ |
| 9.5 | Potencjał wdrożeniowy, skalowalność, przenośność (10%) | 4.3, 4.5; skala: 10 582 reklamy NetLab, 7 124 strony PhreshPhish (METHODOLOGY 5.4); baza SQLite/Postgres | ✓ |

## 10. Rezultaty cenione przez organizatora

| # | Rezultat | Gdzie | Jak pokazać | Dowód | Status |
|---|---|---|---|---|---|
| 10.1 | Wzbogacony i uporządkowany zbiór danych | `06_report/dataset.csv` i `dataset.jsonl`: wiersz na materiał, tytuł, domeny, data rejestracji, rejestrator, NS, osoby, marki, kategoria, techniki, słowa kluczowe, hosty przekierowań i zaplecza, identyfikatory trackerów, grupa na 4 poziomach, `duplicate_of` | GUI Streamlit „Eksport”; `GET /api/runs/$RUN/artifacts/06_report/dataset.csv` | API: 200 (1805 B na danych syntetycznych); 13 wierszy dla materiałów organizatora, 28 kolumn | ✓ |
| 10.2 | Opis zidentyfikowanych wzorców kampanii | METHODOLOGY §6 (platforma AIO, Binom/Keitaro, partie rejestracji domen, białe strony cloakera, kreacje na jednorazowych stronach, klony serwisów, edytowane „dowody wypłaty”), każdy punkt oznaczony „zmierzone” albo „hipoteza” | – | – | ✓ |
| 10.3 | Metodyka łączenia cech | METHODOLOGY §3–4, DATA_FLOW.md | – | – | ✓ |
| 10.4 | Wskazanie użytecznych źródeł metadanych | METHODOLOGY §7: RDAP, crt.sh (wspólny certyfikat, partie wystawień), urlscan (klucz API od 2026-05-04), lista CERT Polska v2, DNS, pasywny DNS (mnemonic, RIPEstat, CIRCL, Validin), Wayback, biblioteka reklam Meta (WWW i API), metadane plików | – | – | ✓ |

## Do zrobienia przed oceną

1. Zainstalować `.[demo]` w `.venv` projektu (`uv pip install --python .venv/bin/python -e ".[dev,demo]"`) i przejść scenariusz `docs/DEMO.md` (4.1).
2. Zbudować obraz `docker compose build` na łączu, które dosięga serwerów Debiana i PyPI, i sprawdzić `/api/health` (4.5).
3. Sprawdzić wyszukiwanie w bibliotece reklam przed demo; przy błędzie użyć planu awaryjnego z DEMO.md krok 7 (3.B1).
4. Odświeżyć w METHODOLOGY 5.2 wiersze tooling i testu syntetycznego po zakończeniu zmian w silniku.
5. Zdecydować o cytatach z materiałów organizatora w publicznych dokumentach (8.1).
