"""Okienkowa steganaliza sekwencyjnego LSB (PNG) i JSteg (JPEG).

Okna biegną w kolejności osadzania używanej przez projekt:

- PNG: próbki RGB w kolejności wierszowej (R, G, B kolejnych pikseli),
  okno obejmuje ``window`` pikseli;
- JPEG: bloki 8×8 Y, następnie Cb, następnie Cr, każdy komponent
  w kolejności raster-scan; okno obejmuje ``window`` bloków.

Dla każdego okna liczone są cechy, z nich model okien daje logarytm
ilorazu wiarygodności (stego / czysty). Ponieważ sekwencyjne metody
zapisują ramkę od początku strumienia, payload tworzy prefiks okien stego.
Koniec payloadu szacujemy jako ``k`` maksymalizujące sumę ograniczonych
log-ilorazów pierwszych ``k`` okien; ta suma jest też wynikiem obrazu.

Wynik okna NIE jest prawdopodobieństwem dla dowolnej steganografii.
Metody rozpraszające zmiany pseudolosowo (F5, nsF5, OutGuess) nie tworzą
prefiksu i nie są lokalizowane przez ten tryb.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
import math
from pathlib import Path
import zlib

import numpy as np

from ._common import positive_int, rgb_image
from .chi_square import _chi_square_sf

__all__ = ['png_window_features', 'jpeg_window_features', 'window_log_ratios',
           'prefix_change_point', 'analyze_stego_windows']

MIN_EXPECTED_COUNT = 5.0
# Okno krótsze niż połowa nominalnego nie jest oceniane (za mało próbek).
MIN_WINDOW_FRACTION = 0.5
JPEG_HISTOGRAM_MAX = 6


def _window_bounds(total: int, window: int):
    starts = np.arange(0, total, window, dtype=np.int64)
    ends = np.minimum(starts + window, total)
    return starts, ends


def _compressibility(bits: np.ndarray) -> float:
    packed = np.packbits(bits, bitorder='big').tobytes()
    if not packed:
        return 0.0
    return 1.0 - len(zlib.compress(packed, level=6)) / len(packed)


def png_window_features(image: np.ndarray, window: int) -> dict:
    """Cechy okien PNG: średnie p χ² RGB i kompresowalność bitplanów 0 i 1.

    ``image``: tablica uint8 (H, W, 3/4); alfa jest pomijana, jak w LSB.
    Zwraca tablice NumPy o długości równej liczbie okien.
    """
    rgb = rgb_image(image)
    window = positive_int(window, 'window')
    pixels = rgb.reshape(-1, 3)
    starts, ends = _window_bounds(pixels.shape[0], window)
    count = starts.size
    # Liczności wartości w każdym oknie i kanale jednym bincountem.
    window_ids = np.repeat(np.arange(count), ends - starts)
    p_values = np.full((count, 3), np.nan)
    for channel in range(3):
        keys = window_ids * 256 + pixels[:, channel]
        pairs = np.bincount(keys, minlength=count * 256).reshape(count, 128, 2)
        totals = pairs.sum(axis=2)
        used = totals / 2.0 >= MIN_EXPECTED_COUNT
        difference = (pairs[:, :, 0] - pairs[:, :, 1]).astype(np.float64)
        with np.errstate(divide='ignore', invalid='ignore'):
            terms = np.where(used, difference * difference / np.maximum(totals, 1), 0.0)
        statistics = terms.sum(axis=1)
        degrees = used.sum(axis=1)
        for index in range(count):
            if degrees[index]:
                p_values[index, channel] = _chi_square_sf(float(statistics[index]), int(degrees[index]))
    lsb = np.empty(count)
    bit1 = np.empty(count)
    for index, (start, end) in enumerate(zip(starts, ends)):
        samples = pixels[start:end].reshape(-1)
        lsb[index] = _compressibility(samples & 1)
        bit1[index] = _compressibility((samples >> 1) & 1)
    return {
        'unit': 'pixel', 'window': window,
        'start': starts, 'end': ends,
        'mean_rgb_p': p_values.mean(axis=1),
        'lsb_compressibility': lsb,
        'bit1_compressibility': bit1,
        'valid': ((ends - starts) >= MIN_WINDOW_FRACTION * window) & np.all(np.isfinite(p_values), axis=1),
    }


def _block_array(blocks) -> np.ndarray:
    if isinstance(blocks, np.ndarray):
        array = blocks
    else:
        array = np.asarray(list(blocks), dtype=np.int64) if len(blocks) else np.zeros((0, 64), np.int64)
    if array.ndim != 2 or array.shape[1] != 64:
        raise ValueError('Bloki JPEG muszą mieć kształt (n, 64)')
    return array.astype(np.int64, copy=False)


def jpeg_window_features(blocks, window: int) -> dict:
    """Cechy okien JPEG z bloków w kolejności Y, Cb, Cr (jak ``_all_blocks``).

    Zwraca liczności |AC| = 1..6 (bez DC) w oknie oraz pochodne udziały:
    ``ac_two_fraction`` = n2 / (n1 + n2) i ``ac_four_fraction`` = n4 / (n3 + n4).
    JSteg zamienia 1→2 oraz wyrównuje pary (2k, 2k+1), co podnosi oba udziały.
    """
    window = positive_int(window, 'window')
    array = np.abs(_block_array(blocks)[:, 1:])
    starts, ends = _window_bounds(array.shape[0], window)
    histogram = np.stack([(array == value).sum(axis=1) for value in range(1, JPEG_HISTOGRAM_MAX + 1)], axis=1)
    if starts.size:
        counts = np.add.reduceat(histogram, starts, axis=0)
    else:
        counts = np.zeros((0, JPEG_HISTOGRAM_MAX), np.int64)
    n1, n2, n3, n4 = (counts[:, i].astype(np.float64) for i in range(4))
    with np.errstate(divide='ignore', invalid='ignore'):
        two = np.where(n1 + n2 > 0, n2 / (n1 + n2), np.nan)
        four = np.where(n3 + n4 > 0, n4 / (n3 + n4), np.nan)
    return {
        'unit': 'block', 'window': window,
        'start': starts, 'end': ends,
        'ac_counts': counts,
        'ac_two_fraction': two,
        # Brak |AC|=3/4 jest typowy dla gładkich okien; wtedy udział 0.5 nie niesie informacji.
        'ac_four_fraction': np.where(np.isfinite(four), four, 0.5),
        'valid': ((ends - starts) >= MIN_WINDOW_FRACTION * window) & (n1 + n2 >= 10),
    }


def design_matrix(features: dict, names) -> np.ndarray:
    """Zbuduj macierz cech modelu okien (także cech pochodnych)."""
    columns = []
    for name in names:
        if name == 'abs_bitplane_difference':
            column = np.abs(features['lsb_compressibility'] - features['bit1_compressibility'])
        else:
            column = features[name]
        columns.append(np.asarray(column, dtype=np.float64))
    return np.column_stack(columns) if columns else np.zeros((0, 0))


def window_log_ratios(features: dict, model: dict) -> np.ndarray:
    """Skalibrowany log-iloraz stego/czysty dla okien (0 dla okien nieocenianych)."""
    x = design_matrix(features, model['feature_names'])
    standardized = (x - np.asarray(model['mean'])) / np.asarray(model['scale'])
    score = model['intercept'] + standardized @ np.asarray(model['coefficients'])
    log_ratio = model['calibration']['slope'] * score + model['calibration']['intercept']
    log_ratio = np.clip(log_ratio, -model['clip'], model['clip'])
    valid = np.asarray(features['valid'], dtype=bool) & np.all(np.isfinite(x), axis=1)
    return np.where(valid, log_ratio, 0.0)


def prefix_change_point(log_ratios: np.ndarray) -> tuple[int, float]:
    """Zwróć (liczba okien prefiksu, wynik) maksymalizujące sumę log-ilorazów.

    Dla wyniku 0 (żaden prefiks nie ma dodatniej sumy) prefiks jest pusty.
    """
    values = np.asarray(log_ratios, dtype=np.float64)
    if not values.size:
        return 0, 0.0
    cumulative = np.concatenate(([0.0], np.cumsum(values)))
    best = int(np.argmax(cumulative))
    return best, float(cumulative[best])


@lru_cache(maxsize=1)
def _model():
    path = Path(__file__).with_name('models') / 'windowed_v1.json'
    with path.open(encoding='utf-8') as stream:
        model = json.load(stream)
    if model.get('schema_version') != 1:
        raise RuntimeError('Nieobsługiwana wersja modelu okienkowego')
    return model


def _window_report(features, log_ratios, flagged, width):
    windows = []
    for index in range(features['start'].size):
        start, end = int(features['start'][index]), int(features['end'][index])
        entry = {'index': index, 'start': start, 'end': end,
                 'valid': bool(features['valid'][index]),
                 'log_ratio': float(log_ratios[index]),
                 'alarm': bool(flagged[index])}
        if features['unit'] == 'pixel':
            entry['rows'] = [start // width, (end - 1) // width]
            for name in ('mean_rgb_p', 'lsb_compressibility', 'bit1_compressibility'):
                value = float(features[name][index])
                entry[name] = value if math.isfinite(value) else None
        else:
            for name in ('ac_two_fraction', 'ac_four_fraction'):
                value = float(features[name][index])
                entry[name] = value if math.isfinite(value) else None
        windows.append(entry)
    return windows


def _jpeg_component_ranges(width, height):
    y = ((width + 7) // 8) * ((height + 7) // 8)
    chroma = ((width + 15) // 16) * ((height + 15) // 16)
    return {'Y': [0, y], 'Cb': [y, y + chroma], 'Cr': [y + chroma, y + 2 * chroma]}


def analyze_stego_windows(source, *, window=None) -> dict:
    """Przeanalizuj obraz oknami i oszacuj zasięg sekwencyjnego payloadu.

    ``source``: ścieżka lub bajty zakodowanego PNG/JPEG (jak w
    ``analyze_stego_probability``). ``window``: rozmiar okna w pikselach (PNG)
    albo blokach 8×8 (JPEG); musi być jednym z rozmiarów, dla których model
    ma kalibrację. Domyślnie używany jest rozmiar wskazany w modelu.

    Zwraca listę okien z log-ilorazem i alarmem, wynik obrazu, decyzję
    (wynik > próg skalibrowany na czystych obrazach) i szacowany koniec
    payloadu w jednostkach strumienia osadzania.
    """
    # Import lokalny: probability importuje ten moduł pośrednio przez pakiet.
    from .probability import _decode_image, _read_input
    family, decoded, metadata = _decode_image(_read_input(source))
    bundle = _model()
    family_models = bundle['models'][family]
    if window is None:
        window = bundle['default_window'][family]
    window = positive_int(window, 'window')
    key = str(window)
    if key not in family_models:
        raise ValueError(f'Brak kalibracji dla okna {window}; dostępne: '
                         + ', '.join(sorted(family_models, key=int)))
    model = family_models[key]
    if family == 'png':
        features = png_window_features(decoded, window)
        total = int(decoded.shape[0] * decoded.shape[1])
    else:
        features = jpeg_window_features(decoded, window)
        total = int(decoded.shape[0])
    log_ratios = window_log_ratios(features, model)
    prefix, score = prefix_change_point(log_ratios)
    detected = score > model['image_threshold']
    payload_end = int(features['end'][prefix - 1]) if detected and prefix else 0
    result = {
        'format': metadata['format'], 'image': metadata,
        'model_version': bundle['model_version'],
        'unit': features['unit'], 'window': window, 'total_units': total,
        'order': ('RGB samples, row-major' if family == 'png'
                  else 'blocks 8x8: Y, Cb, Cr, each raster-scan'),
        'score': score, 'image_threshold': model['image_threshold'],
        'detected': bool(detected),
        'estimated_payload_end': payload_end,
        'estimated_payload_windows': prefix if detected else 0,
        'estimated_stream_fraction': payload_end / total if total else 0.0,
        'window_count': int(features['start'].size),
        'windows': _window_report(features, log_ratios, log_ratios > 0, metadata['width']),
        'scope': deepcopy(bundle['scope']),
    }
    if family == 'jpeg':
        result['component_ranges'] = _jpeg_component_ranges(metadata['width'], metadata['height'])
    return result
