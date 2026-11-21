# X bot — zbieracz wzmianek

Bot na X (Twitter), który zapisuje do bazy posty oznaczone przez użytkowników.
Użytkownik odpowiada pod dowolnym postem i oznacza bota (`@mojbot`) — bot
zapisuje **post nadrzędny** (ten, pod którym napisano odpowiedź) i **wysyła
jego treść mailem**. Bot niczego nie publikuje ani nie odpowiada. Uruchamiany
co ~10 minut przez GitHub Actions.

## Jak to działa

1. Bot odpytuje `GET /2/users/{id}/mentions` (własne wzmianki, od ostatniego
   zapisanego `since_id`).
2. Z każdej wzmianki bierze `referenced_tweets` typu `replied_to` (albo
   `quoted`) — to jest post do zapisania. Retweety, wzmianki własne i odpowiedzi
   pod innymi wzmiankami (szum wątków) są pomijane.
3. Sprawdza w bazie, które posty już zapisano — **przed** płatnym odczytem.
4. Pobiera treści brakujących postów (`GET /2/tweets`, do 100 id na żądanie)
   i zapisuje je; duplikaty po `post_id` są ignorowane.
5. Wysyła maila z treścią każdego zapisanego posta. Baza służy też jako
   kolejka — nieudane wysyłki są ponawiane w następnym uruchomieniu, a każdy
   post jest wysyłany dokładnie raz (kolumna `notified_at`).
6. Dopiero po udanym zapisie przesuwa `since_id` — awaria nie gubi danych.

## Koszty

- Wzmianka: $0.001/post jako „owned read" — **tylko** przy autoryzacji
  OAuth 1.0a kontem bota, które jest właścicielem aplikacji deweloperskiej.
- Post nadrzędny: $0.005/post (`GET /2/tweets`).
- Od 22.11.2026 obiekty z `expansions` są płatne: user $0.010, media $0.005
  za obiekt. Domyślnie `X_EXPAND_USERS=false`, `X_EXPAND_MEDIA=true`.
- Deduplikacja następuje przed płatnym pobieraniem postów.
- Ustaw limit wydatków w console.x.com.

## Konfiguracja X

1. Zaloguj się na konto bota i utwórz konto deweloperskie + aplikację.
2. Nadaj aplikacji uprawnienie **Read**.
3. Wygeneruj API Key/Secret oraz Access Token/Secret — te ostatnie muszą
   należeć do konta bota (inaczej nie ma taryfy owned-read).
4. `X_BOT_USER_ID` jest opcjonalne — ID bota da się wyliczyć z prefiksu
   access tokena (cyfry przed pierwszym `-`).

## E-mail (Gmail)

1. Włącz weryfikację dwuetapową na koncie Gmail nadawcy.
2. Utwórz hasło aplikacji na myaccount.google.com/apppasswords.
3. `SMTP_USER` = adres Gmail nadawcy, `SMTP_PASSWORD` = hasło aplikacji
   (16 znaków), `EMAIL_TO` = odbiorca (można kilka adresów po przecinku).
4. Maksymalnie 20 maili na jedno uruchomienie — reszta czeka w kolejce.

## Supabase

1. W SQL Editor wykonaj `schema.sql`.
2. Z Settings → API Keys skopiuj Project URL oraz secret key (`sb_secret_...`).

## Lokalnie

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# .env już istnieje (szablon z .env.example, EMAIL_TO ustawione)
# — wystarczy uzupełnić klucze
.venv/bin/python -m xbot
.venv/bin/python -m unittest discover -s tests -v   # testy offline
```

Domyślnie dane lądują w SQLite (`data/bot.db`).

## GitHub Actions

Workflow leży w katalogu głównym repo: `.github/workflows/x-bot.yml`
(uruchamia bota z folderu `bot/`).

Sekrety: `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`,
`X_ACCESS_TOKEN_SECRET`, `X_BOT_USER_ID` (opcjonalny), `SUPABASE_URL`,
`SUPABASE_SECRET_KEY`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO` (jako sekret,
żeby adres nie był publiczny). Opcjonalne zmienne repozytorium:
`X_EXPAND_USERS`, `X_EXPAND_MEDIA`, `SMTP_HOST`, `SMTP_PORT`, `EMAIL_FROM`.

Uwagi:

- Repo prywatne ma 2000 darmowych minut/mies., a każdy run zaokrągla się do
  1 minuty — `*/10` to ~4300 min/mies. (darmowa pula starcza na ~2 tygodnie).
  Na dłużej: repo publiczne albo `*/30`.
- Harmonogram wyłącza się po 60 dniach bez aktywności w repo.
- Cron w Actions bywa opóźniony — nie traktuj interwału jako gwarantowanego.

## Ograniczenia

- Heurystyki szumu wątków: pomijane są wzmianki autorstwa bota, odpowiedzi pod
  innymi wzmiankami z tej samej paczki oraz posty nadrzędne, które same
  wspominają bota (X dokleja @wzmianki do odpowiedzi w wątku).
- Limit stron wzmianek (`X_MAX_MENTION_PAGES`, domyślnie 5 × 100) — przy
  przekroczeniu starsze wzmianki z danego runu są pomijane (log warning).
- Usunięte/chronione posty nadrzędne są pomijane.
- Post zapisuje się raz — z danymi **pierwszego** oznaczającego.
