"""Public runtime entry points: encoded inputs, probability semantics and errors."""
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from steganografia.steganalysis import (
    StegoAnalysisError, UnsupportedStegoImageError,
    estimate_stego_probability, analyze_stego_probability,
)
from steganografia.steganalysis.probability import _predict_features
from steganografia.jpeg import write_jpeg


def png_bytes(mode='RGB'):
    rgb=np.random.default_rng(42).integers(0,256,(64,64,3),dtype=np.uint8)
    image=Image.fromarray(rgb).convert(mode)
    stream=io.BytesIO(); image.save(stream,format='PNG')
    return stream.getvalue()


def test_path_and_bytes_have_identical_estimates_without_input_modification(tmp_path):
    data=png_bytes()
    path=tmp_path/'photo.bin'  # Detect content, not extension.
    path.write_bytes(data)
    before=path.stat().st_mtime_ns
    result=analyze_stego_probability(path)
    assert result==analyze_stego_probability(data)
    assert estimate_stego_probability(path)==result['probability_percent']
    assert 0<result['probability_percent']<100
    assert result['format']=='PNG'
    assert result['assumed_prior']==.5
    assert 'image_size_outside_measured_range' in result['domain_notes']
    json.dumps(result,allow_nan=False)
    assert path.read_bytes()==data and path.stat().st_mtime_ns==before
    # Result metadata must not mutate the cached model used by another caller.
    result['scope']['methods'].clear()
    assert analyze_stego_probability(data)['scope']['methods']==['LSB','JSteg']


def test_jpeg_reads_actual_signed_ac_coefficients_and_omits_dc(tmp_path):
    block=np.zeros(64,dtype=np.int32)
    block[0]=20
    block[1:5]=[1,-1,2,-2]
    path=tmp_path/'coefficients.jpg'
    write_jpeg(path,width=16,height=16,y_blocks=[block.copy() for _ in range(4)],cb_blocks=[block.copy()],cr_blocks=[block.copy()])
    original=path.read_bytes()
    result=analyze_stego_probability(original)
    assert result['format']=='JPEG'
    assert result['features']['ac_two_fraction']==.5
    assert result['image']['training_quantization'] is True
    assert result==analyze_stego_probability(path)
    assert path.read_bytes()==original


def test_assumed_prior_shifts_odds_instead_of_rescaling_percentages():
    model={'feature_names':['x'],'mean':[0.],'scale':[1.], 'coefficients':[1.], 'intercept':0.,
           'calibration':{'slope':1.,'intercept':0.}, 'reference_prior':.5}
    assert _predict_features({'x':0.},model,.5)==pytest.approx(.5)
    assert _predict_features({'x':0.},model,.1)==pytest.approx(.1)
    assert _predict_features({'x':0.},model,.9)==pytest.approx(.9)


@pytest.mark.parametrize('prior',[0,1,-.1,float('nan'),float('inf'),True,'50%'])
def test_invalid_prior_is_rejected(prior):
    with pytest.raises(ValueError,match='prior_stego'):
        estimate_stego_probability(png_bytes(),prior_stego=prior)


def test_invalid_and_unsupported_images_are_distinct_errors():
    with pytest.raises(StegoAnalysisError):
        estimate_stego_probability(b'not an image')
    stream=io.BytesIO(); Image.new('RGB',(16,16)).save(stream,format='GIF')
    with pytest.raises(UnsupportedStegoImageError):
        estimate_stego_probability(stream.getvalue())
    stream=io.BytesIO(); Image.new('I;16',(16,16)).save(stream,format='PNG')
    with pytest.raises(UnsupportedStegoImageError):
        estimate_stego_probability(stream.getvalue())


def test_progressive_jpeg_is_rejected_without_recompression():
    stream=io.BytesIO()
    Image.fromarray(np.random.default_rng(1).integers(0,256,(32,32,3),dtype=np.uint8)).save(stream,format='JPEG',progressive=True)
    with pytest.raises(UnsupportedStegoImageError,match='baseline JPEG'):
        estimate_stego_probability(stream.getvalue())


def test_byte_and_pixel_limits_are_checked_before_analysis(monkeypatch):
    import steganografia.steganalysis.probability as probability
    data=png_bytes()
    monkeypatch.setattr(probability,'MAX_FILE_BYTES',100)
    with pytest.raises(StegoAnalysisError,match='limit'):
        estimate_stego_probability(data)
    monkeypatch.setattr(probability,'MAX_FILE_BYTES',64*1024*1024)
    monkeypatch.setattr(probability,'MAX_PIXELS',10)
    with pytest.raises(StegoAnalysisError,match='limit'):
        estimate_stego_probability(data)


def test_model_asset_is_bundled_and_does_not_reference_benchmark_runtime():
    import steganografia.steganalysis.probability as probability
    bundle=probability._model()
    assert set(bundle['models'])=={'png','jpeg'}
    for family,model in bundle['models'].items():
        assert model['reference_prior']==.5
        assert model['calibration']['slope']>0


def test_restart_marker_jpeg_is_explicitly_unsupported(tmp_path):
    from steganografia.steganalysis.probability import _jpeg_header
    block=np.zeros(64,dtype=np.int32); block[1:5]=[1,-1,2,-2]
    path=tmp_path/'base.jpg'
    write_jpeg(path,width=16,height=16,y_blocks=[block.copy() for _ in range(4)],cb_blocks=[block.copy()],cr_blocks=[block.copy()])
    data=path.read_bytes()
    modified=data[:2]+b'\xff\xdd\x00\x04\x00\x01'+data[2:]
    with pytest.raises(UnsupportedStegoImageError,match='restart'):
        _jpeg_header(modified)
