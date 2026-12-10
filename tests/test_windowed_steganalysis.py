"""Okienkowa steganaliza sekwencyjnego LSB/JSteg: cechy, prefiks i wynik publiczny."""
import io
import json

import numpy as np
from PIL import Image
import pytest

from steganografia import lsb
from steganografia.api import METHOD_REGISTRY
from steganografia.frame import pack_bytes
from steganografia.jpeg import png_to_jpeg
from steganografia.steganalysis import StegoAnalysisError, analyze_stego_windows
from steganografia.steganalysis.windowed import (
    jpeg_window_features, png_window_features, prefix_change_point,
)


def smooth_image(height=512, width=512, seed=1):
    """Gładki obraz z lekkim szumem: czysty LSB nie wygląda jak payload."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:height, 0:width]
    base = (128 + 60 * np.sin(x / 37.) + 50 * np.cos(y / 23.))[..., None] + np.array([0, 15, -15])
    return np.clip(base + rng.normal(0, 3, (height, width, 3)), 0, 255).astype(np.uint8)


def pink_noise_image(height=256, width=256, seed=5):
    """Szum o widmie 1/f: rozkład małych AC po kompresji zbliżony do zdjęć.

    Gładkie obrazy syntetyczne mają po JPEG nietypowo mało współczynników
    ±1 i leżą poza dziedziną modelu (podobnie jak w modelu globalnym).
    """
    rng = np.random.default_rng(seed)
    fy, fx = np.fft.fftfreq(height)[:, None], np.fft.fftfreq(width)[None, :]
    radius = np.sqrt(fx ** 2 + fy ** 2)
    radius[0, 0] = 1
    channels = []
    for _ in range(3):
        spectrum = (rng.normal(size=(height, width)) + 1j * rng.normal(size=(height, width))) / radius
        plane = np.real(np.fft.ifft2(spectrum))
        channels.append((plane - plane.mean()) / plane.std())
    planes = np.stack(channels, -1)
    planes = 0.7 * planes + 0.3 * planes.mean(-1, keepdims=True)
    return np.clip(128 + 40 * planes, 0, 255).astype(np.uint8)


def png_bytes(array):
    stream = io.BytesIO()
    Image.fromarray(array).save(stream, format='PNG')
    return stream.getvalue()


def test_png_windows_follow_row_major_pixels_and_mark_short_tail():
    image = smooth_image(10, 10)
    features = png_window_features(image, 30)
    assert features['start'].tolist() == [0, 30, 60, 90]
    assert features['end'].tolist() == [30, 60, 90, 100]
    # 10 pikseli < połowa okna: ostatnie okno nie jest oceniane.
    assert features['valid'].tolist()[-1] is False
    assert features['lsb_compressibility'].shape == (4,)


def test_png_window_features_match_global_chi_square_for_single_window():
    from steganografia.steganalysis import chi_square_analysis
    image = smooth_image(64, 64)
    features = png_window_features(image, 64 * 64)
    expected = np.mean([chi_square_analysis(image)['channels'][c]['global']['p_value'] for c in 'RGB'])
    assert features['mean_rgb_p'][0] == pytest.approx(expected)


def test_lsb_text_prefix_raises_only_prefix_compressibility():
    image = smooth_image(128, 128)
    cap = lsb.capacity_bytes(image)
    frame = pack_bytes(b'Lorem ipsum ' * (cap // 24), capacity_bytes=cap)
    features = png_window_features(lsb.embed_frame(image, frame), 2048)
    inside = features['end'] <= len(frame) * 8 // 3
    after = features['start'] >= -(-len(frame) * 8 // 3)
    assert features['lsb_compressibility'][inside].min() > 0.5
    assert features['lsb_compressibility'][after].max() < 0.2


def test_jpeg_window_features_count_ac_magnitudes_without_dc():
    blocks = np.zeros((5, 64), dtype=np.int64)
    blocks[:, 0] = 99  # DC pomijane
    blocks[0, 1:4] = [1, -2, 2]
    blocks[3, 1:3] = [-1, 3]
    features = jpeg_window_features(blocks, 3)
    assert features['ac_counts'][:, :3].tolist() == [[1, 2, 0], [1, 0, 1]]
    assert features['ac_two_fraction'][0] == pytest.approx(2 / 3)
    assert not features['valid'].any()  # mniej niż 10 współczynników ±1/±2


def test_prefix_change_point_finds_best_prefix_or_none():
    assert prefix_change_point(np.array([2., 2., -2., -2.])) == (2, 4.0)
    assert prefix_change_point(np.array([-1., 3., -2.])) == (2, 2.0)
    assert prefix_change_point(np.array([-1., -1.])) == (0, 0.0)
    assert prefix_change_point(np.array([])) == (0, 0.0)


@pytest.mark.parametrize('kind', ['random', 'lorem'])
def test_png_partial_lsb_payload_is_detected_and_localized(kind):
    image = smooth_image()
    cap = lsb.capacity_bytes(image)
    length = cap // 2 - 13
    data = (np.random.default_rng(7).bytes(length) if kind == 'random'
            else (b'Lorem ipsum dolor sit amet. ' * cap)[:length])
    stego = lsb.embed_frame(image, pack_bytes(data, capacity_bytes=cap))
    result = analyze_stego_windows(png_bytes(stego))
    assert result['detected'] is True
    true_end = -(-(length + 13) * 8 // 3)
    # Koniec szacowany z dokładnością do jednego okna (okno graniczne jest częściowe).
    assert abs(result['estimated_payload_end'] - true_end) <= result['window']
    json.dumps(result, allow_nan=False)


def test_clean_png_is_not_detected_and_reports_windows():
    result = analyze_stego_windows(png_bytes(smooth_image()))
    assert result['detected'] is False
    assert result['estimated_payload_end'] == 0
    assert result['unit'] == 'pixel' and result['window'] == 65536
    assert len(result['windows']) == result['window_count'] == 4
    assert result['windows'][0]['rows'] == [0, 127]


def test_jpeg_sequential_jsteg_is_localized_in_block_stream(tmp_path):
    cover = png_bytes(pink_noise_image())
    (tmp_path / 'cover.png').write_bytes(cover)
    png_to_jpeg(tmp_path / 'cover.png', tmp_path / 'clean.jpg')
    clean = analyze_stego_windows(tmp_path / 'clean.jpg')
    assert clean['detected'] is False
    assert set(clean['component_ranges']) == {'Y', 'Cb', 'Cr'}
    method = METHOD_REGISTRY.get('jsteg')
    capacity = method.capacity_bytes(cover)['payload_capacity_bytes']
    stego = method.embed_bytes(cover, np.random.default_rng(3).bytes(capacity // 3)).data
    result = analyze_stego_windows(stego)
    assert result['detected'] is True
    assert 0 < result['estimated_stream_fraction'] < 0.9


def test_unsupported_window_and_invalid_input():
    data = png_bytes(smooth_image(64, 64))
    with pytest.raises(ValueError, match='Brak kalibracji'):
        analyze_stego_windows(data, window=1000)
    with pytest.raises(StegoAnalysisError):
        analyze_stego_windows(b'not an image')


def test_windows_endpoint_and_openapi(tmp_path):
    from steganografia.server import create_app
    client = create_app(frontend_dir=tmp_path).test_client()
    image = smooth_image()
    cap = lsb.capacity_bytes(image)
    stego = lsb.embed_frame(image, pack_bytes(np.random.default_rng(9).bytes(cap // 2), capacity_bytes=cap))
    response = client.post('/api/v1/steganalysis/windows', data={'file': (io.BytesIO(png_bytes(stego)), 'x.png')},
                           content_type='multipart/form-data')
    assert response.status_code == 200
    body = response.get_json()
    assert body['detected'] is True and body['unit'] == 'pixel'
    spec = client.get('/api/v1/openapi.json').get_json()
    schema = spec['paths']['/steganalysis/windows']['post']['responses']['200']['content']['application/json']['schema']
    assert set(schema['required']) <= set(body)
    bad = client.post('/api/v1/steganalysis/windows', data={'file': (io.BytesIO(png_bytes(stego)), 'x.png'), 'window': 'abc'},
                      content_type='multipart/form-data')
    assert bad.status_code == 400
    missing = client.post('/api/v1/steganalysis/windows', data={}, content_type='multipart/form-data')
    assert missing.status_code == 400
