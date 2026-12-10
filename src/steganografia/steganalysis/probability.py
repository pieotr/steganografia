"""Calibrated stego estimates for the measured PNG-LSB/JPEG-JSteg domain.

Public entry points accept a path or encoded bytes. Nothing is written to the
input. The bundled model is self-contained; benchmark files are not needed.
"""
from __future__ import annotations

from functools import lru_cache
from copy import deepcopy
from typing import Union
import io
import json
import math
import os
from pathlib import Path
import struct
import tempfile
import warnings
import zlib

import numpy as np
from PIL import Image, JpegImagePlugin

from ..dct import CHROMINANCE_QUANTIZATION, LUMINANCE_QUANTIZATION
from ..images import ImageError, MAX_FILE_BYTES, MAX_PIXELS, MAX_DIMENSION
from ..jpeg import read_jpeg
from .chi_square import chi_square_analysis

ImageSource = Union[str, os.PathLike, bytes, bytearray, memoryview]

__all__ = ['StegoAnalysisError', 'UnsupportedStegoImageError',
           'estimate_stego_probability', 'analyze_stego_probability']


class StegoAnalysisError(ImageError):
    """Invalid image or insufficient evidence for the bundled model."""


class UnsupportedStegoImageError(StegoAnalysisError):
    """The decoder cannot safely extract the model's features from this input."""


def _read_input(source):
    if isinstance(source, (str, os.PathLike)):
        try:
            with open(source, 'rb') as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
        except OSError as exc:
            raise StegoAnalysisError(f'Nie można odczytać obrazu: {exc}') from exc
    elif isinstance(source, (bytes, bytearray, memoryview)):
        if (source.nbytes if isinstance(source,memoryview) else len(source)) > MAX_FILE_BYTES:
            raise StegoAnalysisError(f'Plik przekracza limit {MAX_FILE_BYTES} B')
        data = bytes(source)
    else:
        raise TypeError('source musi być ścieżką lub bajtami zakodowanego PNG/JPEG')
    if not data or len(data) > MAX_FILE_BYTES:
        raise StegoAnalysisError(f'Wymagany niepusty plik do {MAX_FILE_BYTES} B')
    return data


def _jpeg_header(data):
    """Validate frame size before the Python coefficient reader allocates blocks."""
    position = 2
    frame = None
    while position < len(data):
        if data[position] != 0xff:
            raise StegoAnalysisError('Niepoprawna struktura nagłówka JPEG')
        while position < len(data) and data[position] == 0xff:
            position += 1
        if position >= len(data):
            break
        marker = data[position]
        position += 1
        if marker == 0xda:
            if position+2 > len(data):
                raise StegoAnalysisError('Ucięty nagłówek skanu JPEG')
            length=int.from_bytes(data[position:position+2],'big')
            if length < 2 or position+length > len(data):
                raise StegoAnalysisError('Ucięty skan JPEG')
            scan=data[position+2:position+length]
            if scan != b'\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00':
                raise UnsupportedStegoImageError('Wymagany pojedynczy standardowy skan JPEG Y/Cb/Cr')
            if frame is None:
                raise StegoAnalysisError('Brak ramki przed skanem JPEG')
            return frame
        if marker in (0x01, 0xd8) or 0xd0 <= marker <= 0xd7:
            continue
        if marker == 0xd9 or position + 2 > len(data):
            raise StegoAnalysisError('Niepełny nagłówek JPEG')
        length = int.from_bytes(data[position:position+2], 'big')
        if length < 2 or position + length > len(data):
            raise StegoAnalysisError('Ucięty segment JPEG')
        payload = data[position+2:position+length]
        position += length
        if marker == 0xdd and payload != b'\x00\x00':
            raise UnsupportedStegoImageError('JPEG ze znacznikami restart nie jest obsługiwany przez dekoder projektu')
        if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
            if frame is not None or len(payload) < 6:
                raise StegoAnalysisError('Niepoprawna ramka JPEG')
            precision, height, width, count = struct.unpack_from('>BHHB', payload)
            if width < 1 or height < 1 or width*height > MAX_PIXELS or max(width,height) > MAX_DIMENSION:
                raise StegoAnalysisError('Wymiary JPEG przekraczają obsługiwany zakres')
            if marker != 0xc0 or precision != 8 or count != 3 or len(payload) != 15:
                raise UnsupportedStegoImageError('Model obsługuje 8-bitowy baseline JPEG YCbCr 4:2:0; progresywne i grayscale JPEG wymagają osobnego dekodera i walidacji')
            components = [tuple(payload[i:i+3]) for i in (6,9,12)]
            if [c[:2] for c in components] != [(1,0x22),(2,0x11),(3,0x11)]:
                raise UnsupportedStegoImageError('Model obsługuje JPEG YCbCr 4:2:0 (baseline)')
            frame = (width,height)
    raise StegoAnalysisError('Brak kompletnej ramki i skanu JPEG')


def _decode_image(data):
    """Zwróć ('png', RGB uint8, metadata) albo ('jpeg', bloki (n, 64), metadata).

    Bloki JPEG są w kolejności osadzania projektu: Y, Cb, Cr (raster-scan).
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                image_format = image.format
                width, height = image.size
                if width*height > MAX_PIXELS or max(width,height) > MAX_DIMENSION:
                    raise StegoAnalysisError('Obraz przekracza limit rozmiaru')
                metadata = {'format':image_format, 'width':width, 'height':height, 'mode':image.mode}
                if image_format == 'PNG':
                    if len(data) < 29 or data[12:16] != b'IHDR' or data[24] not in (1,2,4,8):
                        raise UnsupportedStegoImageError('Wymagany PNG o głębi do 8 bitów na kanał')
                    if getattr(image,'is_animated',False):
                        raise UnsupportedStegoImageError('APNG nie jest obsługiwany')
                    if image.mode not in {'1','L','LA','P','RGB','RGBA'}:
                        raise UnsupportedStegoImageError('Nieobsługiwany tryb PNG')
                    rgb = np.asarray(image.convert('RGB'),dtype=np.uint8)
                    metadata['original_bit_depth'] = data[24]
                    return 'png',rgb,metadata
                if image_format != 'JPEG':
                    raise UnsupportedStegoImageError('Obsługiwane są wyłącznie PNG i JPEG')
                frame = _jpeg_header(data)
                if frame != (width,height):
                    raise StegoAnalysisError('Niezgodne wymiary JPEG')
                # Quantization is read from the ORIGINAL file, never from a recompressed copy.
                tables = image.quantization
                metadata['training_quantization'] = (
                    tables.get(0)==LUMINANCE_QUANTIZATION.astype(int).reshape(-1).tolist()
                    and tables.get(1)==CHROMINANCE_QUANTIZATION.astype(int).reshape(-1).tolist())
                metadata['sampling'] = JpegImagePlugin.get_sampling(image)
        # The existing coefficient reader accepts a path. A private temporary copy
        # supports bytes identically and is removed even when decoding fails.
        with tempfile.TemporaryDirectory(prefix='steganalysis-') as directory:
            temporary = Path(directory)/'input.jpg'
            temporary.write_bytes(data)
            coefficients = read_jpeg(temporary)
        blocks = np.asarray([*coefficients.y_blocks,*coefficients.cb_blocks,*coefficients.cr_blocks],
                            dtype=np.int64).reshape(-1,64)
        return 'jpeg',blocks,metadata
    except StegoAnalysisError:
        raise
    except (OSError,ValueError,SyntaxError,IndexError,KeyError,TypeError,struct.error,
            Image.DecompressionBombWarning,Image.DecompressionBombError) as exc:
        raise StegoAnalysisError(f'Nie można przeanalizować obrazu: {exc}') from exc


def _extract_features(data):
    family, decoded, metadata = _decode_image(data)
    if family == 'png':
        chi = chi_square_analysis(decoded)
        values = [chi['channels'][c]['global']['p_value'] for c in 'RGB']
        if any(value is None for value in values):
            raise StegoAnalysisError('Za mało próbek do testu χ²')
        packed = np.packbits(decoded.reshape(-1)&1,bitorder='big').tobytes()
        compressibility = 1-len(zlib.compress(packed,level=6))/len(packed)
        return 'png',{'mean_rgb_p':float(np.mean(values)), 'lsb_compressibility':compressibility},metadata
    ac = np.abs(decoded[:,1:])
    one = int(np.count_nonzero(ac==1))
    two = int(np.count_nonzero(ac==2))
    if one+two < 10:
        raise StegoAnalysisError('Za mało współczynników AC ±1/±2 do oszacowania')
    return 'jpeg',{'ac_two_fraction':two/(one+two)},metadata


@lru_cache(maxsize=1)
def _model():
    path = Path(__file__).with_name('models')/'probability_v1.json'
    with path.open(encoding='utf-8') as stream:
        model=json.load(stream)
    if model.get('schema_version') != 1:
        raise RuntimeError('Nieobsługiwana wersja modelu steganalizy')
    return model


def _predict_features(features,model,prior_stego):
    vector=np.asarray([features[name] for name in model['feature_names']],dtype=float)
    if not np.all(np.isfinite(vector)):
        raise StegoAnalysisError('Nieskończone wartości cech obrazu')
    standardized=(vector-np.asarray(model['mean']))/np.asarray(model['scale'])
    score=float(model['intercept']+np.dot(standardized,model['coefficients']))
    log_odds=model['calibration']['slope']*score+model['calibration']['intercept']
    reference=model['reference_prior']
    log_odds += math.log(prior_stego)-math.log1p(-prior_stego)-math.log(reference)+math.log1p(-reference)
    probability=float(np.exp(-np.logaddexp(0.,-log_odds)))
    return min(1-1e-12,max(1e-12,probability))


def analyze_stego_probability(source: ImageSource, *, prior_stego: float=0.5) -> dict:
    """Return a JSON-serializable calibrated estimate and its scope.

    ``source``: filesystem path or bytes of a complete encoded PNG/JPEG.
    ``prior_stego``: assumed prevalence, strictly between 0 and 1; default 50%.
    Probability is conditional on the study (DIV2K, full-capacity LSB/JSteg,
    repeated Lorem/random bytes), not a universal probability for any image.
    Raises StegoAnalysisError for invalid/insufficient input and
    UnsupportedStegoImageError for unsupported encoding. No GUI/CLI/API imports.
    """
    if isinstance(prior_stego,bool) or not isinstance(prior_stego,(int,float)) or not math.isfinite(prior_stego) or not 0 < prior_stego < 1:
        raise ValueError('prior_stego musi być skończoną liczbą z przedziału (0, 1)')
    family,features,metadata=_extract_features(_read_input(source))
    bundle=_model()
    model=bundle['models'][family]
    probability=_predict_features(features,model,float(prior_stego))
    conditions=[]
    pixels=metadata['width']*metadata['height']
    if not bundle['training_pixels']['min'] <= pixels <= bundle['training_pixels']['max']:
        conditions.append('image_size_outside_measured_range')
    if family=='png' and (metadata['mode']!='RGB' or metadata['original_bit_depth']!=8):
        conditions.append('png_mode_outside_training_domain')
    if family=='jpeg' and not metadata['training_quantization']:
        conditions.append('jpeg_quantization_outside_training_domain')
    return {'probability_percent':probability*100., 'format':metadata['format'],
            'model_version':bundle['model_version'],'assumed_prior':float(prior_stego),
            'reference_prior':model['reference_prior'],'features':features,'image':metadata,
            'domain_notes':conditions,'scope':deepcopy(bundle['scope'])}


def estimate_stego_probability(source: ImageSource, *, prior_stego: float=0.5) -> float:
    """Return only the estimated percentage (0–100); see analyze_stego_probability."""
    return analyze_stego_probability(source,prior_stego=prior_stego)['probability_percent']
