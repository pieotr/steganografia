# Okienkowa steganaliza sekwencyjnego LSB i JSteg

Implementacja: `src/steganografia/steganalysis/windowed.py`, model
`models/windowed_v1.json` (śledzony w Git, dołączany do wheel).

Zamiast jednej cechy dla całego obrazu analizujemy kolejne okna strumienia
osadzania. Dzięki temu wykrywamy także **częściowo zapełnione** obrazy
i szacujemy, gdzie kończy się ukryta ramka.

```python
from steganografia.steganalysis import analyze_stego_windows

result = analyze_stego_windows('obraz.png')        # albo bajty pliku
result['detected']                 # decyzja dla obrazu
result['estimated_payload_end']    # koniec payloadu w jednostkach strumienia
result['estimated_stream_fraction']
result['windows']                  # lista okien: zakres, cechy, log_ratio, alarm
```

## API i interfejs

`POST /api/v1/steganalysis/windows` przyjmuje plik w polu multipart `file`
i opcjonalne `window`. Zwraca słownik z `analyze_stego_windows`, a schemat
jest w OpenAPI. Rozmiar okna bez kalibracji w modelu daje odpowiedź 400.

```sh
curl -X POST http://localhost:5000/api/v1/steganalysis/windows -F "file=@obraz.png"
```

W zakładce **Analyze** frontend wysyła obraz równolegle do obu endpointów.
Pod procentem pokazuje sekcję „Window scan”: podsumowanie, nakładkę okien
na obrazie (PNG: zakresy pikseli wierszami; JPEG: tylko okna bloków Y)
i pasek całego strumienia z granicami Y/Cb/Cr oraz znacznikiem
szacowanego końca payloadu. Błąd trybu okienkowego nie ukrywa wyniku
procentowego.

## Okna

| Format | Jednostka | Kolejność | Okna w modelu | Domyślne |
|---|---|---|---|---|
| PNG | piksel (3 próbki RGB) | wierszami, jak `lsb.embed_frame` | 65536 | 65536 |
| JPEG | blok 8×8 | Y, potem Cb, potem Cr, każdy raster-scan, jak JSteg | 64, 256, 1024 | 64 |

Okno PNG ma pole `rows` (zakres wierszy obrazu). Wynik JPEG ma
`component_ranges` z zakresami bloków Y/Cb/Cr. Okno krótsze niż połowa
nominalnego (ogon strumienia) nie jest oceniane.

## Cechy i model

- PNG: średnie p testu par χ² w R, G, B, kompresowalność (zlib) bitplanu 0
  i bitplanu 1 oraz moduł ich różnicy. χ² wykrywa losowe bajty, a
  kompresowalność wykrywa tekst. Bitplan 1 odróżnia tekst od naturalnie
  regularnych obszarów, np. prześwietleń.
- JPEG: `n2/(n1+n2)` i `n4/(n3+n4)` dla |AC| (bez DC). JSteg zamienia 1→2
  i wyrównuje pary (2k, 2k+1).
- Regresja logistyczna okien, następnie kalibracja Platta do log-ilorazu
  stego/czysty, obcięta do ±clip.
- Wynik obrazu to maksymalna suma log-ilorazów prefiksu okien. Prefiks,
  który ją osiąga, wyznacza szacowany koniec payloadu. Sekwencyjne metody
  zapisują ramkę od początku strumienia, więc payload jest prefiksem.
- Alarm dla obrazu: wynik > `image_threshold`, czyli 99. percentyl wyników
  czystych zdjęć części calibration.

Log-iloraz okna i wynik obrazu **nie są prawdopodobieństwami**.

## Dane i ocena

Skrypty:

```bash
.venv/bin/python benchmarks/windowed.py --workers 6
.venv/bin/python benchmarks/windowed.py \
  --results benchmarks/statistical-results-independent-50 \
  --output benchmarks/statistical-results-windowed-independent-50
.venv/bin/python benchmarks/train_windowed_model.py \
  --validation benchmarks/statistical-results-windowed-independent-50
```

Wejście to zapisane czyste PNG/JPEG z próby DIV2K-500 (`statistical.py`).
Warianty stego powstają funkcjami aplikacji: LSB oraz JSteg na
współczynnikach czystego JPEG. Każda ramka jest weryfikowana odczytem.
Zapełnienie wynosi 5, 10, 25, 50 i 100% pojemności, z powtarzanym Lorem
ipsum i z losowymi bajtami. Podział według zdjęć:
reference 200 (uczenie), calibration 100 (kalibracja, progi, wybór cech,
obcięcia i domyślnego okna), test 200 (wyłącznie ocena). Dodatkowo
niezależna próba 50 zdjęć DIV2K valid.

Błąd lokalizacji to |szacowany − rzeczywisty koniec| / długość strumienia.
Niewykryty obraz ma szacowany koniec 0.

| Model | Próba | FPR obrazów | TPR (wszystkie zapełnienia) | Mediana błędu lokalizacji |
|---|---|---:|---:|---:|
| PNG, 65536 px | test 200 | 2/200 | 0,995–1,000 | 0,003–0,013 |
| PNG, 65536 px | niezależna 50 | 1/50 | 1,000 | 0,003–0,013 |
| JPEG, 64 bloki | test 200 | 2/200 | 1,000 | ≤ 0,0003 |
| JPEG, 64 bloki | niezależna 50 | 0/50 | 1,000 | ≤ 0,0004 |

Pełne tabele per payload i zapełnienie zapisuje skrypt w
`benchmarks/results/windowed-model-v1/summary.md`.

PNG z oknami 4096 i 16384 px **nie trafiło do modelu**. W tak małych
oknach χ² ma za mało próbek, a zaszumione czyste zdjęcia wyglądają jak
losowy payload. Na części calibration średni TPR wyniósł ok. 0,46–0,48
(Lorem wykrywany od 25%, losowe dane prawie wcale). Rozmiar okna trafia
do modelu tylko przy średnim TPR ≥ 0,9 na części calibration.

## Ograniczenia

- Tylko metody **sekwencyjne** (LSB i JSteg z tego projektu).
  F5, nsF5 i OutGuess rozpraszają zmiany pseudolosowo, więc nie tworzą
  prefiksu. JSteg-MF nie był mierzony.
- Koniec payloadu jest szacowany z dokładnością do okna. Okno graniczne,
  tylko częściowo stego, zwykle nie jest wliczane, więc wynik jest
  zaniżony o mniej niż jedno okno (65536 px w PNG, 64 bloki w JPEG).
  Pojedyncze przeoczone okno tuż przed końcem (ok. 2% okien losowego
  payloadu PNG) przesuwa granicę o kolejne okno. W małych obrazach jedno
  okno to duża część strumienia: 1024×768 ma 12 okien, po ok. 8%.
- Zakres jak w modelu globalnym: DIV2K, PNG RGB 8-bit, JPEG baseline 4:2:0
  z tablicami kwantyzacji projektu, Lorem/losowe bajty. Gładkie obrazy
  syntetyczne mają nietypowy rozkład AC po kompresji i mogą dawać
  fałszywe alarmy. Małe obrazy mają mało okien 65536 px (512×512 → 4).
- Próg obrazu PNG wynosi 0: alarm wywołuje dowolny prefiks z dodatnią sumą.
  FPR obrazów szacujemy na części test i próbie niezależnej (powyżej);
  przy 100 zdjęciach kalibracji rozdzielczość percentyla jest ograniczona.
