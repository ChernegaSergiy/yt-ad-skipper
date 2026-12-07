"""Cross-backend screen capture module (Wayland, X11, and static file)."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import cv2
import numpy as np


def detect_session_type() -> str:
    """Detect current desktop session type ('wayland', 'x11', or 'unknown')."""
    session = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if session in ("wayland", "x11"):
        return session
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


class ScreenCapturer:
    """Capture desktop screenshots as BGR NumPy arrays across Linux backends."""

    VALID_BACKENDS = (
        "auto",
        "file",
        "gnome-dbus",
        "grim",
        "gnome-screenshot",
        "mss",
        "pil",
    )

    def __init__(self, backend: str = "auto", image_path: Path | str | None = None) -> None:
        if backend not in self.VALID_BACKENDS:
            raise ValueError(f"Unsupported capture backend: {backend}")
        self.requested_backend = backend
        self.image_path = Path(image_path) if image_path else None
        self.active_backend = self._resolve_backend(backend, self.image_path)

    @classmethod
    def _resolve_backend(cls, backend: str, image_path: Path | None) -> str:
        if image_path is not None or backend == "file":
            return "file"
        if backend != "auto":
            return backend

        session = detect_session_type()
        if session == "wayland":
            if shutil.which("grim"):
                return "grim"
            if shutil.which("gdbus"):
                return "gnome-dbus"
            if shutil.which("gnome-screenshot"):
                return "gnome-screenshot"
        else:
            if _has_module("mss"):
                return "mss"
            if _has_module("PIL"):
                return "pil"
            if shutil.which("gnome-screenshot"):
                return "gnome-screenshot"
            if shutil.which("gdbus"):
                return "gnome-dbus"
        return "unavailable"

    def capture(self) -> np.ndarray:
        """Capture current frame and return OpenCV BGR array."""
        backend = self.active_backend
        if backend == "file":
            if self.image_path is None:
                raise RuntimeError("Capture backend 'file' requires image_path.")
            frame = cv2.imread(str(self.image_path), cv2.IMREAD_COLOR)
            if frame is None:
                raise RuntimeError(f"Could not read image file: {self.image_path}")
            return frame

        if backend == "mss":
            import mss  # type: ignore

            with mss.mss() as sct:
                monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = np.array(sct.grab(monitor))
                return cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)

        if backend == "pil":
            from PIL import ImageGrab

            img = ImageGrab.grab()
            return cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)

        if backend in ("gnome-dbus", "grim", "gnome-screenshot"):
            return self._capture_via_subprocess(backend)

        raise RuntimeError(
            "No screen capture backend available. Install 'grim', 'gnome-screenshot', "
            "'mss', or run on GNOME Shell with 'gdbus' / pass '--once-image'."
        )

    @staticmethod
    def _capture_via_subprocess(backend: str) -> np.ndarray:
        with tempfile.NamedTemporaryFile(prefix="yt_skip_shot_", suffix=".png", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        try:
            if backend == "gnome-dbus":
                cmd = [
                    "gdbus",
                    "call",
                    "--session",
                    "--dest",
                    "org.gnome.Shell.Screenshot",
                    "--object-path",
                    "/org/gnome/Shell/Screenshot",
                    "--method",
                    "org.gnome.Shell.Screenshot.Screenshot",
                    "false",
                    "false",
                    str(tmp_path),
                ]
            elif backend == "grim":
                cmd = ["grim", str(tmp_path)]
            else:
                cmd = ["gnome-screenshot", "-f", str(tmp_path)]

            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
                detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
                raise RuntimeError(f"Screenshot backend '{backend}' failed: {detail}")

            frame = cv2.imread(str(tmp_path), cv2.IMREAD_COLOR)
            if frame is None:
                raise RuntimeError(f"Failed to decode screenshot captured by '{backend}'.")
            return frame
        finally:
            tmp_path.unlink(missing_ok=True)
