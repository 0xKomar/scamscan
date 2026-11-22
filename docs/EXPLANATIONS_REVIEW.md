# Przegląd wyjaśnień po polsku

Kryterium oceny (15%): „czytelność i interpretowalność prezentowanych powiązań”; narzędzie ma pokazywać „cechy i przesłanki, które wpłynęły na powiązanie”. Ten przegląd sprawdza zdania z `ftf/explain.py` (etykiety z `config/labels_pl.toml`) na 30 losowych wyjaśnieniach, przed poprawkami i po nich. Zmieniono tylko sformułowania i etykiety; punktacja i to, co zostaje połączone, są bez zmian (testy `tests/test_explain.py` przechodzą, wagi i statusy w próbce są identyczne przed i po).

## Próbka

- Korpusy: materiały organizatora (`out/features_kit`, 13 materiałów, z RDAP) i publiczne reklamy Meta (`data/eval/meta_pl/features`, 3680 reklam, RDAP i CT z pamięci podręcznej).
- 10 połączeń: 5 połączonych (poziomy strona, kampania, narzędzie; w tym rodziny `domain_stem`, `shared_nameservers`, `narrative_layer`) i 5 niepołączonych: `below_threshold`, `veto`, `unbacked`, `corroboration_only`, `common_only`. Statusy `cut_by_guard` i `conflict` nie wystąpiły w losowaniu (400 krawędzi na poziom); sprawdzono je osobno na parze 61/strona_2–61/strona_3 z wymuszonym cięciem.
- 10 grup (3 z materiałów organizatora, 7 z Meta, wszystkie poziomy) i 10 materiałów (3 bez grupy z materiałów organizatora, 7 z Meta).
- Wybór losowy z ziarnem 7, ten sam przed poprawkami i po nich.

Rodziny, których nie było w próbce (`kit_residue`, `kit_config`, `lead_sink`, `operator_secret`, `shared_certificate`, `cert_batch`, `same_audio`, `same_favicon`, `registration_batch`, `llm_judge`, wartości `person_face` i `brand_logo`), sprawdzono przez `Explainer.render` na wartościach w formacie z ekstraktorów.

## Oceny

Każde wyjaśnienie oceniono w skali 0–2 w trzech kryteriach:
(a) **prawdziwe**: zgadza się z dowodami w grafie;
(b) **zrozumiałe** dla analityka NASK, który nie programuje: bez nazw typów cech, angielskiego, żargonu, z wyjaśnionymi liczbami;
(c) **użyteczne**: mówi, co łączy materiały, a przy braku połączenia, czego brakuje.

| | (a) prawdziwe | (b) zrozumiałe | (c) użyteczne |
|---|---|---|---|
| Połączenia (10) przed | 15/20 | 9/20 | 13/20 |
| Połączenia (10) po | 20/20 | 19/20 | 20/20 |
| Grupy (10) przed | 19/20 | 4/20 | 17/20 |
| Grupy (10) po | 20/20 | 18/20 | 20/20 |
| Materiały (10) przed | 20/20 | 8/20 | 11/20 |
| Materiały (10) po | 20/20 | 19/20 | 19/20 |
| **Razem przed** | **54/60** | **21/60** | **41/60** |
| **Razem po** | **60/60** | **56/60** | **59/60** |

## Co było nie tak (przed)

1. **Fałszywa rzadkość (a).** Zdania mówiły „występuje w 1 z 3680 materiałów”, a silnik liczy częstość w niezależnych źródłach (strona reklamodawcy, konto publikujące, strona), których w zbiorze Meta jest 1028. Wartość wspólna dla dwóch reklam jednego reklamodawcy pokazywała „1 z 3680”, co przeczyło temu, że obie reklamy ją mają. Dotyczyło wszystkich zdań z rzadkością w zbiorze Meta, a w materiałach organizatora było 13 materiałów i 12 źródeł.
2. **Skrót pokazany jak tekst (a, b).** `ocr_shingle` (fragment tekstu z kreacji) był cytowany: „fragment tekstu z kreacji „0e63ed0d5ba9””, choć to skrót, a nie tekst.
3. **Żargon (b).** „Połączenia trzyma ta sama domena (1 z 2)”, „ma nadmiarowe dowody”, „mocny klucz … niezależny sygnał: treść, kreacja, zestaw narzędzi lub backend”, „identyfikator jednoznaczny”, „zabezpieczenie przed łańcuchowaniem”, „podobieństwo HTML (TLSH) 0,93”.
4. **Angielskie i surowe wartości (b).** „kategoria oszustwa shop”, „technika perswazji guaranteed_gain”, „osoba z bazy referencyjnej karol_nawrocki”, „marka polsat_news”.
5. **Nieczytelne liczby i obcięcia (b).** „waga 2,02, próg 0,8” bez słowa o tym, czym jest waga; wartości ucinane do 10 znaków („rejestrator i serwery DNS NameSilo, …”, „identyfikator śledzący google_tag…”); „ten sam obraz (obraz)”; gołe numery materiałów („48 nie ma grupy”, „1 i 2:”).
6. **Gramatyka.** „2 wspólnych wartości”, „(i 2 innych)”, zagnieżdżone nawiasy: „identyczne pliki strony (identyczny plik strony (skrót sha256 …) i 19 innych wartości)”.
7. **Brak „dlaczego nie” (c).** `common_only` nie mówiło, które wartości są zbyt powszechne; `corroboration_only` i `common_only` nie mówiły, jaki dowód by wystarczył; `below_threshold` podawało tylko „brakuje 0,1 do progu”; `unbacked` nie mówiło, co łączy parę ani dlaczego reguła dotyczy reklam z Biblioteki Meta.
8. **Długie listy (b, c).** Materiał: „łącznie ta sama strona reklamodawcy, ta sama domena, te same obrazy, prawie identyczny tekst, … (9 rodzin)”, bez wskazania najważniejszych.

## Przykłady przed i po

**Połączenie, rozstrzygający identyfikator (Meta, narzędzie)**
- Przed: „fb_2136897337251109 i fb_865025316037194: połączenie pewne na poziomie „narzędzie” (waga 1,97, próg 0,8). Rozstrzyga ta sama strona reklamodawcy: strona reklamodawcy w Meta 1179573618563617 (występuje w 1 z 3680 materiałów) (bez tego połączenia by nie było).”
- Po: „Materiały fb_2136897337251109 i fb_865025316037194: połączenie pewne na poziomie „narzędzie” (ten sam kit lub platforma; waga dowodów 1,97 przy progu 0,8). Rozstrzyga ta sama strona reklamodawcy: strona reklamodawcy w Meta 1179573618563617 (występuje u 1 z 1028 reklamodawców lub stron). Bez tego dowodu połączenia by nie było.”

**Brak potwierdzenia (`unbacked`)**
- Przed: „… bo waga 2,5 przekracza próg, ale na poziomie „kampania” mocny klucz (domena, strona reklamodawcy, nazwa oferty) musi potwierdzić niezależny sygnał: treść, kreacja, zestaw narzędzi lub backend; tutaj go brak.”
- Po: „… bo waga 2,5 przekracza próg 0,8, ale łączy je tylko ta sama domena, ta sama oferta lub nazwa kampanii i ta sama strona reklamodawcy. Obie reklamy są z Biblioteki reklam Meta, gdzie jeden reklamodawca prowadzi różne promocje pod tą samą stroną, domeną i marką, więc na poziomie „kampania” połączenie musi potwierdzić wspólna treść strony, te same obrazy, kit strony lub serwer; tutaj tego brak. Na poziomie „operator” te materiały są połączone.” Pole `missing`: „potrzebny jeszcze jeden z tych dowodów: identyczne pliki strony, prawie identyczny HTML, … lub ten sam kit strony”.

**Tylko powszechne wartości (`common_only`)**
- Przed: „… bo wspólne są tylko wartości zbyt powszechne, żeby coś znaczyć.” / „brak wspólnej rzadkiej wartości”
- Po: „… np. słowo kluczowe bonus (występuje u 32 z 1028 reklamodawców lub stron).” / „potrzebna wspólna rzadka wartość, np. ten sam landing w trackerze, identyczne pliki strony lub te same obrazy”

**Weto**
- Przed: „sprzeczne identyfikatory jednoznaczne (weto): inny identyfikator kampanii AIO (0b9611d9-d… ≠ 849a04c0-c…) … (mimo że łączy je ten sam tytuł lub nagłówek (nagłówek „…” i 1 inna wartość); te same obrazy (1 obraz, np. „avatar.webp”))”
- Po: „mają różne identyfikatory, które w jednej kampanii lub na jednym koncie są zawsze takie same (weto): identyfikator kampanii AIO się różni: 0b9611d9-d… u jednego, 849a04c0-c… u drugiego … Weto ma pierwszeństwo, choć łączy je ten sam tytuł lub nagłówek: 2 wspólne wartości, np. nagłówek „…”; te same obrazy: 1 wspólny obraz, np. „avatar.webp”.”

**Grupa**
- Przed: „Grupa P-015 (32 materiały, pewność wysoka). Wspólne: … ten sam obraz (obraz) (w 21 z 32) … Połączenia trzyma ten sam tytuł lub nagłówek (1 z 31). 30 z 31 połączeń ma nadmiarowe dowody, głównie: …”
- Po: „Grupa P-015 (32 materiały, pewność wysoka, poziom „strona”: ta sama strona wystawiona ponownie). Wspólne: … ten sam obraz (u 21 z 32) … Grupę spaja 31 połączeń. Dowody, bez których część z nich by zniknęła: ten sam tytuł lub nagłówek (w 1 z 31). 30 z 31 połączeń spajających grupę przetrwałoby utratę dowolnego pojedynczego dowodu; najwięcej wnoszą: …”

**Skrót**
- Przed: „fragment tekstu z kreacji „0e63ed0d5ba9” (w 2 z 2)”
- Po: „4-wyrazowy fragment tekstu z kreacji (skrót 0e63ed0d5ba9) (u 2 z 2)”

**Materiał w grupie**
- Przed: „fb_2510701456078905 należy do grupy O-007 (73 materiały). Najsilniej łączy go z fb_1733497288088997: łącznie ta sama strona reklamodawcy, ta sama domena, te same obrazy, prawie identyczny tekst, ten sam tytuł lub nagłówek, ta sama oferta lub nazwa kampanii, ten sam rzadki obraz, ta sama narracja i ten sam rdzeń nazwy domeny (waga 6,45).”
- Po: „Materiał fb_2510701456078905 należy do grupy O-007 (73 materiały, poziom „operator”). Najsilniej łączy go z materiałem fb_1733497288088997: ta sama strona reklamodawcy, ta sama domena, te same obrazy i 6 innych dowodów (waga dowodów 6,45).”

**Materiał bez grupy**
- Przed: „10 nie ma grupy na poziomie „kampania”. Najbliżej jest 14/save (grupa C-003), ale waga 0,02 jest poniżej progu 0,8 (dowód główny: identyczne pliki strony (identyczny plik strony (skrót sha256 97f9b10039…))); brakuje 0,78 do progu 0,8.”
- Po: „Materiał 10 nie ma grupy na poziomie „kampania”. Najbliżej jest materiał 14/save (grupa C-003), ale waga 0,02 jest poniżej progu 0,8; łączy je tylko identyczne pliki strony: identyczny plik strony o skrócie SHA-256 97f9b10039…. Brakuje 0,78 do progu 0,8; wystarczyłby jeszcze jeden niezależny dowód, np. ten sam landing w trackerze, ten sam identyfikator kampanii lub reklamy lub ta sama domena.”

**Nowe rodziny (wartości wzorcowe)**
- `cert_batch`: „pierwszy certyfikat: Let's Encrypt R10, 2026-10-08 12:10 (to samo okno 10 minut)”, wcześniej „wystawca i czas certyfikatu Let's Encrypt…” (ucięte).
- `operator_secret`: „bot Telegrama (skrót 001122334455…)”; etykieta rodziny „ten sam bot, portfel lub token operatora” zamiast „ten sam sekret operatora”.
- `lead_sink`: „ten sam odbiorca danych z formularza: adres odbierający dane z formularza g3g.run/titlepost.php”, wcześniej „odbiorca leadów”.
- `llm_judge`: „ocena modelu językowego (druga opinia): model ocenił, że to ta sama kampania (pewność 0,73, wartość przykładowa); dodaje tylko tyle wagi, ile brakowało do progu”, wcześniej sama etykieta.
- `person_face`, `brand_logo`, `person_ref`, `brand_impersonated`: „osoba z bazy referencyjnej: Rafał Brzoska”, „logo marki rozpoznane na obrazie: TVN24” (nazwy w `[values.person]`, `[values.brand]`).
- `cut_by_guard`: „Połączenie jednak przecięto: dowody przekraczają próg (waga 0,87), ale to jedyne połączenie między dwiema większymi grupami, a jedno słabe ogniwo mogłoby skleić niezwiązane kampanie; takie połączenie (most) musi mieć wagę co najmniej 1,5.”

## Co zmieniono

- `ftf/explain.py` (tylko sformułowania): rzadkość liczona w źródłach, a nie w materiałach, gdy źródeł jest mniej („u 1 z 1028 reklamodawców lub stron”; `Value.of` to teraz liczba źródeł); skróty oznaczone „(skrót …)”; polskie nazwy wartości wyliczeniowych; UUID skracane do 8 znaków, inne wartości do 48; „Materiał”/„Materiały” przed identyfikatorem; objaśnienie poziomu („strona”: ta sama strona wystawiona ponownie, „narzędzie”: ten sam kit lub platforma); „waga dowodów X przy progu Y”; przykład pominiętej powszechnej wartości; zdania „dlaczego nie” dla `unbacked`, `veto`, `cut_by_guard`, `corroboration_only`, `common_only`, `below_threshold` z przykładami rodzin, które mogłyby połączyć (`_could_link`, tylko opis); zdania grupy bez „trzyma”/„nadmiarowe”; materiał w grupie pokazuje 3 najważniejsze rodziny i liczbę pozostałych; TLSH i struktura w procentach; `llm_judge` z pewnością modelu; `cert_batch` czytelnie; poprawiona odmiana liczebników.
- `config/labels_pl.toml`: nowe sekcje `[values.scam_category]`, `[values.persuasion_technique]`, `[values.person]`, `[values.brand]`; jaśniejsze etykiety (`kit_residue`, `lead_sink`, `operator_secret`, `llm_judge`, `page_structure`, `server_fingerprint`) i opisy (kit, cloaker, tracker, DOM, TLSH); etykiety cech bez żargonu („końcówka domeny”, „parametr w adresie”, „ikona strony (odcisk wyglądu)”).
- `docs/API.md`: status `unbacked`, znaczenie `items`/`of`, nowe przykłady zdań.

## Co zostaje

- Zdania grup z najbliższym materiałem objętym wetem są długie (G1, I1: dwa identyfikatory i dwa dowody za). Treść jest potrzebna, ale interfejs powinien ją składać w listę, nie w jedno zdanie.
- Identyfikatory materiałów z Biblioteki Meta (`fb_…`) są długie; interfejs pokazuje miniatury, zdanie nie ma lepszej nazwy.
- Połączenia na poziomie „narzędzie” bywają rozstrzygane przez tę samą stronę reklamodawcy. Zdanie opisuje to zgodnie z prawdą, ale objaśnienie poziomu („ten sam kit lub platforma”) brzmi wtedy dziwnie. To kwestia konfiguracji rodzin, nie sformułowań.
- `same_audio` pokazuje liczbę wspólnych fragmentów odcisku audio jako „wspólne wartości”; czytelniejszy byłby udział wspólnego dźwięku w procentach, ale wymaga to danych, których `Hit` dziś nie niesie.
