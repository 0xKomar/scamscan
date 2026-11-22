# API dla frontu

Start: `.venv/bin/uvicorn ftf.api:app --reload --port 8000`. Interaktywna dokumentacja OpenAPI jest pod `http://localhost:8000/docs`, a schemat pod `/openapi.json`, więc można z niego wygenerować klienta TypeScript.

Przykładowe odpowiedzi każdego endpointu leżą w `frontend/fixtures/`. Powstały na syntetycznych materiałach z `tests/fixtures/materials`, więc front można budować bez uruchomionego backendu. Odświeża je `python scripts/export_api_examples.py`.

## Typowy przebieg w interfejsie

1. `POST /api/runs` z `{"data": "/ścieżka/do/materiałów"}` zwraca `{"id", "poll"}`.
2. Odpytuj `GET /api/runs/{id}` co około sekundę i pokazuj etapy po kolei (`stages[]` ze statusem, czasem, `outputs` i `artifacts`). To jest widok przepływu danych.
3. Gdy `status == "done"`:
   - `GET /api/runs/{id}/campaigns?level=campaign` daje listę kampanii;
   - `GET /api/runs/{id}/graph?level=campaign` daje graf (węzły z `group`, krawędzie z `families`);
   - kliknięcie kampanii: `GET /api/runs/{id}/campaigns/{group_id}` (członkowie i każde połączenie z dowodami);
   - kliknięcie krawędzi: `GET /api/runs/{id}/links?a=..&b=..`, czyli „dlaczego połączone”;
   - kliknięcie materiału: `GET /api/runs/{id}/items/{item_id}`, czyli ślad materiału przez etapy.
4. Nowe materiały: `POST /api/runs/{id}/assign` (multipart) zwraca decyzję dla każdego materiału i poziomu oraz propozycje nowych kampanii (szczegóły niżej).
   - `urls`: adres, domena albo nazwa produktu, po jednej w wierszu (pole może się powtarzać). **Adres nie jest otwierany**: rekord powstaje z samego napisu (`page_domain`, `page_reg_domain`, `page_tld`, `landing_path_pattern`, nazwy parametrów, liczbowe identyfikatory reklam); nazwa produktu trafia do `offer_name` i tekstu.
   - `files`: pliki. Domyślnie wszystkie luźne pliki to jeden materiał; prefiks folderu w nazwie pliku (`matA/page.html`, tak wysyła folder przeglądarka) daje osobny materiał na folder; `?separate=true` robi z każdego luźnego pliku osobny materiał.
   - `?no_video=true` pomija wideo (domyślnie wideo jest analizowane).

## Endpointy

| Metoda i ścieżka | Do czego | Przykład |
|---|---|---|
| `GET /api/health` | czy backend działa | – |
| `GET /api/pipeline` | definicja etapów i poziomów (legenda do widoku przepływu) | `pipeline.json` |
| `GET /api/relations` | rodziny dowodów: poziom, waga, czy tylko potwierdzają, czy to identyfikator, opis (legenda do wyjaśnień) | `relations.json` |
| `GET /api/labels` | polskie nazwy poziomów, rodzin dowodów (`families.<nazwa>.label`, `describe`), typów cech i wartości (`config/labels_pl.toml`) | — |
| `POST /api/runs` | start przebiegu w tle: `data` albo `features`, opcjonalnie `rdap`, `no_video`, `keep_registry` | – |
| `GET /api/runs` | lista przebiegów, najnowsze najpierw | `runs.json` |
| `GET /api/runs/{id}` | status i etapy przebiegu (przepływ danych) | `run.json` |
| `GET /api/runs/{id}/artifacts/{path}` | surowy artefakt etapu, np. `06_report/report.md` | – |
| `GET /api/runs/{id}/campaigns?level=` | grupy na poziomie (z `representative`, `weakest_link`, `thumbnail`), niepołączone materiały, zdarzenia rejestru, przecięte mosty | `campaigns.json` |
| `GET /api/runs/{id}/campaigns/{group_id}?level=` | członkowie grupy (z `first_seen`, `last_seen`, `registered`, `media`) i połączenia z dowodami; `timeline` grupy | `campaign_detail.json` |
| `GET /api/runs/{id}/media?item=&n=` | n-ty obraz materiału (zrzut ekranu, kreacja reklamy) do miniatur; tylko obrazy, tylko spod folderu wejściowego przebiegu i `FTF_ALLOWED_ROOTS` | – |
| `GET /api/runs/{id}/graph?level=&linked_only=` | węzły i krawędzie do wizualizacji | `graph.json` |
| `GET /api/runs/{id}/links?a=&b=&level=` | rozpisanie jednej krawędzi | `link.json` |
| `GET /api/runs/{id}/items` | wszystkie materiały | `items.json` |
| `GET /api/runs/{id}/items/{item_id}` | ślad materiału: `1_input`, `2_features`, `3_enrichment`, `4_5_links_and_groups`, `signals` | `item_trace.json` |
| `GET /api/runs/{id}/explain/link?a=&b=&level=` | wyjaśnienie po polsku, dlaczego dwa materiały są (albo nie są) połączone | `explain_link.json`, `explain_link_unlinked.json` |
| `GET /api/runs/{id}/explain/group/{group_id}?level=` | co łączy członków grupy, co ją trzyma, co odróżnia od najbliższego materiału z zewnątrz | `explain_group.json` |
| `GET /api/runs/{id}/explain/item/{item_id}?level=` | dlaczego materiał jest w grupie albo dlaczego został sam; bez `level` wszystkie poziomy | `explain_item.json`, `explain_item_alone.json` |
| `POST /api/runs/{id}/assign` | nowe materiały (pliki i/lub `urls`) i przypisanie do opublikowanych grup; każdy poziom ma pole `explanation`; `batch_groups` to grupy wśród nowych materiałów | `assign.json` |
| `GET /api/materials?source=` | materiały zebrane w bazie, z podziałem na źródła | – |
| `GET /api/materials/{id}/history?level=` | do jakiej kampanii materiał należał w kolejnych przebiegach (najnowszy pierwszy) | – |
| `POST /api/discover` | wyszukiwanie w bibliotece reklam Meta w tle (`keywords`, `country`, `days`, `max_total`) | – |
| `GET /api/discover/{job_id}` | status wyszukiwania: `stage` (`search` → `records` → `grouping` → `done` albo `blocked`), `stage_detail`, `round`, `summary`, koniec logu | – |
| `GET /api/discover/rounds` | historia rund (z interfejsu i z harmonogramu), od najnowszej: liczba reklam, nowe, dołączone do kampanii, nowe kampanie, frazy, blokada | – |
| `GET /api/discover/rounds/{round}` | jedna runda: podsumowanie, `attached` / `formed` (z `members` i `materials`: materiały spoza biblioteki w tej samej kampanii) oraz `cards`: karta każdej reklamy (link do biblioteki, strona, tekst, daty, miniatura, kampania, sygnały) | – |
| `GET /api/discover/media/{round}/media/{file}?w=` | pobrana kreacja reklamy, tylko obrazy rastrowe; `w` = miniatura JPEG | – |

**Sygnały ostrzegawcze** (`signals`, w śladzie materiału i w każdym elemencie `items` odpowiedzi `POST /assign`): co materiał oferuje, jak naciska i pod kogo się podszywa, bez werdyktu.
`{"scam_category":[{"value","label"}], "persuasion_technique":[…], "brand_impersonated":[…], "person_ref":[…], "keyword":[do 8 słów], "registered":"<iso>"|null}`.
Etykiety z `config/labels_pl.toml [values]`; `brand_impersonated` i `person_ref` obejmują też dopasowania logo i twarzy z obrazów; `registered` to data rejestracji domeny (RDAP), gdy jest znana.

`level` przyjmuje `page`, `campaign`, `operator` albo `tooling`. Identyfikatory materiałów mogą zawierać `/` (np. `61/strona_1`), co ścieżka `items/{item_id}` obsługuje.

## Jak czytać krawędź (`links`, `campaign_detail.links[]`)

```json
{
  "a": "campaign_a_v1", "b": "campaign_a_v2",
  "weight": 1.9,          // ostateczna waga (0 = brak połączenia)
  "primary": 1.4,         // suma dowodów głównych
  "corroboration": 0.35,  // dowody potwierdzające (najwyżej 25% głównych)
  "bonus": 0.15,          // premia za różnorodność rodzin
  "conflict": 0,          // dowód przeciw (np. inny identyfikator kampanii)
  "linked": true,
  "hits": [               // posortowane według wkładu: gotowe do wykresu kaskadowego
    {"family": "same_copy", "tier": "page", "contribution": 0.7, "strength": 1.0,
     "corroboration_only": false, "values": ["title=..."], "common_ignored": [],
     "detail": "", "conflict": 0, "conflict_values": []}
  ]
}
```

Opis każdej rodziny (`family`) daje `GET /api/relations`. Wartości z `common_ignored` warto pokazać przekreślone: są wspólne, ale zbyt powszechne, żeby coś znaczyć.

## Wyjaśnienia po polsku (`explain/*`)

Wyjaśnienia liczy `ftf/explain.py` na etapie `report` i zapisuje w `06_report/explanations.json` (graf w `05_group/graph.json` ma niezmieniony kształt). Każde zdanie wynika z zapisanych dowodów; jedynym dodatkowym rachunkiem jest kontrfaktyczny: waga krawędzi liczona ponownie bez jednej rodziny dowodów. Etykiety rodzin i typów cech są w `config/labels_pl.toml`. Para, której nie ma w pliku (np. dwa niepołączone materiały), jest wyjaśniana na żądanie.

**Format pliku a odpowiedzi API.** W pliku z góry liczone są wyjaśnienia par, które trzymają grupy (najsilniejsze drzewo rozpinające każdej grupy: n−1 par), par odciętych przez ochronę przed łańcuchowaniem oraz najsilniejszych połączeń każdego materiału. Każda para jest zapisana raz, w `levels[poziom].links` pod kluczem `"a|b"`. W grupach (`groups[id].spanning_links`) i materiałach (`items[id].links`) plik trzyma tylko listy takich kluczy. Endpointy `/explain/group` i `/explain/item` zamieniają klucze na pełne wyjaśnienia (`ftf.explain.resolve_links`), więc odpowiedzi API mają pełne obiekty, jak w `frontend/fixtures/explain_group.json`. Kto czyta `explanations.json` bezpośrednio, rozwiązuje klucze sam: `links[klucz]`. Każdą inną parę wylicza na żądanie `/explain/link` (ta sama funkcja, ten sam wynik).

### Połączenie (`explain/link`)

```json
{
  "a": "1", "b": "2", "level": "campaign",
  "status": "linked",        // linked | cut_by_guard | veto | conflict | unbacked | below_threshold | corroboration_only | common_only | no_evidence
  "linked": true,
  "strength": "pewne",       // pewne (waga ≥ 2 albo rozstrzyga identyfikator jednoznaczny) | mocne (≥ 1,4) | umiarkowane (≥ próg) | brak
  "weight": 2.5, "raw_weight": 2.5, "threshold": 0.8,   // raw_weight: waga przed progiem, wetem i cięciem mostu
  "sentence": "Materiały 1 i 2: połączenie pewne na poziomie „kampania” (waga dowodów 2,5 przy progu 0,8). Rozstrzyga ta sama domena: x.live (występuje w 2 z 13 materiałów). Bez tego dowodu połączenia by nie było. …",
  "decisive":   [Part],      // rodziny, bez których połączenia by nie było (pusta lista = dowody nadmiarowe)
  "supporting": [Part],      // pozostałe dowody za; role: supporting (tworzy połączenie na tym poziomie) albo corroborating (tylko potwierdza)
  "ignored_common": [Value + {"family", "label"}],   // wspólne, ale zbyt powszechne: pokazać przekreślone
  "against":    [Part],      // konflikty i weta (role: against)
  "waterfall": [{"kind": "decisive|primary|corroboration|cap|bonus|conflict|corroboration_unused",
                 "family": "shared_domain", "label": "ta sama domena", "delta": 0.9}],
  "reason": "",              // dla niepołączonych: dlaczego
  "missing": "",             // dla niepołączonych: czego brakuje, np. "brakuje 0,3 do progu 0,8; wystarczyłby jeszcze jeden niezależny dowód, np. …"
  "other_levels": {"page": 0, "campaign": 2.5, "operator": 2.9, "tooling": 3.1}   // waga na każdym poziomie
}
```

`Part`: `{family, label, describe, tier, role, contribution, strength, text, brief, values: [Value], n_shared, ignored_common: [Value], detail, conflict, veto, sufficient_alone}`. `brief` to krótka forma („ta sama domena: domena x.live”), `sufficient_alone` mówi, czy ta rodzina sama utworzyłaby połączenie. `text` to gotowe zdanie, np. „identyczne pliki strony: 12 wspólnych wartości, np. identyczny plik „logo.svg” (występuje w 2 z 13 materiałów)”.

`Value`: `{type, value, text, items, of, rarity, common, background}`: `items` z `of` to liczba niezależnych źródeł z tą wartością i liczba wszystkich źródeł w korpusie, `rarity` to te same liczby słowami. Źródło to strona reklamodawcy albo konto publikujące (`scoring.source_keys`), a bez nich jeden materiał (ponowne zapisy tej samej strony liczą się raz); gdy źródeł jest tyle co materiałów, zdanie mówi „w 2 z 13 materiałów”, inaczej „u 2 z 1028 reklamodawców lub stron” (wartość używana przez jednego reklamodawcę w 40 reklamach liczy się raz). Wartości zapisane jako skrót (fragment tekstu z OCR, skrypt osadzony, bot Telegrama, token) są w `text` oznaczone „(skrót …)”, a wartości wyliczeniowe (kategoria oszustwa, technika perswazji, osoba, marka) mają polskie nazwy z `[values]` w `config/labels_pl.toml`.

Status `unbacked`: waga przekracza próg, ale na poziomie kampanii dwie reklamy z Biblioteki Meta łączy tylko mocny klucz (domena, strona reklamodawcy, oferta) bez potwierdzenia treścią, obrazem, kitem lub serwerem (`[requires.campaign]` w `relations.toml`). Dla `below_threshold`, `corroboration_only` i `common_only` pole `missing` podaje przykładowe rodziny dowodów, które mogłyby utworzyć połączenie na tym poziomie.

Suma `waterfall[].delta` (bez kroków `corroboration_unused`, które pokazują dowody potwierdzające bez dowodu głównego, więc nieliczone) daje `raw_weight`. Krok `cap` to ucięcie dowodów potwierdzających do 25% dowodów głównych.

### Grupa (`explain/group/{group_id}`)

`{id, level, size, members, confidence, score, sentence, common: [Value + {members, size, family, label, primary}], ignored_common, decided_by: [{family, label, links, of}], spanning_links: [Link], nearest_other: {item, group, member, status, raw_weight, reason, missing, sentence} | null}`

- `common`: wartości obecne u co najmniej połowy członków (najmniej dwóch), najpierw te, które na tym poziomie tworzą połączenia;
- `spanning_links`: najsilniejsze połączenia, które razem trzymają grupę (maksymalne drzewo rozpinające), każde jako pełne wyjaśnienie połączenia;
- `decided_by`: ile z tych połączeń rozstrzyga każda rodzina;
- `nearest_other`: najsilniejsza odrzucona krawędź do materiału spoza grupy i powód odrzucenia.

### Materiał (`explain/item/{item_id}`)

Bez `level`: `{id, levels: {page, campaign, operator, tooling}}`, z `level`: jeden obiekt `{id, level, group, size, sentence, links: [Link], nearest: [{item, group, status, raw_weight, weight, reason, missing, sentence}]}`. `links` (do 3 najsilniejszych) jest wypełnione dla materiałów w grupie, `nearest` (do 3 kandydatów) dla materiałów bez grupy.

### Nowe materiały (`assign`)

```json
{
  "batch": "3f2a…",
  "items": [{"item": "upload__3f2a…__url00", "extracted_from": "https://x.example/a", "input": "url|name|files",
             "feature_types": [...], "errors": [], "media": ["/api/runs/…/media?item=…&n=0"],
             "levels": {"campaign": {"decision": "attach", "group_id": "C-001", "explanation": {...}}, ...}}],
  "batch_groups": {"campaign": [{"members": [...], "size": 2, "score": 1.9, "confidence": "medium", "families": [...],
                                 "representative": "...", "weakest_link": 1.2,
                                 "decision": "new_campaign|joins_known", "known_groups": [], "links": [Link]}]},
  "item": "...", "levels": {...}       // pierwszy materiał, jak przed obsługą wielu materiałów
}
```

Każdy materiał jest przypisywany do opublikowanych grup osobno (`ftf.graph.assign`), a grupy wśród samych nowych materiałów liczy ten sam silnik (`build_graph` na korpusie przebiegu z dodanymi materiałami, ograniczony do nowych). `new_campaign`: materiały powiązane ze sobą, a z żadną znaną kampanią; `joins_known`: przynajmniej jeden z nich dołącza do znanej grupy (`known_groups`). `links` to pełne wyjaśnienia połączeń (jak `explain/link`).

### Wyjaśnienie decyzji (`assign` → `levels.<poziom>.explanation`)

`{decision, group_id, score, runner_up, runner_up_group, margin, ambiguity_margin, threshold, sentence, best_link: Link | null}`. `best_link` to wyjaśnienie najlepszej krawędzi nowego materiału do opublikowanego materiału (dla decyzji `new`: najbliższej odrzuconej).

## Ustawienia przez zmienne środowiskowe

- `FTF_RUNS_DIR`: gdzie zapisywać przebiegi (domyślnie `./runs`).
- `FTF_ALLOWED_ROOTS`: lista folderów rozdzielona dwukropkami, z których przebieg może czytać i z których `media` serwuje obrazy. Brak ustawienia oznacza dowolny folder, co jest w porządku tylko lokalnie.
- `FTF_CORS_ORIGINS`: lista originów rozdzielona przecinkami (domyślnie `*`).
