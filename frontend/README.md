# Frontend: miejsce na interfejs

Działa już prosty interfejs demo wbudowany w backend (`ftf/web/index.html`, czysty HTML i JS, bez budowania), dostępny pod `http://localhost:8000/`. Pokrywa wszystkie widoki z listy poniżej i wymóg „prostego interfejsu graficznego”. Docelowy front może go zastąpić; logikę wywołań API widać w tym jednym pliku.

Tu powstaje interfejs (technologia dowolna). Backend jest gotowy i opisany w [`../docs/API.md`](../docs/API.md), a przepływ danych w [`../docs/DATA_FLOW.md`](../docs/DATA_FLOW.md).

## Widoki, które musimy pokazać (wymagania zadania)

1. **Uruchomienie analizy:** wskazanie folderu materiałów albo wgranie plików, potem start przebiegu.
2. **Przepływ danych:** etapy z `GET /api/runs/{id}` (`stages[]`): status, czas, liczniki wejść i wyjść, linki do artefaktów. Przebieg ma być widoczny na żywo, więc odpytujemy w trakcie.
3. **Kampanie:** lista grup z poziomem pewności i rodzinami dowodów, przełącznik poziomu (strona, kampania, operator, narzędzie).
4. **Graf:** węzły pokolorowane według grupy, krawędzie podpisane głównymi rodzinami dowodów.
5. **„Dlaczego połączone”:** wykres kaskadowy z `hits[]`, czyli wkład każdej rodziny. Wartości pominięte jako powszechne pokazujemy przekreślone, a konflikty (dowód przeciw) osobno.
6. **Materiał:** ślad przez etapy (`items/{id}`): pliki wejściowe, cechy, wzbogacenie, połączenia na każdym poziomie.
7. **Nowy materiał:** upload i decyzja `attach` / `ambiguous` / `new` z kandydatami i dowodami.
8. **Opcjonalnie: wyszukiwanie w bibliotece reklam Meta** przez `POST /api/discover`, potem przebieg na `data/discover/features`.

## Jak pokazywać wyjaśnienia

Każde wyjaśnienie z `GET /api/runs/{id}/explain/...` ma gotowe zdanie po polsku (`sentence`) i części do narysowania (kształt w `docs/API.md`, przykłady w `fixtures/explain_*.json`).

- **Zdanie na górze:** `sentence` jako lead. Pod nim etykieta siły (`strength`: pewne, mocne, umiarkowane).
- **Wykres kaskadowy:** `waterfall[]` po kolei, słupek na krok (`delta`), linia progu na `threshold`. Kroki `decisive` wyróżnione kolorem, `cap` i `conflict` jako ujemne, `corroboration_unused` (gdy nie ma dowodu głównego) wyszarzone.
- **Najpierw rozstrzygające:** lista `decisive` (dowód, bez którego połączenia nie byłoby), potem `supporting`. Każda część ma `text` i `values[]` z `rarity` („występuje w 2 z 13 materiałów”). Pusta lista `decisive` oznacza dowody nadmiarowe: napisać to wprost.
- **Powszechne przekreślone:** `ignored_common[]` jako ~~wartość~~ z liczbą materiałów (`items` z `of`).
- **Przeciw osobno:** `against[]` na czerwono; `veto: true` znaczy, że połączenie jest zablokowane.
- **Niepołączone:** `reason` i `missing` („brakuje 0,3 do progu 0,8”).
- **Grupa:** `common[]` jako tabela „co mają wspólnego” (`members` z `size`), `decided_by[]` jako słupki, `nearest_other` jako ramka „dlaczego nie razem z …”.
- **Materiał bez grupy:** `nearest[]` z `reason` i `missing`.
- **Nowy materiał:** `levels.campaign.explanation.sentence` i `best_link` w tym samym widoku co połączenie.

## Praca bez backendu

`fixtures/*.json` to prawdziwe odpowiedzi API na syntetycznym zbiorze (5 stron, 2 kampanie, 1 strona niepowiązana). Nazwy plików odpowiadają endpointom z tabeli w `docs/API.md`.

## Uruchomienie backendu

```bash
cd ..
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/uvicorn ftf.api:app --reload --port 8000
# dokumentacja: http://localhost:8000/docs
# szybki przebieg na danych syntetycznych:
curl -X POST localhost:8000/api/runs -H 'content-type: application/json' \
  -d "{\"data\": \"$(pwd)/tests/fixtures/materials\", \"no_video\": true}"
```
