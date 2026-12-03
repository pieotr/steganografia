"""Read-only sampling of photos and paired, full-capacity steganalysis pilot."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
import csv
import hashlib
import gzip
import shutil
from datetime import datetime, timezone
import io
import json
import math
import os
from pathlib import Path
import platform
import sys
import time

import numpy as np
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from steganografia import lsb
from steganografia.frame import HEADER_SIZE, pack_bytes
from steganografia.images import MAX_PIXELS, MAX_DIMENSION, MAX_FILE_BYTES, load_cover, save_png
from steganografia.jpeg import png_to_jpeg, read_jpeg, write_jpeg
from steganografia.jsteg import _all_blocks, _embed_coefficients, _extract_coefficients, _position_range, _jpeg_positions
from steganografia.steganalysis import chi_square_analysis, hellinger_distance, calibrate_histogram_detector, histogram_detection

LOREM = (b'Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor '
         b'incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, quis nostrud '
         b'exercitation ullamco laboris nisi ut aliquip ex ea commodo consequat. ')
VARIANTS = ('png_clean', 'png_lorem', 'png_random', 'jpeg_clean', 'jpeg_lorem', 'jpeg_random')
EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp'}


def dump(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    temporary.replace(path)


def guard_paths(source, output):
    source, output = source.resolve(strict=True), output.resolve()
    if source == output or source in output.parents or output in source.parents:
        raise ValueError('Źródło i wyniki muszą być rozłącznymi drzewami katalogów')
    return source, output


def payload(kind, length, seed):
    if kind == 'lorem':
        return (LOREM * (length // len(LOREM) + 1))[:length]
    return np.random.default_rng(seed).bytes(length)


def inventory(source, seed):
    paths, counts = [], Counter()
    folders = [source]
    while folders:
        folder = folders.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    folders.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    extension = Path(entry.name).suffix.lower()
                    counts[extension] += 1
                    if extension in EXTENSIONS:
                        relative = str(Path(entry.path).relative_to(source))
                        priority = hashlib.sha256(f'{seed}:{relative}'.encode()).hexdigest()
                        paths.append((priority, relative))
    return [relative for _, relative in sorted(paths)], dict(counts)


def prepare(source, output, count, seed):
    start = time.perf_counter()
    paths, counts = inventory(source, seed)
    dump(output / 'inventory.json', {'extensions': counts, 'candidates': len(paths), 'seconds': time.perf_counter() - start})
    selected, skipped, seen = [], [], set()
    for relative in paths:
        if len(selected) == count:
            break
        path = source / relative
        try:
            before = path.stat()
            if before.st_size > MAX_FILE_BYTES:
                raise ValueError('source_file_size_limit')
            with path.open('rb') as stream:
                data = stream.read()
            with Image.open(io.BytesIO(data)) as image:
                if getattr(image, 'is_animated', False):
                    raise ValueError('animated_image')
                if image.width * image.height > MAX_PIXELS or max(image.size) > MAX_DIMENSION:
                    raise ValueError('pixel_limit_no_resize')
                if image.mode not in {'1', 'L', 'LA', 'P', 'RGB', 'RGBA', 'CMYK'}:
                    raise ValueError('unsupported_mode_no_depth_reduction')
                if image.format == 'PNG' and len(data) > 24 and data[24] > 8:
                    raise ValueError('unsupported_png_depth')
                rgb = np.asarray(ImageOps.exif_transpose(image).convert('RGB')).copy()
            pixel_hash = hashlib.sha256(rgb.tobytes()).hexdigest()
            if pixel_hash in seen:
                raise ValueError('duplicate_rgb')
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('source_changed_during_read')
            image_id = f'{len(selected):04d}'
            directory = output / 'images' / image_id
            directory.mkdir(parents=True)
            save_png(rgb, directory / 'png_clean.png')
            seen.add(pixel_hash)
            selected.append({'id': image_id, 'source': relative, 'source_sha256': hashlib.sha256(data).hexdigest(),
                             'source_size': before.st_size, 'source_mtime_ns': before.st_mtime_ns,
                             'rgb_sha256': pixel_hash, 'width': rgb.shape[1], 'height': rgb.shape[0]})
            if len(selected) % 25 == 0:
                print(f'Przygotowano {len(selected)}/{count} PNG', flush=True)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            skipped.append({'source': relative, 'reason': str(exc)})
    if len(selected) != count:
        raise ValueError(f'Tylko {len(selected)} poprawnych obrazów z wymaganych {count}')
    # Split by photo, after deterministic random ordering; all variants share a split.
    for index, item in enumerate(selected):
        item['split'] = 'reference' if index < int(count * .4) else 'calibration' if index < int(count * .6) else 'test'
    manifest = {'source': str(source), 'count': count, 'seed': seed, 'images': selected,
                'skipped': skipped, 'preparation_seconds': time.perf_counter() - start,
                'python': platform.python_version(), 'numpy': np.__version__, 'pillow': Image.__version__}
    dump(output / 'manifest.json', manifest)
    return manifest


def histogram(values):
    bins, counts = np.unique(values, return_counts=True)
    return {'values': bins.tolist(), 'counts': counts.tolist()}


def dct_features(coefficients):
    components = {}
    for name, blocks in zip(('Y', 'Cb', 'Cr'), (coefficients.y_blocks, coefficients.cb_blocks, coefficients.cr_blocks)):
        array = np.asarray(blocks)
        ac = array[:, 1:].reshape(-1)
        components[name] = {'ac': histogram(ac), 'dc': histogram(array[:, 0]),
                            'zero_fraction': float(np.mean(ac == 0)),
                            'unit_fraction': float(np.mean(np.abs(ac) == 1)),
                            'positions': [histogram(array[:, p]) for p in range(1, 64)]}
    counts = Counter()
    for component in components.values():
        counts.update(dict(zip(component['ac']['values'], component['ac']['counts'])))
    values = sorted(counts)
    return {'all_ac': {'values': values, 'counts': [counts[v] for v in values]}, 'components': components}


def quality(reference, actual):
    # Row chunks avoid several full-resolution float64 intermediates.
    squared, changed = 0., 0
    for start in range(0, reference.shape[0], 128):
        a, b = reference[start:start+128], actual[start:start+128]
        diff = a.astype(np.float64) - b
        squared += float(np.sum(diff * diff))
        changed += int(np.count_nonzero(a != b))
    mse = squared / reference.size
    return {'mse': mse, 'psnr_db': 10 * math.log10(255 ** 2 / mse) if mse else None,
            'changed_sample_fraction': changed / reference.size}


def process_image(item, output_string, seed, window_size):
    output = Path(output_string)
    directory = output / 'images' / item['id']
    report_path = directory / 'report.json'
    if report_path.exists():
        return json.loads(report_path.read_text())
    start = time.perf_counter()
    rgb = load_cover(directory / 'png_clean.png')
    rows = []
    for variant in VARIANTS:
        stage_start = time.perf_counter()
        is_png = variant.startswith('png')
        kind = variant.split('_')[1]
        target = directory / (variant + ('.png' if is_png else '.jpg'))
        cap, used, verified = 0, 0, None
        frame = None
        data = None
        if is_png:
            if kind == 'clean':
                actual = rgb
            else:
                cap = lsb.capacity_bytes(rgb)
                data = payload(kind, cap - HEADER_SIZE, [seed, int(item['id']), 0])
                frame = pack_bytes(data, capacity_bytes=cap)
                actual = lsb.embed_frame(rgb, frame)
                save_png(actual, target, overwrite=True)
                actual = load_cover(target)
                verified = lsb.extract_frame(actual) == frame
                used = len(data)
        else:
            if kind == 'clean':
                png_to_jpeg(directory / 'png_clean.png', target, overwrite=True)
            else:
                # Modify the ACTUAL clean JPEG coefficients, without a second RGB recompression.
                coefficients = read_jpeg(directory / 'jpeg_clean.jpg')
                blocks = _all_blocks(coefficients.y_blocks, coefficients.cb_blocks, coefficients.cr_blocks)
                cap = len(_jpeg_positions(blocks, **_position_range(False))) // 8
                data = payload(kind, cap - HEADER_SIZE, [seed, int(item['id']), 1])
                frame = pack_bytes(data, capacity_bytes=cap)
                _embed_coefficients(blocks, frame, **_position_range(False))
                write_jpeg(target, width=coefficients.width, height=coefficients.height,
                           y_blocks=coefficients.y_blocks, cb_blocks=coefficients.cb_blocks, cr_blocks=coefficients.cr_blocks)
                del blocks, coefficients
                used = len(data)
            coefficients = read_jpeg(target)
            if frame is not None:
                verified = _extract_coefficients(_all_blocks(coefficients.y_blocks, coefficients.cb_blocks, coefficients.cr_blocks), **_position_range(False)) == frame
            with Image.open(target) as image:
                actual = np.asarray(image.convert('RGB')).copy()
        if verified is False:
            raise ValueError(f'Niepoprawne odzyskanie {item["id"]}/{variant}')
        reference = rgb
        if not is_png and kind != 'clean':
            with Image.open(directory / 'jpeg_clean.jpg') as image:
                reference = np.asarray(image.convert('RGB')).copy()
        row = {'id': item['id'], 'split': item['split'], 'variant': variant, 'width': item['width'], 'height': item['height'],
               'frame_capacity_bytes': cap, 'payload_bytes': used, 'embedded_bits': len(frame)*8 if frame else 0,
               'unused_capacity_bits': ((rgb.size if is_png else len(_jpeg_positions(_all_blocks(coefficients.y_blocks, coefficients.cb_blocks, coefficients.cr_blocks), **_position_range(False)))) - len(frame)*8) if frame else None,
               'verified': verified, 'file_bytes': target.stat().st_size, 'quality_reference': 'png_clean' if is_png or kind == 'clean' else 'jpeg_clean',
               **quality(reference, actual)}
        row['artifact'] = str(target.relative_to(output))
        row['artifact_sha256'] = hashlib.sha256(target.read_bytes()).hexdigest()
        row['payload_sha256'] = hashlib.sha256(data).hexdigest() if data is not None else None
        row['frame_sha256'] = hashlib.sha256(frame).hexdigest() if frame is not None else None
        row['chi_square'] = chi_square_analysis(actual, window_size=window_size)
        if not is_png:
            row['dct'] = dct_features(coefficients)
            del coefficients
        row['seconds'] = time.perf_counter() - stage_start
        rows.append(row)
    report = {'id': item['id'], 'seconds': time.perf_counter() - start, 'rows': rows}
    dump(report_path, report)
    return report


def wilson(successes, total):
    if not total:
        return None
    z = 1.959963984540054
    p = successes / total
    center = (p + z*z/(2*total)) / (1 + z*z/total)
    half = z * math.sqrt(p*(1-p)/total + z*z/(4*total*total)) / (1 + z*z/total)
    return [max(0., center-half), min(1., center+half)]


def confusion_metrics(evaluations):
    """Positive = hidden payload present; reuse each clean case once per comparison."""
    lookup = {entry['variant']: entry for entry in evaluations}
    result = []
    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None
    for family in ('png', 'jpeg'):
        clean = lookup[family + '_clean']
        for kind in ('lorem', 'random', 'all'):
            positives = [lookup[family + '_' + k] for k in (('lorem','random') if kind == 'all' else (kind,))]
            tp = sum(entry['alarms'] for entry in positives)
            fn = sum(entry['n'] - entry['alarms'] for entry in positives)
            fp, tn = clean['alarms'], clean['n'] - clean['alarms']
            recall, specificity = ratio(tp,tp+fn), ratio(tn,tn+fp)
            result.append({'family':family, 'payload':kind, 'positive_class':'hidden_payload',
                           'tn':tn, 'fp':fp, 'fn':fn, 'tp':tp, 'n':tn+fp+fn+tp,
                           'matrix_actual_rows_predicted_columns':[[tn,fp],[fn,tp]],
                           'precision':ratio(tp,tp+fp), 'recall':recall, 'specificity':specificity,
                           'fpr':ratio(fp,fp+tn), 'fnr':ratio(fn,fn+tp),
                           'f1':ratio(2*tp,2*tp+fp+fn), 'accuracy':ratio(tp+tn,tp+tn+fp+fn),
                           'balanced_accuracy':(recall+specificity)/2 if recall is not None and specificity is not None else None})
    return result


def write_confusion(output, evaluations):
    entries = confusion_metrics(evaluations)
    dump(output / 'confusion_matrices.json', entries)
    fields = ['family','payload','n','tn','fp','fn','tp','precision','recall','specificity','fpr','fnr','f1','accuracy','balanced_accuracy']
    with (output / 'confusion_metrics.csv').open('w',newline='',encoding='utf-8') as stream:
        writer = csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        writer.writerows({key:entry[key] for key in fields} for entry in entries)
    lines = ['## Macierze pomyłek detektorów', '',
             'Klasa dodatnia: obraz zawiera ukryte dane. TP = poprawne wykrycie, TN = poprawne rozpoznanie czystego obrazu, FP = fałszywy alarm, FN = niewykryte stego.',
             'Wiersze macierzy: rzeczywisty stan (czysty, stego); kolumny: decyzja detektora (czysty, stego). Układ: [[TN, FP], [FN, TP]].', '',
             '| Format / payload | TN | FP | FN | TP | Precision | Recall (TPR) | FPR | FNR | F1 | Accuracy |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for entry in entries:
        label = {'lorem':'Lorem ipsum','random':'losowe bajty','all':'oba payloady łącznie'}[entry['payload']]
        metrics = ['—' if entry[key] is None else f"{entry[key]:.1%}" for key in ('precision','recall','fpr','fnr','f1','accuracy')]
        lines.append(f"| {entry['family'].upper()} / {label} | {entry['tn']} | {entry['fp']} | {entry['fn']} | {entry['tp']} | " + ' | '.join(metrics) + ' |')
    lines += ['', 'Precision = TP/(TP+FP); recall = TP/(TP+FN); FPR = FP/(FP+TN); FNR = FN/(FN+TP); F1 = 2TP/(2TP+FP+FN). Brak mianownika oznacza wynik niezdefiniowany (— / null).',
              'Każde porównanie jednego payloadu zestawia czyste obrazy z ich wersjami stego. Porównanie łączne obejmuje obydwa payloady; czyste obrazy są liczone tylko raz, a nie podwajane. Warianty tych samych zdjęć testowych nie są niezależnymi zdjęciami. Wiersze tabeli są osobnymi porównaniami i nie należy ich sumować.',
              'Poprawne odzyskanie ramek mierzy integralność zapisu/odczytu. Nie mierzy skuteczności detektorów. Powyższe macierze dotyczą tylko odrębnego zbioru testowego; progi i przewidywania pozostają bez zmian.']
    text = '\n'.join(lines)+'\n'
    (output / 'confusion_matrices.md').write_text(text,encoding='utf-8')
    return text


def summarize(output, manifest, reports, elapsed):
    rows = [r for report in sorted(reports, key=lambda x:x['id']) for r in report['rows']]
    for row in rows:
        for channel in ('R', 'G', 'B'):
            for key in ('statistic', 'p_value', 'degrees_of_freedom'):
                row[f'chi_{channel}_{key}'] = row['chi_square']['channels'][channel]['global'][key]
    fields = ['id','split','variant','width','height','frame_capacity_bytes','payload_bytes','embedded_bits','unused_capacity_bits','verified','file_bytes','quality_reference','mse','psnr_db','changed_sample_fraction','seconds']
    fields += ['artifact','artifact_sha256','payload_sha256','frame_sha256']
    fields += [f'chi_{channel}_{key}' for channel in ('R','G','B') for key in ('statistic','p_value','degrees_of_freedom')]
    with (output / 'measurements.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k:r.get(k) for k in fields} for r in rows)
    # Equal weight per photo. Calibration and evaluation never use a photo from reference.
    models, evaluations, predictions = {}, [], []
    for family in ('png', 'jpeg'):
        clean = [r for r in rows if r['variant'] == family + '_clean']
        def feature(row):
            if family == 'jpeg':
                return row['dct']['all_ac']
            # Empirical distribution of the three global p-values, retaining raw data in reports.
            return np.mean([c['global']['p_value'] for c in row['chi_square']['channels'].values() if c['global']['p_value'] is not None])
        if family == 'jpeg':
            model = calibrate_histogram_detector([feature(r) for r in clean if r['split']=='reference'], [feature(r) for r in clean if r['split']=='calibration'])
            def score(row):
                return histogram_detection(feature(row), model)['distance']
        else:
            scores = [float(feature(r)) for r in clean if r['split']=='calibration']
            model = {'method':'mean_rgb_chi_square_p', 'threshold':float(np.quantile(scores,.95,method='higher')), 'quantile':.95}
            def score(row):
                return float(feature(row))
        models[family] = model
        family_predictions = []
        for row in (r for r in rows if r['variant'].startswith(family)):
            value = score(row)
            truth = int(not row['variant'].endswith('clean'))
            predicted = int(value > model['threshold'])
            entry = {'id':row['id'], 'split':row['split'], 'variant':row['variant'],
                     'actual_stego':truth, 'predicted_stego':predicted, 'score':value,
                     'threshold':model['threshold'], 'outcome':(('TP' if predicted else 'FN') if truth else ('FP' if predicted else 'TN'))}
            family_predictions.append(entry)
        predictions.extend(family_predictions)
        for variant in [v for v in VARIANTS if v.startswith(family)]:
            test = [r for r in family_predictions if r['variant']==variant and r['split']=='test']
            alarms = sum(r['predicted_stego'] for r in test)
            evaluations.append({'variant':variant, 'n':len(test), 'alarms':alarms,'rate':alarms/len(test), 'wilson95':wilson(alarms,len(test))})
    with (output / 'predictions.csv').open('w',newline='',encoding='utf-8') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(predictions[0]))
        writer.writeheader()
        writer.writerows(predictions)
    with gzip.open(output / 'raw_measurements.jsonl.gz.tmp','wt',encoding='utf-8') as stream:
        for row in rows:
            stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')
    (output / 'raw_measurements.jsonl.gz.tmp').replace(output / 'raw_measurements.jsonl.gz')
    paired = []
    by_id = {(r['id'], r['variant']): r for r in rows}
    rng = np.random.default_rng(manifest['seed'])
    for variant in ('png_lorem', 'png_random', 'jpeg_lorem', 'jpeg_random'):
        changes = []
        for row in (r for r in rows if r['variant'] == variant):
            clean = by_id[(row['id'], variant.split('_')[0] + '_clean')]
            delta = np.mean([row['chi_square']['channels'][c]['global']['p_value'] - clean['chi_square']['channels'][c]['global']['p_value'] for c in ('R','G','B')])
            entry = {'id':row['id'], 'variant':variant, 'delta_mean_rgb_p':float(delta)}
            if variant.startswith('jpeg'):
                entry['paired_ac_hellinger'] = hellinger_distance(clean['dct']['all_ac'], row['dct']['all_ac'])
            paired.append(entry)
            changes.append(delta)
        samples = rng.choice(changes, size=(2000, len(changes)), replace=True)
        medians = np.median(samples, axis=1)
        models[variant + '_paired_description'] = {'median_delta_mean_rgb_p':float(np.median(changes)), 'bootstrap95':np.quantile(medians,[.025,.975]).tolist(), 'resamples':2000}
        if variant.startswith('jpeg'):
            distances = [entry['paired_ac_hellinger'] for entry in paired if entry['variant'] == variant]
            distance_medians = np.median(rng.choice(distances, size=(2000, len(distances)), replace=True), axis=1)
            models[variant + '_paired_description'].update({'median_ac_hellinger':float(np.median(distances)), 'ac_hellinger_bootstrap95':np.quantile(distance_medians,[.025,.975]).tolist()})
    dump(output / 'paired_analysis.json', paired)
    dump(output / 'models.json', models)
    dump(output / 'evaluation.json', evaluations)
    confusion_text = write_confusion(output, evaluations)
    lines = ['# Pilotaż analizy statystycznej', '', f"Zdjęcia: {manifest['count']}; seed: {manifest['seed']}. Sześć wariantów na zdjęcie.",
             f"Przygotowanie: {manifest['preparation_seconds']:.1f} s; bieżące przetwarzanie: {elapsed:.1f} s.",
             'Podział zdjęć: 40% wzorzec, 20% kalibracja, 40% test. Dokładne duplikaty RGB odrzucono.', '',
             '| Wariant | N | Mediana czasu [s] | p95 czasu [s] | Mediana MSE | Mediana rozmiaru [MiB] | Odczyt poprawny |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for variant in VARIANTS:
        subset = [r for r in rows if r['variant']==variant]
        lines.append(f"| {variant} | {len(subset)} | {np.median([r['seconds'] for r in subset]):.3f} | {np.quantile([r['seconds'] for r in subset],.95):.3f} | {np.median([r['mse'] for r in subset]):.6f} | {np.median([r['file_bytes'] for r in subset])/1024**2:.2f} | {sum(r['verified'] is True for r in subset) if not variant.endswith('clean') else '—'} |")
    descriptive = []
    lines += ['', '| Wariant | Mediana średniego p RGB | Q1–Q3 | Mediana udziału zer AC Y (JPEG) |', '|---|---:|---:|---:|']
    for variant in VARIANTS:
        subset = [r for r in rows if r['variant'] == variant]
        scores = [np.mean([r['chi_square']['channels'][c]['global']['p_value'] for c in ('R','G','B')]) for r in subset]
        q1, median, q3 = [float(v) for v in np.quantile(scores,[.25,.5,.75])]
        zeros = float(np.median([r['dct']['components']['Y']['zero_fraction'] for r in subset])) if variant.startswith('jpeg') else None
        descriptive.append({'variant':variant, 'n':len(subset), 'mean_rgb_p_q1':q1, 'mean_rgb_p_median':median, 'mean_rgb_p_q3':q3, 'median_y_ac_zero_fraction':zeros})
        zero_text = f'{zeros:.4f}' if zeros is not None else '—'
        lines.append(f'| {variant} | {median:.6g} | {q1:.6g}–{q3:.6g} | {zero_text} |')
    dump(output / 'descriptive.json', descriptive)
    lines += ['', '| Wariant testowy | Alarmy / N | Udział | 95% CI Wilsona |', '|---|---:|---:|---:|']
    for e in evaluations:
        lo, hi = e['wilson95']
        lines.append(f"| {e['variant']} | {e['alarms']}/{e['n']} | {e['rate']:.1%} | {lo:.1%}–{hi:.1%} |")
    lines += ['', 'PNG: alarm, gdy średnia globalnych p RGB przekracza 95. percentyl czystej kalibracji. JPEG: odległość Hellingera histogramu wszystkich AC od wzorca; próg z czystej kalibracji.',
              'Dla czystych obrazów udział alarmów to FPR, dla stego to TPR. Wartość p nie jest prawdopodobieństwem steganografii; zero może wynikać z niedomiaru arytmetyki zmiennoprzecinkowej. Okna χ² i histogramy AC/DC oraz 63 pozycji są w raportach zdjęć.',
              'Pojemność pełna oznacza wszystkie kompletne bajty ramki; nagłówek STEG zajmuje 13 B, pozostaje 0–7 nieużytych bitów. JSteg: AC 1–63, pomijane zera, wszystkie komponenty.',
              'MSE stego JPEG odnosi się do czystego JPEG; MSE czystego JPEG do PNG. PSNR=null oznacza brak zmian (∞). Czasy obejmują zapis, ponowny odczyt, kontrolę danych i analizę; pojedynczy pomiar, bez tracemalloc.',
              'Baza źródłowa była otwierana tylko do odczytu. Nazwy źródeł i zdjęcia pozostają lokalnie w katalogu wyników. Źródła JPEG zachowują ślady wcześniejszej kompresji po konwersji do PNG.',
              'Pilotaż dotyczy pełnego zapełnienia i obsługiwanych obrazów do 16 Mpx / 64 MiB. Losowanie plików nie gwarantuje reprezentatywności scen; podobne ujęcia mogą pozostać między częściami zbioru. Przedziały Wilsona zakładają niezależność zdjęć.']
    lines += ['', confusion_text, '', 'Surowe dane: measurements.csv (pomiary), predictions.csv (wyniki i decyzje z podziałem), raw_measurements.jsonl.gz (pełne χ², okna i histogramy DCT), manifest.json (dobór źródeł), models.json (progi).']
    (output / 'summary.md').write_text('\n'.join(lines)+'\n')


def export_results(output, destination):
    if destination.resolve() == output.resolve():
        return
    destination.mkdir(parents=True,exist_ok=True)
    names = ('summary.md','measurements.csv','predictions.csv','raw_measurements.jsonl.gz',
             'evaluation.json','descriptive.json','paired_analysis.json','models.json',
             'confusion_matrices.md','confusion_matrices.json','confusion_metrics.csv',
             'manifest.json','configuration.json','source_audit.json','run.json','inventory.json')
    for name in names:
        if (output/name).exists():
            shutil.copyfile(output/name,destination/name)
    if (output/'provenance').exists():
        shutil.copytree(output/'provenance',destination/'provenance',dirs_exist_ok=True)
    checksums = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(destination)}" for path in sorted(destination.rglob('*')) if path.is_file() and path.name!='SHA256SUMS']
    (destination/'SHA256SUMS').write_text('\n'.join(checksums)+'\n',encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('benchmarks/statistical-results-50'))
    parser.add_argument('--count', type=int, default=50)
    parser.add_argument('--seed', type=int, default=20261203)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--window-size', type=int, default=65536)
    parser.add_argument('--plots',action='store_true',help='Wygeneruj PNG/SVG z zapisanych danych')
    parser.add_argument('--export-results',type=Path,help='Skopiuj wyniki i surowe dane, bez obrazów')
    args = parser.parse_args()
    if args.count < 5 or args.workers < 1 or args.window_size < 1:
        parser.error('count >= 5, workers >= 1, window-size >= 1')
    source, output = guard_paths(args.source, args.output)
    if args.export_results is not None:
        guard_paths(source,args.export_results)
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / 'manifest.json'
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if (manifest['source'], manifest['count'], manifest['seed']) != (str(source), args.count, args.seed):
            raise ValueError('Niezgodne parametry wznowienia; użyj nowego katalogu')
    else:
        if (output / 'images').exists():
            raise ValueError('Nieukończone przygotowanie; użyj nowego katalogu wyników')
        print('Inwentaryzacja źródeł (tylko odczyt)…', flush=True)
        manifest = prepare(source, output, args.count, args.seed)
    configuration = {'window_size':args.window_size, 'workers':args.workers, 'variants':list(VARIANTS), 'seed':args.seed, 'numpy':np.__version__, 'pillow':Image.__version__, 'python':platform.python_version(), 'platform':platform.platform(), 'cpu_count':os.cpu_count(), 'payload_rng':'numpy.default_rng(PCG64)', 'payload_seed':'[seed, int(image_id), 0 for PNG / 1 for JPEG]', 'lorem_ascii':LOREM.decode('ascii'), 'frame_header_bytes':HEADER_SIZE}
    configuration_path = output / 'configuration.json'
    if configuration_path.exists():
        previous = json.loads(configuration_path.read_text())
        if previous['window_size'] != args.window_size:
            raise ValueError('Niezgodny rozmiar okna przy wznowieniu')
    dump(configuration_path, configuration)
    provenance = output/'provenance'
    provenance.mkdir(exist_ok=True)
    for name in ('statistical.py','plot_statistical.py'):
        shutil.copyfile(Path(__file__).with_name(name),provenance/name)
    if (source.parent/'provenance-train.json').exists():
        shutil.copyfile(source.parent/'provenance-train.json',provenance/'dataset.json')
    package_source = Path(__file__).resolve().parents[1]/'src'/'steganografia'
    implementation_hashes = {}
    for path in package_source.rglob('*.py'):
        relative = path.relative_to(package_source)
        target = provenance/'steganografia'/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,target)
        implementation_hashes[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    dump(provenance/'implementation_sha256.json',implementation_hashes)
    run_started = datetime.now(timezone.utc).isoformat()
    start = time.perf_counter()
    reports, errors = [], []
    executor = ThreadPoolExecutor if args.workers == 1 else ProcessPoolExecutor
    with executor(max_workers=args.workers) as pool:
        futures = {pool.submit(process_image, item, str(output), args.seed, args.window_size):item['id'] for item in manifest['images']}
        for future in as_completed(futures):
            try:
                report = future.result()
                reports.append(report)
                done = len(reports)
                elapsed = time.perf_counter()-start
                print(f'{done}/{args.count} id={report["id"]} czas={report["seconds"]:.1f}s upłynęło={elapsed:.1f}s ETA={(args.count-done)*elapsed/done:.1f}s', flush=True)
            except Exception as exc:
                errors.append({'id':futures[future], 'error':repr(exc)})
                print(f'ERROR {futures[future]}: {exc}', flush=True)
            elapsed = time.perf_counter() - start
            dump(output / 'progress.json', {'completed':len(reports), 'requested':args.count, 'elapsed_seconds':elapsed,
                 'estimated_remaining_seconds':(args.count-len(reports))*elapsed/len(reports) if reports else None, 'errors':errors})
    if errors:
        raise RuntimeError(f'{len(errors)} błędów; raporty ukończonych zdjęć zachowane, można wznowić')
    changed = [item['id'] for item in manifest['images'] if ((source/item['source']).stat().st_size, (source/item['source']).stat().st_mtime_ns) != (item['source_size'],item['source_mtime_ns'])]
    hash_matches = sum(hashlib.sha256((source/item['source']).read_bytes()).hexdigest()==item['source_sha256'] for item in manifest['images'])
    dump(output / 'source_audit.json', {'checked':len(manifest['images']), 'changed_size_or_mtime':changed,'sha256_match_count':hash_matches})
    if changed or hash_matches != len(manifest['images']):
        raise RuntimeError('Źródła zmieniły się podczas przetwarzania')
    elapsed = time.perf_counter()-start
    summarize(output, manifest, reports, elapsed)
    dump(output/'run.json', {'started_utc':run_started,'finished_utc':datetime.now(timezone.utc).isoformat(), 'preparation_seconds':manifest['preparation_seconds'], 'processing_seconds':elapsed, 'workers':args.workers, 'images':len(reports), 'variants':len(reports)*len(VARIANTS), 'verified_frames':sum(r['verified'] is True for report in reports for r in report['rows'])})
    if args.plots:
        from plot_statistical import generate
        generate(output)
    if args.export_results is not None:
        export_results(output,args.export_results)
        if args.plots:
            generate(args.export_results)
            export_results_checksums = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(args.export_results)}" for path in sorted(args.export_results.rglob('*')) if path.is_file() and path.name!='SHA256SUMS']
            (args.export_results/'SHA256SUMS').write_text('\n'.join(export_results_checksums)+'\n')
    print(f'Gotowe: {output / "summary.md"}', flush=True)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
