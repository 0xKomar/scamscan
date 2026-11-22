# Scenariusz demo (6–7 minut)

Interfejs demo to aplikacja Streamlit w `app/`. Jest cienkim klientem API (`ftf/api.py`): nie liczy niczego sama, a materiały wysyła tylko do naszego API. Strony docelowe nie są otwierane, ani przez aplikację, ani przez API.

## Przygotowanie (przed jury)

```bash
uv pip install --python .venv/bin/python -e ".[dev,demo]"     # streamlit 1.54.0
# terminal 1: API
.venv/bin/python -I -m uvicorn ftf.api:app --port 8000
# terminal 2: interfejs
FTF_API_URL=http://localhost:8000 .venv/bin/streamlit run app/streamlit_app.py
#   -> http://localhost:8501
```

Wcześniej, na spokojnie:

1. Uruchom przebieg na materiałach organizatora (sekcja „Zbiór i przebieg”, folder z materiałami, „Uruchom analizę”). Trwa kilka minut z wideo, około minuty bez wideo. W czasie demo wybierasz gotowy przebieg z listy.
2. Przygotuj w Finderze folder z plikami do wgrania: HTML materiału 48, sam plik `acrosscommunities.live.har` z materiału 2, oraz `tests/fixtures/materials/*/page.html` (strony syntetyczne).
3. Raz sprawdź „Wyszukiwanie w bibliotece reklam” (patrz krok 7): jeśli Meta blokuje sesję, w demo użyj planu awaryjnego.

Identyfikatory grup (`C-002`, `P-003`) zależą od przebiegu. Poniżej są te z przebiegu na 13 materiałach organizatora; jeśli w Twoim przebiegu są inne, szukaj po materiałach (`1`, `2`, `48`, `61/…`).

## 1. Zbiór i przebieg (40 s)

- Kliknij **Zbiór i przebieg**. Po prawej w „Istniejący przebieg” wybierz przebieg na materiałach organizatora i kliknij **Wybierz ten przebieg**.
- Widać sześć etapów: ingest → extract → enrich → link → group → report, każdy z licznikami.
- Oczekiwane: `ingest` 13 materiałów (html 12, har 11, media 25); `extract` 13 rekordów, 0 z błędami; `enrich` 12 z datą rejestracji domeny; `link` na poziomie kampanii 5 połączonych par, 6 zablokowanych dowodem przeciw; `group` kampania: 3 grupy, 6 materiałów osobno.
- Co powiedzieć: każdy etap zostawia artefakt, więc każdą liczbę da się sprawdzić.

## 2. Kampanie i graf (80 s)

- Kliknij **Kampanie**, poziom **kampania**. Tabela: `C-001` (3 strony na glowpixel.org), `C-002` (materiały 1 i 2), `C-003` (materiał 14). Kolumny: rozmiar, pewność, rodziny dowodów, materiał reprezentatywny, najsłabsze połączenie.
- Kliknij wiersz `C-002`: dwie podróbki artykułu „«Wiem, kto strzelał»…” na dwóch domenach (civicdaybook.live, acrosscommunities.live). Pod spodem miniatury zrzutów, oś czasu (przechwycenia i rejestracja domen) i wyjaśnienie grupy: wspólny identyfikator kampanii i landingu w trackerze AIO, te same pliki strony.
- Przełącz poziom na **duplikaty**: `P-003` to ta sama podróbka w stylu TVN24 („37 minut po emisji wyprowadzono go w kajdankach…”) na dwóch domenach, novumfy.com (48) i glowpixel.org (61/strona_1).
- Przełącz na **narzędzia**: `T-001` łączy 7 materiałów na 5 domenach (1, 2, 3, 48, 61/…): ten sam kit i platforma, ale nie ta sama kampania.
- Kliknij **Graf**, poziom **narzędzia**. Kolor to grupa, grubość krawędzi to waga. Najedź na krawędź `1 ↔ 2`: pod grafem pojawia się waga 9,34 i najsilniejsze dowody (`same_landing`, `shared_page_assets`, `campaign_id`). Pod grafem lista „Wyjaśnij krawędź” rozpisuje dowolną krawędź.

## 3. Wyjaśnienie połączenia i braku połączenia (60 s)

- Kliknij **Dlaczego połączone?**, poziom **kampania**, przycisk **Przykład: połączenie** (para 1 i 2).
  Oczekiwane: „połączone · siła: pewne”, waga 9,34 przy progu 0,8, zdanie po polsku, listy dowodów wspierających, wykres kaskadowy z czerwoną linią progu (dowody główne, potwierdzające, limit potwierdzeń, premia). „Żaden dowód nie jest konieczny: 4 z nich wystarczyłyby osobno.”
- Kliknij **Przykład: brak połączenia (weto)** (para 48 i 61/strona_1) albo wybierz ręcznie A = `1`, B = `48`.
  Oczekiwane: czerwony komunikat „weto”. Zdanie: inny identyfikator kampanii AIO i inny właściciel konta AIO, mimo że łączą je identyczne pliki strony. „Czego brakuje do progu: połączenie zablokowane, dopóki identyfikatory się różnią.” Na dole: „Na poziomie narzędzia te materiały są połączone”.
- Co powiedzieć: ten sam szablon to nie ta sama kampania. Jednoznaczny identyfikator wygrywa z podobieństwem.

## 4. Nowy materiał: wariant, materiał niezwiązany, duplikat (70 s)

Kliknij **Nowy materiał**.

- **Wariant**: w polu tekstowym wpisz `https://civicdaybook.live/artykul/brzoska-2` i kliknij **Przypisz**.
  Oczekiwane: „dołącz C-002”, wynik 1,12 przy progu 0,8; „Rozstrzyga ta sama domena: civicdaybook.live”. Adres nie jest otwierany: liczy się sam napis.
- **Materiał niezwiązany**: wyczyść pole, wgraj `tests/fixtures/materials/unrelated_page/page.html` (przepis na pierogi), **Przypisz**.
  Oczekiwane: „nowa grupa”, wynik 0; „materiał nie dzieli dowodów z żadnym opublikowanym materiałem”.
- **Duplikat**: wgraj plik HTML materiału 48 („37 minut po emisji…html”), **Przypisz**, przełącz poziom na **duplikaty**.
  Oczekiwane: „dołącz P-003”, wynik około 3,4: ta sama strona co 48 i 61/strona_1.
- Przy każdej decyzji: wynik, drugi kandydat i jego wynik, margines, decyzje na innych poziomach i rozpisane najlepsze połączenie.

## 5. Niepełne dane: sam HAR (30 s)

- Usuń poprzednie pliki, wgraj tylko `2/acrosscommunities.live.har` (bez HTML i zrzutu), **Przypisz**, poziom **kampania**.
- Oczekiwane: „dołącz C-002”, wynik około 8,9. Lista cech pokazuje, co dało się odczytać z samego ruchu sieciowego (domena, identyfikatory trackera, zasoby strony).
- Co powiedzieć: brak zrzutu czy HTML nie blokuje analizy; decyzja opiera się na tym, co jest.

## 6. Partia, która tworzy nową kampanię (40 s)

- Wgraj naraz trzy pliki: `tests/fixtures/materials/campaign_a_v1/page.html`, `campaign_a_v2/page.html`, `unrelated_page/page.html`. Upewnij się, że „każdy plik to osobny materiał (partia)” jest zaznaczone. **Przypisz**.
- Oczekiwane: każdy z trzech materiałów osobno dostaje „nowa grupa” (nie pasują do kampanii organizatora). Niżej „Grupy wśród nowych materiałów”: **Proponowana nowa kampania**: 2 materiały (`m00_page`, `m01_page`), wynik około 1,0, z wyjaśnieniem połączenia. Strona z pierogami zostaje poza nią.

## 7. Wyszukiwanie w bibliotece reklam na żywo (60 s)

- Kliknij **Wyszukiwanie w bibliotece reklam**. Słowo kluczowe: `Sweet Bonanza`, „Najwięcej reklam” 10–20, **Szukaj**.
- Status odświeża się co 3 s; wyszukiwanie trwa około 1–2 minut (headless Chromium po stronie API). W tym czasie opowiedz krok 8 i wróć.
- Oczekiwane po zakończeniu: „status: gotowe”, liczba reklam, a jeśli podsumowanie zmieściło się w logu, sekcja „New ads attached to existing campaigns” (które reklamy dołączyły do znanych grup reklam i przez jakie dowody).
- Powiązanie z materiałem organizatora 10 („App Store – Słodka Bonanza”, domena shop-77vault.xyz): w **Nowy materiał** wklej adres strony docelowej reklamy, np. `https://shop-77vault.xyz/app`, **Przypisz**. Oczekiwane: „dołącz materiał 10”, wynik 1,12; „Rozstrzyga ta sama domena: shop-77vault.xyz”. Sama fraza `Sweet Bonanza` wraca jako „nowa grupa”: narracja tylko potwierdza, nie łączy.
- Przycisk **Analizuj znalezione reklamy** uruchamia przebieg na wszystkich zebranych reklamach (zakładka „Zbiór i przebieg” pokazuje postęp, potem „Kampanie”: około 48 grup reklam).

Plan awaryjny (brak sieci, brak Chromium albo Meta blokuje sesję): komunikat „Wyszukiwanie się nie powiodło…” jest oczekiwany i nie psuje aplikacji. Wtedy: (a) wybierz w „Zbiór i przebieg” gotowy przebieg na `data/discover/features` (reklamy zebrane wcześniej) i pokaż go w „Kampanie”, (b) pokaż dołączenie do materiału 10 przez wklejenie `https://shop-77vault.xyz/app` jak wyżej; to nie wymaga sieci.

## 8. Metryki i eksport (40 s)

- Kliknij **Eksport**. Na górze liczby z przebiegu: materiały, grupy na każdym poziomie, połączenia i blokady.
- Przyciski pobierania: `dataset.csv` i `dataset.jsonl` (zbiór wzbogacony: wiersz na materiał, główne cechy, grupa na każdym poziomie), `explanations.json` (wszystkie wyjaśnienia po polsku), `report.md`, `graph.json`. W rozwijanym „Raport przebiegu” widać raport.
- Metryki jakości (z `docs/METHODOLOGY.md`, odtwarzalne skryptami z `eval/`): 13/13 leave-one-out na materiałach organizatora; na 113 materiałach zewnętrznych precyzja/czułość par 1,00/0,84 (kampania) i 0,97/0,89 (operator), 0 grup mieszających oszustwa z phishingiem; 0 błędnych dołączeń w teście syntetycznych wariantów.
- Uwaga: przebiegi sprzed dodania eksportu nie mają `dataset.*`; przycisk pokazuje wtedy „brak w tym przebiegu”. Uruchom nowy przebieg.

## 9. Opcjonalnie: bot na X (30 s)

- Ktoś oznacza bota pod podejrzanym postem; `bot/xbot` zbiera oznaczenia, a post staje się materiałem ze źródłem `x_post`.
- W interfejsie: link z posta wklej w **Nowy materiał** (adres nie jest otwierany) i pokaż decyzję. Bot działa osobno (`python -m xbot` w `bot/`) i potrzebuje kluczy X API z `.env`; bez nich pomiń ten krok.

## Gdy coś nie działa

- „Brak połączenia z API (…)”: API nie działa albo inny adres. Uruchom uvicorn albo popraw „Adres API” w panelu bocznym.
- „Brak dostępu do tej ścieżki”: folder spoza `FTF_ALLOWED_ROOTS`. Użyj folderu dozwolonego na serwerze (w Dockerze `/materials`).
- „Przebieg jeszcze się nie zakończył”: poczekaj, aż wszystkie etapy będą zielone.
- Brak sieci w ogóle: wszystko poza krokiem 7 działa lokalnie (Cytoscape.js jest dołączony w `ftf/web/vendor`).
- Awaria Streamlit: ten sam przebieg pokazuje wbudowany interfejs pod `http://localhost:8000/`.
