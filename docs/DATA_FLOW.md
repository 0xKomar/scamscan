# Przepływ danych

Każdy przebieg analizy (*run*) przechodzi przez sześć etapów. Każdy etap zapisuje własny artefakt w `runs/<run_id>/` i dopisuje do `run.json` swój status, czas, wejścia, liczniki wyjść oraz listę artefaktów. Dzięki temu można prześledzić, co się stało z każdym materiałem: na dysku, przez API (`GET /api/runs/{id}`) albo w interfejsie.

```mermaid
flowchart LR
    subgraph Źródła
        A1[Folder materiałów<br/>HTML, HAR, MHTML,<br/>zrzuty, wideo, info.json]
        A2[Biblioteka reklam Meta<br/>ftf.discover]
        A3[Zbiory publiczne<br/>ftf.adapters]
        A4[Nowy materiał<br/>upload w API]
        A5[Zgłoszenia z X<br/>bot + ftf.intake.xposts]
    end
    A1 --> S1[1. ingest<br/>podział na materiały]
    S1 --> S2[2. extract<br/>rekord cech na materiał]
    A2 --> R[(rekordy cech JSON)]
    A3 --> R
    A5 --> R
    S2 --> R
    R --> S3[3. enrich<br/>RDAP, cechy z HTML/HAR,<br/>filtr infrastruktury, obrazy]
    S3 --> S4[4. link<br/>porównanie par,<br/>wagi dowodów na 4 poziomach]
    S4 --> S5[5. group<br/>grupy + stałe ID kampanii]
    S5 --> S6[6. report<br/>wyjaśnienia]
    S5 --> API[(API / front)]
    S6 --> API
    A4 --> X[extract jednego materiału] --> M[przypisanie do<br/>opublikowanych grup] --> API
```

## Etapy

| # | Etap | Wejście | Co robi | Artefakt | Liczniki w `run.json` |
|---|---|---|---|---|---|
| 1 | `ingest` | folder materiałów (tylko odczyt) | Dzieli pliki na materiały: jeden folder to jeden materiał, podfoldery ze stroną to osobne materiały z rodzicem, a HAR trafia do strony, której adres zawiera. | `01_ingest/items.json` | liczba materiałów, pliki według rodzaju, materiały bez strony |
| 2 | `extract` | materiały | Wyciąga cechy z typami: identyfikatory trackerów i reklam, domeny i hosty, hashe plików i obrazów, szkielet DOM, klasy CSS, kształt żądań, tekst, OCR zrzutów i napisów, parametry linku. Tokeny i IP odwiedzających są zapisywane tylko jako hashe. | `02_extract/features/*.json`, `coverage.md` | rekordy, rekordy z błędami, typy cech, wartości |
| 3 | `enrich` | rekordy cech | Dodaje daty rejestracji domen (RDAP), cechy niezależne od kitu z surowego HTML i HAR, usuwa wspólną infrastrukturę (CDN, analityka, Cloudflare), łączy podobne obrazy i oznacza wartości powszechne. | `03_enrich/corpus.json` | próg „powszechności”, wartości z listy tła, materiały z datą rejestracji |
| 4 | `link` | korpus | Porównuje każdą parę materiałów rodzina po rodzinie (`config/relations.toml`) i liczy wagę krawędzi na czterech poziomach. | `04_link/stats.json` | pary z dowodami, połączenia, blokady konfliktem, cięcia mostów |
| 5 | `group` | krawędzie | Spójne składowe grafu to grupy. Rejestr nadaje stałe identyfikatory kampanii między przebiegami. | `05_group/graph.json`, `05_group/state.json` | grupy, materiały w grupach, niepołączone, zdarzenia rejestru |
| 6 | `report` | graf | Opisuje każdą grupę i każde połączenie: co łączy, ile waży, co zostało pominięte, co blokuje. | `06_report/report.md` | liczba linii |

**Tekst z obrazów i wideo w `extract`.** Tekst z OCR zrzutów ekranu, napisów wypalonych w wideo i do 8 największych obrazów z folderu `*_files` strony (krótszy bok co najmniej 200 px) trafia do `ocr_text` rekordu i do cechy `ocr_shingle` (rodzina `creative_text`). Shingle liczy ta sama funkcja co dla reklam z biblioteki Meta (`ftf.discover.to_records.creative_shingles`); wcześniej odrzucane są linie interfejsu platformy (karta biblioteki reklam, przyciski, formularz komentarza), bo powtarzają się przy każdej reklamie. Pliki SVG (najczęściej logotypy) są rasteryzowane przez `rsvg-convert` (lub `cairosvg`, jeśli jest; inaczej pomijane) i dostają pHash/dHash jak inne obrazy, z niższym progiem entropii. Ikona strony (nazwa `favicon`/`.ico`, plik z `<link rel=icon>` albo `data:` URI) dostaje poza hashem pliku także `favicon_phash`, więc ta sama ikona zapisana w innym formacie też się zgadza. Segmenty `.ts` wymienione w playliście `.m3u8` są łączone (ffmpeg concat, bez ponownego kodowania) i analizowane jako jedno wideo. Wyniki OCR i wideo są w cache `_cache/` według hasha treści.

Jeśli przebieg dostaje gotowe rekordy (`features` zamiast `data`, np. z crawlera biblioteki Meta), etapy 1 i 2 mają status `skipped` z podanym powodem.

## Poziomy powiązania

| Poziom | Znaczenie | Przykładowe dowody tworzące połączenie |
|---|---|---|
| `page` | ta sama strona wystawiona drugi raz | ten sam landing w trackerze, identyczne pliki, ten sam tytuł, ten sam układ DOM |
| `campaign` | ta sama kampania | ten sam identyfikator kampanii w trackerze, ta sama strona reklamodawcy, ta sama domena, ta sama oferta, ten sam tekst w kreacji |
| `operator` | to samo konto operatora | ten sam właściciel w trackerze, ten sam piksel lub konto reklamowe, wspólny niepubliczny host, klucze afiliacyjne |
| `tooling` | ten sam kit lub platforma | ten sam szablon, kształt żądań, ścieżki plików kitu, słownik klas CSS, ten sam rzadki obraz |

## Jak powstaje krawędź

1. **Waga wartości.** Każda wspólna wartość waży tym więcej, im jest rzadsza w korpusie. Wartości powszechne (w zbyt wielu materiałach albo na liście tła z 2 tys. zwykłych stron) są pokazywane jako „pominięte”. Identyfikatory jeden do jednego, np. strona reklamodawcy, zawsze mają pełną wagę.
2. **Dowód główny.** Tylko rodziny z danego poziomu lub niższego mogą stworzyć połączenie.
3. **Dowód potwierdzający.** Rejestrator, czas rejestracji, nazwy plików, parametry URL, narracja, ikona strony oraz rodziny z wyższych poziomów tylko wzmacniają istniejące połączenie, najwyżej o 25% wagi dowodu głównego.
4. **Premia za różnorodność.** +0,15 za każdą kolejną rodzinę dowodu głównego, najwyżej za trzy.
5. **Dowód przeciw.** Inna oferta odejmuje wagę. Inny identyfikator kampanii albo właściciela w trackerze blokuje połączenie (weto).
6. **Próg.** Krawędź istnieje od wagi 0,8.
7. **Zabezpieczenie przed łańcuchowaniem.** Pojedyncza słaba krawędź, która trzyma razem dwie grupy po co najmniej dwa elementy, jest przecinana i raportowana.

## Nowy materiał

`POST /api/runs/{id}/assign` wyciąga cechy z wgranych plików i porównuje je z grupami, które przebieg już opublikował. Nie przebudowuje ich, więc dodanie materiału nie zmienia tego, co widzi front. Wynik dla każdego poziomu to `attach`, `ambiguous` (druga grupa w granicy 0,25) albo `new`, z dowodami dla najlepszych kandydatów.
