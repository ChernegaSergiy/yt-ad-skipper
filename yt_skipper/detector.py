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


class SkipButtonDetector:
    """Multi-scale OpenCV template matcher across one or more PNG button templates."""

    def __init__(
        self,
        templates_dir: Path | str = Path("assets"),
        threshold: float = 0.75,
        scales: tuple[float, ...] = DEFAULT_SCALES,
    ) -> None:
        self.templates_dir = Path(templates_dir)
        self.threshold = float(threshold)
        self.scales = tuple(scales)
        self._templates = self._load_templates(self.templates_dir)

    @property
    def template_names(self) -> list[str]:
        """Return loaded template identifiers."""
        return [name for name, _, _ in self._templates]

    @staticmethod
    def _load_templates(
        templates_dir: Path,
    ) -> list[tuple[str, np.ndarray, np.ndarray | None]]:
        if not templates_dir.is_dir():
            raise FileNotFoundError(f"Templates directory not found: {templates_dir}")

        loaded: list[tuple[str, np.ndarray, np.ndarray | None]] = []
        for path in sorted(templates_dir.glob("*.png")):
            raw = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if raw is None:
                continue
            if raw.ndim == 3 and raw.shape[2] == 4:
                gray_tmpl = cv2.cvtColor(raw[:, :, :3], cv2.COLOR_BGR2GRAY)
                mask: np.ndarray | None = np.where(raw[:, :, 3] >= 128, 255, 0).astype(np.uint8)
                if mask.max() == 0:
                    mask = None
            else:
                gray_tmpl = _to_grayscale(raw)
                mask = None
            loaded.append((path.stem, gray_tmpl, mask))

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

        for name, tmpl, mask in self._templates:
            th, tw = tmpl.shape[:2]
            for scale in self.scales:
                sw = max(8, int(round(tw * scale)))
                sh = max(8, int(round(th * scale)))
                if sw >= frame_w or sh >= frame_h:
                    continue

                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                scaled = tmpl if scale == 1.0 else cv2.resize(tmpl, (sw, sh), interpolation=interp)

                if mask is not None:
                    scaled_mask = (
                        mask
                        if scale == 1.0
                        else cv2.resize(mask, (sw, sh), interpolation=cv2.INTER_NEAREST)
                    )
                    res = cv2.matchTemplate(
                        gray, scaled, cv2.TM_CCOEFF_NORMED, mask=scaled_mask
                    )
                else:
                    res = cv2.matchTemplate(gray, scaled, cv2.TM_CCOEFF_NORMED)

                res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)
                _, max_val, _, max_loc = cv2.minMaxLoc(res)
                if max_val > best_conf:
                    best_conf = float(max_val)
                    bbox = (max_loc[0], max_loc[1], sw, sh)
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
            bbox=bbox,
        )
