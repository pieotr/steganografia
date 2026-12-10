# Steganografia w obrazach

## CLI: ukrywanie i odczyt tekstu oraz plików

Po instalacji `python -m pip install -e .` dostępne są komendy
`steganografia embed`, `steganografia extract` i `steganografia capacity`.
Te same komendy można uruchamiać przez `python -m steganografia`.

Metoda JSteg jest dostępna dla obrazów PNG przez osobną grupę komend:

```sh
steganografia jsteg capacity oryginal.png
steganografia jsteg embed oryginal.png wiadomosc.jpg --text "Tajna wiadomość"
steganografia jsteg extract wiadomosc.jpg
```

Każda metoda z `METHOD_REGISTRY` może też ukrywać dowolne bajty pliku. Użyj
`--payload-file` zamiast `--text` lub `--text-file`, a przy ekstrakcji
`--output-file`, aby zapisać dokładne odzyskane bajty:

```sh
steganografia jsteg embed oryginal.png dokument.jpg --payload-file dokument.pdf
steganografia jsteg extract dokument.jpg --output-file odzyskany.pdf
```

Te same opcje są dostępne dla metod `lsb`, `jsteg-mf`, `f5`, `outguess` i
`nsf5`. `--output-file` nie próbuje dekodować payloadu jako UTF-8.

JSteg modyfikuje parzystość niezerowych współczynników AC luminancji
i chrominancji (Y, Cb, Cr) po kwantyzacji. Wynik jest zapisywany jako JPEG bezpośrednio ze zmodyfikowanych,
skwantyzowanych współczynników DCT. Ekstrakcja odczytuje te współczynniki
z pliku JPEG i nie wykonuje pośredniej rekonstrukcji RGB.

Wariant JSteg-MF ogranicza osadzanie do niezerowych współczynników AC
o pozycjach 5–40 w kolejności zig-zag i pomija współczynniki `+1` oraz `-1`.
Udostępnia te same podkomendy:

```sh
steganografia jsteg-mf capacity oryginal.png
steganografia jsteg-mf embed oryginal.png wiadomosc.jpg --text "Tajna wiadomość"
steganografia jsteg-mf extract wiadomosc.jpg
```

F5 jest dostępny z opcjonalnym kluczem (domyślnie `steganografia-f5`):

```sh
steganografia f5 capacity oryginal.png
steganografia f5 embed oryginal.png wiadomosc.jpg --text "Tajna wiadomość" --key moj-klucz
steganografia f5 extract wiadomosc.jpg --key moj-klucz
```

F5 wykorzystuje współczynniki AC wszystkich komponentów JPEG (`Y`, `Cb` i
`Cr`), kodowanie macierzowe `(3, 2)` oraz obsługę shrinkage, gdy modyfikacja
współczynnika `+1` lub `-1` tworzy zero.

nsF5 jest wariantem F5 bez shrinkage i używa wet-paper codingu:

```sh
steganografia nsf5 capacity oryginal.png
steganografia nsf5 embed oryginal.png wiadomosc.jpg --text "Tajna wiadomość" --key moj-klucz
steganografia nsf5 extract wiadomosc.jpg --key moj-klucz
```

Współczynniki `+1` i `-1` pozostają niemodyfikowalne, a syndrom jest
rozwiązywany przez kombinację pozostałych współczynników w stałych grupach.

OutGuess jest dostępny z opcjonalnym kluczem (domyślnie
`steganografia-outguess`):

```sh
steganografia outguess capacity oryginal.png
steganografia outguess embed oryginal.png wiadomosc.jpg --text "Tajna wiadomość" --key moj-klucz
steganografia outguess extract wiadomosc.jpg --key moj-klucz
```

OutGuess wykorzystuje pseudolosową kolejność współczynników AC oraz
niewykorzystane współczynniki do kompensacji zmian histogramu wartości DCT.
Raportowana pojemność jest teoretyczną pojemnością ramki; konkretne osadzanie
może zostać odrzucone, jeśli dla danego klucza i payloadu nie da się wykonać
korekty histogramu.

```sh
steganografia capacity oryginal.png
steganografia embed oryginal.png wiadomosc.png --text "Zażółć gęślą jaźń"
steganografia extract wiadomosc.png > odzyskany.txt
```

### Zdjęcia HEIC z iPhone'a

Każda metoda przyjmuje jako obraz nośnika także zdjęcie HEIC/HEIF (domyślny
format aparatu Apple; obsługa przez pakiet `pillow-heif`). Zdjęcie jest
dekodowane do 8-bitowego RGB z zastosowaną orientacją, a wynik zapisywany jest
jak zwykle jako PNG (LSB) lub JPEG (metody DCT):

```sh
steganografia embed IMG_0001.HEIC wiadomosc.png --text "Tajna wiadomość"
steganografia f5 embed IMG_0001.HEIC wiadomosc.jpg --text "Tajna wiadomość"
```

Wynik nie może być HEIC-iem: ponowna stratna kompresja HEVC zniszczyłaby
osadzone bity, dlatego `extract` i steganaliza odrzucają pliki HEIC.

Możesz też wczytać wiadomość bezpośrednio z pliku TXT i zapisać odzyskany
tekst bez przekierowania powłoki:

```sh
steganografia embed oryginal.png wiadomosc.png --text-file wiadomosc.txt
steganografia extract wiadomosc.png --output odzyskany.txt
```

`--text`, `--text-file` i `--payload-file` są wzajemnie wykluczające; podaj
dokładnie jedno z tych źródeł. `--text-file` musi zawierać poprawny UTF-8.
Zachowywane są
wszystkie znaki, końce wierszy (również CRLF) i ewentualny BOM; nie jest
dodawany nowy BOM ani koniec wiersza. `--output` (skrót `-o`) zapisuje tekst
do wskazanego pliku i pozostawia stdout pusty. Istniejący plik tekstowy
jest chroniony; nadpisanie wymaga `extract --output odzyskany.txt --overwrite`.
`--output-file` zapisuje payload jako bajty i również wymaga `--overwrite`
do nadpisania istniejącego pliku. Katalog docelowy musi istnieć. Błędna ramka
nie tworzy ani nie nadpisuje pliku wynikowego.

`odzyskany.txt` zawiera dokładny tekst UTF-8, bez dodanego końca wiersza.
`embed` i `extract` wypisują informacje o pojemności na stderr.
`extract` bez `--output` lub `--output-file` wysyła na stdout wyłącznie tekst;
dla payloadu binarnego użyj `--output-file`. Pojemność jest liczona w bajtach
payloadu, po odjęciu 13-bajtowego nagłówka ramki.
Istniejący PNG można nadpisać wyłącznie z flagą `--overwrite`.
Kod zakończenia: `0` — sukces, `1` — błąd danych lub pliku,
`2` — błędna składnia komendy.

## API Flask

Dla frontendowca w projekcie jest dostępny też serwer Flask z endpointami dla
LSB i metod JPEG (JSteg, JSteg-MF, F5, OutGuess, nsF5).

Uruchomienie:

```sh
python -m pip install -e .
steganografia-api --host 0.0.0.0 --port 5000
```

Alternatywnie można uruchomić bez instalacji z katalogu projektu:

```sh
python -m steganografia.server --host 0.0.0.0 --port 5000
```

Frontend jest zintegrowany z pakietem aplikacji i znajduje się w `src/steganografia/static/`.
Jest hostowany w tym samym procesie Flask, więc strona główna jest dostępna pod
`http://localhost:5000/`, a API pozostaje pod `/api/v1/*`. Domyślny port to `5000`;
pod adresem `/api/v1/swagger` działa przeglądarka Swagger UI, a spec OpenAPI jest dostępna
pod `/api/v1/openapi.json`.

Najważniejsze endpointy:

- `GET /api/v1/health` — status serwera,
- `POST /api/v1/lsb/capacity` — pojemność obrazu PNG,
- `POST /api/v1/lsb/embed` — osadzenie tekstu w PNG,
- `POST /api/v1/lsb/extract` — odczyt tekstu z PNG,
- `POST /api/v1/jsteg/capacity` — pojemność PNG dla JSteg,
- `POST /api/v1/jsteg/embed` — osadzenie tekstu w PNG i wynikowy JPEG,
- `POST /api/v1/jsteg/extract` — odczyt tekstu z JPEG.

Przykład `curl`:

```sh
curl -X POST http://localhost:5000/api/v1/lsb/capacity \
  -F "file=@oryginal.png"

curl -X POST http://localhost:5000/api/v1/lsb/embed \
  -F "file=@oryginal.png" \
  -F "text=Cześć od frontendowca!"

curl -X POST http://localhost:5000/api/v1/lsb/extract \
  -F "file=@stego.png"
```

Dokumentacja bardziej szczegółowa znajduje się w [docs/api.md](docs/api.md).

Pełna [demonstracja CLI](docs/cli-demo.md) tworzy wejściowy PNG i prowadzi
przez zapis oraz ponowny odczyt. Zobacz też
[raport weryfikacji](docs/reports/cli-verification.md)
i [materiał do Sprint 1 Review](docs/sprint-1-review.md).

## API Pythona

### Przygotowanie obrazu do DCT

Obraz można wczytać istniejącym `load_cover`, a następnie przekonwertować
z RGB do składowych JPEG: jasności `Y` oraz chrominancji `Cb` i `Cr`.
Konwersja zwraca wartości `float64`, bez zaokrąglania, aby nie utracić
dokładności przed kolejnym etapem DCT:

```python
from steganografia import load_cover, rgb_to_ycbcr

rgb = load_cover("oryginal.png")
ycbcr = rgb_to_ycbcr(rgb)
print(ycbcr[0, 0])  # [Y, Cb, Cr]
```

Subsampling 4:2:0 można wykonać jako kolejny krok. `Y` pozostaje w pełnej
rozdzielczości, a `Cb` i `Cr` są uśredniane w blokach 2×2:

```python
from steganografia import load_cover, rgb_to_ycbcr, subsample_420

ycbcr = rgb_to_ycbcr(load_cover("oryginal.png"))
y, cb, cr = subsample_420(ycbcr)
print(y.shape, cb.shape, cr.shape)
```

To przygotowuje komponenty do dalszego kodowania JPEG, ale nie zapisuje
jeszcze pliku i nie wykonuje dopełnienia do bloków 8×8.

Pojedynczy blok 8×8 można pobrać po indeksie liczonym w kolejności
wierszami (od zera):

```python
from steganografia import get_block

block = get_block(y, index=0)
print(block)
```

Jeśli rozmiar komponentu nie jest wielokrotnością 8, brakujące wartości są
uzupełniane przez powielenie ostatniego wiersza lub kolumny.

Na pojedynczym bloku można teraz wykonać DCT:

```python
from steganografia import dct_block, get_block

block = get_block(y, index=0)
coefficients = dct_block(block)
print(coefficients)
```

Przed transformacją domyślnie odejmowane jest 128 (`level shift`), ponieważ
próbki obrazu mają zakres 0–255, a DCT wygodniej analizuje wartości skupione
wokół zera. Współczynnik `coefficients[0, 0]` (DC) opisuje średnią jasność
bloku, a pozostałe współczynniki (AC) opisują coraz szybsze zmiany jasności
w poziomie i pionie. DCT nie kompresuje jeszcze danych i nie zaokrągla
współczynników — robi to dopiero późniejsza kwantyzacja.

Kwantyzację wykonujemy osobno dla luminancji i chrominancji:

```python
from steganografia import (
    CHROMINANCE_QUANTIZATION,
    LUMINANCE_QUANTIZATION,
    dct_block,
    get_block,
    quantize_block,
)

dct = dct_block(get_block(y, index=0))
quantized = quantize_block(dct, LUMINANCE_QUANTIZATION)
```

Współczynnik jest dzielony przez odpowiadającą mu wartość macierzy, a wynik
zaokrąglany. Duże wartości macierzy, szczególnie przy wysokich
częstotliwościach, powodują wyzerowanie wielu szczegółów. To właśnie tutaj
pojawia się główna utrata jakości JPEG. Dla `Cb` i `Cr` używamy
`CHROMINANCE_QUANTIZATION`.

Po kwantyzacji współczynniki odczytujemy po zygzaku:

```python
from steganografia import quantize_block, zigzag_scan

quantized = quantize_block(dct, LUMINANCE_QUANTIZATION)
ordered = zigzag_scan(quantized)
print(ordered)
```

Pierwszy element to współczynnik DC. Następne elementy to współczynniki AC,
uporządkowane od niskich do wysokich częstotliwości. W praktycznym obrazie
końcowa część tablicy często składa się z zer, dlatego taki układ jest
korzystny dla następnego etapu, czyli kodowania długości serii (RLE).

Gotowe, zmodyfikowane współczynniki można zapisać bez ponownego wykonywania
DCT przez własny enkoder JPEG:

```python
from steganografia import write_jpeg

write_jpeg(
    "wynik.jpg",
    width=128,
    height=128,
    y_blocks=y_blocks,
    cb_blocks=cb_blocks,
    cr_blocks=cr_blocks,
)
```

`y_blocks`, `cb_blocks` i `cr_blocks` zawierają skwantyzowane bloki po
`zigzag_scan`, w kolejności raster-scan komponentu. Dla kolorowego JPEG
enkoder zapisuje układ 4:2:0: cztery bloki `Y`, jeden `Cb` i jeden `Cr` na
każdą jednostkę MCU. Własny zapis wykonuje kodowanie DC, RLE AC, Huffmana,
byte stuffing i nagłówki baseline JPEG.

Cały pipeline dla PNG jest dostępny również w CLI:

```sh
steganografia jpeg oryginal.png wynik.jpg
```

Komenda wykonuje RGB→YCbCr, subsampling 4:2:0, DCT, kwantyzację,
odczyt zygzakowy i zapis własnego JPEG. Istniejący plik wynikowy jest
chroniony; jawne nadpisanie wymaga:

```sh
steganografia jpeg oryginal.png wynik.jpg --overwrite
```

Moduł [`lsb`](src/steganografia/lsb.py) udostępnia własne osadzanie i
odczyt sekwencji bitów oraz kompletnych ramek STEG v1 w najmłodszych bitach
próbek obrazu RGB/RGBA.

```python
from steganografia import (
    capacity_bytes,
    embed_frame,
    extract_frame,
    payload_capacity_bytes,
)
from steganografia.frame import pack, unpack

max_payload = payload_capacity_bytes(image)
frame_bytes = pack("Zażółć gęślą jaźń", capacity_bytes=capacity_bytes(image))
encoded_image = embed_frame(image, frame_bytes)
frame_bytes = extract_frame(encoded_image)
text = unpack(frame_bytes, capacity_bytes=capacity_bytes(image))
```

Ramka ma 13-bajtowy nagłówek; `payload_capacity_bytes` zwraca pojemność
netto po jego odjęciu. Szczegóły kolejności próbek i bitów opisano w
[dokumentacji formatu i LSB](docs/frame-v1.md).
`pack(text, *, capacity_bytes)` tworzy kompletną ramkę STEG v1 z tekstu
UTF-8 i sprawdza długość w bajtach względem pojemności obrazu.

## Pliki obrazów (Pillow)

Instalacja: `python -m pip install -e .`.
Moduł [`images`](src/steganografia/images.py) obsługuje **statyczne PNG**,
rozpoznawane po zawartości pliku. Inne formaty (w tym JPEG), animowane
PNG/APNG i głębia 16 bitów są odrzucane z `ImageError`.

`load_cover` normalizuje wejście **przed osadzaniem** do tablicy NumPy
`uint8` o układzie `(wysokość, szerokość, 3)`:

| Tryb PNG | Normalizacja |
| --- | --- |
| 1, L | Rozwinięcie skali szarości do R, G, B |
| P (także palety 1/2/4-bitowe) | Rozwinięcie palety do RGB |
| LA, RGBA | Pominięcie alfa bez mieszania z tłem; zachowanie kolorów także przezroczystych pikseli |
| RGB | Zachowanie wartości 8-bitowych kanałów |

Nie wykonujemy skalowania obrazu, korekcji gamma, zarządzania kolorem ICC
ani obrotu według EXIF. Metadane, paleta i przezroczystość nie są przenoszone
do wyniku. Dopuszczalne głębie wejściowego PNG to 1, 2, 4 i 8 bitów,
zgodnie z dozwolonymi kombinacjami PNG; inne tryby są odrzucane.

```python
from steganografia import (
    capacity_bytes, pack, load_cover, load_stego, save_png, embed_frame, extract_frame,
)

cover = load_cover("oryginal.png")
frame_bytes = pack("Zażółć gęślą jaźń", capacity_bytes=capacity_bytes(cover))
encoded = embed_frame(cover, frame_bytes)
save_png(encoded, "wiadomosc.png")
recovered_bytes = extract_frame(load_stego("wiadomosc.png"))
assert recovered_bytes == frame_bytes
```

`save_png` przyjmuje wyłącznie gotowe `uint8 RGB` i zapisuje **bezstratny
PNG**, z rozszerzeniem `.png`. JPEG nie jest ścieżką zapisu, ponieważ
stratna kompresja niszczy LSB. `load_stego` wymaga 8-bitowego RGB PNG
i odczytuje próbki bez ponownej normalizacji; inne tryby odrzuca.

Istniejący plik, w tym oryginał, jest domyślnie chroniony przed nadpisaniem.
Należy wybrać nową nazwę; nadpisanie wymaga jawnego
`save_png(encoded, "oryginal.png", overwrite=True)`. Zapis jest publikowany
atomowo po zakończeniu kodowania.

Limity: plik do **64 MiB**, do **16 000 000 pikseli**, każdy wymiar do
**16 384 pikseli**. Limity wejścia są sprawdzane przed dekodowaniem pikseli;
zapis również sprawdza wymiary i rozmiar pliku wynikowego. Błędne,
nieobsługiwane i zbyt duże pliki oraz błędy zapisu zgłaszają `ImageError`
z opisem przyczyny. Limit wiadomości pozostaje zależny od pojemności LSB
i jest zgłaszany jako `FrameError`.

## Steganaliza — funkcje Pythona

Moduł `steganografia.steganalysis` udostępnia funkcje analizy, bez integracji
z CLI, API HTTP ani GUI. Funkcje nie modyfikują danych wejściowych i zwracają
słowniki z typami obsługiwanymi przez `json.dumps`, bez zapisywania plików.
Nie wymagają nowych zależności.

```python
from steganografia import (
    load_stego,
    chi_square_analysis,
    dct_histogram_report,
)

image = load_stego("wiadomosc.png")
chi = chi_square_analysis(image, window_size=4096)
dct = dct_histogram_report("wiadomosc.jpg")
```

- **Chi-kwadrat**: osobne raporty R/G/B, globalnie i opcjonalnie w rozłącznych
  oknach. `window_size` oznacza liczbę pikseli w kolejności wierszowej;
  `start`/`end` to indeksy pikseli, z wyłączonym końcem. Końcowe niepełne okno
  także jest analizowane. `channels["R"]["global"]` zawiera statystykę Pearsona,
  stopnie swobody, `p_value` i liczbę użytych próbek/par. Testuje równość
  liczebności wartości `(2k, 2k+1)`. Pary z oczekiwaną licznością mniejszą niż
  `min_expected_count` (domyślnie 5 na komórkę) są pomijane. Wykorzystuje obie
  komórki każdej pary i jeden stopień swobody na parę, warunkowo względem jej
  sumy. Jest to wariant testu par, a nie konwencja statystyki i k−1 stopni
  swobody z oryginalnego ataku Westfelda/Pfitzmanna. Duże `p_value` oznacza
  zgodność z wyrównaniem par, **nie prawdopodobieństwo obecności wiadomości**.
  Brak par spełniających minimum daje `status="insufficient_samples"`
  oraz `statistic=None` i `p_value=None`.
- **RS**: rozłączne grupy próbek jednego kanału, domyślnie cztery kolejne
  piksele poziomo i maska `(0, 1, 1, 0)`. Grupy nie przekraczają granicy
  wiersza, a przy `axis=0` — kolumny. Niepełne grupy są pomijane. Maska może
  zawierać 0 i 1, z co najmniej jedną jedynką. Raport `channels["R"]` zawiera
  liczności regular/singular/unusable dla maski dodatniej i ujemnej, przed
  i po odwróceniu wszystkich LSB. `embedding_rate` szacuje udział próbek
  użytych do osadzania losowych bitów, nie udział faktycznych zmian.
  Estymacja zakłada rozproszone osadzanie; przy sekwencyjnym LSB i tekście
  UTF-8 jest orientacyjna. Wartości poza `[0, 1]` nie są przycinane i mają
  `status="out_of_range"`; brak rozwiązania lub grup daje `None`
  i odpowiedni status. Wynik nie jest decyzją o wykryciu wiadomości.
- **Histogramy DCT**: funkcja przyjmuje ścieżkę JPEG albo `JpegCoefficients`
  z `read_jpeg()`. `components["Y"]` (analogicznie `Cb`, `Cr`) zawiera
  histogram `dc`, zbiorczy `ac` oraz `ac_by_position` dla pozycji zig-zag 1–63.
  Każdy histogram przechowuje posortowane `values` i odpowiadające im `counts`,
  liczbę i udział zer, liczności `+1`/`-1`, niezerowych parzystych i nieparzystych.
  Uwzględnia pełny zakres wartości ze znakami oraz zapisane bloki dopełnienia.
  Nieobecny komponent ma puste histogramy i `zero_fraction=None`.
  Ograniczenia formatu wejścia są takie same jak w `read_jpeg()` — baseline JPEG.
  Raport nie wykonuje kalibracji ani klasyfikacji obrazu.

Analizy przestrzenne przyjmują niepuste tablice NumPy `uint8` RGB lub RGBA
(alfa jest pomijana). Same raporty chi-kwadrat i histogramów nie zawierają
automatycznego progu detekcji. Detektor opisany poniżej kalibruje próg na danych.
Założenia statystyczne wymagają osobnej oceny na reprezentatywnych obrazach.

Podstawy metod: [atak par wartości Westfelda i Pfitzmanna](https://users.ece.cmu.edu/~adrian/487-s06/westfeld-pfitzmann-ihw99.pdf)
oraz [RS — Fridrich, Goljan, Du](https://dde.binghamton.edu/publications/acm_2001_03.pdf).

### Detektor histogramowy — odległość Hellingera

Detektor normalizuje histogramy do udziałów i porównuje badany obraz ze
średnim histogramem czystych obrazów. Każdy obraz wzorcowy ma jednakową wagę,
niezależnie od rozmiaru. Wartości współczynników są dopasowywane według ich
wartości (ze znakami), a brakujący słupek ma udział zero.

Odległość wynosi `sqrt(sum((sqrt(h[v]) - sqrt(b[v]))**2) / 2)` i mieści się
w `[0, 1]`. Zero oznacza identyczne histogramy. Nie jest to wartość `p` ani
prawdopodobieństwo ukrycia wiadomości.

```python
import json
from pathlib import Path
from steganografia import (
    calibrate_dct_histogram_detector,
    dct_histogram_detection,
)

# Dwa osobne, niepuste zbiory czystych zdjęć o porównywalnej kompresji.
model = calibrate_dct_histogram_detector(
    sorted(Path("dane/wzorzec").glob("*.jpg")),
    sorted(Path("dane/kalibracja").glob("*.jpg")),
    quantile=0.95,
)
Path("model.json").write_text(json.dumps(model), encoding="utf-8")

model = json.loads(Path("model.json").read_text(encoding="utf-8"))
result = dct_histogram_detection("badany.jpg", model)
print(result["distance"], result["threshold"], result["alarm"])
```

Próg to 95. percentyl odległości w zbiorze kalibracyjnym, wyznaczony metodą
`numpy.quantile(..., method="higher")`. Alarm występuje wyłącznie przy
`distance > threshold`; równość nie wywołuje alarmu. Można wybrać inny kwantyl
z zakresu `(0, 1]`. Model zawiera wzorzec, próg, liczby obrazów, odległości
kalibracyjne i `calibration_false_alarm_rate` — empiryczny odsetek alarmów
na zbiorze kalibracyjnym, a nie oszacowanie skuteczności na nowych zdjęciach.

Domyślnie detektor łączy wszystkie AC z Y/Cb/Cr, pomijając DC. Opcje
`component="Y"` (także `"Cb"`, `"Cr"`, `"all"`) oraz
`zigzag_position=1` (zakres 1–63, domyślnie `None`, czyli wszystkie AC)
pozwalają wybrać szczegółowy histogram. Wybór jest zapisywany w modelu
i stosowany przy detekcji. Wejściami funkcji DCT mogą być również obiekty
`JpegCoefficients`. Ograniczenia odczytu JPEG są takie jak w `read_jpeg()`.

Można także pracować bezpośrednio na histogramach `{"values": [...],
"counts": [...]}`, np. wybranych z `dct_histogram_report()`:

```python
from steganografia import (
    hellinger_distance,
    calibrate_histogram_detector,
    histogram_detection,
)

baza = {"values": [-1, 0, 1], "counts": [25, 50, 25]}
obraz = {"values": [0, 1], "counts": [50, 50]}
print(hellinger_distance(obraz, baza))  # 0.3826834323650898
# W tym wariancie model budujemy z list wybranych histogramów:
# model = calibrate_histogram_detector(histogramy_wzorcowe, histogramy_kalibracyjne)
# result = histogram_detection(obraz, model)
```

W polu `reference.counts` zapisanego modelu znajdują się średnie udziały,
czyli wagi sumujące się do 1, a nie surowe liczności. Funkcje nie zmieniają
wejść ani nie zapisują plików. Nie wymagają dodatkowych zależności.

Należy samodzielnie zapewnić rozdzielenie obrazów wzorcowych, kalibracyjnych
i użytych do oceny skuteczności oraz dopasowanie warunków kompresji.
Funkcje nie sprawdzają zgodności tablic kwantyzacji. Alarm oznacza nietypowy
histogram, nie dowód steganografii. Detektor zbiorczego histogramu nie
rozróżni zapisu OutGuess, który zachowuje ten histogram. Przydatność
szczegółowych histogramów wymaga osobnej oceny na danych czystych i stego.

## Jak uruchomić wszystkie testy

Wymagania: **Python 3.10 lub nowszy** z modułami `venv` i `pip`.
Wszystkie poniższe komendy wykonuj z głównego katalogu repozytorium
`steganografia` — tego, który zawiera `pyproject.toml`.

**1. Przygotuj środowisko wirtualne** (jednorazowo):

```sh
python -m venv .venv
```

Jeżeli Python jest dostępny jako `python3`, użyj `python3 -m venv .venv`.

**2. Aktywuj środowisko** w bieżącym terminalu.

Linux/macOS (Bash/Zsh):

```sh
source .venv/bin/activate
```

Windows (PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
```

**3. Zainstaluj projekt wraz z zależnościami testowymi**, w tym pytest:

```sh
python -m pip install -e ".[test]"
```

Samo `pip install -e .` nie instaluje pytest. Jeśli pojawi się
`No module named pytest`, wykonaj powyższą instalację w aktywnym środowisku.

**4. Uruchom cały zestaw testów**:

```sh
python -m pytest -q
```

Ta komenda automatycznie zbiera wszystkie testy z `tests/`, zgodnie
z konfiguracją w `pyproject.toml`. Nie trzeba podawać nazw plików.
Przy kolejnych uruchomieniach wystarczy aktywować środowisko i wykonać
`python -m pytest -q` z głównego katalogu repozytorium.

Wynik `46 passed` oznacza, że obecne 46 testów przeszło; liczba wzrośnie
po dodaniu kolejnych testów. `FAILED` lub `ERROR` oznacza problem wymagający
sprawdzenia. Sukces kończy proces kodem `0`.

Aby zobaczyć nazwy wszystkich testów i ich wyniki:

```sh
python -m pytest -v
```

Aby uruchomić wszystkie testy i jednocześnie zapisać raport JUnit:

```sh
python -m pytest -q --junitxml=reports/pytest.xml
```

Raport powstanie w `reports/pytest.xml`; pytest utworzy katalog raportu,
jeśli jeszcze nie istnieje. To ten sam format raportu, który zapisuje CI.

Obecne testy sprawdzają ramkę i CRC32, reguły LSB oraz pełny zapis
i ponowny odczyt rzeczywistego PNG. Plik testów znajduje się w
`tests/test_karty_s1.py` (został przeniesiony z `src/steganografia/`).

Workflow [Testy pytest](.github/workflows/pytest.yml) uruchamia istniejący
zestaw po pushu, w pull requestach i ręcznie. Zapisuje raport JUnit jako
artefakt `raport-pytest`, także przy błędzie testów. Nie wdraża aplikacji.
Nowe testy CLI pozostają zadaniem członka zespołu odpowiedzialnego za testy;
lokalny raport istniejących testów nie potwierdza jeszcze wykonania workflow.

### Wspólny moduł procentowej estymaty steganografii

```python
from steganografia.steganalysis import estimate_stego_probability, analyze_stego_probability

percent = estimate_stego_probability('obraz.png')
result = analyze_stego_probability(uploaded_bytes)  # słownik gotowy do JSON
```

Moduł dla CLI/backendu/GUI: `src/steganografia/steganalysis/probability.py`.
Używa dołączonego, skalibrowanego modelu z pomiarów; działa bez katalogu
benchmarków. [Kontrakt, zakres modelu i przykłady integracji](docs/stego-probability.md).

Tryb okienkowy (`analyze_stego_windows`) wykrywa także częściowo zapełnione
obrazy sekwencyjnego LSB/JSteg i szacuje koniec payloadu:
[metodyka, wyniki i ograniczenia](docs/stego-windowed.md).
