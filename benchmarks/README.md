# Procedura benchmarku jakosci, czasu, pamieci i BER (S4-02)

## Cel i zakres
Benchmark porownuje w identycznych warunkach 6 metod: lsb (PNG) oraz jsteg, jsteg-mf, f5, nsf5, outguess (JPEG).

## Zbior testowy (10 obrazow)
Skrypt benchmarks/run.py generuje deterministycznie (seed=20261126) 10 obrazow RGB: 2 gladkie, 3 sceny, 3 tekstury oraz 2 wzory o wysokim kontrascie i rozdzielczosci 256x256.

## Dobor payloadu i pojemnosc
Dla kazdego obrazu i metody wyznaczana jest pojemnosc netto. Wybierany jest jeden wspolny payload (70% najmniejszej pojemnosci netto w zbiorze), aby zmiescil sie w kazdej metodzie (najmniejsza ma OutGuess), a procent wykorzystania pojemnosci jest raportowany w osobnej kolumnie.

## Metryki i metodyka pomiaru
1. MSE i PSNR: liczone na tej samej siatce RGB po konwersji uint8 do float64; dla MSE=0 PSNR wynosi inf.
2. Czas wykonania: mierzony przez time.perf_counter() w 5 powtorzeniach dla kazdej pary (obraz x metoda); raportowana jest mediana oraz wszystkie 5 probek.
3. Zuzycie pamieci RAM: mierzone przez tracemalloc.get_traced_memory()[1] po gc.collect(). Uwaga: tracemalloc obejmuje sledzone alokacje sterty Pythona, a nie pelny szczytowy RSS procesu w systemie operacyjnym.
4. BER (Bit Error Rate): porownuje bity odzyskanego payloadu ze znana sekwencja przy zgodnej dlugosci; uszkodzona ramka lub blad odczytu raportowany jest jako osobny status (np. CORRUPTED_FRAME) i ber=NA, nigdy jako BER=0.

## Uruchomienie
Uruchom z katalogu glownego: python benchmarks/run.py
Wyniki zapisuja sie do benchmarks/results/benchmark_raw.csv oraz benchmarks/results/summary.md.

## Pilotaż statystyczny: 50 publicznych PNG DIV2K

Źródło i warunki użycia opisuje [datasets-source.md](datasets-source.md).
Pobierz oficjalne archiwum `DIV2K_valid_HR.zip` do `benchmarks/datasets/`
i rozpakuj katalog `DIV2K_valid_HR` obok archiwum.

Z katalogu repozytorium:

```bash
.venv/bin/python benchmarks/statistical.py \
  --source benchmarks/datasets/DIV2K_valid_HR \
  --output benchmarks/statistical-results-div2k-50 \
  --count 50 --workers 2 --seed 20261203
```

Źródło jest wyłącznie odczytywane (`rb`); skrypt odrzuca katalog wyników
nakładający się ze źródłem. Zdjęcia, ścieżki źródłowe i raporty pozostają
w lokalnym katalogu `benchmarks/statistical-results-*` (lub `benchmarks/private-*`), ignorowanym przez Git.
Skrypt nie wysyła zdjęć ani raportów przez sieć. Nie kieruj wyników poza
ignorowany katalog, jeśli pracujesz z prywatną bazą.

Próba jest wybierana przez sortowanie SHA-256(seed + ścieżka względna),
spośród obsługiwanych plików (PNG, JPEG, WebP, TIFF, BMP). Symlinki są
pomijane. Odrzucane są animacje, pliki >64 MiB, obrazy >16 Mpx lub
wymiarze >16384, nieobsługiwane głębie/tryby i dokładne duplikaty pikseli
RGB. Odrzucenia są raportowane; skrypt dobiera kolejne pliki aż do żądanej liczby (domyślnie 50).
Nie zmniejsza rozdzielczości. Orientacja EXIF jest stosowana przed
konwersją RGB; metadane prywatne nie są kopiowane do obrazów wynikowych.
PNG uzyskany z JPEG nadal zawiera ślady wcześniejszej kompresji.

Każde źródło ma sześć wariantów:

- `png_clean`: RGB PNG bez nowego payloadu;
- `png_lorem`, `png_random`: sekwencyjne LSB z pełną ramką;
- `jpeg_clean`: konwersja czystego PNG przez nasz `png_to_jpeg`;
- `jpeg_lorem`, `jpeg_random`: JSteg w rzeczywistych współczynnikach
  poprzedniego JPEG, bez ponownej kompresji RGB.

Lorem ipsum jest powtarzany i przycinany do pojemności. Losowe bajty
pochodzą z deterministycznego generatora NumPy, osobno dla każdego
zdjęcia i rodziny formatów. Zapełnienie wykorzystuje wszystkie pełne
bajty pojemności, wliczając 13-bajtowy nagłówek STEG; 0–7 końcowych bitów
pozostaje wolnych. JSteg używa wszystkich komponentów i niezerowych AC
1–63, zgodnie z implementacją repozytorium. Zapisane obrazy są ponownie
odczytywane i cała ramka musi zgadzać się bit po bicie.

Dane dzielone są według zdjęć, w proporcji 40/20/40: wzorzec, kalibracja,
test. Wszystkie warianty zdjęcia pozostają w tej samej części. Wzorzec
JPEG to średnia znormalizowanych histogramów AC (równa waga zdjęć);
próg Hellingera to 95. percentyl czystej kalibracji. Dla PNG prosty
empiryczny detektor porównuje średnią globalnych wartości p RGB z 95.
percentylem czystej kalibracji. Żaden próg nie jest dobierany na teście.
To pilotaż jednej reguły PNG i jednej JPEG, przy pełnym zapełnieniu;
wartość p i odległość Hellingera nie są prawdopodobieństwem steganografii.
Podobne ujęcia i serie zdjęć nie są wykrywane jako duplikaty.

Wyniki:

- `summary.md`: czasy, rozmiary, MSE, poprawność odczytu, FPR/TPR i 95% CI Wilsona;
- `measurements.csv`: pomiary wszystkich wariantów i globalne statystyki χ² RGB;
- `images/NNNN/report.json`: globalne i okienkowe χ² (domyślnie 65536 pikseli),
  histogramy DC/AC Y/Cb/Cr i każdej pozycji AC;
- `descriptive.json`: kwartyle średniej p RGB i udziału zer AC Y;
- `models.json`, `evaluation.json`: modele, progi i wyniki na osobnym teście;
- `paired_analysis.json`: zmiany średniej p względem tego samego czystego zdjęcia
  i odległości histogramów JPEG; bootstrapowe CI median zmian są w `models.json`;
- `manifest.json`: skład próby, odrzucenia, źródłowe SHA-256 i podział;
- `inventory.json`, `progress.json`, `source_audit.json`: inwentaryzacja,
  postęp i końcowe porównanie rozmiarów/mtime źródeł.

MSE stego JPEG porównuje z czystym JPEG, a MSE czystego JPEG z PNG.
`psnr_db=null` oznacza ∞ przy MSE=0. Czas wariantu obejmuje zapis, odczyt,
sprawdzenie ramki i analizę; nie jest samym czasem osadzania. Czas
przygotowania próby jest raportowany osobno. Przy dwóch procesach suma
czasów wariantów różni się od czasu ściennego. To pojedynczy przebieg,
nie benchmark wielokrotnych powtórzeń. Rozmiar wyników rośnie z rozdzielczością i liczebnością próby.

Ponowne uruchomienie z tymi samymi argumentami wznawia pracę z manifestu
i pomija zdjęcia z kompletnym `report.json`. Zmiana próby/seed/źródła lub
rozmiaru okna wymaga nowego katalogu. Po przerwaniu samego przygotowania
(przed zapisaniem manifestu) również użyj nowego katalogu. Błędy są
raportowane i powodują niezerowy kod wyjścia, zamiast cichego zmniejszania
liczebności próby. Nie uruchamiaj dwóch przebiegów do tego samego katalogu.

Opcja `--workers 1` używa jednego wątku i nie wymaga lokalnych gniazd
mechanizmu multiprocessing. Większa liczba procesów przyspiesza obliczenia,
ale zwiększa zużycie RAM. Przebieg wykonuje się w terminalu.

### Wykresy zapisanych wyników

Opcjonalne zależności: `python -m pip install -e '.[plots]'`.
Wykresy powstają z CSV/JSON; skrypt nie otwiera plików zdjęć.

```bash
.venv/bin/python benchmarks/plot_statistical.py \
  --results benchmarks/results/statistical-div2k-50 \
  --details benchmarks/statistical-results-div2k-50
```

W katalogu `figures/` zapisują się PNG i SVG oraz galeria `README.md`.
Skrypt dodaje odnośnik i podgląd do `summary.md`. Wariant bez `--details`
generuje sześć wykresów z samych udostępnionych wyników. Opcjonalny siódmy
wykres histogramów wymaga liczbowych raportów `images/*/report.json`.
Każde zdjęcie ma równą wagę w średnim histogramie. Wykres pomija słupek 0
i pokazuje wartości AC od −8 do 8; zachowuje normalizację względem wszystkich
współczynników. Udział pominiętych zer jest opisany pod wykresem.


Macierze pomyłek są dostępne w `confusion_matrices.md` i
`confusion_matrices.json`, a metryki także w `confusion_metrics.csv`.
Pozytywna klasa oznacza obecność ukrytych danych; wiersze macierzy oznaczają
rzeczywisty stan, kolumny decyzję: `[[TN, FP], [FN, TP]]`.
Wykres `06-macierze-pomylek` łączy oba payloady, a `07-macierze-payloady`
rozdziela tekst i losowe dane. Czystych obrazów nie podwaja się przy łączeniu
payloadów. Odzyskanie ramek jest osobną miarą poprawności zapisu/odczytu.

## Pełna analiza 500 PNG i surowe dane

Próba 500 pochodzi z **DIV2K train HR (800 PNG)**, niezależnie od
wcześniejszych 50 obrazów validation HR. Archiwum źródłowe to
`https://data.vision.ee.ethz.ch/cvl/DIV2K/DIV2K_train_HR.zip`.
Po pobraniu do `benchmarks/datasets/` rozpakuj katalog `DIV2K_train_HR`.

```bash
.venv/bin/python benchmarks/statistical.py \
  --source benchmarks/datasets/DIV2K_train_HR \
  --output benchmarks/statistical-results-div2k-500 \
  --count 500 --seed 20261203 --workers 4 \
  --plots --export-results benchmarks/results/statistical-div2k-500
```

Wybór jest deterministyczny, bez zmniejszania rozdzielczości; podział
wzorzec/kalibracja/test wynosi 200/100/200 zdjęć. Dla każdego zdjęcia
powstaje sześć wariantów. `--plots` generuje PNG/SVG po analizie,
a `--export-results` tworzy przenośny katalog wyników bez plików zdjęć.
Nie należy porównywać czasów 50 i 500 jako efektu samej liczebności:
przebiegi używają odpowiednio dwóch i czterech procesów i innych zdjęć.

Zachowywane są:

- `images/NNNN/report.json`: pełny raport każdego zdjęcia, zapisywany
  natychmiast po jego ukończeniu, także gdy dalszy przebieg się przerwie;
- `raw_measurements.jsonl.gz`: surowe rekordy wszystkich 3000 wariantów,
  zawierające globalne i okienkowe χ², histogramy AC/DC komponentów i pozycji
  DCT, czasy, jakość, pojemności, kontrolę odczytu i hashe artefaktów/payloadu;
- `measurements.csv`: płaska tabela pomiarów i statystyk globalnych;
- `predictions.csv`: dla każdego wariantu ID, podział, prawdziwa klasa,
  wynik cechy, próg, decyzja i TP/TN/FP/FN. **Do oceny skuteczności wybieraj
  wyłącznie `split=test`**; zapis obejmuje również wzorzec i kalibrację;
- `manifest.json`: dokładne źródła, ich SHA-256, wymiary, odrzucenia i podział;
- `models.json`, `configuration.json`: modele, progi, wersje bibliotek,
  seed, generator payloadu i pełny powtarzany tekst;
- `provenance/`: kopie skryptów i kodu metod z chwili uruchomienia,
  hashe implementacji oraz metadane pobranego archiwum;
- `source_audit.json`: końcowa kontrola rozmiaru, mtime i SHA-256 źródeł;
- `run.json`: czas i liczebności zakończonego przebiegu;
- `SHA256SUMS`: sumy kontrolne wyeksportowanych plików.

Pliki źródłowe, obrazy wynikowe i checkpointy pozostają w lokalnych,
ignorowanych katalogach. Eksport zawiera wszystkie dane potrzebne do
ponownego rysowania, bez otwierania ani przetwarzania zdjęć:

```bash
.venv/bin/python benchmarks/plot_statistical.py \
  --results benchmarks/results/statistical-div2k-500
```

Skrypt automatycznie odczytuje histogramy z `raw_measurements.jsonl.gz`.
Do własnej analizy można odczytać JSONL standardową biblioteką Pythona:

```python
import gzip, json
with gzip.open('benchmarks/results/statistical-div2k-500/raw_measurements.jsonl.gz',
               'rt', encoding='utf-8') as stream:
    for line in stream:
        row = json.loads(line)
        # row['id'], row['variant'], row['chi_square'], row.get('dct')
```

Po zmianie wykresów sumy kontrolne figur należy wygenerować ponownie;
`SHA256SUMS` opisuje stan eksportu po zakończeniu pierwotnego przebiegu.

## Eksperyment z mniejszym FN

`improve_detectors.py` porównuje pierwotne reguły z dodatkowymi cechami:
kompresowalnością strumienia bitów LSB RGB w PNG (OR z pierwotnym alarmem)
oraz udziałem |AC|=2 wśród |AC|=1 i |AC|=2 dla JPEG. Ta druga cecha wynika
z reguły zwiększania modułu współczynnika w naszej implementacji JSteg.
Obie cechy nie potrzebują oryginału ani odczytu ramki. Próg nowej cechy
wyznaczany jest z etykietowanych przykładów kalibracyjnych; przy rozdzieleniu
klas jest środkiem luki między nimi. W przeciwnym razie wybiera maksymalny
recall przy kalibracyjnym FPR≤5%. Nie gwarantuje to FPR na przyszłych danych.

```bash
.venv/bin/python benchmarks/improve_detectors.py
```

Wyniki i surowe nowe cechy trafiają do
`benchmarks/results/detector-improvements-div2k-500/`. Pierwotne wyniki
pozostają bez zmian. **To eksperyment rozwojowy na znanym teście**:
obejrzane wcześniej wyniki i histogramy pomogły wybrać cechy. Nie należy
przedstawiać tego wyniku jako niezależnego pomiaru uogólniania.

`validate_improvements.py` zamraża modele i sprawdza je na 50 źródłach
wybranych deterministycznie z 300 niewykorzystanych zdjęć DIV2K train HR.
Wyklucza również identyczność pikseli z poprzednimi 500 źródłami. Wszystkie
nowe zdjęcia służą wyłącznie do testu; żaden próg nie jest na nich dobierany.
Regenerowane są wszystkie sześć wariantów, z innym seed payloadów.

```bash
.venv/bin/python benchmarks/validate_improvements.py
```

Raport niezależny: `benchmarks/results/detector-improvements-independent-50/`.
Zakres oceny: nasze LSB i JSteg, pełne zapełnienie, powtarzany Lorem ipsum
oraz równomierne bajty losowe, stały własny pipeline kwantyzacji JPEG.
Ocena innych tekstów, mniejszego zapełnienia i innych metod wymaga dalszych
prób. Wysokie wyniki w tym zadaniu nie oznaczają rozwiązania uniwersalnej
steganalizy. Suma kontrolna zamrożonych modeli znajduje się w
`frozen_models.json`; nowe surowe pomiary i decyzje także są zachowane.

## Histogramy χ² i uśrednione histogramy DCT nowych detektorów

Zestaw dla bazy 500 (opisowe histogramy wszystkich 500 zdjęć; macierze
nowych reguł na 200 wcześniej oglądanych zdjęciach testowych):

```bash
.venv/bin/python benchmarks/plot_distributions.py \
  --data benchmarks/results/statistical-div2k-500 \
  --evaluation benchmarks/results/detector-improvements-div2k-500 \
  --output benchmarks/results/detector-improvements-div2k-500/figures \
  --role development
```

Oddzielny zestaw dla niezależnych 50 nowych zdjęć:

```bash
.venv/bin/python benchmarks/plot_distributions.py \
  --data benchmarks/results/detector-improvements-independent-50 \
  --evaluation benchmarks/results/detector-improvements-independent-50 \
  --output benchmarks/results/detector-improvements-independent-50/figures \
  --role independent
```

W każdej galerii są macierze obu formatów (także osobno dla payloadów),
histogramy surowego globalnego χ² osobno dla R/G/B, uśredniony histogram AC
DCT ze wszystkich komponentów oraz osobne histogramy AC/DC Y/Cb/Cr.
Wykresy zapisują się jako PNG i SVG. χ² ma wspólne przedziały równe w skali
logarytmicznej; wysokość oznacza odsetek zdjęć w przedziale, nie gęstość.
Nie dzielimy tu statystyki przez stopnie swobody ani nie uśredniamy RGB.

Histogramy DCT są średnią histogramów znormalizowanych osobno dla zdjęć,
z równą wagą każdego obrazu. CSV zawiera również średnie surowe liczności.
Pełen zakres i zera zachowano w danych; powiększenie okolicy ±1/±2 pomija
słupek 0 bez zmiany normalizacji. DC pokazano osobno od AC. Wszystkie dane
wykresów są eksportowane do `chi_square_values.csv`, `chi_square_bins.csv`
i `mean_dct_histograms.csv`. Galeria wyraźnie wskazuje rolę próby i różnicę
między liczbą zdjęć histogramów a liczbą źródeł macierzy pomyłek.

## Steganaliza okienkowa: częściowe zapełnienie LSB/JSteg

`benchmarks/windowed.py` liczy cechy okien dla zapełnienia 5/10/25/50/100%
na zapisanych czystych obrazach próby (bez zmiany plików wejściowych),
a `benchmarks/train_windowed_model.py` uczy i ocenia model
`src/steganografia/steganalysis/models/windowed_v1.json`. Metodykę, wyniki
i ograniczenia opisuje [docs/stego-windowed.md](../docs/stego-windowed.md).
