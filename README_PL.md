# DDLille — codzienna aktualizacja istniejącego projektu Pages

## Potwierdzona wykonalność i obecny stan

Mechanizm technicznie wykonalny: publiczne repozytorium GitHub uruchamia istniejący generator Pythona raz dziennie przez GitHub Actions, a oficjalny Wrangler publikuje przetestowany katalog do ISTNIEJĄCEGO projektu `ddlille-sitemap`. Nie wymaga podłączania repozytorium do Pages, przebudowy strony DDLille ani zmiany DNS. Obsługuje więc także projekt utworzony wcześniej przez Direct Upload.

Stan 13 grudnia 2026: kod przygotowany, 24 testy lokalne zakończone powodzeniem, YAML odczytany i sprawdzony strukturalnie. Po zalogowaniu odczytano rzeczywisty projekt, aktualne wdrożenie i nagłówki. Automatyzacja NIE jest uruchomiona. Nie utworzono repozytorium, tokenu, zadania w usłudze ani wdrożenia. Nie wykonano testu publikacji lub rollbacku na Cloudflare; testy tych operacji używały atrap odpowiedzi API.

Potwierdzono w panelu: adres `https://ddlille-sitemap.pages.dev`, gałąź produkcyjna `main`, brak połączenia Git i udane wdrożenie `5885588d-9b6a-4b54-a4a2-b1c5381ca24f`. Lista zasobów: `404.html`, `google6d3a5cd6232d1a95.html`, `index.html`, `sitemap.xml`. Odczytano także obecne reguły `_headers` i zachowano ich treść. Szczegóły znajdują się w `project-readonly-evidence.json`.

Wcześniejszy HTTP 403 z kodem 1010 dotyczył domyślnego identyfikatora biblioteki urllib. Cloudflare dokumentuje ten przypadek i zaleca własny opisowy User-Agent aplikacji. Istniejący klient automatu już wysyła `DDLille-Daily-Sitemap/1.0`: odczyty działają bez podszywania się pod przeglądarkę i bez zmiany zabezpieczeń serwera. Oficjalne wyjaśnienie: https://developers.cloudflare.com/pages/platform/known-issues/#browser-integrity-check-on-pages

`settings.json` został uzupełniony rzeczywistą nazwą pliku Google i sumami SHA-256 zachowywanych plików w `static/`. Plik Google ma 53 bajty i SHA-256 `bcd64f8a7f69ddaaa5afdfc9c0672e664881bac9c3f45155b0f6b516250a3263`. Produkcyjny XML odczytany przed testem zawiera 1675 adresów; SHA-256 `e6adec72e1e887fc41302bbfbff21ddafe2c796ee33253e4add6cb7944f6526e`. Nie należy zastępować rzeczywistego pliku Google przykładem z testów.

Rzeczywisty przebieg `automation.py prepare` zakończył się powodzeniem: 1675 adresów, wszystkie pliki bazowe poprawne, suma SHA-256 nowego XML identyczna z aktualnie opublikowaną mapą. Wynik `changed: false` oznacza, że workflow pominąłby oba wdrożenia zamiast niepotrzebnie publikować tę samą mapę. Dane pochodzą z rzeczywistego odczytu API Strapi i hostingu, a nie z atrap testowych. Publikacja ani wywołanie Cloudflare API z tokenem nie nastąpiły.

## Koszt i harmonogram

- GitHub Actions: standardowy runner `ubuntu-24.04` w PUBLICZNYM repozytorium jest bezpłatny. Workflow odmawia uruchomienia zadania w repozytorium prywatnym. Nie korzysta z płatnych większych runnerów, płatnego cache ani przechowywania artefaktów Actions.
- Pages: publikowane są wyłącznie statyczne pliki. Brak Workers, Functions, R2, KV, D1 i płatnych dodatków. Generator pracuje w Actions, nie w runtime Cloudflare.
- Zwykle jedno wdrożenie preview i jedno produkcyjne dziennie, czyli do około 62 wdrożeń miesięcznie; przy identycznym XML oba są pomijane. Harmonogram nie uruchamia się po commicie statusu, tylko przez `schedule` albo ręczne `workflow_dispatch`.
- Termin: 05:17 Europe/Paris raz dziennie. GitHub obsługuje strefę czasową przy `schedule`. To harmonogram, nie gwarancja uruchomienia co do minuty: dostawca opisuje możliwość opóźnienia lub pominięcia zadania przy przeciążeniu.
- GitHub może wyłączyć harmonogram publicznego repo po 60 dniach bez aktywności. Workflow zapisuje rzeczywisty codzienny raport operacyjny w `.state/last-run.json` i wykonuje commit tego raportu, również przy błędzie generowania. Wymaga to prawa `contents: write` dla `GITHUB_TOKEN` i możliwości zapisu do gałęzi domyślnej. Nie ustawia płatnych usług ani nie uruchamia kolejnego workflow po takim commicie.

## Działanie i zachowanie weryfikacji Google

1. Uruchomienie testów nowej automatyzacji. Oryginalny generator został wykorzystany bez zmian. Nie powtarzano audytu technicznego strony. Przy sprawdzaniu integracji wykonano rzeczywisty przebieg przygotowania nowej mapy z API, porównany z istniejącą mapą i plikiem Google, bez publikacji.
2. Sprawdzenie lokalnego i publicznego pliku Google oraz pozostałych plików bazowych według zatwierdzonych sum SHA-256. Dla `index.html` odczytywana jest strona `/`; `_headers` jest sprawdzany lokalnie, ponieważ Pages nie udostępnia go jako publicznego pliku.
3. Pobranie poprzedniego poprawnego XML z hostingu. Jeśli odczyt się nie powiedzie, pipeline nie publikuje niczego.
4. Generowanie do nowego katalogu tymczasowego z publicznego API Strapi: tylko GET, tylko PL i opublikowane dokumenty, pełna paginacja i kontrola liczników.
5. Walidacja XML, manifestu i kompletności oraz kontrola ubytku względem poprzedniej mapy. Spadek większy niż 5% ogółem LUB w którejś grupie artykułów blokuje aktualizację. Celowe większe usunięcia wymagają świadomego przeglądu, nie automatycznego obejścia.
6. Utworzenie katalogu `publish/` zawierającego wyłącznie nowy XML oraz identyczne bajtowo pliki bazowe, w szczególności istniejący `google….html`. Raporty, skrypty i sekrety nie trafiają do hostingu.
7. Odczyt istniejącego projektu z Cloudflare API: nazwa, domena, faktyczna gałąź produkcyjna i identyfikator poprzedniego wdrożenia. Nie zmienia się żadnego ustawienia projektu. Błędne konto/projekt/gałąź lub zmieniona mapa blokują publikację.
8. Publikacja katalogu na osobną gałąź preview `daily-sitemap-preview`. Jeżeli jest to nazwa gałęzi produkcyjnej, mechanizm przerywa zamiast ryzykować publikację testu na produkcję.
9. Pobranie XML, strony głównej i pliku Google z adresu preview zwróconego przez oficjalną akcję. Wszystkie muszą zgadzać się bajt po bajcie z przygotowanymi plikami.
10. Powtórzenie kontroli stanu produkcji tuż przed publikacją. Następnie publikacja dokładnie tego samego katalogu do odczytanej gałęzi produkcyjnej.
11. Kontrola produkcji. Po błędzie etapu produkcyjnego workflow sprawdza aktualne wdrożenie. Jeżeli nadal działa poprzednie — nie wykonuje zapisu. Jeżeli aktualne wdrożenie jest tym utworzonym przez bieżący przebieg — wywołuje udokumentowane API rollback do zapamiętanego wdrożenia i kontroluje przywrócenie poprzedniego XML oraz pliku Google. Cudzego, równoległego wdrożenia nie nadpisuje.

Przy błędach API Strapi, generowania, walidacji, braku pliku Google, niedostępnym hostingu lub nieudanym preview poprzednia mapa pozostaje bez zmian, ponieważ etap produkcyjny nie jest wywoływany.

Granica gwarancji: w razie awarii API Cloudflare po publikacji, anulowania/utraty runnera podczas publikacji albo utraty identyfikatora wdrożenia może nie dać się natychmiast potwierdzić lub wykonać rollbacku. Mechanizm zgłasza błąd; nie twierdzi wtedy, że poprzednia wersja została przywrócona. Nie należy równolegle wykonywać ręcznych wdrożeń tego projektu. To ograniczenia zewnętrznych usług, których nie usuwa samo przygotowanie kodu.

## Pliki i testy

- `generate_sitemap.py`, `verify_export.py` — wcześniej przygotowany generator i walidator, bez zmian.
- `automation.py` — sprawdzenia, przygotowanie katalogu, odczyt metadanych projektu, test zawartości hostingu i jawnie wydzielony rollback.
- `enroll_baseline.py` — jednorazowe lokalne zapisanie plików z istniejącego wdrożenia, po ich odczycie i porównaniu z hostingiem. Niczego nie publikuje.
- `.github/workflows/daily-sitemap.yml` — właściwy harmonogram i bramki publikacji.
- `settings.json`, `static/` — konfiguracja i potwierdzona kopia rzeczywistych plików Google i hostingu.
- `project-readonly-evidence.json` — wynik odczytu panelu, lista plików, gałąź i identyfikator wdrożenia.
- `integration-result.json` — wynik rzeczywistego lokalnego przygotowania aktualizacji bez publikacji.
- `tests/test_automation.py` — 24 testy nowych zabezpieczeń.
- `tests/fixtures/sitemap.xml` — wcześniejsza mapa 1675 adresów wyłącznie jako dane testowe; NIE jest źródłem codziennych aktualizacji.
- `test-results.txt` — faktyczny wynik testów.

W testach sprawdzono: brak i zmianę pliku Google; identyczność zachowanych plików; blokadę brakującej konfiguracji i plików wykonywalnych; błędy API/hostingu; niepoprawny XML; duplikaty; ubytek adresów w pojedynczej grupie; zgodność preview; faktyczną gałąź produkcyjną; zmianę produkcji podczas generowania; kontrolę i wykonanie symulowanego rollbacku; odmowę nadpisania cudzego wdrożenia; brak niepotrzebnego zapisu po nieudanej publikacji; zabezpieczenie ścieżki pliku Google oraz mapę 1675 adresów.

Lokalne testy bez publikacji:

```bash
python3 -m unittest discover -s tests -v
```

Jednorazowy etap zapisania obecnych plików wykonano już w tym pakiecie. Nie trzeba go powtarzać. Gdy w przyszłości świadomie zmieni się plik Google albo konfiguracja statyczna, ponowne zapisanie kopii wymaga osobnego przeglądu. Służy do tego:

```bash
python3 enroll_baseline.py --source-dir KOPIA_AKTUALNEGO_WDROZENIA --google-file DOKLADNA_NAZWA_PLIKU_GOOGLE.html
```

Codzienny etap `python3 automation.py prepare` wykonuje tylko odczyt publicznych danych i zapis lokalny. Wymaga braku wcześniejszych katalogów `publish/` i `runtime/`; runner GitHub przy każdym przebiegu dostaje świeży checkout. Te katalogi robocze nie są dołączone do pakietu. Publikacja następuje dopiero w osobnych krokach workflow po kontrolach.

## Minimalne dostępy do późniejszego uruchomienia

1. Odczyt konta Cloudflare i istniejącego projektu — wykonany. Nie potrzeba dostępu do OVH ani repozytorium strony.
2. Publiczne repozytorium GitHub na kod pomocniczy oraz możliwość utworzenia workflow i sekretów Actions. Repozytorium oryginalnej aplikacji DDLille pozostaje niepotrzebne.
3. Token Cloudflare z uprawnieniem Account / Cloudflare Pages / Edit (w nowszym nazewnictwie API: Pages Write), ograniczony do właściwego konta. Nie wymaga uprawnień DNS ani uprawnień do Workers lub baz. Uprawnienie na poziomie konta Pages nie jest obietnicą technicznego ograniczenia tokenu wyłącznie do jednego projektu; sam kod jest na stałe ograniczony do `ddlille-sitemap`.
4. `CLOUDFLARE_API_TOKEN` i `CLOUDFLARE_ACCOUNT_ID` jako sekrety Actions. Nie wpisywać tokenu do czatu, kodu, pliku ZIP ani publicznego repozytorium. Przekazanie nowego tokenu do GitHub i ustanowienie dostępu automatu jest oddzielnym etapem uruchomienia, nie zostało wykonane w ramach przygotowania.
5. `GITHUB_TOKEN` generowany przez platformę z prawem zapisu raportu operacyjnego do tego jednego repozytorium. Nie potrzeba dodatkowego PAT.

Nie trzeba codziennie zgłaszać tego samego adresu mapy w GSC. Ten automat nie dotyka Search Console, rekordów DNS, OVH, Strapi ani kodu strony DDLille; tylko czyta publiczne API i po uruchomieniu aktualizowałby dedykowany projekt mapy.

## Oficjalne podstawy procedury

- Cloudflare: Direct Upload obsługuje Wrangler i zewnętrzne CI także dla istniejących projektów: https://developers.cloudflare.com/pages/get-started/direct-upload/
- Cloudflare: wdrożenie z GitHub Actions, token Pages Edit i sekrety: https://developers.cloudflare.com/pages/how-to/use-direct-upload-with-continuous-integration/
- Cloudflare: statyczne żądania są bezpłatne: https://developers.cloudflare.com/pages/functions/pricing/
- Cloudflare: rollback produkcyjnego wdrożenia: https://developers.cloudflare.com/api/pages/deployments/methods/rollback/
- Oficjalna akcja i jej wyjścia `deployment-url`, `pages-deployment-id`: https://github.com/cloudflare/wrangler-action/blob/main/action.yml
- GitHub: bezpłatne standardowe runnery publicznych repozytoriów: https://docs.github.com/en/actions/concepts/billing-and-usage
- GitHub: schedule, strefy czasowe, opóźnienia i limit nieaktywności: https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule
