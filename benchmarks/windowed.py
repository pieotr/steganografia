"""Cechy okienkowe dla częściowego zapełnienia LSB/JSteg na zapisanych czystych obrazach.

Wejście: katalog wyników ``benchmarks/statistical.py`` (manifest.json oraz
images/NNNN/png_clean.png i jpeg_clean.jpg). Pliki wejściowe są tylko
odczytywane. Warianty stego powstają w pamięci: LSB na tablicy RGB, JSteg
na skwantyzowanych współczynnikach czystego JPEG (bez rekompresji RGB),
dokładnie tymi funkcjami, których używa aplikacja. Ramka jest weryfikowana
odczytem przed policzeniem cech.

Wyjście: ``features/NNNN.npz`` z cechami każdego okna, wariantu i rozmiaru
okna oraz rzeczywistym końcem payloadu w jednostkach strumienia.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import math
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from statistical import payload  # noqa: E402
from steganografia import lsb  # noqa: E402
from steganografia.frame import HEADER_SIZE, pack_bytes  # noqa: E402
from steganografia.images import load_cover  # noqa: E402
from steganografia.jpeg import read_jpeg  # noqa: E402
from steganografia.jsteg import _embed_coefficients, _extract_coefficients, _jpeg_positions, _position_range  # noqa: E402
from steganografia.steganalysis.windowed import jpeg_window_features, png_window_features  # noqa: E402

FILLS = (0.05, 0.1, 0.25, 0.5, 1.0)
KINDS = ('lorem', 'random')
PNG_WINDOWS = (4096, 16384, 65536)
JPEG_WINDOWS = (64, 256, 1024)
PNG_KEYS = ('mean_rgb_p', 'lsb_compressibility', 'bit1_compressibility')
JPEG_KEYS = ('ac_two_fraction', 'ac_four_fraction')


def variants():
    yield 'clean', 0.0
    for kind in KINDS:
        for fill in FILLS:
            yield kind, fill


def _frame(kind, fill, capacity, seed, image_id, family_index, fill_index):
    length = max(0, math.floor(fill * capacity) - HEADER_SIZE)
    data = payload(kind, length, [seed, int(image_id), family_index, fill_index])
    return pack_bytes(data, capacity_bytes=capacity)


def _store(arrays, prefix, features, keys):
    arrays[prefix + '/start'] = features['start']
    arrays[prefix + '/end'] = features['end']
    arrays[prefix + '/valid'] = features['valid']
    for key in keys:
        arrays[f'{prefix}/{key}'] = features[key]


def process(item, results, output, seed):
    target = output / 'features' / f'{item["id"]}.npz'
    if target.exists():
        return item['id'], 0.0
    start = time.perf_counter()
    directory = results / 'images' / item['id']
    arrays, truth = {}, {}
    rgb = load_cover(directory / 'png_clean.png')
    capacity = lsb.capacity_bytes(rgb)
    for fill_index, (kind, fill) in enumerate(variants()):
        name = f'png_{kind}_{fill:g}'
        if kind == 'clean':
            image, end = rgb, 0
        else:
            frame = _frame(kind, fill, capacity, seed, item['id'], 0, fill_index)
            image = lsb.embed_frame(rgb, frame)
            if lsb.extract_frame(image) != frame:
                raise ValueError(f'Niepoprawne odzyskanie {item["id"]}/{name}')
            end = math.ceil(len(frame) * 8 / 3)  # piksele zawierające bity ramki
        truth[name] = {'payload_end': end, 'total': int(rgb.shape[0] * rgb.shape[1])}
        for window in PNG_WINDOWS:
            _store(arrays, f'{name}/{window}', png_window_features(image, window), PNG_KEYS)
    del rgb, image
    coefficients = read_jpeg(directory / 'jpeg_clean.jpg')
    clean_blocks = np.asarray([*coefficients.y_blocks, *coefficients.cb_blocks, *coefficients.cr_blocks],
                              dtype=np.int64).reshape(-1, 64)
    del coefficients
    positions = _jpeg_positions(list(clean_blocks), **_position_range(False))
    capacity = len(positions) // 8
    for fill_index, (kind, fill) in enumerate(variants()):
        name = f'jpeg_{kind}_{fill:g}'
        if kind == 'clean':
            blocks, end = clean_blocks, 0
        else:
            frame = _frame(kind, fill, capacity, seed, item['id'], 1, fill_index)
            blocks = clean_blocks.copy()
            rows = list(blocks)  # widoki wierszy: osadzanie modyfikuje ``blocks``
            _embed_coefficients(rows, frame, **_position_range(False))
            if _extract_coefficients(rows, **_position_range(False)) != frame:
                raise ValueError(f'Niepoprawne odzyskanie {item["id"]}/{name}')
            end = positions[len(frame) * 8 - 1][0] + 1  # bloki zawierające bity ramki
        truth[name] = {'payload_end': end, 'total': int(clean_blocks.shape[0])}
        for window in JPEG_WINDOWS:
            _store(arrays, f'{name}/{window}', jpeg_window_features(blocks, window), JPEG_KEYS)
    arrays['truth'] = np.frombuffer(json.dumps(truth).encode(), dtype=np.uint8)
    temporary = target.with_suffix('.tmp.npz')
    np.savez_compressed(temporary, **arrays)
    temporary.replace(target)
    return item['id'], time.perf_counter() - start


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, default=Path('benchmarks/statistical-results-div2k-500'))
    parser.add_argument('--output', type=Path, default=Path('benchmarks/statistical-results-windowed-div2k-500'))
    parser.add_argument('--seed', type=int, default=20261210)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    results, output = args.results.resolve(strict=True), args.output.resolve()
    if results == output or results in output.parents or output in results.parents:
        raise SystemExit('Wejście i wyjście muszą być rozłącznymi katalogami')
    (output / 'features').mkdir(parents=True, exist_ok=True)
    manifest = json.loads((results / 'manifest.json').read_text())
    configuration = {'results': str(args.results), 'seed': args.seed, 'fills': FILLS, 'kinds': KINDS,
                     'png_windows': PNG_WINDOWS, 'jpeg_windows': JPEG_WINDOWS,
                     'splits': {item['id']: item['split'] for item in manifest['images']}}
    config_path = output / 'configuration.json'
    if config_path.exists() and json.loads(config_path.read_text()) != json.loads(json.dumps(configuration)):
        raise SystemExit('Inna konfiguracja w katalogu wyjściowym; użyj nowego katalogu')
    config_path.write_text(json.dumps(configuration, indent=2) + '\n')
    failures = 0
    with ProcessPoolExecutor(args.workers) as pool:
        futures = {pool.submit(process, item, results, output, args.seed): item['id'] for item in manifest['images']}
        for done, future in enumerate(as_completed(futures), 1):
            try:
                image_id, seconds = future.result()
                print(f'[{done}/{len(futures)}] {image_id} {seconds:.1f}s', flush=True)
            except Exception as exc:  # raportuj i kontynuuj; kod wyjścia != 0
                failures += 1
                print(f'BŁĄD {futures[future]}: {exc!r}', flush=True)
    if failures:
        raise SystemExit(f'{failures} obrazów z błędami')


if __name__ == '__main__':
    main()
