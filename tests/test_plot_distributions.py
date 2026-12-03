"""Verify equal image weighting in the exported mean DCT histograms."""
import importlib.util
from pathlib import Path
import sys

import pytest

pytest.importorskip('matplotlib')
sys.path.insert(0,str(Path(__file__).parents[1]/'benchmarks'))
SPEC=importlib.util.spec_from_file_location('plot_distributions',Path(__file__).parents[1]/'benchmarks/plot_distributions.py')
plots=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(plots)


def component(value,count):
    return {'ac':{'values':[value],'counts':[count]},'dc':{'values':[0],'counts':[1]}}


def test_mean_histogram_weights_images_equally_despite_different_sizes():
    rows=[{'variant':'jpeg_clean','dct':{'components':{'Y':component(1,10)}}},
          {'variant':'jpeg_clean','dct':{'components':{'Y':component(2,100)}}}]
    lookup,export=plots.mean_histograms(rows)
    assert lookup['jpeg_clean','Y','ac']=={1:.5,2:.5}
    assert lookup['jpeg_clean','all','ac']=={1:.5,2:.5}
    counts={r['value']:r['mean_count'] for r in export if r['component']=='Y' and r['kind']=='ac'}
    assert counts=={1:5.,2:50.}


def test_combined_components_are_pooled_within_each_image():
    rows=[{'variant':'jpeg_clean','dct':{'components':{'Y':component(-1,4),'Cb':component(2,2)}}}]
    lookup,_=plots.mean_histograms(rows)
    assert lookup['jpeg_clean','all','ac']=={-1:pytest.approx(2/3),2:pytest.approx(1/3)}
    assert sum(lookup['jpeg_clean','all','dc'].values())==pytest.approx(1.)
