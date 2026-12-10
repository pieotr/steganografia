"""Statystyczna steganaliza bez zależności od CLI, API i interfejsu graficznego."""

from .probability import (
    StegoAnalysisError, UnsupportedStegoImageError,
    estimate_stego_probability, analyze_stego_probability,
)
from .chi_square import chi_square_analysis
from .windowed import analyze_stego_windows
from .histograms import dct_histogram_report
from .detector import (
    calibrate_dct_histogram_detector,
    calibrate_histogram_detector,
    dct_histogram_detection,
    hellinger_distance,
    histogram_detection,
)

__all__ = [
    "StegoAnalysisError", "UnsupportedStegoImageError",
    "estimate_stego_probability", "analyze_stego_probability",
    "analyze_stego_windows",
    "chi_square_analysis", "dct_histogram_report",
    "hellinger_distance", "calibrate_histogram_detector", "histogram_detection",
    "calibrate_dct_histogram_detector", "dct_histogram_detection",
]
