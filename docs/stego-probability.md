# Wspólny moduł prawdopodobieństwa steganografii

Implementacja: `src/steganografia/steganalysis/probability.py`.
Import publiczny: `steganografia.steganalysis`. Moduł nie importuje CLI,
Flaska ani GUI. Nie wymaga plików benchmarków podczas działania.

## Najprostsze wywołanie

```python
from steganografia.steganalysis import estimate_stego_probability

percent = estimate_stego_probability('obraz.png')  # float, skala 0–100
percent = estimate_stego_probability(uploaded_bytes)
```

Obsługiwane wejścia: `str`, `PathLike`, `bytes`, `bytearray`, `memoryview`.
Format rozpoznawany jest z zawartości, a nie rozszerzenia. Nie zmieniamy
wejściowego obrazu, nie odczytujemy wiadomości i nie wymagamy oryginału.

Dla backendu lub GUI wygodniejszy jest słownik gotowy do serializacji JSON:

```python
from steganografia.steganalysis import analyze_stego_probability

result = analyze_stego_probability(uploaded_bytes)
# result['probability_percent'] — procentowa estymata
# result['format'] — 'PNG' / 'JPEG'
# result['model_version'] — identyfikator użytego modelu
# result['features'] — zmierzone cechy
# result['domain_notes'] — wykryte różnice względem warunków pomiaru
# result['scope'] — zakres, dla którego opracowano model
```

Na przykład w endpointzie Flask można przekazać wynik do `jsonify(result)`;
CLI i GUI mogą użyć tej samej funkcji. Dla zapisu liczbę można zaokrąglić
na warstwie prezentacji; moduł zwraca `float` bez zaokrąglania.

## Endpoint HTTP

Serwer udostępnia `POST /api/v1/steganalysis/probability`. Prześlij obraz PNG
lub JPEG w polu multipart `file`; opcjonalne pole `prior_stego` zmienia
założony prior (domyślnie `0.5`). Odpowiedź zawiera pełny słownik z
`analyze_stego_probability`, a nie tylko procent. Schemat żądania, odpowiedzi
i błędów jest generowany razem ze specyfikacją OpenAPI dostępną pod
`/api/v1/openapi.json` i widoczną w Swagger UI.

```sh
curl -X POST http://localhost:5000/api/v1/steganalysis/probability \
  -F "file=@obraz.jpg"
```

Szczegóły endpointu i przykładowe żądanie z innym priorem opisuje
[dokumentacja API](api.md#post-apiv1steganalysisprobability).

## Co oznacza procent

Jest to estymata `P(stego | cechy, warunki badania, założona częstość stego)`.
Nie jest wartością p testu χ² ani odległością histogramu przemnożoną przez 100.
Domyślnie zakładamy **50% stego / 50% czystych obrazów**. Pomiarowa baza
ma dwa warianty stego na jeden czysty; na etapie uczenia i kalibracji
zastosowano wagi klas wyrównujące ten sztuczny stosunek.

Jeśli aplikacja ma uzasadnione inne założenie o częstości, może je podać:

```python
result = analyze_stego_probability(uploaded_bytes, prior_stego=0.1)
```

`prior_stego` musi należeć do `(0, 1)`. Korekta zmienia iloraz szans zgodnie
z twierdzeniem Bayesa. Ustawianie mniejszego prior obniża procentowe wyniki;
wybór wartości należy oprzeć na warunkach aplikacji, nie na chęci uzyskania
lepszej macierzy pomyłek. Poza zakresem danych to ekstrapolacja, a nie
potwierdzone prawdopodobieństwo dla dowolnej steganografii.

## Model i jego pochodzenie

Plik `models/probability_v1.json` należy do pakietu i ma być śledzony w Git:
jest parametrem runtime, nie katalogiem wyników benchmarków.

- PNG: średnia globalnych p RGB i kompresowalność zapakowanego strumienia LSB
  (`zlib`, poziom 6), identycznie jak w pomiarach.
- JPEG: liczba AC o module 2 podzielona przez sumę liczności AC o modułach 1 i 2,
  dla Y/Cb/Cr. DC są pomijane. Używamy zapisanych współczynników JPEG,
  bez dekodowania do RGB i ponownej kompresji.
- Osobna regresja logistyczna dla każdego formatu, standaryzacja cech i L2.
- Uczenie: warianty 200 zdjęć `reference`.
- Kalibracja sigmoidalna: warianty osobnych 100 zdjęć `calibration`,
  wyrównane wagi klas i wygładzone etykiety Platta.
- 200 zdjęć `test` i dodatkowe 50 wcześniej użyte do testu zamrożonych reguł
  nie uczestniczą w dopasowaniu współczynników ani kalibratora.
- Definicje cech powstały w toku rozwoju na znanej bazie 500; raportujemy
  zakres tej walidacji jawnie. Dopasowanie nie wykorzystuje etykiet testu.

Osobne dane kalibracji i interpretacja procentów:
[dokumentacja kalibracji prawdopodobieństw scikit-learn](https://scikit-learn.org/stable/modules/calibration.html).
W runtime i podczas uczenia tego modelu wystarczają NumPy i Pillow;
nie dodajemy zależności scikit-learn.

Odtworzenie parametrów z zachowanych wyników:

```bash
.venv/bin/python benchmarks/train_probability_model.py
```

Skrypt zapisuje współczynniki, hashe wejściowych CSV i opis podziału w
modelu, a wyniki kalibracji w ignorowanym
`benchmarks/results/probability-model-v1/`. Brier score i log loss są
liczone z wagami odpowiadającymi domyślnemu prior 50/50.

W dodatkowej próbie 50 zdjęć, przy decyzji `probability_percent >= 50`:

| Format | TN | FP | FN | TP | Brier 50/50 |
|---|---:|---:|---:|---:|---:|
| PNG | 50 | 0 | 2 | 98 | 0,00530 |
| JPEG | 50 | 0 | 0 | 100 | 0,000134 |

To model procentowy, zatem jego decyzje przy progu 50% różnią się od
wcześniejszych reguł OR/progu histogramu. Nie przenosimy do niego deklaracji
„0 FN” z tamtego eksperymentu. Aplikacja może dobierać próg decyzji
z uwzględnieniem kosztu FP/FN; procent i decyzja to osobne wyniki.

## Obsługiwane obrazy i ograniczenia

- Statyczny PNG do 8 bitów na kanał; RGB/RGBA, paleta i skala szarości.
  Alfa jest pomijana, bez mieszania z tłem; nie stosujemy obrotu EXIF,
  który zmieniłby kolejność strumienia LSB. PNG z innym trybem niż RGB 8-bit
  dostaje notatkę o wyjściu poza warunki uczenia.
- JPEG baseline, 8-bitowy YCbCr **4:2:0**, obsługiwany przez projektowy
  dekoder współczynników. JPEG progresywne, grayscale i 4:4:4/4:2:2 są
  jawnie odrzucane; podobnie skany niestandardowe i znaczniki restart. Nie ma fallbacku polegającego na ponownej kompresji.
- Dla JPEG porównujemy tablice kwantyzacji z tablicami użytymi w pomiarach;
  inne tablice oznaczane są w `domain_notes`.
- Limity: 64 MiB zakodowanego pliku, 16 Mpx, maksymalny wymiar 16384.
- Obrazy dużo mniejsze/większe niż uczące otrzymują notatkę
  `image_size_outside_measured_range`.
- Badanie obejmuje pełną pojemność LSB/JSteg, powtarzany Lorem ipsum i bajty
  równomiernie losowe. Inne teksty, mniejsza pojemność, JPEG o innej jakości
  i pozostałe metody wymagają dalszych danych. Wysoki wynik dla syntetycznych
  regularnych obrazów może być fałszywym alarmem; niski wynik nie dowodzi
  braku wiadomości.

## Błędy

```python
from steganografia.steganalysis import (
    StegoAnalysisError, UnsupportedStegoImageError,
    analyze_stego_probability,
)

try:
    result = analyze_stego_probability(uploaded_bytes)
except UnsupportedStegoImageError as exc:
    # Nieobsługiwane kodowanie / format.
    ...
except StegoAnalysisError as exc:
    # Uszkodzony, za duży obraz lub za mało próbek do oszacowania.
    ...
```

`StegoAnalysisError` dziedziczy po projektowym `ImageError` / `ValueError`.
Niepoprawny prior zgłasza `ValueError`, zły typ wejścia `TypeError`.
Nieobsługiwany/uszkodzony plik nie otrzymuje mylącego wyniku 0%.
JPEG z bajtów przechodzi przez prywatny plik tymczasowy usuwany po odczycie;
oryginały są otwierane wyłącznie do odczytu. Model JSON jest dołączony do wheel.
