"""HEIC/HEIF (zdjęcia Apple) jako obraz nośnika w images, CLI i API."""

import base64
import io

import numpy as np
import pytest
from PIL import Image

pillow_heif = pytest.importorskip("pillow_heif")

from steganografia.cli import main as cli_main
from steganografia.images import ImageError, is_heif, load_cover, load_stego

TEKST = "Zażółć gęślą jaźń — zdjęcie z iPhone'a"


@pytest.fixture
def heic_bytes() -> bytes:
    pillow_heif.register_heif_opener()
    rng = np.random.default_rng(7)
    obraz = rng.integers(0, 256, size=(96, 128, 3), dtype=np.uint8)
    stream = io.BytesIO()
    Image.fromarray(obraz).save(stream, format="HEIF", quality=90)
    return stream.getvalue()


@pytest.fixture
def heic_path(tmp_path, heic_bytes):
    path = tmp_path / "IMG_0001.HEIC"
    path.write_bytes(heic_bytes)
    return path


def test_is_heif_rozpoznaje_kontener(heic_bytes):
    assert is_heif(heic_bytes[:64])
    png = io.BytesIO()
    Image.new("RGB", (4, 4)).save(png, format="PNG")
    assert not is_heif(png.getvalue()[:64])
    assert not is_heif(b"")


def test_load_cover_dekoduje_heic_do_rgb(heic_path):
    image = load_cover(heic_path)
    assert image.dtype == np.uint8
    assert image.shape == (96, 128, 3)


def test_load_stego_odrzuca_heic(heic_path):
    with pytest.raises(ImageError, match="HEIC"):
        load_stego(heic_path)


@pytest.mark.parametrize("method", [None, "f5"])
def test_cli_osadza_w_heic(tmp_path, heic_path, method, capsys):
    suffix = ".png" if method is None else ".jpg"
    output = tmp_path / f"wynik{suffix}"
    prefix = [] if method is None else [method]
    assert cli_main([*prefix, "embed", str(heic_path), str(output), "--text", TEKST]) == 0
    capsys.readouterr()
    assert cli_main([*prefix, "extract", str(output)]) == 0
    assert capsys.readouterr().out == TEKST


@pytest.mark.parametrize("method_name", ["lsb", "jsteg", "f5"])
def test_api_embed_i_capacity_przyjmuja_heic(tmp_path, heic_bytes, method_name):
    from steganografia.server import create_app

    client = create_app(frontend_dir=tmp_path).test_client()
    capacity = client.post(
        f"/api/v1/{method_name}/capacity",
        data={"file": (io.BytesIO(heic_bytes), "IMG_0001.HEIC")},
        content_type="multipart/form-data",
    )
    assert capacity.status_code == 200, capacity.get_json()
    assert capacity.get_json()["payload_capacity_bytes"] > len(TEKST.encode())

    embed = client.post(
        f"/api/v1/{method_name}/embed",
        data={"file": (io.BytesIO(heic_bytes), "IMG_0001.HEIC"), "text": TEKST},
        content_type="multipart/form-data",
    )
    assert embed.status_code == 200, embed.get_json()
    encoded = base64.b64decode(embed.get_json()["image_base64"])

    extract = client.post(
        f"/api/v1/{method_name}/extract",
        data={"file": (io.BytesIO(encoded), "wynik")},
        content_type="multipart/form-data",
    )
    assert extract.status_code == 200, extract.get_json()
    assert extract.get_json()["text"] == TEKST


def test_api_extract_odrzuca_heic(tmp_path, heic_bytes):
    from steganografia.server import create_app

    client = create_app(frontend_dir=tmp_path).test_client()
    response = client.post(
        "/api/v1/lsb/extract",
        data={"file": (io.BytesIO(heic_bytes), "IMG_0001.HEIC")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert "HEIC" in response.get_json()["error"]


def test_api_konwersja_heic_do_png(tmp_path, heic_bytes, heic_path):
    from steganografia.server import create_app

    client = create_app(frontend_dir=tmp_path).test_client()
    response = client.post(
        "/api/v1/convert/heic",
        data={"file": (io.BytesIO(heic_bytes), "IMG_0001.HEIC")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    with Image.open(io.BytesIO(response.data)) as png:
        assert png.format == "PNG"
        assert np.array_equal(np.array(png.convert("RGB")), load_cover(heic_path))

    png_bytes = io.BytesIO()
    Image.new("RGB", (4, 4)).save(png_bytes, format="PNG")
    rejected = client.post(
        "/api/v1/convert/heic",
        data={"file": (io.BytesIO(png_bytes.getvalue()), "a.png")},
        content_type="multipart/form-data",
    )
    assert rejected.status_code == 400


def test_openapi_publikuje_heic_dla_osadzania(tmp_path):
    from steganografia.server import create_app

    spec = create_app(frontend_dir=tmp_path).test_client().get("/api/v1/openapi.json").get_json()
    embed = spec["paths"]["/lsb/embed"]["post"]["x-steganography"]
    extract = spec["paths"]["/lsb/extract"]["post"]["x-steganography"]
    assert embed["input_format"] == "PNG"
    assert embed["input_formats"] == ["PNG", "HEIC"]
    assert extract["input_formats"] == ["PNG"]
    assert "/convert/heic" in spec["paths"]
