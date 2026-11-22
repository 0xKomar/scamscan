# Scenariusz demo (6–7 minut)

Interfejs demo to aplikacja Streamlit w `app/`. Jest cienkim klientem API (`ftf/api.py`): nie liczy niczego sama, a materiały wysyła tylko do naszego API. Strony docelowe nie są otwierane, ani przez aplikację, ani przez API.

Jury ma zobaczyć (zadanie §6): przetworzenie materiału wejściowego, ekstrakcję cech, porównanie z innymi przypadkami, grupowanie i prezentację wyników. Wejście (s. 7): adres URL, zrzut ekranu z linkiem, nazwa produktu albo plik. Wszystkie cztery są w kroku 4.

Zrzuty ekranu z próby na danych syntetycznych: `docs/demo_screens/`.

## Przygotowanie (przed jury)

```bash
uv pip install --python .venv/bin/python -e ".[dev,demo]"     # streamlit 1.54.0
# terminal 1: API
FTF_ALLOWED_ROOTS=$PWD/tests/fixtures:/ścieżka/do/materiałów .venv/bin/python -I -m uvicorn ftf.api:app --port 8000
# terminal 2: interfejs
FTF_API_URL=http://localhost:8000 .venv/bin/streamlit run app/streamlit_app.py --server.address localhost
#   -> http://localhost:8501
```

Bez `streamlit` w `.venv` można użyć systemowego (1.54.0, pakiety w katalogu użytkownika): `python3 -m streamlit run app/streamlit_app.py --server.address localhost`. `--server.address localhost` nie wystawia aplikacji w sieci sali.

Wcześniej, na spokojnie:

1. **Przebieg do demo przygotuj z linii poleceń**, nie przyciskiem w interfejsie:
   ```bash
   .venv/bin/python -I -m ftf.pipeline --data /ścieżka/do/materiałów --rdap-offline --no-video
   ```
   Trwa około 2,5 minuty (ekstrakcja 150 s, z czego materiał 48 około 60 s). `--rdap-offline` bierze daty rejestracji domen z lokalnej pamięci podręcznej (bez sieci). Przebieg uruchomiony przyciskiem „Uruchom analizę” nie ma dat rejestracji (API nie przyjmuje `rdap_offline`) i trwa dłużej (próba: 5,5 minuty), więc w demo pokazuje się go tylko jako „tak to się uruchamia”.
2. Zapisz identyfikator tego przebiegu (w próbie: `20261122T021847Z-905d39`). Przebiegi sprzed dodania eksportu nie mają `dataset.csv/jsonl` (np. `20261121T192546Z-b1ee24`); do demo ich nie wybieraj.
3. Przygotuj w Finderze folder z plikami do wgrania: HTML materiału 48, zrzut ekranu materiału 48 (`Zrzut ekranu 2026-10-28 122734.png`), sam plik `acrosscommunities.live.har` z materiału 2, oraz `tests/fixtures/materials/*/page.html` (strony syntetyczne).
4. Raz sprawdź „Wyszukiwanie w bibliotece reklam” (krok 7). Jeśli Meta blokuje sesję, w demo użyj planu B.
5. Otwórz w drugiej karcie `http://localhost:8000/` (wbudowany interfejs, plan B) i wybierz w nim ten sam przebieg.

Identyfikatory grup (`C-002`, `P-003`, `T-003`) zależą od przebiegu. Poniżej są te z przebiegu `905d39` na 13 materiałach organizatora; jeśli w Twoim są inne, szukaj po materiałach (`1`, `2`, `48`, `61/…`).

## 1. Zbiór i przebieg (40 s)

- Kliknij **Zbiór i przebieg**. Po prawej w „Istniejący przebieg” wybierz przygotowany przebieg i kliknij **Wybierz ten przebieg**.
- Widać sześć etapów: ingest → extract → enrich → link → group → report, każdy z licznikami.
- Oczekiwane: `ingest` 13 materiałów (html 12, har 11, media 25); `extract` 13 rekordów, 0 z błędami; `enrich` 12 z datą rejestracji domeny; `link` na poziomie kampanii 57 par z dowodami, 5 połączonych, 6 zablokowanych dowodem przeciw; `group` kampania: 3 grupy, 6 materiałów osobno.
- Co powiedzieć: każdy etap zostawia artefakt, więc każdą liczbę da się sprawdzić.

## 2. Kampanie i graf (80 s)

- Kliknij **Kampanie**, poziom **kampania**. Tabela: `C-001` (61/strona_1–3 na glowpixel.org), `C-002` (materiały 1 i 2), `C-003` (14/capture, 14/save). Kolumny: rozmiar, pewność, materiały, domeny, rodziny dowodów.
- Kliknij pole wyboru przy `C-002`: dwie podróbki artykułu „«Wiem, kto strzelał»…” na dwóch domenach (civicdaybook.live, acrosscommunities.live). Pod spodem miniatury zrzutów, oś czasu (przechwycenia i rejestracja domen) i wyjaśnienie grupy: wspólny identyfikator kampanii i landingu w trackerze AIO, te same pliki strony.
- Przełącz poziom na **duplikaty**: `P-003` to ta sama podróbka w stylu TVN24 („37 minut po emisji wyprowadzono go w kajdankach…”) na dwóch domenach, novumfy.com (48) i glowpixel.org (61/strona_1).
- Przełącz na **narzędzia**: grupa `T-…` łączy 7 materiałów na 5 domenach (1, 2, 3, 48, 61/…): ten sam kit i platforma, ale nie ta sama kampania.
- Kliknij **Graf**, poziom **narzędzia**. Kolor to grupa, grubość krawędzi to waga. Najedź na krawędź `1 ↔ 2`: waga około 10 (w `905d39`: 10,47) i najsilniejsze dowody (`same_landing`, `shared_page_assets`, `campaign_id`). Pod grafem lista „Wyjaśnij krawędź” rozpisuje dowolną krawędź. Etykiety skupiska 61/… nachodzą na siebie: przeciągnij węzeł myszą.

## 3. Wyjaśnienie połączenia i braku połączenia (60 s)

- Kliknij **Dlaczego połączone?**, poziom **kampania**, przycisk **Przykład: połączenie** (para 1 i 2).
  Oczekiwane: „połączone · siła: pewne”, waga około 10 przy progu 0,8, zdanie po polsku, listy dowodów wspierających, wykres kaskadowy z czerwoną linią progu (dowody główne, potwierdzające, limit potwierdzeń, premia).
- Kliknij **Przykład: brak połączenia (weto)** (para 48 i 61/strona_1).
  Oczekiwane: czerwony komunikat „weto”. Zdanie: inny identyfikator kampanii AIO i inny właściciel konta AIO, mimo że łączą je identyczny nagłówek i te same obrazy. „Czego brakuje do progu: połączenie zablokowane, dopóki identyfikatory się różnią.” W zdaniu: „Na poziomie »narzędzie« te materiały są połączone”.
- Co powiedzieć: ten sam szablon to nie ta sama kampania. Jednoznaczny identyfikator wygrywa z podobieństwem.

## 4. Nowy materiał: cztery rodzaje wejścia (80 s)

Kliknij **Nowy materiał**. Każde przypisanie trwa 1–3 s. Po każdym przypisaniu usuń poprzednie pliki (×) albo wyczyść pole tekstowe.

- **Adres URL (wariant znanej kampanii)**: wpisz `https://civicdaybook.live/artykul/brzoska-2`, **Przypisz**.
  Oczekiwane: „dołącz C-002”, wynik 1,12 przy progu 0,8; „Rozstrzyga ta sama domena: civicdaybook.live”. Adres nie jest otwierany: liczy się sam napis.
- **Plik niezwiązany**: wyczyść pole, wgraj `tests/fixtures/materials/unrelated_page/page.html` (przepis na pierogi), **Przypisz**.
  Oczekiwane: „nowa grupa”, wynik 0.
- **Duplikat (plik HTML)**: wgraj plik HTML materiału 48 („37 minut po emisji…html”), **Przypisz**, przełącz poziom na **duplikaty**.
  Oczekiwane: „dołącz P-003”, wynik około 3,4: ta sama strona co 48 i 61/strona_1.
- **Zrzut ekranu**: wgraj sam zrzut z materiału 48 (`Zrzut ekranu 2026-10-28 122734.png`), **Przypisz**, poziom **kampania**.
  Oczekiwane: „dołącz materiał 48”, wynik około 2,9 (4 s): z OCR odczytana nazwa strony reklamodawcy i ten sam obraz. Lista cech: `ocr_shingle`, `ad_library_page_name`, `screenshot_phash`.
- **Nazwa produktu**: wpisz `Sweet Bonanza`, **Przypisz**. Oczekiwane: „nowa grupa”; najbliżej jest materiał 10, ale sama narracja tylko potwierdza, nie łączy.
- Przy każdej decyzji: wynik, drugi kandydat i jego wynik, margines, decyzje na innych poziomach i rozpisane najlepsze połączenie.

## 5. Niepełne dane: sam HAR (30 s)

- Usuń poprzednie pliki, wgraj tylko `2/acrosscommunities.live.har` (bez HTML i zrzutu), **Przypisz**, poziom **kampania**.
- Oczekiwane: „dołącz C-002”, wynik około 8,8 (3 s). Lista cech pokazuje, co dało się odczytać z samego ruchu sieciowego (domena, identyfikatory trackera, zasoby strony).
- Co powiedzieć: brak zrzutu czy HTML nie blokuje analizy; decyzja opiera się na tym, co jest.

## 6. Partia, która tworzy nową kampanię (40 s)

- Wgraj naraz trzy pliki: `tests/fixtures/materials/campaign_a_v1/page.html`, `campaign_a_v2/page.html`, `unrelated_page/page.html`. „Każdy plik to osobny materiał (partia)” zaznacza się samo przy kilku plikach. **Przypisz**.
- Oczekiwane: każdy z trzech materiałów osobno dostaje „nowa grupa” (nie pasują do kampanii organizatora). Niżej (przewiń) „Grupy wśród nowych materiałów”: **Proponowana nowa kampania**: 2 materiały (`m00_page`, `m01_page`), wynik około 1,0, z wyjaśnieniem połączenia. Strona z pierogami zostaje poza nią.

## 7. Wyszukiwanie w bibliotece reklam na żywo (40 s, może się nie udać)

- Kliknij **Wyszukiwanie w bibliotece reklam**. Słowo kluczowe: `Sweet Bonanza`, „Najwięcej reklam” 10–20 (domyślnie 20), **Szukaj**.
- Status odświeża się co 3 s; w próbie wyszukiwanie trwało 17–23 s (headless Chromium po stronie API).
- Oczekiwane: „status: gotowe”, liczniki: reklamy, nowe reklamy, ile dołączyło do znanych grup, nowe grupy. Jeśli wszystkie reklamy były już w zbiorze („Wszystkie znalezione reklamy były już w zbiorze…”), to też jest poprawny wynik: powiedz, że deduplikacja działa, i przejdź dalej.
- Powiązanie z materiałem organizatora 10 („App Store – Słodka Bonanza”, domena shop-77vault.xyz): w **Nowy materiał** wklej `https://shop-77vault.xyz/app`, **Przypisz**. Oczekiwane: „dołącz materiał 10”, wynik około 1,1; „Rozstrzyga ta sama domena: shop-77vault.xyz”.
- Nie klikaj w demo **Analizuj znalezione reklamy**: uruchamia nowy przebieg na wszystkich zebranych reklamach. Zamiast tego pokaż gotowy przebieg na reklamach (plan B, punkt 3).

## 8. Metryki i eksport (40 s)

- Kliknij **Eksport**. Na górze liczby z przebiegu: materiały, grupy na każdym poziomie, połączenia i blokady.
- Przyciski pobierania: `dataset.csv` i `dataset.jsonl` (zbiór wzbogacony: wiersz na materiał, główne cechy, grupa na każdym poziomie), `explanations.json` (wszystkie wyjaśnienia po polsku), `report.md`, `graph.json`. W rozwijanym „Raport przebiegu” widać raport.
- Metryki jakości (z `docs/METHODOLOGY.md`, odtwarzalne skryptami z `eval/`): 13/13 leave-one-out na materiałach organizatora; na 113 materiałach zewnętrznych precyzja/czułość par 1,00/0,84 (kampania) i 0,97/0,89 (operator), 0 grup mieszających oszustwa z phishingiem; 0 błędnych dołączeń w teście syntetycznych wariantów.
- Przebiegi sprzed dodania eksportu pokazują ostrzeżenie „Ten przebieg powstał przed dodaniem eksportu…”.

## 9. Opcjonalnie: bot na X (30 s)

- Ktoś oznacza bota pod podejrzanym postem; `bot/xbot` zbiera oznaczenia, a post staje się materiałem ze źródłem `x_post`.
- W interfejsie: link z posta wklej w **Nowy materiał** (adres nie jest otwierany) i pokaż decyzję. Bot działa osobno (`python -m xbot` w `bot/`) i potrzebuje kluczy X API z `.env`; bez nich pomiń ten krok.

## Plan B: co pokazać, gdy coś zawiedzie

Zasada: wszystko poza krokiem 7 działa bez sieci (Cytoscape.js jest dołączony w `ftf/web/vendor`). Przed demo zapisz na kartce trzy identyfikatory przebiegów z `GET /api/runs` (w próbie):

| Przebieg | Do czego |
|---|---|
| `20261122T021847Z-905d39` | materiały organizatora, daty rejestracji domen, eksport (główny) |
| `20261121T192559Z-f06b79` | reklamy z biblioteki Meta zebrane wcześniej (48 grup) |
| `20261122T022533Z-ecb1d5` | 5 stron syntetycznych (`tests/fixtures`) |

1. **Nie ma sieci.** Krok 7 pomiń. Wszystkie pozostałe kroki działają lokalnie, także wklejanie adresów (adres nie jest otwierany).
2. **Meta blokuje sesję albo brak Chromium.** Komunikat „Wyszukiwanie się nie powiodło…” jest oczekiwany i nie psuje aplikacji. Pokaż: (a) w „Zbiór i przebieg” przebieg `f06b79` i jego grupy w „Kampanie”; (b) dołączenie do materiału 10 przez wklejenie `https://shop-77vault.xyz/app` w „Nowy materiał” (sieć niepotrzebna).
3. **Streamlit nie startuje albo się zawiesza.** Otwórz `http://localhost:8000/` (wbudowany interfejs API, ta sama logika). Lista przebiegów u góry: wybierz `905d39`. Sekcje: 1. przepływ danych, 2. kampanie i powiązania (z grafem), 3. wyjaśnienie, 4. nowe materiały (pole na adresy i nazwy, wgrywanie plików, przycisk **Przypisz**), 5. biblioteka reklam. Scenariusz kroków 1–6 przechodzi tam tak samo.
4. **API nie działa** („Brak połączenia z API (…)” w Streamlit). Uruchom uvicorn ponownie (polecenie wyżej) albo popraw „Adres API” w panelu bocznym. Przebiegi leżą w `runs/` i są od razu widoczne po starcie, nic nie trzeba liczyć od nowa.
5. **Docker nie działa.** Demo nie wymaga Dockera: API i Streamlit z `.venv` na hoście (Przygotowanie). Gdy działa tylko Docker, Streamlitu w kontenerze nie ma: użyj `http://localhost:8000/` (punkt 3), materiały są pod `/materials`.
6. **Nic graficznego nie działa.** Linia poleceń, na przygotowanym przebiegu (`RUN=20261122T021847Z-905d39`):
   ```bash
   curl -s localhost:8000/api/runs/$RUN | python3 -m json.tool | head -60          # etapy i liczniki
   curl -s "localhost:8000/api/runs/$RUN/campaigns?level=campaign" | python3 -m json.tool | head -40
   curl -s "localhost:8000/api/runs/$RUN/explain/link?a=48&b=61/strona_1&level=campaign" | python3 -m json.tool | head -20
   curl -s -XPOST "localhost:8000/api/runs/$RUN/assign" --form-string 'urls=https://civicdaybook.live/artykul/brzoska-2'
   less runs/$RUN/06_report/report.md
   ```
   Bez API: `.venv/bin/python -I -m ftf.pipeline --data … --rdap-offline --no-video` wypisuje te same liczniki etapów, a raport jest w `runs/<id>/06_report/report.md`.
7. **Komunikaty, które mogą się pojawić.** „Brak dostępu do tej ścieżki”: folder spoza `FTF_ALLOWED_ROOTS` (w Dockerze użyj `/materials`). „Przebieg jeszcze się nie zakończył”: poczekaj, aż wszystkie etapy będą zielone. „Nie znaleziono materiału do analizy”: w wysłanych plikach nie ma HTML, HAR, MHTML, obrazu ani wideo.
