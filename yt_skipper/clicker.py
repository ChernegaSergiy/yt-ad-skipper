"""Cross-backend mouse click controller (Wayland, X11, and dry-run)."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from typing import Any

from yt_skipper.capture import detect_session_type
from yt_skipper.portal import REMOTEDESKTOP_IFACE, is_portal_available


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


class MouseClicker:
    """Click target screen coordinates using Wayland or X11 input backends."""

    VALID_BACKENDS = ("auto", "portal", "dry-run", "ydotool", "dotool", "xdotool", "pyautogui")

    def __init__(
        self,
        backend: str = "auto",
        dry_run: bool = False,
        portal_session: Any | None = None,
    ) -> None:
        if backend not in self.VALID_BACKENDS:
            raise ValueError(f"Unsupported click backend: {backend}")
        self.requested_backend = backend
        self.dry_run = bool(dry_run)
        self._portal_session = portal_session
        self.active_backend = self._resolve_backend(
            backend, self.dry_run, portal_session=portal_session
        )

    @classmethod
    def _resolve_backend(
        cls,
        backend: str,
        dry_run: bool,
        portal_session: Any | None = None,
    ) -> str:
        if dry_run or backend == "dry-run":
            return "dry-run"
        if backend != "auto":
            return backend

        session = detect_session_type()
        if session == "wayland":
            if portal_session is not None or is_portal_available(REMOTEDESKTOP_IFACE):
                return "portal"
            if shutil.which("ydotool"):
                return "ydotool"
            if shutil.which("dotool"):
                return "dotool"
        else:
            if shutil.which("xdotool"):
                return "xdotool"
            if _has_module("pyautogui"):
                return "pyautogui"
        return "unavailable"

    def click(self, x: int, y: int) -> str:
        """Click at screen pixel coordinates (x, y) and return used backend name."""
        backend = self.active_backend
        ix, iy = int(x), int(y)

        if backend == "dry-run":
            return "dry-run"

        if backend == "portal":
            if self._portal_session is None:
                raise RuntimeError(
                    "MouseClicker 'portal' backend requires an active WaylandPortalSession."
                )
            self._portal_session.click(ix, iy)
            return "portal"

        if backend == "ydotool":
            move = subprocess.run(
                ["ydotool", "mousemove", "--absolute", "-x", str(ix), "-y", str(iy)],
                capture_output=True,
                text=True,
                check=False,
            )
            if move.returncode != 0:
                raise RuntimeError(f"ydotool mousemove failed: {move.stderr.strip()}")
            clk = subprocess.run(
                ["ydotool", "click", "0xC0"],
                capture_output=True,
                text=True,
                check=False,
            )
            if clk.returncode != 0:
                raise RuntimeError(f"ydotool click failed: {clk.stderr.strip()}")
            return "ydotool"

        if backend == "dotool":
            proc = subprocess.run(
                ["dotool"],
                input=f"mouseto {ix} {iy}\nclick left\n",
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"dotool click failed: {proc.stderr.strip()}")
            return "dotool"

        if backend == "xdotool":
            proc = subprocess.run(
                ["xdotool", "mousemove", str(ix), str(iy), "click", "1"],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"xdotool click failed: {proc.stderr.strip()}")
            return "xdotool"

        if backend == "pyautogui":
            import pyautogui  # type: ignore

            pyautogui.click(ix, iy)
            return "pyautogui"

        session = detect_session_type()
        hint = (
            "Install 'ydotool' or 'dotool' for Wayland clicks (e.g. `sudo dnf install ydotool`), "
            if session == "wayland"
            else "Install 'xdotool' or 'pyautogui' for X11 clicks, "
        )
        raise RuntimeError(f"No mouse click backend available. {hint}or pass --dry-run.")
