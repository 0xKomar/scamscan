# Grupowanie w kampanie i jego wyjaśnialność

Krótki opis algorytmu grupowania: co robi każdy krok, gdzie jest w kodzie, jakie ma parametry i co z tego kroku widzi analityk w wyjaśnieniu. Pełna metodologia (cechy, rzadkość, ewaluacja): `docs/METHODOLOGY.md`. Parametry: `config/relations.toml`.

## W jednym zdaniu

Materiały łączymy krawędzią tylko wtedy, gdy mają **konkretne wspólne dowody** (ten sam identyfikator kampanii, domena, obraz, tekst, kit strony…), ważone rzadkością. Grupy to spójne składowe grafu takich krawędzi. Słabe połączenia, które sklejałyby dwie osobne kampanie, przecinamy w dwóch krokach (mosty, potem podział na społeczności). **Każda decyzja ma zapisany powód**: dlaczego połączone, dlaczego nie, dlaczego przecięte.

Nie używamy k-means ani klastrowania po embeddingach. Liczby klastrów nie znamy, większość materiałów nie należy do żadnej kampanii, a analityk musi móc sprawdzić każde połączenie. Graf dowodów spełnia te trzy warunki z definicji.

```mermaid
flowchart LR
    A[Materiały<br/>cechy] --> B[1. Pary kandydatów<br/>blocking]
    B --> C[2. Waga krawędzi<br/>dowody, rzadkość, weta]
    C --> D[3. Spójne składowe<br/>powyżej progu]
    D --> E[4a. Ochrona przed<br/>łańcuchowaniem: mosty]
    E --> F[4b. Podział na<br/>społeczności: Louvain]
    F --> G[Grupy + reprezentant,<br/>najsłabsze ogniwo, pewność]
    G --> H[Wyjaśnienia<br/>każdej krawędzi i grupy]
```

## Poziomy powiązań

Grupowanie liczymy osobno na czterech poziomach, od najwęższego:

| poziom | znaczy | przykład dowodu |
|---|---|---|
| `page` | ta sama strona (ponowne przechwycenie) | ten sam adres docelowy, prawie identyczny HTML |
| `campaign` | ta sama kampania | identyfikator kampanii trackera, te same kreacje i tekst |
| `operator` | ten sam operator / konto | ta sama strona reklamodawcy, wspólny backend |
| `tooling` | to samo narzędzie / kit | ślady tego samego kitu phishingowego |

Każda rodzina dowodów ma swój poziom (`tier`). Na danym poziomie liczą się w pełni rodziny z tego samego lub węższego poziomu, a szersze tylko jako potwierdzenie.

## Kroki

### 1. Pary kandydatów (blocking)
`ftf/engine/grouping.py: candidate_pairs`

Nie porównujemy wszystkich par. Parą kandydatów są dwa materiały, które dzielą rzadką wartość cechy zdolnej tworzyć połączenia, jeden z najbardziej charakterystycznych terminów tekstu albo oba mają odcisk HTML. Dzięki temu 3 680 reklam liczy się w około 40 s, a nie w czasie kwadratowym.

### 2. Waga krawędzi
`ftf/engine/evidence.py: pair_hits, edge_at`

Dla każdej pary i każdej rodziny dowodów (`[relations.*]` w configu) liczymy:

- **siłę**: rzadkość wspólnej wartości (wartość używana przez wiele niezależnych stron reklamodawców jest „powszechna” i nic nie wnosi) albo podobieństwo (tekst, obraz), przeskalowane między `floor` a `ceiling`;
- **wkład** = waga rodziny × siła × mnożnik poziomu.

```
waga = dowód główny
     + min(potwierdzenia, 0.25 × dowód główny)       corroboration_cap
     + 0.15 × (liczba niezależnych rodzin − 1, max 3) diversity_bonus
     − konflikt
```

Krawędź **nie powstaje** (waga 0), gdy:
- waga < próg poziomu (`[thresholds]`, 0.8);
- **weto**: różne wartości identyfikatora, który w jednej kampanii jest zawsze taki sam (np. dwa różne identyfikatory kampanii trackera);
- **brak potwierdzenia** (`[requires.campaign]`): dwie reklamy z Biblioteki Meta łączy tylko mocny klucz (strona, domena, nazwa oferty), bez wspólnej treści, kreacji, kitu lub serwera. Prawdziwi reklamodawcy prowadzą różne promocje pod jedną stroną.

### 3. Spójne składowe
`ftf/engine/grouping.py: components`

Union-find po krawędziach z wagą > 0. Wynik jest deterministyczny i nie wymaga podawania liczby grup. Materiał bez krawędzi zostaje sam.

### 4a. Ochrona przed łańcuchowaniem (mosty)
`ftf/engine/grouping.py: apply_chaining_guard`, `[guard] bridge_min_weight = 1.5`

Spójne składowe łączą łańcuchowo: A–B i B–C dają grupę A, B, C, choć A i C nic nie łączy. Jedna słaba krawędź może więc skleić dwie kampanie. Algorytmem Tarjana znajdujemy **mosty**, czyli krawędzie, których usunięcie rozspaja grupę. Most słabszy niż 1.5, który łączy dwie części po co najmniej dwa materiały, przecinamy (od najsłabszego, potem liczymy od nowa).

### 4b. Podział na społeczności (Louvain)
`ftf/engine/grouping.py: split_communities, louvain`, `[guard] community = "louvain"`, `resolution = 0.1`

Most nie łapie dwóch gęstych części trzymanych przez **kilka** słabych połączeń. Ważony Louvain (maksymalizacja modularności) dzieli każdą grupę od 3 materiałów na zwarte społeczności i przecina krawędzie między nimi. Implementacja jest własna, deterministyczna i działa bez sieci. Niska rozdzielczość (0.1) jest wybrana celowo: odcina tylko luźno doczepione części. Od 0.5 w górę Louvain dzieli prawdziwe duże kampanie (F1 na dev 0.94 → 0.88 przy 0.5, 0.12 przy 2.0).

### 5. Opis grupy
`ftf/engine/grouping.py: score_group, group_shape, spanning_edges`

- **pewność** = suma wag krawędzi wewnątrz / liczba członków (wysoka ≥ 2.0, średnia ≥ 1.0, niska);
- **reprezentant**: członek najsilniej powiązany z resztą (przy remisie najbogatszy w dane);
- **najsłabsze ogniwo**: najniższa waga krawędzi w grupie, czyli miejsce, w którym grupa najłatwiej by się rozpadła;
- **szkielet**: najsilniejsze krawędzie trzymające grupę w całości (maksymalne drzewo rozpinające). Kampania z n materiałami ma do n(n−1)/2 połączeń, a n−1 wystarcza, by pokazać, dlaczego się trzyma.

### 6. Przypisanie nowego materiału
`ftf/engine/assignment.py: assign`

Grup nie przebudowujemy. Nowy materiał porównujemy z każdą grupą (najsilniejsza krawędź do dowolnego członka). Wynik to `attach`, `ambiguous` (druga grupa bliżej niż `ambiguity_margin = 0.25`) albo `new`.

## Wyjaśnialność: co widzi analityk

Wyjaśnienia (`ftf/explain.py`, kształty w `docs/API.md`) powstają z tych samych dowodów, z których liczona jest waga. Nic nie jest liczone drugi raz inną metodą. Jedyny dodatkowy rachunek jest kontrfaktyczny: ta sama funkcja wagi bez jednej rodziny mówi, bez których dowodów połączenia by nie było (`decisive`).

**Para materiałów** („Dlaczego połączone?” / „Dlaczego nie?”) ma status, który wskazuje dokładnie krok algorytmu:

| status | krok | co znaczy |
|---|---|---|
| `linked` | 2–3 | połączone; lista dowodów rozstrzygających i wspierających z wartościami i ich rzadkością |
| `below_threshold` | 2 | dowody są, ale za słabe; podaje brakującą wagę i przykład dowodu, który by wystarczył |
| `veto` | 2 | sprzeczne identyfikatory, np. dwa różne id kampanii trackera |
| `unbacked` | 2 | łączy je tylko mocny klucz bez potwierdzenia treścią |
| `conflict` | 2 | dowód przeciw obniżył wagę poniżej progu |
| `common_only` | 2 | wspólne są tylko wartości powszechne (pokazane jako „pominięte”) |
| `corroboration_only` | 2 | wspólne są tylko dowody, które same nie łączą |
| `no_evidence` | 2 | brak wspólnych dowodów |
| `cut_by_guard` | 4a | przecięte jako słaby most; podaje brakującą wagę |
| `cut_by_community` | 4b | przecięte między dwiema zwartymi częściami grupy |

Każde wyjaśnienie pary podaje też wagę na pozostałych poziomach (`other_levels`), np. „nie ta sama kampania, ale ten sam operator”, oraz rozkład wagi krok po kroku (`waterfall`).

**Grupa** ma zdanie po polsku, wspólne dowody, rodziny, które ją tworzą (`decided_by`), szkielet połączeń, reprezentanta, najsłabsze ogniwo i najbliższą inną grupę.

**Przecięte połączenia** trafiają do `graph.json` (`cut_by_guard` z polem `reason`: `bridge` albo `community`). Wynik jest więc widoczny: analityk widzi nie tylko grupy, ale też gdzie i dlaczego algorytm je rozdzielił.

Przykład z materiałów organizatora: 48 i 61/strona_1 mają wspólne dowody, ale różne identyfikatory kampanii trackera, więc status to `veto` z wartościami obu identyfikatorów.

## Jakość (stan na 2026-11-22)

Złoty zbiór par (`eval/gold/`, etykiety: ta sama kampania / ten sam operator / różne). Para jest „połączona”, gdy oba materiały trafiają do **tej samej końcowej grupy**, więc metryka ocenia wynik grupowania, łącznie z łańcuchowaniem, a nie pojedyncze krawędzie.

| F1 | dev (300 par) | walidacja (150) |
|---|---|---|
| kampania | 0.94 | 0.96 |
| operator | 0.97 | 0.99 |

Zbiór testowy (200 par) jest odłożony do jednorazowej oceny. Wartości parametrów (próg mostu, rozdzielczość Louvaina) wybieraliśmy tylko na dev.

**Sprawdzone i odrzucone** (gorzej albo bez zysku): wyuczone wagi (regresja logistyczna, drzewo decyzyjne: gorsze na walidacji), embeddingi tekstu (+4/−1 pary), niższy próg mostu, Louvain z rozdzielczością ≥ 0.5, sędzia LLM dla par z pogranicza (mały zysk, wymaga sieci i klucza).

**Znane słabości**: pojedynczy materiał z pożyczoną rzadką wartością może połączyć dwie kampanie (żadna z ochron nie tnie mostu, gdy po jednej stronie jest jeden materiał); parafrazy tekstu bez wspólnego tytułu i obrazów nie łączą się. Szczegóły: `docs/METHODOLOGY.md` 5.5.

## Gdzie zmienić zachowanie

| chcę… | zmieniam |
|---|---|
| dodać nowy rodzaj dowodu | ekstraktor cechy + `[relations.<rodzina>]` + etykieta w `config/labels_pl.toml` |
| łączyć ostrożniej / śmielej | `[thresholds]` |
| wyłączyć podział na społeczności | `[guard] community = ""` |
| silniej ciąć łańcuchy | `[guard] bridge_min_weight` |

Każdą zmianę oceny trzeba poprzeć liczbami (`CLAUDE.md`).
