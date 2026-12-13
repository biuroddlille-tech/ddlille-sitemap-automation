# Automatyczne kanały turystyczne DDLille

Osobny workflow `daily-rss.yml` codziennie o 06:47 Europe/Paris pobiera wyłącznie
opublikowane przewodniki PL i FR z publicznego API Strapi. Standardowy publiczny
runner GitHub jest bezpłatny. Osobny projekt Cloudflare Pages `ddlille-rss`
korzysta z istniejącego konta i sekretów GitHub. Nie zmieniamy DNS, OVH, aplikacji
DDLille, pliku daily-sitemap.yml, ustawień ani publikacji projektu ddlille-sitemap.

Docelowe adresy:
- https://ddlille-rss.pages.dev/guide-pl.xml
- https://ddlille-rss.pages.dev/guide-fr.xml

Każdy kanał zawiera do 50 najnowszych przewodników z poprawnym zdjęciem, opisem,
tytułem i opublikowaną polską trasą. Nie wstawiamy brakujących tłumaczeń.
GUID jest stały dla dokumentu i języka. Zmiana tytułu nie tworzy nowego GUID.
Obraz pobieramy z publicznego Cloudinary przez media:content (bez kopiowania
zdjęć). RSS ma format 2.0, language, datę RFC 822 i właściwy nagłówek XML.
manifest.json podaje liczbę źródeł, pominięcia i sumy kontrolne kanałów.

Oba języki mają obecnie wspólne adresy artykułów. Nie dodajemy fikcyjnego
parametru lang: język strony docelowej zależy od preferencji aplikacji.
Francuskie piny będą mieć francuskie teksty, ale wejście nie gwarantuje FR.

W razie błędu API lub walidacji nie dochodzi do publikacji. Po nieudanej
publikacji/weryfikacji workflow przywraca poprzedni deployment projektu RSS,
jeżeli istnieje. Pierwsze wdrożenie nie ma poprzedniej wersji do przywrócenia.

Testy lokalne: `python -m unittest -v test_rss_feeds`
Generowanie: `python rss_feeds.py generate --output NOWY_KATALOG`
Kontrola wdrożenia: `python rss_feeds.py verify --output KATALOG_KANDYDATA`
Ręczne uruchomienie kontrolne: Actions → Daily DDLille tourism RSS → Run workflow.

## Pinterest

Oficjalne wymagania: https://help.pinterest.com/en/business/article/auto-publish-pins-from-your-rss-feed
RSS 2.0, title, description, media:content oraz link każdej pozycji do
zweryfikowanej domeny ddlille.eu. Pinterest wymaga konta firmowego i potwierdzenia
własności domeny. Samo opublikowanie RSS nie aktywuje pinów. Kanały podłączamy do
osobnych publicznych tablic PL i FR dopiero po uzyskaniu dostępu do tych funkcji.
Pinterest deklaruje odczyt aktualizacji w ciągu 24 h i do 200 pinów dziennie.
Pierwsze podłączenie może opublikować archiwalne pozycje obecne w kanale (do 50
na język). Nie dodajemy wszystkich 611 przewodników na raz.

Nie uruchamiamy reklam, nie dodajemy płatności, nie logujemy się do Pinteresta
w ramach przygotowania kanałów. Rzeczywisty import Pinterest pozostaje osobnym
testem po potwierdzeniu konta i domeny; walidacja XML nie zastępuje importu.
