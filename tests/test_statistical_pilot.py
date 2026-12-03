"""Integration checks for the private-photo pilot; only synthetic fixtures."""
import importlib.util
import json
import csv
import gzip
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

SPEC = importlib.util.spec_from_file_location('statistical_pilot', Path(__file__).parents[1] / 'benchmarks/statistical.py')
pilot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pilot)


def test_output_cannot_overlap_read_only_source(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    for output in (source, source / 'results', tmp_path):
        with pytest.raises(ValueError, match='rozłącznymi'):
            pilot.guard_paths(source, output)
    assert pilot.guard_paths(source, tmp_path / 'output') == (source, tmp_path / 'output')


def test_full_paired_pipeline_and_no_source_mutation(tmp_path):
    source, output = tmp_path / 'source', tmp_path / 'output'
    source.mkdir()
    output.mkdir()
    for i in range(5):
        Image.fromarray(np.random.default_rng(i).integers(0, 256, (35, 41, 3), dtype=np.uint8)).save(source / f'{i}.png')
    originals = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in source.iterdir()}
    manifest = pilot.prepare(source, output, 5, 42)
    reports = [pilot.process_image(item, str(output), 42, 512) for item in manifest['images']]
    pilot.summarize(output, manifest, reports, 1.)
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in source.iterdir()} == originals
    for report in reports:
        assert len(report['rows']) == 6
        for row in report['rows']:
            if row['variant'].endswith(('random', 'lorem')):
                assert row['verified'] is True
                assert row['payload_bytes'] + 13 == row['frame_capacity_bytes']
                assert 0 <= row['unused_capacity_bits'] < 8
    evaluation = json.loads((output / 'evaluation.json').read_text())
    assert len(evaluation) == 6
    assert all(item['n'] == 2 for item in evaluation)
    with gzip.open(output/'raw_measurements.jsonl.gz','rt') as stream:
        raw = [json.loads(line) for line in stream]
    assert len(raw) == 30
    assert all('chi_square' in row for row in raw)
    assert all('dct' in row for row in raw if row['variant'].startswith('jpeg'))
    assert all(row['payload_sha256'] and row['frame_sha256'] for row in raw if row['verified'] is True)
    with (output/'predictions.csv').open() as stream:
        predictions = list(csv.DictReader(stream))
    assert len(predictions) == 30
    for entry in evaluation:
        held_out = [r for r in predictions if r['split']=='test' and r['variant']==entry['variant']]
        assert len(held_out) == entry['n']
        assert sum(int(r['predicted_stego']) for r in held_out) == entry['alarms']
    assert 'Macierze pomyłek' in (output/'summary.md').read_text()
    pilot.export_results(output,tmp_path/'export')
    assert (tmp_path/'export'/'raw_measurements.jsonl.gz').read_bytes() == (output/'raw_measurements.jsonl.gz').read_bytes()
    assert (tmp_path/'export'/'SHA256SUMS').exists()
    assert len({item['rgb_sha256'] for item in manifest['images']}) == 5
    assert {s:sum(item['split']==s for item in manifest['images']) for s in ('reference','calibration','test')} == {'reference':2,'calibration':1,'test':2}


def test_confusion_uses_held_out_alarms_and_counts_clean_once():
    evaluations = [{'variant':variant,'n':20,'alarms':alarms} for variant,alarms in (
        ('png_clean',3),('png_lorem',0),('png_random',20),
        ('jpeg_clean',0),('jpeg_lorem',6),('jpeg_random',3))]
    metrics = {(entry['family'],entry['payload']):entry for entry in pilot.confusion_metrics(evaluations)}
    png = metrics['png','all']
    assert png['matrix_actual_rows_predicted_columns'] == [[17,3],[20,20]]
    assert png['n'] == 60
    assert png['precision'] == pytest.approx(20/23)
    assert png['recall'] == .5
    assert png['f1'] == pytest.approx(40/63)
    jpeg = metrics['jpeg','all']
    assert jpeg['matrix_actual_rows_predicted_columns'] == [[20,0],[31,9]]
    assert jpeg['fnr'] == pytest.approx(31/40)
    assert metrics['png','random']['accuracy'] == .925
    assert metrics['png','lorem']['recall'] == 0


def test_confusion_undefined_precision_is_not_reported_as_perfect_detection():
    evaluations = [{'variant':variant,'n':2,'alarms':0} for variant in pilot.VARIANTS]
    for entry in pilot.confusion_metrics(evaluations):
        assert entry['precision'] is None
        assert entry['recall'] == 0
        assert entry['f1'] == 0
        assert entry['specificity'] == 1
