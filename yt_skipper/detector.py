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


def _fill_transparent_with_mean(gray_tmpl: np.ndarray, mask: np.ndarray | None) -> np.ndarray:
    """Fill transparent pixels with the opaque mean so unmasked FFT ignores border pixels."""
    if mask is None:
        return gray_tmpl
    opaque = mask > 0
    if not np.any(opaque) or np.all(opaque):
        return gray_tmpl
    mean_val = int(round(float(gray_tmpl[opaque].mean())))
    return np.where(opaque, gray_tmpl, mean_val).astype(np.uint8)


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
        self._prepared = self._prepare_templates(self._templates, self.scales)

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

    @staticmethod
    def _prepare_templates(
        templates: list[tuple[str, np.ndarray, np.ndarray | None]],
        scales: tuple[float, ...],
    ) -> list[tuple[float, str, np.ndarray, np.ndarray | None, np.ndarray, np.ndarray]]:
        """Precompute scaled templates and 0.5x coarse FFT templates ordered closest to 1.0."""
        prepared: list[tuple[float, str, np.ndarray, np.ndarray | None, np.ndarray, np.ndarray]] = []
        ordered_scales = sorted(scales, key=lambda s: abs(s - 1.0))
        for scale in ordered_scales:
            for name, tmpl, mask in templates:
                th, tw = tmpl.shape[:2]
                sw = max(8, int(round(tw * scale)))
                sh = max(8, int(round(th * scale)))
                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                scaled = tmpl if scale == 1.0 else cv2.resize(tmpl, (sw, sh), interpolation=interp)
                scaled_mask = (
                    None
                    if mask is None
                    else (
                        mask
                        if scale == 1.0
                        else cv2.resize(mask, (sw, sh), interpolation=cv2.INTER_NEAREST)
                    )
                )
                filled = _fill_transparent_with_mean(scaled, scaled_mask)
                c_sw = max(8, int(round(sw * 0.5)))
                c_sh = max(8, int(round(sh * 0.5)))
                coarse_half = cv2.resize(filled, (c_sw, c_sh), interpolation=cv2.INTER_AREA)
                prepared.append((scale, name, scaled, scaled_mask, filled, coarse_half))
        return prepared

    def detect(self, frame: np.ndarray) -> DetectionResult:
        """Find best matching template position and scale on the given screen frame."""
        if frame is None or frame.size == 0:
            raise ValueError("Empty frame passed to SkipButtonDetector.detect()")

        gray = _to_grayscale(frame)
        frame_h, frame_w = gray.shape[:2]

        coarse_factor = 0.5 if frame_w >= 1200 and frame_h >= 600 else 1.0
        if coarse_factor < 1.0:
            search_gray = cv2.resize(
                gray,
                (int(round(frame_w * coarse_factor)), int(round(frame_h * coarse_factor))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            search_gray = gray
        search_h, search_w = search_gray.shape[:2]

        best_conf = -1.0
        best_match: tuple[str, float, tuple[int, int], tuple[int, int, int, int]] | None = None
        early_stop = max(self.threshold, 0.90)

        for scale, name, scaled, scaled_mask, filled, coarse_half in self._prepared:
            sh, sw = scaled.shape[:2]
            if sw >= frame_w or sh >= frame_h:
                continue

            search_tmpl = coarse_half if coarse_factor < 1.0 else filled
            c_sh, c_sw = search_tmpl.shape[:2]
            if c_sw >= search_w or c_sh >= search_h:
                continue

            res = cv2.matchTemplate(search_gray, search_tmpl, cv2.TM_CCOEFF_NORMED)
            res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)

            for _ in range(2):
                _, coarse_val, _, coarse_loc = cv2.minMaxLoc(res)
                if coarse_val < max(0.35, best_conf - 0.25):
                    break

                fx = int(round(coarse_loc[0] / coarse_factor))
                fy = int(round(coarse_loc[1] / coarse_factor))
                pad = 8
                x0 = max(0, fx - pad)
                y0 = max(0, fy - pad)
                x1 = min(frame_w, fx + sw + pad)
                y1 = min(frame_h, fy + sh + pad)
                roi = gray[y0:y1, x0:x1]

                if roi.shape[1] >= sw and roi.shape[0] >= sh:
                    if scaled_mask is not None:
                        mres = cv2.matchTemplate(
                            roi, scaled, cv2.TM_CCOEFF_NORMED, mask=scaled_mask
                        )
                    else:
                        mres = cv2.matchTemplate(roi, scaled, cv2.TM_CCOEFF_NORMED)
                    mres = np.nan_to_num(mres, nan=-1.0, posinf=-1.0, neginf=-1.0)
                    _, val, _, mloc = cv2.minMaxLoc(mres)
                    if val > best_conf:
                        best_conf = float(val)
                        lx = x0 + mloc[0]
                        ly = y0 + mloc[1]
                        bbox = (lx, ly, sw, sh)
                        center = (lx + sw // 2, ly + sh // 2)
                        best_match = (name, scale, center, bbox)
                        if best_conf >= early_stop:
                            return DetectionResult(
                                found=best_conf >= self.threshold,
                                x=center[0],
                                y=center[1],
                                confidence=max(0.0, best_conf),
                                template=name,
                                scale=scale,
                                bbox=bbox,
                            )

                supp_x0 = max(0, coarse_loc[0] - c_sw // 2)
                supp_y0 = max(0, coarse_loc[1] - c_sh // 2)
                supp_x1 = min(res.shape[1], coarse_loc[0] + c_sw // 2 + 1)
                supp_y1 = min(res.shape[0], coarse_loc[1] + c_sh // 2 + 1)
                res[supp_y0:supp_y1, supp_x0:supp_x1] = -1.0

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
