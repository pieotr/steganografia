"""Check calibration rules and the implementation-specific DCT feature."""
import importlib.util
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).parents[1]/'benchmarks'))
SPEC=importlib.util.spec_from_file_location('detector_improvements',Path(__file__).parents[1]/'benchmarks/improve_detectors.py')
experiment=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(experiment)


def test_calibration_gap_uses_margin_instead_of_test_data():
    model=experiment.select_threshold([.1,.2],[.6,.8])
    assert model['threshold']==pytest.approx(.4)
    assert model['calibration_fpr']==0
    assert model['calibration_recall']==1


def test_overlapping_scores_respect_false_positive_budget():
    clean=np.linspace(0,1,100)
    positive=np.linspace(.4,1.4,100)
    model=experiment.select_threshold(clean,positive,max_fpr=.05)
    assert np.mean(clean>model['threshold'])<=.05
    assert model['calibration_recall']==np.mean(positive>model['threshold'])
    with pytest.raises(ValueError):
        experiment.select_threshold([],positive)


def test_jpeg_feature_counts_both_signs_and_omits_zero_and_dc():
    row={'dct':{'all_ac':{'values':[-2,-1,0,1,2,3], 'counts':[3,4,100,6,7,50]}}}
    assert experiment.jpeg_unit_score(row)==.5


def test_features_from_another_dataset_are_not_silently_reused(tmp_path):
    import json
    results,output=tmp_path/'results',tmp_path/'experiment'
    results.mkdir(); output.mkdir()
    for name in ('predictions.csv','raw_measurements.jsonl.gz','evaluation.json'):
        (results/name).write_bytes(b'changed dataset')
    (output/'bitplane_features.csv').touch()
    (output/'inputs.json').write_text(json.dumps({'files':{}}))
    with pytest.raises(ValueError,match='innych pomiarów'):
        experiment.compare(results,tmp_path/'images',output)
