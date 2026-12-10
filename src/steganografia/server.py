"""Dynamiczne Flask API dla wszystkich metod z METHOD_REGISTRY.

Dostępne endpointy:
- /api/v1/health
- /api/v1/lsb/capacity
- /api/v1/lsb/embed
- /api/v1/lsb/extract
- /api/v1/jsteg/capacity
- /api/v1/jsteg/embed
- /api/v1/jsteg/extract
- /api/v1/jsteg-mf/capacity
- /api/v1/jsteg-mf/embed
- /api/v1/jsteg-mf/extract
- /api/v1/f5/capacity
- /api/v1/f5/embed
- /api/v1/f5/extract
- /api/v1/outguess/capacity
- /api/v1/outguess/embed
- /api/v1/outguess/extract
- /api/v1/nsf5/capacity
- /api/v1/nsf5/embed
- /api/v1/nsf5/extract
- /api/v1/steganalysis/probability
- /api/v1/steganalysis/windows
- /api/v1/openapi.json
- /api/v1/swagger
"""

from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from flask import Flask, Response, jsonify, request, send_from_directory
from werkzeug.exceptions import BadRequest, HTTPException, MethodNotAllowed

from .api import (
    METHOD_REGISTRY,
    decode_file_payload,
    encode_file_payload,
    read_jpeg_bytes,
    read_png_bytes,
)
from .images import is_heif
from .steganalysis import analyze_stego_probability, analyze_stego_windows


def _resolve_frontend_dir() -> Path:
    packaged = Path(__file__).resolve().parent / "static"
    if packaged.exists():
        return packaged

    candidates = (
        Path(__file__).resolve().parents[3] / "steganography-frontend",
        Path(__file__).resolve().parents[2] / "steganography-frontend",
        Path(__file__).resolve().parents[1] / "steganography-frontend",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return packaged


FRONTEND_DIR = _resolve_frontend_dir()


def build_openapi_spec() -> dict[str, Any]:
    """Generuj specyfikację OpenAPI bezpośrednio z METHOD_REGISTRY."""
    error_schema = {
        "type": "object",
        "properties": {
            "error": {"type": "string", "description": "Opis błędu"},
            "status": {"type": "string", "enum": ["error"]},
        },
        "required": ["error", "status"],
    }
    standard_error_responses = {
        "400": {
            "description": "Nieprawidłowe dane wejściowe lub nieobsługiwany format pliku",
            "content": {"application/json": {"schema": error_schema}},
        },
        "413": {
            "description": "Przekroczono limit 64 MB zawartości żądania",
            "content": {"application/json": {"schema": error_schema}},
        },
        "404": {
            "description": "Nie znaleziono zasobu lub metody",
            "content": {"application/json": {"schema": error_schema}},
        },
        "405": {
            "description": "Nieobsługiwana metoda HTTP",
            "content": {"application/json": {"schema": error_schema}},
        },
        "500": {
            "description": "Wewnętrzny błąd serwera",
            "content": {"application/json": {"schema": error_schema}},
        },
    }
    health_error_responses = {
        "500": standard_error_responses["500"],
    }

    probability_scope_schema = {
        "type": "object",
        "properties": {
            "dataset": {
                "type": "string",
                "enum": ["DIV2K RGB 8-bit"],
                "description": "Zbiór i format obrazów użyty do opracowania modelu.",
            },
            "methods": {
                "type": "array",
                "enum": [["LSB", "JSteg"]],
                "items": {"type": "string", "enum": ["LSB", "JSteg"]},
                "minItems": 2,
                "maxItems": 2,
                "description": "Metody uwzględnione w badaniu.",
            },
            "payloads": {
                "type": "array",
                "enum": [["repeated Lorem ipsum", "uniform random bytes"]],
                "items": {
                    "type": "string",
                    "enum": ["repeated Lorem ipsum", "uniform random bytes"],
                },
                "minItems": 2,
                "maxItems": 2,
                "description": "Rodzaje payloadów uwzględnione w badaniu.",
            },
            "capacity_fraction": {
                "type": "number",
                "enum": [1.0],
                "description": "Część pojemności obrazu zajęta przez payload.",
            },
            "positive_payload_mixture": {
                "type": "object",
                "properties": {
                    "lorem": {"type": "number", "enum": [0.5]},
                    "random": {"type": "number", "enum": [0.5]},
                },
                "required": ["lorem", "random"],
                "additionalProperties": False,
                "description": "Udziały payloadów w klasie obrazów ze steganografią.",
            },
            "probability_interpretation": {
                "type": "string",
                "enum": [
                    "conditional on this study and assumed prior; not universal steganography probability"
                ],
                "description": "Ograniczenie interpretacji wyniku modelu.",
            },
        },
        "required": [
            "dataset",
            "methods",
            "payloads",
            "capacity_fraction",
            "positive_payload_mixture",
            "probability_interpretation",
        ],
        "additionalProperties": False,
        "description": "Dokładny zakres badania, dla którego skalibrowano wynik.",
    }

    probability_result_schema = {
        "type": "object",
        "properties": {
            "probability_percent": {
                "type": "number",
                "format": "double",
                "minimum": 0,
                "exclusiveMinimum": True,
                "maximum": 100,
                "exclusiveMaximum": True,
                "description": "Oszacowane prawdopodobieństwo w procentach (0, 100).",
            },
            "format": {
                "type": "string",
                "enum": ["PNG", "JPEG"],
                "description": "Format rozpoznany na podstawie zawartości pliku.",
            },
            "model_version": {
                "type": "string",
                "enum": ["div2k-full-capacity-v1"],
                "description": "Identyfikator użytej wersji modelu.",
            },
            "assumed_prior": {
                "type": "number",
                "format": "double",
                "exclusiveMinimum": True,
                "minimum": 0,
                "exclusiveMaximum": True,
                "maximum": 1,
                "description": "Prior podany w żądaniu lub domyślny 0.5; zawsze z (0, 1).",
            },
            "reference_prior": {
                "type": "number",
                "enum": [0.5],
                "description": "Prior referencyjny zastosowany podczas kalibracji modelu.",
            },
            "features": {
                "oneOf": [
                    {
                        "type": "object",
                        "properties": {
                            "mean_rgb_p": {
                                "type": "number",
                                "minimum": 0,
                                "maximum": 1,
                                "description": "Średnia wartości p testu χ² dla kanałów RGB.",
                            },
                            "lsb_compressibility": {
                                "type": "number",
                                "description": (
                                    "1 minus stosunek długości skompresowanego strumienia "
                                    "LSB do długości strumienia; może być ujemne."
                                ),
                            },
                        },
                        "required": ["mean_rgb_p", "lsb_compressibility"],
                        "additionalProperties": False,
                        "description": "Cechy wyliczane dla PNG.",
                    },
                    {
                        "type": "object",
                        "properties": {
                            "ac_two_fraction": {
                                "type": "number",
                                "minimum": 0,
                                "maximum": 1,
                                "description": (
                                    "Udział współczynników AC o wartości bezwzględnej 2 "
                                    "wśród współczynników o wartości bezwzględnej 1 lub 2."
                                ),
                            },
                        },
                        "required": ["ac_two_fraction"],
                        "additionalProperties": False,
                        "description": "Cecha wyliczana dla JPEG.",
                    },
                ],
                "description": "Zestaw cech zależny od rozpoznanego formatu obrazu.",
            },
            "image": {
                "oneOf": [
                    {
                        "type": "object",
                        "properties": {
                            "format": {"type": "string", "enum": ["PNG"]},
                            "width": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 16384,
                            },
                            "height": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 16384,
                            },
                            "mode": {
                                "type": "string",
                                "enum": ["1", "L", "LA", "P", "RGB", "RGBA"],
                            },
                            "original_bit_depth": {
                                "type": "integer",
                                "enum": [1, 2, 4, 8],
                                "description": "Głębia bitowa z nagłówka PNG.",
                            },
                        },
                        "required": [
                            "format",
                            "width",
                            "height",
                            "mode",
                            "original_bit_depth",
                        ],
                        "additionalProperties": False,
                        "description": "Metadane obsługiwanego PNG.",
                    },
                    {
                        "type": "object",
                        "properties": {
                            "format": {"type": "string", "enum": ["JPEG"]},
                            "width": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 16384,
                            },
                            "height": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 16384,
                            },
                            "mode": {"type": "string", "enum": ["RGB"]},
                            "training_quantization": {
                                "type": "boolean",
                                "description": (
                                    "Czy oryginalne tablice kwantyzacji są zgodne "
                                    "z użytymi podczas uczenia."
                                ),
                            },
                            "sampling": {
                                "type": "integer",
                                "enum": [2],
                                "description": "Pillow sampling code 2 oznacza YCbCr 4:2:0.",
                            },
                        },
                        "required": [
                            "format",
                            "width",
                            "height",
                            "mode",
                            "training_quantization",
                            "sampling",
                        ],
                        "additionalProperties": False,
                        "description": "Metadane obsługiwanego JPEG baseline YCbCr 4:2:0.",
                    },
                ],
                "description": (
                    "Wymiary są ograniczone dodatkowo do 16 000 000 pikseli łącznie."
                ),
            },
            "domain_notes": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": [
                        "image_size_outside_measured_range",
                        "png_mode_outside_training_domain",
                        "jpeg_quantization_outside_training_domain",
                    ],
                },
                "uniqueItems": True,
                "description": (
                    "Lista zera lub więcej notatek o warunkach poza domeną pomiarową. "
                    "image_size_outside_measured_range oznacza liczbę pikseli poza "
                    "zakresem 1517760–4161600. "
                    "png_mode_outside_training_domain oznacza PNG inny niż RGB 8-bit. "
                    "jpeg_quantization_outside_training_domain oznacza tablice "
                    "kwantyzacji JPEG inne niż użyte w treningu. Dla PNG możliwe są "
                    "pierwsze dwie wartości; dla JPEG pierwsza i trzecia."
                ),
            },
            "scope": probability_scope_schema,
        },
        "required": [
            "probability_percent",
            "format",
            "model_version",
            "assumed_prior",
            "reference_prior",
            "features",
            "image",
            "domain_notes",
            "scope",
        ],
        "additionalProperties": False,
    }

    window_entry_schema = {
        "type": "object",
        "properties": {
            "index": {"type": "integer", "minimum": 0},
            "start": {"type": "integer", "minimum": 0, "description": "Początek okna (włącznie) w jednostkach strumienia."},
            "end": {"type": "integer", "minimum": 1, "description": "Koniec okna (wyłącznie) w jednostkach strumienia."},
            "valid": {"type": "boolean", "description": "Czy okno ma dość próbek do oceny."},
            "log_ratio": {"type": "number", "format": "double", "description": "Skalibrowany, obcięty log-iloraz stego/czysty; 0 dla okien nieocenianych."},
            "alarm": {"type": "boolean", "description": "log_ratio > 0."},
            "rows": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2, "description": "PNG: pierwszy i ostatni wiersz obrazu objęty oknem."},
            "mean_rgb_p": {"type": ["number", "null"], "format": "double"},
            "lsb_compressibility": {"type": ["number", "null"], "format": "double"},
            "bit1_compressibility": {"type": ["number", "null"], "format": "double"},
            "ac_two_fraction": {"type": ["number", "null"], "format": "double"},
            "ac_four_fraction": {"type": ["number", "null"], "format": "double"},
        },
        "required": ["index", "start", "end", "valid", "log_ratio", "alarm"],
    }

    windows_result_schema = {
        "type": "object",
        "properties": {
            "format": {"type": "string", "enum": ["PNG", "JPEG"]},
            "image": {"type": "object", "description": "Metadane rozpoznanego obrazu."},
            "model_version": {"type": "string", "enum": ["div2k-windowed-sequential-v1"]},
            "unit": {"type": "string", "enum": ["pixel", "block"], "description": "PNG: piksel; JPEG: blok 8×8."},
            "window": {"type": "integer", "minimum": 1},
            "total_units": {"type": "integer", "minimum": 1},
            "order": {"type": "string", "description": "Kolejność strumienia osadzania."},
            "score": {"type": "number", "format": "double", "minimum": 0, "description": "Maksymalna suma log-ilorazów prefiksu okien; nie jest prawdopodobieństwem."},
            "image_threshold": {"type": "number", "format": "double"},
            "detected": {"type": "boolean", "description": "score > image_threshold."},
            "estimated_payload_end": {"type": "integer", "minimum": 0},
            "estimated_payload_windows": {"type": "integer", "minimum": 0},
            "estimated_stream_fraction": {"type": "number", "format": "double", "minimum": 0, "maximum": 1},
            "window_count": {"type": "integer", "minimum": 0},
            "windows": {"type": "array", "items": window_entry_schema},
            "component_ranges": {
                "type": "object",
                "description": "JPEG: zakresy bloków [start, end) komponentów Y, Cb, Cr w strumieniu.",
                "additionalProperties": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
            },
            "scope": {"type": "object", "description": "Zakres badania, dla którego skalibrowano model okien."},
        },
        "required": [
            "format", "image", "model_version", "unit", "window", "total_units", "order", "score",
            "image_threshold", "detected", "estimated_payload_end", "estimated_payload_windows",
            "estimated_stream_fraction", "window_count", "windows", "scope",
        ],
    }

    paths: dict[str, Any] = {
        "/health": {
            "get": {
                "summary": "Stan serwera",
                "responses": {
                    "200": {
                        "description": "Serwer działa",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "status": {"type": "string", "enum": ["ok"]},
                                        "service": {"type": "string"},
                                        "methods": {
                                            "type": "array",
                                            "items": {"type": "string"},
                                        },
                                    },
                                    "required": ["status", "service", "methods"],
                                }
                            }
                        },
                    },
                    **health_error_responses,
                },
            }
        },
        "/openapi.json": {
            "get": {
                "summary": "Specyfikacja OpenAPI",
                "responses": {
                    "200": {
                        "description": "Dynamiczna specyfikacja OpenAPI",
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    },
                    **health_error_responses,
                },
            }
        },
        "/swagger": {
            "get": {
                "summary": "Interfejs Swagger UI",
                "responses": {
                    "200": {
                        "description": "Strona HTML Swagger UI",
                        "content": {"text/html": {"schema": {"type": "string"}}},
                    },
                    **health_error_responses,
                },
            }
        },
        "/convert/heic": {
            "post": {
                "summary": "Konwersja zdjęcia HEIC/HEIF (Apple) do PNG",
                "description": (
                    "Dekoduje główny obraz HEIC/HEIF do 8-bitowego RGB z zastosowaną "
                    "orientacją i zwraca bezstratny PNG. Endpointy embed/capacity "
                    "przyjmują HEIC bezpośrednio; ta konwersja służy m.in. do podglądu "
                    "w przeglądarkach, które nie dekodują HEIC."
                ),
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "file": {"type": "string", "format": "binary", "description": "Zdjęcie HEIC/HEIF"},
                                },
                                "required": ["file"],
                            }
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": "Obraz PNG",
                        "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
                    },
                    **standard_error_responses,
                },
            }
        },
        "/steganalysis/windows": {
            "post": {
                "summary": "Okienkowa steganaliza sekwencyjnego LSB/JSteg",
                "description": (
                    "Dzieli strumień osadzania na okna (PNG: piksele wierszami; JPEG: "
                    "bloki Y, Cb, Cr), ocenia każde okno i szacuje koniec ramki "
                    "zapisanej od początku strumienia. Dotyczy metod sekwencyjnych; "
                    "F5, nsF5 i OutGuess są poza zakresem."
                ),
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "file": {"type": "string", "format": "binary", "description": "Obraz wejściowy PNG lub JPEG"},
                                    "window": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "description": (
                                            "Rozmiar okna (PNG: piksele, JPEG: bloki); musi mieć "
                                            "kalibrację w modelu. Domyślnie: PNG 65536, JPEG 64."
                                        ),
                                    },
                                },
                                "required": ["file"],
                            }
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": "Wynik okien i szacowany zasięg payloadu",
                        "content": {"application/json": {"schema": windows_result_schema}},
                    },
                    **standard_error_responses,
                },
            }
        },
        "/steganalysis/probability": {
            "post": {
                "summary": "Oszacuj prawdopodobieństwo steganografii",
                "description": (
                    "Analizuje obraz PNG lub JPEG. Wynik jest warunkowy względem "
                    "zakresu modelu i przyjętego prior; nie jest uniwersalnym "
                    "prawdopodobieństwem dla dowolnej metody steganografii."
                ),
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "file": {
                                        "type": "string",
                                        "format": "binary",
                                        "description": "Obraz wejściowy PNG lub JPEG",
                                    },
                                    "prior_stego": {
                                        "type": "number",
                                        "format": "double",
                                        "minimum": 0,
                                        "exclusiveMinimum": True,
                                        "maximum": 1,
                                        "exclusiveMaximum": True,
                                        "default": 0.5,
                                        "description": (
                                            "Założony udział obrazów ze steganografią "
                                            "w populacji, z przedziału (0, 1)"
                                        ),
                                    },
                                },
                                "required": ["file"],
                            }
                        }
                    },
                },
                "responses": {
                    "200": {
                        "description": "Szczegółowy wynik analizy",
                        "content": {
                            "application/json": {
                                "schema": probability_result_schema,
                            }
                        },
                    },
                    **standard_error_responses,
                },
            }
        },
    }

    for name in METHOD_REGISTRY.names():
        metadata = METHOD_REGISTRY.get(name).metadata
        label = metadata.label
        input_formats = tuple(metadata.input_formats)
        output_format = metadata.output_format
        input_description = (
            "Jeden z obsługiwanych formatów: " + ", ".join(fmt.upper() for fmt in input_formats)
            if input_formats
            else "Obsługiwany format obrazu"
        )

        option_properties: dict[str, Any] = {}
        for option_name, option in metadata.options.items():
            option_properties[option_name] = {
                "type": option.get("type", "string"),
                "default": option.get("default"),
            }

        base_file_properties = {
            "file": {
                "type": "string",
                "format": "binary",
                "description": input_description,
            }
        }

        for operation in ("capacity", "embed", "extract"):
            properties = {
                "file": dict(base_file_properties["file"])
            }
            if operation == "extract":
                properties["file"]["description"] = (
                    f"Obraz wynikowy {output_format.upper()}"
                )
            if operation == "embed":
                properties["payload_file"] = {
                    "type": "string",
                    "format": "binary",
                    "description": "Plik binarny do ukrycia; użyj zamiast pola text",
                }
                properties["text"] = {
                    "type": "string",
                    "description": "Tekst UTF-8 do ukrycia; użyj zamiast pola payload_file",
                }
            if operation == "extract":
                properties["payload_type"] = {
                    "type": "string",
                    "enum": ["text", "file"],
                    "default": "text",
                    "description": "Rodzaj payloadu do odzyskania",
                }
            properties.update(option_properties)
            required = ["file"]

            if operation == "capacity":
                summary = f"Pojemność obrazu dla {label}"
                response_description = "Pojemność w bajtach"
                success_schema = {
                    "type": "object",
                    "properties": {
                        "method": {"type": "string", "enum": [name]},
                        "format": {"type": "string", "enum": [fmt.upper() for fmt in input_formats]},
                        "output_format": {"type": "string", "enum": [output_format.upper()]},
                        "capacity_bytes": {"type": "integer", "minimum": 0},
                        "payload_capacity_bytes": {"type": "integer", "minimum": 0},
                    },
                    "required": ["method", "format", "output_format", "capacity_bytes", "payload_capacity_bytes"],
                }
            elif operation == "embed":
                summary = f"Osadź tekst lub plik metodą {label}"
                response_description = f"Obraz {output_format.upper()} zakodowany w base64"
                success_schema = {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {
                                "success": {"type": "boolean", "enum": [True]},
                                "method": {"type": "string", "enum": [name]},
                                "format": {"type": "string", "enum": [output_format.upper()]},
                                "image_base64": {"type": "string", "format": "byte"},
                                "payload_length_chars": {"type": "integer", "minimum": 0},
                            },
                            "required": [
                                "success", "method", "format", "image_base64",
                                "payload_length_chars",
                            ],
                        },
                        {
                            "type": "object",
                            "properties": {
                                "success": {"type": "boolean", "enum": [True]},
                                "method": {"type": "string", "enum": [name]},
                                "format": {"type": "string", "enum": [output_format.upper()]},
                                "image_base64": {"type": "string", "format": "byte"},
                                "payload_type": {"type": "string", "enum": ["file"]},
                                "payload_filename": {"type": "string"},
                                "payload_length_bytes": {"type": "integer", "minimum": 0},
                            },
                            "required": [
                                "success", "method", "format", "image_base64", "payload_type",
                                "payload_filename", "payload_length_bytes",
                            ],
                        },
                    ],
                }
            else:
                summary = f"Odczytaj tekst lub plik metodą {label}"
                response_description = (
                    "Tekst odzyskany z obrazu albo plik odzyskany jako base64"
                )
                success_schema = {
                    "oneOf": [
                        {
                            "type": "object",
                            "title": "Odpowiedź tekstowa",
                            "description": "Ukryty payload był tekstem UTF-8.",
                            "properties": {
                                "success": {"type": "boolean", "enum": [True]},
                                "method": {"type": "string", "enum": [name]},
                                "text": {"type": "string"},
                                "length_chars": {"type": "integer", "minimum": 0},
                                "encoding": {"type": "string", "enum": ["utf-8"]},
                            },
                            "required": [
                                "success", "method", "text", "length_chars", "encoding"
                            ],
                        },
                        {
                            "type": "object",
                            "title": "Odpowiedź plikowa",
                            "description": (
                                "Ukryty payload był plikiem; file_base64 zawiera jego "
                                "oryginalne bajty zakodowane w base64."
                            ),
                            "properties": {
                                "success": {"type": "boolean", "enum": [True]},
                                "method": {"type": "string", "enum": [name]},
                                "payload_type": {"type": "string", "enum": ["file"]},
                                "filename": {"type": "string"},
                                "content_type": {"type": "string"},
                                "file_base64": {"type": "string", "format": "byte"},
                                "payload_length_bytes": {"type": "integer", "minimum": 0},
                            },
                            "required": [
                                "success", "method", "payload_type", "filename",
                                "content_type", "file_base64", "payload_length_bytes",
                            ],
                        },
                    ],
                }

            # Formaty obrazów dla frontendu: embed/capacity przyjmują format
            # wejściowy metody, extract przyjmuje jej format wynikowy.
            operation_input = (
                output_format if operation == "extract" else (input_formats[0] if input_formats else output_format)
            )
            paths[f"/{name}/{operation}"] = {
                "post": {
                    "summary": summary,
                    "x-steganography": {
                        "input_format": operation_input.upper(),
                        "input_formats": (
                            [output_format.upper()] if operation == "extract"
                            else [fmt.upper() for fmt in input_formats]
                        ),
                        "output_format": output_format.upper(),
                    },
                    "requestBody": {
                        "required": True,
                        "content": {
                            "multipart/form-data": {
                                "schema": {
                                    "type": "object",
                                    "properties": properties,
                                    "required": required,
                                    **(
                                        {"oneOf": [{"required": ["text"]}, {"required": ["payload_file"]}]}
                                        if operation == "embed"
                                        else {}
                                    ),
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": response_description,
                            "content": {
                                "application/json": {
                                    "schema": success_schema,
                                    **(
                                        {
                                            "examples": {
                                                "text": {
                                                    "summary": "Payload tekstowy",
                                                    "value": {
                                                        "success": True,
                                                        "method": name,
                                                        "text": "Przykładowy tekst",
                                                        "length_chars": 17,
                                                        "encoding": "utf-8",
                                                    },
                                                },
                                                "file": {
                                                    "summary": "Payload plikowy",
                                                    "value": {
                                                        "success": True,
                                                        "method": name,
                                                        "payload_type": "file",
                                                        "filename": "dokument.bin",
                                                        "content_type": "application/octet-stream",
                                                        "file_base64": "AAECAwQ=",
                                                        "payload_length_bytes": 5,
                                                    },
                                                },
                                            }
                                        }
                                        if operation == "extract"
                                        else {}
                                    ),
                                }
                            },
                        },
                        **standard_error_responses,
                    },
                }
            }

    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Steganografia API",
            "version": "1.0.0",
            "description": "Dynamiczne API steganografii generowane z METHOD_REGISTRY.",
        },
        "servers": [{"url": "/api/v1", "description": "Wewnętrzny serwer API"}],
        "paths": paths,
    }


def _json_error(message: str, status_code: int = 400):
    response = jsonify({"error": message, "status": "error"})
    response.status_code = status_code
    return response


def _resolve_method(method_name: str):
    try:
        return METHOD_REGISTRY.get(method_name)
    except Exception as exc:  # pragma: no cover - fallback do odpowiedzi HTTP
        raise ValueError(str(exc)) from exc


def _read_method_input(uploaded_file, image_format: str, *, cover: bool = False) -> bytes:
    """Wczytaj przesłany obraz zgodnie z formatem z metadanych metody.

    Obraz nośnika (``cover=True``) może być też HEIC; jest wtedy konwertowany do PNG.
    """
    normalized_format = image_format.lower()
    if normalized_format in {"png"}:
        return read_png_bytes(uploaded_file, allow_heif=cover)
    if normalized_format in {"jpg", "jpeg"}:
        return read_jpeg_bytes(uploaded_file)
    raise BadRequest(f"Nieobsługiwany format obrazu wejściowego: {image_format}.")


def create_app(frontend_dir: Optional[Union[str, os.PathLike[str]]] = None) -> Flask:
    """Funkcja fabryki aplikacji Flask. Ułatwia testowanie i uruchamianie."""
    static_dir = Path(frontend_dir) if frontend_dir is not None else FRONTEND_DIR
    app = Flask(__name__, static_folder=str(static_dir), static_url_path="")
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024
    app.config["JSON_SORT_KEYS"] = False

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.errorhandler(BadRequest)
    def handle_bad_request(exc: BadRequest):
        return _json_error(str(exc.description or "Nieprawidłowe żądanie."), 400)

    @app.errorhandler(ValueError)
    def handle_value_error(exc: ValueError):
        return _json_error(str(exc), 400)

    @app.errorhandler(404)
    def handle_not_found(exc):
        return _json_error("Nie znaleziono zasobu.", 404)

    @app.errorhandler(405)
    def handle_method_not_allowed(exc):
        return _json_error("Nieobsługiwana metoda HTTP.", 405)

    @app.errorhandler(413)
    def handle_request_too_large(exc):
        return _json_error("Przekroczono limit rozmiaru żądania.", 413)

    @app.errorhandler(500)
    def handle_internal_error(exc):
        return _json_error("Wewnętrzny błąd serwera.", 500)

    @app.errorhandler(HTTPException)
    def handle_http_error(exc: HTTPException):
        return _json_error(exc.description, exc.code or 500)

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc: Exception):
        app.logger.exception("Nieoczekiwany błąd API", exc_info=exc)
        return _json_error("Wewnętrzny błąd serwera.", 500)

    @app.get("/api/v1/health")
    def health():
        return jsonify({
            "status": "ok",
            "service": "steganografia",
            "methods": METHOD_REGISTRY.names(),
        })

    @app.post("/api/v1/steganalysis/probability")
    def steganalysis_probability():
        uploaded_file = request.files.get("file")
        if uploaded_file is None:
            raise BadRequest("Brakuje pola 'file'.")

        image_data = uploaded_file.read()
        raw_prior = request.form.get("prior_stego")
        if raw_prior is None:
            result = analyze_stego_probability(image_data)
        else:
            try:
                prior_stego = float(raw_prior)
            except ValueError as exc:
                raise BadRequest(
                    "Pole 'prior_stego' musi być liczbą z przedziału (0, 1)."
                ) from exc
            result = analyze_stego_probability(
                image_data,
                prior_stego=prior_stego,
            )
        return jsonify(result)

    @app.post("/api/v1/convert/heic")
    def convert_heic():
        uploaded_file = request.files.get("file")
        if uploaded_file is None:
            raise BadRequest("Brakuje pola 'file'.")
        head = uploaded_file.stream.read(64)
        if not is_heif(head):
            raise BadRequest("Przesłany plik nie jest zdjęciem HEIC/HEIF.")
        png = read_png_bytes(uploaded_file, allow_heif=True)
        return Response(png, mimetype="image/png")

    @app.post("/api/v1/steganalysis/windows")
    def steganalysis_windows():
        uploaded_file = request.files.get("file")
        if uploaded_file is None:
            raise BadRequest("Brakuje pola 'file'.")
        raw_window = request.form.get("window")
        window = None
        if raw_window is not None and raw_window.strip() != "":
            try:
                window = int(raw_window)
            except ValueError as exc:
                raise BadRequest("Pole 'window' musi być dodatnią liczbą całkowitą.") from exc
        return jsonify(analyze_stego_windows(uploaded_file.read(), window=window))

    @app.get("/api/v1/openapi.json")
    def openapi_json():
        return jsonify(build_openapi_spec())

    @app.get("/api/v1/swagger")
    def swagger_ui():
        html = """
        <!doctype html>
        <html lang="pl">
          <head>
            <meta charset="utf-8" />
            <title>Steganografia API</title>
            <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css" />
            <style>
              body { margin: 0; background: #f7f9fc; }
              #swagger-ui { max-width: 1200px; margin: 20px auto; }
            </style>
          </head>
          <body>
            <div id="swagger-ui"></div>
            <script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
            <script>
              window.onload = () => {
                SwaggerUIBundle({
                  url: '/api/v1/openapi.json',
                  dom_id: '#swagger-ui',
                  deepLinking: true,
                  presets: [SwaggerUIBundle.presets.apis, SwaggerUIBundle.SupportedSubmitMethods]
                });
              };
            </script>
          </body>
        </html>
        """
        return html

    def _method_options(method) -> dict[str, Any]:
        options: dict[str, Any] = {}
        for option_name, option in method.metadata.options.items():
            value = request.form.get(option_name)
            if value is not None:
                options[option_name] = value
        return options

    def _register_method_routes(method_name: str) -> None:
        method = _resolve_method(method_name)
        input_format = (
            method.metadata.input_formats[0]
            if method.metadata.input_formats
            else "png"
        )
        output_format = method.metadata.output_format
        route_prefix = f"/api/v1/{method_name}"

        for operation_name in ("capacity", "embed", "extract"):
            unsupported_path = f"{route_prefix}/{operation_name}"

            @app.route(
                unsupported_path,
                methods=["GET", "PUT", "PATCH", "DELETE"],
                endpoint=f"{method_name}_{operation_name}_unsupported",
            )
            def unsupported_method(operation_name=operation_name):
                raise MethodNotAllowed(
                    valid_methods=["POST"],
                    description=f"Endpoint wymaga metody POST; operacja {operation_name} nie jest dostępna metodą HTTP żądania.",
                )

        @app.post(f"{route_prefix}/capacity", endpoint=f"{method_name}_capacity")
        def capacity(method=method, method_name=method_name):
            cover = _read_method_input(request.files.get("file"), input_format, cover=True)
            stats = method.capacity_bytes(cover, **_method_options(method))
            return jsonify({
                "method": method_name,
                "format": input_format.upper(),
                "output_format": output_format.upper(),
                "capacity_bytes": stats["capacity_bytes"],
                "payload_capacity_bytes": stats["payload_capacity_bytes"],
            })

        @app.post(f"/api/v1/{method_name}/embed", endpoint=f"{method_name}_embed")
        def embed(method=method, method_name=method_name):
            text = request.form.get("text")
            payload_file = request.files.get("payload_file")
            if payload_file is not None and text is not None:
                raise BadRequest("Podaj dokładnie jedno z pól 'text' lub 'payload_file'.")
            if payload_file is None and text is None:
                raise BadRequest("Brakuje pola 'text'.")
            cover = _read_method_input(request.files.get("file"), input_format, cover=True)
            if payload_file is not None:
                filename = payload_file.filename
                if not filename:
                    raise BadRequest("Plik payload_file musi mieć nazwę.")
                payload_data = payload_file.read()
                payload = encode_file_payload(
                    filename,
                    payload_file.mimetype or "application/octet-stream",
                    payload_data,
                )
                encoded = method.embed_bytes(cover, payload, **_method_options(method))
                result = {
                    "success": True,
                    "method": method_name,
                    "format": output_format.upper(),
                    "image_base64": base64.b64encode(encoded.data).decode("ascii"),
                    "payload_type": "file",
                    "payload_filename": filename.replace("\\", "/").rsplit("/", 1)[-1],
                    "payload_length_bytes": len(payload_data),
                }
            elif text is not None:
                encoded = method.embed_bytes(cover, text, **_method_options(method))
                result = {
                    "success": True,
                    "method": method_name,
                    "format": output_format.upper(),
                    "image_base64": base64.b64encode(encoded.data).decode("ascii"),
                    "payload_length_chars": len(text),
                }
            else:
                raise BadRequest("Podaj dokładnie jedno z pól 'text' lub 'payload_file'.")
            return jsonify(result)

        @app.post(f"/api/v1/{method_name}/extract", endpoint=f"{method_name}_extract")
        def extract(method=method, method_name=method_name):
            payload_type = request.form.get("payload_type", "text")
            if payload_type not in {"text", "file"}:
                raise BadRequest("Pole 'payload_type' musi mieć wartość 'text' lub 'file'.")
            uploaded_file = request.files.get("file")
            if uploaded_file is None:
                raise BadRequest("Brakuje pola 'file'.")
            encoded = _read_method_input(uploaded_file, output_format)
            if payload_type == "file":
                payload = method.extract_payload_bytes(encoded, **_method_options(method))
                filename, content_type, file_data = decode_file_payload(payload)
                return jsonify({
                    "success": True,
                    "method": method_name,
                    "payload_type": "file",
                    "filename": filename,
                    "content_type": content_type,
                    "file_base64": base64.b64encode(file_data).decode("ascii"),
                    "payload_length_bytes": len(file_data),
                })
            text = method.extract_bytes(encoded, **_method_options(method))
            return jsonify({
                "success": True,
                "method": method_name,
                "text": text,
                "length_chars": len(text),
                "encoding": "utf-8",
            })

    for registered_method_name in METHOD_REGISTRY.names():
        _register_method_routes(registered_method_name)

    return app


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Uruchom serwer deweloperski z opcjonalnym konfigurowaniem hosta, portu i frontendu."""
    parser = argparse.ArgumentParser(description="Uruchom Flask API z zintegrowanym frontendem steganografii.")
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"), help="Host nasłuchu (domyślnie 0.0.0.0).")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "5000")), help="Port nasłuchu (domyślnie 5000).")
    parser.add_argument(
        "--frontend-dir",
        type=Path,
        default=FRONTEND_DIR,
        help="Katalog ze statycznym frontendem do podania przez Flask.",
    )
    parser.add_argument("--debug", action="store_true", help="Włącz debug mode Flask.")
    args = parser.parse_args(argv)

    app = create_app(args.frontend_dir)
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
