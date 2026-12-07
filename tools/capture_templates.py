#!/usr/bin/env python3
"""Render and crop clean YouTube Skip button templates via a headless browser."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import quote

import numpy as np
from PIL import Image


BUTTON_SPECS: tuple[tuple[str, str], ...] = (
    ("skip_uk.png", "Пропустити"),
    ("skip_en.png", "Skip"),
)

BG_RGB = (32, 32, 32)  # #202020 neutral backdrop without video noise


def build_template_html(label: str) -> str:
    """Build minimal HTML matching YouTube's modern .ytp-skip-ad-button pill."""
    escaped = (
        label.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f"""<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="utf-8">
<style>
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: 420px;
    height: 160px;
    background: #202020;
    overflow: hidden;
  }}
  .stage {{
    position: relative;
    width: 420px;
    height: 160px;
    background: #202020;
  }}
  .ytp-skip-ad-button {{
    position: absolute;
    top: 40px;
    left: 40px;
    height: 40px;
    padding: 0 14px 0 18px;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(0, 0, 0, 0.72);
    border: 1px solid rgba(255, 255, 255, 0.28);
    border-radius: 24px;
    color: #ffffff;
    font-family: Roboto, "Noto Sans", Arial, sans-serif;
    font-size: 16px;
    font-weight: 500;
    line-height: 1;
    letter-spacing: 0.2px;
    white-space: nowrap;
  }}
  .ytp-skip-ad-button svg {{
    width: 22px;
    height: 22px;
    display: block;
    fill: #ffffff;
    flex-shrink: 0;
  }}
</style>
</head>
<body>
  <div class="stage">
    <button class="ytp-skip-ad-button" type="button">
      <span>{escaped}</span>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"></path>
      </svg>
    </button>
  </div>
</body>
</html>
"""


def _resolve_browsers(choice: str) -> list[tuple[str, str]]:
    """Return available headless browsers in preferred execution order."""
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    firefox = shutil.which("firefox")
    candidates: list[tuple[str, str]] = []
    if choice in ("auto", "chrome") and chrome:
        candidates.append(("chrome", chrome))
    if choice in ("auto", "firefox") and firefox:
        candidates.append(("firefox", firefox))
    if not candidates:
        raise RuntimeError(
            "No supported headless browser found (expected google-chrome or firefox)."
        )
    return candidates


def _run_screenshot(kind: str, binary: str, html_path: Path, png_path: Path) -> bool:
    """Invoke browser headless screenshot and return True if PNG was written."""
    file_url = f"file://{quote(str(html_path.resolve()))}"
    if kind == "chrome":
        cmd = [
            binary,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            "--window-size=420,160",
            f"--screenshot={png_path}",
            file_url,
        ]
    else:
        cmd = [
            binary,
            "--headless",
            "--window-size",
            "420,160",
            "--screenshot",
            str(png_path),
            file_url,
        ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode == 0 and png_path.is_file() and png_path.stat().st_size > 0


def crop_button_image(raw_png: Path, out_png: Path) -> tuple[int, int]:
    """Crop screenshot tightly around non-background pixels and save PNG."""
    with Image.open(raw_png) as img:
        rgb = img.convert("RGB")
        arr = np.asarray(rgb, dtype=np.int16)
        bg = np.array(BG_RGB, dtype=np.int16)
        mask = np.any(np.abs(arr - bg) > 4, axis=2)
        ys, xs = np.where(mask)
        if xs.size == 0 or ys.size == 0:
            raise RuntimeError(f"Rendered button not found inside {raw_png}")
        box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        cropped = rgb.crop(box)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(out_png, format="PNG")
        return cropped.size


def capture_all(out_dir: Path, browser: str = "auto") -> list[tuple[Path, tuple[int, int], str]]:
    """Capture all configured YouTube Skip button templates."""
    browsers = _resolve_browsers(browser)
    results: list[tuple[Path, tuple[int, int], str]] = []

    with tempfile.TemporaryDirectory(prefix="yt_skip_tpl_") as tmp_str:
        tmp_dir = Path(tmp_str)
        for filename, label in BUTTON_SPECS:
            html_path = tmp_dir / f"{Path(filename).stem}.html"
            raw_png = tmp_dir / f"{Path(filename).stem}_raw.png"
            html_path.write_text(build_template_html(label), encoding="utf-8")

            used_browser: str | None = None
            for kind, binary in browsers:
                if raw_png.exists():
                    raw_png.unlink()
                if _run_screenshot(kind, binary, html_path, raw_png):
                    used_browser = kind
                    break
            if used_browser is None:
                raise RuntimeError(f"All headless browsers failed to render {filename}.")

            out_path = out_dir / filename
            size = crop_button_image(raw_png, out_path)
            results.append((out_path, size, used_browser))

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("assets"),
        help="Directory where cropped PNG templates will be saved.",
    )
    parser.add_argument(
        "--browser",
        choices=("auto", "chrome", "firefox"),
        default="auto",
        help="Headless browser engine to render HTML templates.",
    )
    args = parser.parse_args()

    for path, size, engine in capture_all(args.out_dir, browser=args.browser):
        print(f"Captured {path} ({size[0]}x{size[1]}) via {engine}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
