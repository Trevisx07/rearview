"""Finds moments that might be corrections. Free, no model calls, tuned for recall."""

from rearview.detection.detector import DetectionResult, detect
from rearview.detection.heuristics import HEURISTICS

__all__ = ["HEURISTICS", "DetectionResult", "detect"]
