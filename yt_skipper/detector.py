"""OpenCV multi-scale template detector for YouTube Skip buttons."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


DEFAULT_SCALES: tuple[float, ...] = (0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.4)


@dataclass(frozen=True)
class DetectionResult:
    """Result of scanning a screen frame for a Skip button template."""

    found: bool
    x: int | None = None
    y: int | None = None
    confidence: float = 0.0
    template: str | None = None
    scale: float | None = None
    bbox: tuple[int, int, int, int] | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize result for JSON HTTP responses and CLI output."""
        return {
            "found": self.found,
            "x": self.x,
            "y": self.y,
            "confidence": round(self.confidence, 4),
            "template": self.template,
            "scale": self.scale,
            "bbox": list(self.bbox) if self.bbox is not None else None,
        }


def _to_grayscale(frame: np.ndarray) -> np.ndarray:
    """Normalize input frame (2D gray, 3ch BGR, or 4ch BGRA) to uint8 grayscale."""
    if frame.ndim == 2:
        return frame
    if frame.shape[2] == 4:
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def _crop_inset(gray: np.ndarray, inset: int) -> tuple[np.ndarray, int]:
    """Trim rounded outer pill border pixels so video corners don't hurt matching."""
    h, w = gray.shape[:2]
    safe_inset = min(max(inset, 0), max(0, (h - 8) // 2), max(0, (w - 8) // 2))
    if safe_inset == 0:
        return gray, 0
    return gray[safe_inset : h - safe_inset, safe_inset : w - safe_inset], safe_inset


class SkipButtonDetector:
    """Multi-scale OpenCV template matcher across one or more PNG button templates."""

    def __init__(
        self,
        templates_dir: Path | str = Path("assets"),
        threshold: float = 0.75,
        scales: tuple[float, ...] = DEFAULT_SCALES,
        inset: int = 4,
    ) -> None:
        self.templates_dir = Path(templates_dir)
        self.threshold = float(threshold)
        self.scales = tuple(scales)
        self.inset = int(inset)
        self._templates = self._load_templates(self.templates_dir, self.inset)

    @property
    def template_names(self) -> list[str]:
        """Return loaded template identifiers."""
        return [name for name, _, _, _ in self._templates]

    @staticmethod
    def _load_templates(
        templates_dir: Path, inset: int
    ) -> list[tuple[str, np.ndarray, tuple[int, int], int]]:
        if not templates_dir.is_dir():
            raise FileNotFoundError(f"Templates directory not found: {templates_dir}")

        loaded: list[tuple[str, np.ndarray, tuple[int, int], int]] = []
        for path in sorted(templates_dir.glob("*.png")):
            raw = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if raw is None:
                continue
            trimmed, used_inset = _crop_inset(raw, inset)
            loaded.append((path.stem, trimmed, (raw.shape[1], raw.shape[0]), used_inset))

        if not loaded:
            raise FileNotFoundError(f"No readable PNG templates found in {templates_dir}")
        return loaded

    def detect(self, frame: np.ndarray) -> DetectionResult:
        """Find best matching template position and scale on the given screen frame."""
        if frame is None or frame.size == 0:
            raise ValueError("Empty frame passed to SkipButtonDetector.detect()")

        gray = _to_grayscale(frame)
        frame_h, frame_w = gray.shape[:2]

        best_conf = -1.0
        best_match: tuple[str, float, tuple[int, int], tuple[int, int, int, int]] | None = None

        for name, tmpl, (orig_w, orig_h), used_inset in self._templates:
            th, tw = tmpl.shape[:2]
            for scale in self.scales:
                sw = max(8, int(round(tw * scale)))
                sh = max(8, int(round(th * scale)))
                if sw >= frame_w or sh >= frame_h:
                    continue

                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                scaled = tmpl if scale == 1.0 else cv2.resize(tmpl, (sw, sh), interpolation=interp)

                res = cv2.matchTemplate(gray, scaled, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(res)
                if max_val > best_conf:
                    best_conf = float(max_val)
                    pad = int(round(used_inset * scale))
                    full_w = int(round(orig_w * scale))
                    full_h = int(round(orig_h * scale))
                    bbox = (max(0, max_loc[0] - pad), max(0, max_loc[1] - pad), full_w, full_h)
                    center = (max_loc[0] + sw // 2, max_loc[1] + sh // 2)
                    best_match = (name, scale, center, bbox)

        if best_match is None:
            return DetectionResult(found=False, confidence=0.0)

        name, scale, (cx, cy), bbox = best_match
        return DetectionResult(
            found=best_conf >= self.threshold,
            x=cx,
            y=cy,
            confidence=max(0.0, best_conf),
            template=name,
            scale=scale,
            bbox=(bx, by, bw, bh),
        )
