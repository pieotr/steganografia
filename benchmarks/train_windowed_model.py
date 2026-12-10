"""Uczenie, kalibracja i ocena okienkowego modelu sekwencyjnego LSB/JSteg.

Dane: wynik ``benchmarks/windowed.py``. Podział według zdjęć z manifestu:
- reference: dopasowanie regresji logistycznej okien,
- calibration: kalibracja Platta do log-ilorazu, wybór wariantu (zestaw
  cech, obcięcie log-ilorazu, domyślne okno) i próg obrazu (kwantyl wyników
  czystych zdjęć),
- test: wyłącznie ocena.

Etykiety okien: okno czyste z wariantu clean (0), okno w całości wewnątrz
ramki (1). Okna graniczne i okna za końcem ramki są pomijane w uczeniu
(są to duplikaty okien czystych z tego samego zdjęcia).
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from train_probability_model import fit_logistic  # noqa: E402
from steganografia.steganalysis.windowed import design_matrix, prefix_change_point, window_log_ratios  # noqa: E402

FEATURE_SETS = {
    'png': {
        'global_features': ['mean_rgb_p', 'lsb_compressibility'],
        'bitplanes': ['mean_rgb_p', 'lsb_compressibility', 'bit1_compressibility', 'abs_bitplane_difference'],
    },
    'jpeg': {
        'ac_two': ['ac_two_fraction'],
        'ac_two_four': ['ac_two_fraction', 'ac_four_fraction'],
    },
}
CLIPS = (2.0, 4.0, 8.0)
IMAGE_QUANTILE = 0.99
# Rozmiar okna trafia do modelu runtime tylko, gdy na części calibration
# średni TPR (po rodzajach payloadu i zapełnieniach) osiąga ten poziom.
MIN_CALIBRATION_TPR = 0.9


def load(directory):
    configuration = json.loads((directory / 'configuration.json').read_text())
    images = []
    for path in sorted((directory / 'features').glob('[0-9]*.npz')):
        if path.name.endswith('.tmp.npz'):
            continue
        with np.load(path) as archive:
            arrays = {key: archive[key] for key in archive.files}
        truth = json.loads(bytes(arrays.pop('truth')))
        image_id = path.stem
        images.append({'id': image_id, 'split': configuration['splits'][image_id], 'truth': truth, 'arrays': arrays})
    return configuration, images


def cases(images, family, window, split):
    """Warianty obrazów danej rodziny: cechy okien i prawda o payloadzie."""
    for image in images:
        if image['split'] not in split:
            continue
        for name, truth in image['truth'].items():
            if not name.startswith(family + '_'):
                continue
            _, kind, fill = name.split('_')
            prefix = f'{name}/{window}/'
            features = {key[len(prefix):]: value for key, value in image['arrays'].items() if key.startswith(prefix)}
            features['unit'] = 'pixel' if family == 'png' else 'block'
            yield {'id': image['id'], 'kind': kind, 'fill': float(fill), 'features': features, **truth}


def window_samples(rows, names):
    xs, ys, ws = [], [], []
    groups = defaultdict(list)
    for row in rows:
        f = row['features']
        x = design_matrix(f, names)
        keep = f['valid'] & np.all(np.isfinite(x), axis=1)
        if row['kind'] == 'clean':
            label = np.zeros(len(x))
        else:
            label = np.ones(len(x))
            keep &= f['end'] <= row['payload_end']
        if np.any(keep):
            groups['clean' if row['kind'] == 'clean' else row['kind']].append((x[keep], label[keep]))
    # Równe wagi: czyste 50%, każdy rodzaj payloadu po równo w pozostałych 50%.
    stego_kinds = [kind for kind in groups if kind != 'clean']
    for kind, parts in groups.items():
        total = sum(len(x) for x, _ in parts)
        share = .5 if kind == 'clean' else .5 / len(stego_kinds)
        for x, y in parts:
            xs.append(x); ys.append(y); ws.append(np.full(len(x), share / total))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(ws)


def fit(train_rows, calibration_rows, names, clip):
    x, y, w = window_samples(train_rows, names)
    mean = np.average(x, axis=0, weights=w)
    scale = np.maximum(np.sqrt(np.average((x - mean) ** 2, axis=0, weights=w)), 1e-8)
    beta = fit_logistic((x - mean) / scale, y, w, 1e-3)
    cx, cy, cw = window_samples(calibration_rows, names)
    logits = beta[0] + ((cx - mean) / scale) @ beta[1:]
    centre = float(np.average(logits, weights=cw))
    spread = max(1e-8, float(np.sqrt(np.average((logits - centre) ** 2, weights=cw))))
    calibration = fit_logistic(((logits - centre) / spread)[:, None], cy, cw, 1e-4)
    slope = float(calibration[1] / spread)
    if slope <= 0:
        raise RuntimeError('Nieprawidłowy kierunek kalibracji okien')
    return {'feature_names': list(names), 'mean': mean.tolist(), 'scale': scale.tolist(),
            'intercept': float(beta[0]), 'coefficients': beta[1:].tolist(),
            'calibration': {'slope': slope, 'intercept': float(calibration[0] - slope * centre)},
            'clip': clip}


def score_rows(rows, model):
    output = []
    for row in rows:
        ratios = window_log_ratios(row['features'], model)
        prefix, score = prefix_change_point(ratios)
        output.append({**{k: row[k] for k in ('id', 'kind', 'fill', 'payload_end', 'total')},
                       'score': score, 'prefix': prefix,
                       'estimated_end': int(row['features']['end'][prefix - 1]) if prefix else 0,
                       'window_alarm_rate': float(np.mean(ratios > 0)) if len(ratios) else 0.0})
    return output


def evaluate(scored, threshold):
    clean = [r for r in scored if r['kind'] == 'clean']
    report = {'images': len(clean), 'fpr': float(np.mean([r['score'] > threshold for r in clean])),
              'false_alarms': int(sum(r['score'] > threshold for r in clean)), 'by_payload': {}}
    for kind in sorted({r['kind'] for r in scored} - {'clean'}):
        for fill in sorted({r['fill'] for r in scored if r['kind'] == kind}):
            subset = [r for r in scored if r['kind'] == kind and r['fill'] == fill]
            detected = np.array([r['score'] > threshold for r in subset])
            # Błąd lokalizacji: |szacowany - rzeczywisty koniec| / długość strumienia;
            # niewykryty obraz ma szacowany koniec 0.
            errors = np.array([abs((r['estimated_end'] if d else 0) - r['payload_end']) / r['total']
                               for r, d in zip(subset, detected)])
            report['by_payload'][f'{kind}@{fill:g}'] = {
                'n': len(subset), 'tpr': float(detected.mean()),
                'localization_error_median': float(np.median(errors)),
                'localization_error_p90': float(np.quantile(errors, .9)),
            }
    tprs = [v['tpr'] for v in report['by_payload'].values()]
    report['mean_tpr'] = float(np.mean(tprs))
    report['mean_localization_error'] = float(np.mean([v['localization_error_median'] for v in report['by_payload'].values()]))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--features', type=Path, default=Path('benchmarks/statistical-results-windowed-div2k-500'))
    parser.add_argument('--validation', type=Path, default=None,
                        help='opcjonalny niezależny katalog cech (wszystkie zdjęcia jako test)')
    parser.add_argument('--output', type=Path, default=Path('src/steganografia/steganalysis/models/windowed_v1.json'))
    parser.add_argument('--report', type=Path, default=Path('benchmarks/results/windowed-model-v1'))
    args = parser.parse_args()
    configuration, images = load(args.features)
    validation = load(args.validation)[1] if args.validation else []
    for image in validation:
        image['split'] = 'test'
    splits = defaultdict(set)
    for image in images:
        splits[image['split']].add(image['id'])
    assert not (splits['reference'] & splits['calibration']) and not (splits['test'] & splits['calibration'])
    bundle = {'schema_version': 1, 'model_version': 'div2k-windowed-sequential-v1',
              'scope': {'dataset': 'DIV2K RGB 8-bit', 'methods': ['LSB (sequential)', 'JSteg (sequential)'],
                        'payloads': ['repeated Lorem ipsum', 'uniform random bytes'],
                        'capacity_fractions': configuration['fills'],
                        'embedding_order': 'payload is a prefix of the embedding stream',
                        'interpretation': 'window log-ratio and image score are calibrated on this study only; '
                                          'scattered methods (F5, nsF5, OutGuess) are out of scope'},
              'fitting': {'train_split': 'reference', 'calibration_split': 'calibration', 'test_split': 'test',
                          'images': {k: len(v) for k, v in splits.items()},
                          'image_threshold_quantile': IMAGE_QUANTILE,
                          'selection': 'feature set, clip and default window chosen on calibration split: '
                                       'max mean TPR, then min mean localization error',
                          'min_calibration_mean_tpr': MIN_CALIBRATION_TPR},
              'default_window': {}, 'models': {}}
    report = {}
    for family, windows in (('png', configuration['png_windows']), ('jpeg', configuration['jpeg_windows'])):
        bundle['models'][family] = {}
        report[family] = {}
        best = None
        for window in windows:
            train = list(cases(images, family, window, {'reference'}))
            calibration = list(cases(images, family, window, {'calibration'}))
            test = list(cases(images, family, window, {'test'}))
            candidates = []
            for set_name, names in FEATURE_SETS[family].items():
                for clip in CLIPS:
                    model = fit(train, calibration, names, clip)
                    scored = score_rows(calibration, model)
                    clean_scores = [r['score'] for r in scored if r['kind'] == 'clean']
                    model['image_threshold'] = float(np.quantile(clean_scores, IMAGE_QUANTILE, method='higher'))
                    metrics = evaluate(scored, model['image_threshold'])
                    candidates.append(((metrics['mean_tpr'], -metrics['mean_localization_error']), set_name, model, metrics))
            key, set_name, model, calibration_metrics = max(candidates, key=lambda c: c[0])
            model['feature_set'] = set_name
            test_metrics = evaluate(score_rows(test, model), model['image_threshold'])
            entry = {'feature_set': set_name, 'clip': model['clip'], 'calibration': calibration_metrics,
                     'test': test_metrics,
                     'candidates_on_calibration': [{'feature_set': s, 'clip': m['clip'], 'mean_tpr': k[0],
                                                    'mean_localization_error': -k[1]} for k, s, m, _ in candidates]}
            if validation:
                entry['independent'] = evaluate(score_rows(list(cases(validation, family, window, {'test'})), model),
                                                model['image_threshold'])
            entry['published'] = calibration_metrics['mean_tpr'] >= MIN_CALIBRATION_TPR
            report[family][str(window)] = entry
            if entry['published']:
                bundle['models'][family][str(window)] = model
            if best is None or key > best[0]:
                best = (key, window)
        bundle['default_window'][family] = int(best[1])
    bundle['source_sha256'] = hashlib.sha256(
        (args.features / 'configuration.json').read_bytes()).hexdigest()
    args.output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    args.report.mkdir(parents=True, exist_ok=True)
    (args.report / 'evaluation.json').write_text(json.dumps(report, indent=2) + '\n')
    lines = ['# Okienkowy model sekwencyjnego LSB/JSteg — ocena', '',
             f'Domyślne okna: PNG {bundle["default_window"]["png"]} px, JPEG {bundle["default_window"]["jpeg"]} bloków.', '']
    for family, windows in report.items():
        for window, entry in windows.items():
            for part in ('test', 'independent'):
                if part not in entry:
                    continue
                m = entry[part]
                status = 'w modelu' if entry['published'] else 'POMINIĘTE w modelu (za niski TPR na calibration)'
                lines += [f'## {family.upper()} okno {window} — {part} ({entry["feature_set"]}, clip {entry["clip"]:g}; {status})', '',
                          f'FPR obrazów: {m["fpr"]:.3f} ({m["false_alarms"]}/{m["images"]})', '',
                          '| payload | n | TPR | błąd lokalizacji mediana | p90 |', '|---|---:|---:|---:|---:|']
                lines += [f'| {k} | {v["n"]} | {v["tpr"]:.3f} | {v["localization_error_median"]:.4f} | {v["localization_error_p90"]:.4f} |'
                          for k, v in m['by_payload'].items()]
                lines.append('')
    (args.report / 'summary.md').write_text('\n'.join(lines))
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
