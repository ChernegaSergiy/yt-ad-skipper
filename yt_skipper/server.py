"""Stdlib HTTP control server wired to OpenCV detector, clicker, and mDNS."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
from typing import Any

from yt_skipper import __version__
from yt_skipper.capture import ScreenCapturer
from yt_skipper.clicker import MouseClicker
from yt_skipper.detector import DetectionResult, SkipButtonDetector
from yt_skipper.mdns import MDNSAdvertiser


class SkipperController:
    """Thread-safe coordinator executing capture -> OpenCV detect -> click."""

    def __init__(
        self,
        detector: SkipButtonDetector,
        capturer: ScreenCapturer,
        clicker: MouseClicker,
        mdns: MDNSAdvertiser | None = None,
    ) -> None:
        self.detector = detector
        self.capturer = capturer
        self.clicker = clicker
        self.mdns = mdns
        self._lock = threading.Lock()
        self.last_result: DetectionResult | None = None
        self.skip_count = 0

    def status(self) -> dict[str, Any]:
        """Return daemon configuration, backends, mDNS state, and last detection."""
        return {
            "version": __version__,
            "templates": self.detector.template_names,
            "threshold": self.detector.threshold,
            "capture_backend": self.capturer.active_backend,
            "click_backend": self.clicker.active_backend,
            "dry_run": self.clicker.dry_run,
            "skip_count": self.skip_count,
            "mdns": self.mdns.info() if self.mdns is not None else None,
            "last_result": self.last_result.to_dict() if self.last_result is not None else None,
        }

    def trigger_skip(self) -> tuple[int, dict[str, Any]]:
        """Capture screen, locate Skip button with OpenCV, and click if matched."""
        with self._lock:
            try:
                frame = self.capturer.capture()
                result = self.detector.detect(frame)
                self.last_result = result
            except Exception as exc:
                return (
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"ok": False, "error": str(exc)},
                )

            if not result.found or result.x is None or result.y is None:
                return (
                    HTTPStatus.NOT_FOUND,
                    {
                        "ok": False,
                        "reason": "skip_button_not_found",
                        "detection": result.to_dict(),
                    },
                )

            try:
                used_backend = self.clicker.click(result.x, result.y)
            except Exception as exc:
                return (
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": str(exc),
                        "detection": result.to_dict(),
                    },
                )

            self.skip_count += 1
            return (
                HTTPStatus.OK,
                {
                    "ok": True,
                    "clicked": not self.clicker.dry_run,
                    "dry_run": self.clicker.dry_run,
                    "click_backend": used_backend,
                    "detection": result.to_dict(),
                },
            )


class SkipperHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer holding a reference to SkipperController."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        controller: SkipperController,
        quiet: bool = False,
    ) -> None:
        self.controller = controller
        self.quiet = quiet
        super().__init__(server_address, SkipperRequestHandler)


class DualStackSkipperHTTPServer(SkipperHTTPServer):
    """Dual-stack IPv6+IPv4 HTTP server accepting both IPv4 and IPv6 mDNS clients."""

    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            pass
        super().server_bind()


class SkipperRequestHandler(BaseHTTPRequestHandler):
    """JSON HTTP handler for LAN / mDNS remote control clients."""

    server: SkipperHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        if not self.server.quiet:
            super().log_message(format, *args)

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        ctrl = self.server.controller

        if path == "/":
            self._send_json(
                HTTPStatus.OK,
                {
                    "service": "yt-ad-skipper",
                    "version": __version__,
                    "endpoints": {
                        "health": "GET /health",
                        "status": "GET /status",
                        "skip": "POST /skip",
                    },
                    "mdns": ctrl.mdns.info() if ctrl.mdns is not None else None,
                },
            )
            return

        if path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if path == "/status":
            self._send_json(HTTPStatus.OK, ctrl.status())
            return

        if path == "/skip":
            code, payload = ctrl.trigger_skip()
            self._send_json(code, payload)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {path}"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/skip":
            code, payload = self.server.controller.trigger_skip()
            self._send_json(code, payload)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {path}"})


def create_server(
    host: str,
    port: int,
    controller: SkipperController,
    quiet: bool = False,
) -> SkipperHTTPServer:
    """Create configured ThreadingHTTPServer bound to host:port (dual-stack on wildcard)."""
    target_port = int(port)
    if host in ("", "0.0.0.0", "::") and socket.has_ipv6:
        try:
            return DualStackSkipperHTTPServer(("::", target_port), controller=controller, quiet=quiet)
        except OSError:
            return SkipperHTTPServer(("0.0.0.0", target_port), controller=controller, quiet=quiet)
    if ":" in host:
        return DualStackSkipperHTTPServer((host, target_port), controller=controller, quiet=quiet)
    return SkipperHTTPServer((host, target_port), controller=controller, quiet=quiet)
