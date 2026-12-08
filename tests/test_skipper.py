"""Unit and integration tests for yt_skipper detector, mDNS, and HTTP server."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import socket
import struct
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import cv2
import numpy as np

import main as skipper_cli
from yt_skipper.capture import ScreenCapturer
from yt_skipper.clicker import MouseClicker
from yt_skipper.detector import SkipButtonDetector
from yt_skipper.mdns import (
    MDNSAdvertiser,
    SERVICE_TYPE_LOCAL,
    build_mdns_announcement,
    encode_dns_name,
    encode_txt_records,
)
from yt_skipper.portal import SCREENCAST_IFACE, extract_bgr_frame, scale_coordinates
from yt_skipper.server import (
    DualStackSkipperHTTPServer,
    SkipperController,
    create_server,
)


REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"


def make_synthetic_frame(seed: int = 42, bright: bool = True) -> np.ndarray:
    """Create a realistic textured 1280x720 BGR video-like frame."""
    rng = np.random.default_rng(seed)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    x_grad = np.linspace(0, 255 if bright else 90, 1280, dtype=np.uint8)
    y_grad = np.linspace(20, 210 if bright else 70, 720, dtype=np.uint8)
    frame[:, :, 0] = x_grad[None, :]
    frame[:, :, 1] = y_grad[:, None]
    frame[:, :, 2] = (x_grad[None, :] // 2 + y_grad[:, None] // 2).astype(np.uint8)
    noise = rng.integers(-18, 19, size=frame.shape, dtype=np.int16)
    return np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)


def composite_translucent_button(
    frame: np.ndarray,
    tmpl_path: Path,
    top_left: tuple[int, int],
    scale: float = 1.0,
    bg_alpha: float = 0.72,
) -> tuple[np.ndarray, tuple[int, int]]:
    """Overlay template semi-transparently over frame and return expected center."""
    out = frame.copy()
    tmpl = cv2.imread(str(tmpl_path), cv2.IMREAD_UNCHANGED)
    if scale != 1.0:
        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        tmpl = cv2.resize(
            tmpl,
            (int(round(tmpl.shape[1] * scale)), int(round(tmpl.shape[0] * scale))),
            interpolation=interp,
        )

    th, tw = tmpl.shape[:2]
    x0, y0 = top_left
    roi = out[y0 : y0 + th, x0 : x0 + tw].astype(np.float32)

    if tmpl.ndim == 3 and tmpl.shape[2] == 4:
        bgr = tmpl[:, :, :3].astype(np.float32)
        alpha = (tmpl[:, :, 3:4].astype(np.float32)) / 255.0
    else:
        bgr = tmpl.astype(np.float32)
        luma = bgr.mean(axis=2, keepdims=True)
        alpha = np.where(luma > 130.0, 0.95, bg_alpha).astype(np.float32)

    blended = alpha * bgr + (1.0 - alpha) * roi
    out[y0 : y0 + th, x0 : x0 + tw] = np.clip(blended, 0, 255).astype(np.uint8)
    return out, (x0 + tw // 2, y0 + th // 2)


class _StubCapturer:
    """Deterministic ScreenCapturer stand-in for HTTP server tests."""

    def __init__(self, frame: np.ndarray) -> None:
        self.frame = frame
        self.active_backend = "stub"

    def capture(self) -> np.ndarray:
        return self.frame


class SkipButtonDetectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.detector = SkipButtonDetector(templates_dir=ASSETS_DIR, threshold=0.75)

    def test_detects_ukrainian_and_english_across_scales_and_backgrounds(self) -> None:
        cases = [
            ("skip_uk.png", 1.0, True, (980, 580)),
            ("skip_uk.png", 1.25, False, (920, 560)),
            ("skip_en.png", 0.8, True, (1040, 600)),
            ("skip_en.png", 1.0, False, (1010, 575)),
        ]
        for filename, scale, bright, top_left in cases:
            with self.subTest(filename=filename, scale=scale, bright=bright):
                base = make_synthetic_frame(seed=int(scale * 100), bright=bright)
                frame, (exp_x, exp_y) = composite_translucent_button(
                    base, ASSETS_DIR / filename, top_left=top_left, scale=scale
                )
                res = self.detector.detect(frame)
                self.assertTrue(res.found, f"Expected match for {filename} at scale {scale}")
                self.assertEqual(res.template, Path(filename).stem)
                self.assertGreaterEqual(res.confidence, 0.75)
                self.assertIsNotNone(res.x)
                self.assertIsNotNone(res.y)
                self.assertLessEqual(abs((res.x or 0) - exp_x), 4)
                self.assertLessEqual(abs((res.y or 0) - exp_y), 4)

    def test_returns_not_found_on_blank_video_frame(self) -> None:
        frame = make_synthetic_frame(seed=7, bright=True)
        res = self.detector.detect(frame)
        self.assertFalse(res.found)

    def test_templates_have_transparent_rgba_corners(self) -> None:
        for name in ("skip_uk.png", "skip_en.png"):
            with self.subTest(template=name):
                im = cv2.imread(str(ASSETS_DIR / name), cv2.IMREAD_UNCHANGED)
                self.assertIsNotNone(im)
                self.assertEqual(im.ndim, 3)
                self.assertEqual(im.shape[2], 4)
                alpha = im[:, :, 3]
                self.assertEqual(
                    [int(alpha[0, 0]), int(alpha[0, -1]), int(alpha[-1, 0]), int(alpha[-1, -1])],
                    [0, 0, 0, 0],
                )
                self.assertEqual(int(alpha.max()), 255)

    def test_detects_button_over_pure_white_background(self) -> None:
        white_bg = np.full((720, 1280, 3), 255, dtype=np.uint8)
        frame, (exp_x, exp_y) = composite_translucent_button(
            white_bg, ASSETS_DIR / "skip_uk.png", top_left=(900, 540), scale=1.0
        )
        res = self.detector.detect(frame)
        self.assertTrue(res.found)
        self.assertEqual(res.template, "skip_uk")
        self.assertGreaterEqual(res.confidence, 0.75)
        self.assertLessEqual(abs((res.x or 0) - exp_x), 2)
        self.assertLessEqual(abs((res.y or 0) - exp_y), 2)

    def test_flat_solid_frame_does_not_produce_nan_or_false_positive(self) -> None:
        for value in (0, 255):
            with self.subTest(pixel_value=value):
                solid = np.full((360, 640, 3), value, dtype=np.uint8)
                res = self.detector.detect(solid)
                self.assertFalse(res.found)
                self.assertTrue(math.isfinite(res.confidence))


class MDNSPacketTests(unittest.TestCase):
    def test_encode_dns_name_and_txt(self) -> None:
        encoded = encode_dns_name(SERVICE_TYPE_LOCAL)
        self.assertEqual(encoded, b"\x08_yt-skip\x04_tcp\x05local\x00")

        txt = encode_txt_records({"path": "/skip"})
        self.assertEqual(txt, b"\x0apath=/skip")

    def test_build_mdns_announcement_wire_layout(self) -> None:
        pkt = build_mdns_announcement(
            service_name="laptop-yt",
            service_type="_yt-skip._tcp",
            hostname="fedora-box",
            ip_address="192.168.1.42",
            port=8765,
            txt={"path": "/skip", "transport": "http"},
        )
        txid, flags, qdcount, ancount, nscount, arcount = struct.unpack("!HHHHHH", pkt[:12])
        self.assertEqual(txid, 0)
        self.assertEqual(flags, 0x8400)
        self.assertEqual((qdcount, nscount, arcount), (0, 0, 0))
        self.assertEqual(ancount, 4)
        self.assertIn(b"laptop-yt", pkt)
        self.assertIn(b"_yt-skip", pkt)
        self.assertIn(b"path=/skip", pkt)
        self.assertIn(struct.pack("!H", 8765), pkt)
        self.assertIn(socket.inet_aton("192.168.1.42"), pkt)


class HTTPServerTests(unittest.TestCase):
    def test_health_status_and_skip_endpoints(self) -> None:
        frame, (exp_x, exp_y) = composite_translucent_button(
            make_synthetic_frame(seed=99, bright=True),
            ASSETS_DIR / "skip_uk.png",
            top_left=(950, 560),
            scale=1.0,
        )
        stub_capturer = _StubCapturer(frame)
        detector = SkipButtonDetector(templates_dir=ASSETS_DIR, threshold=0.75)
        clicker = MouseClicker(dry_run=True)
        mdns = MDNSAdvertiser(
            service_name="test-skipper",
            port=8765,
            backend="none",
            ip_address="127.0.0.1",
        )
        ctrl = SkipperController(
            detector=detector,
            capturer=stub_capturer,  # type: ignore[arg-type]
            clicker=clicker,
            mdns=mdns,
        )
        srv = create_server("127.0.0.1", 0, controller=ctrl, quiet=True)
        port = srv.server_port
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        try:
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read()), {"status": "ok"})

            with urlopen(f"http://127.0.0.1:{port}/status", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                status = json.loads(resp.read())
                self.assertIn("skip_uk", status["templates"])
                self.assertEqual(status["mdns"]["service_name"], "test-skipper")

            req = Request(f"http://127.0.0.1:{port}/skip", method="POST", data=b"")
            with urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read())
                self.assertTrue(body["ok"])
                self.assertTrue(body["dry_run"])
                self.assertLessEqual(abs(body["detection"]["x"] - exp_x), 4)
                self.assertLessEqual(abs(body["detection"]["y"] - exp_y), 4)

            stub_capturer.frame = make_synthetic_frame(seed=100, bright=False)
            req_miss = Request(f"http://127.0.0.1:{port}/skip", method="POST", data=b"")
            with self.assertRaises(HTTPError) as ctx:
                urlopen(req_miss, timeout=3)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_default_cli_port_zero_binds_and_advertises_actual_port(self) -> None:
        args = skipper_cli.build_parser().parse_args([])
        self.assertEqual(args.port, 0)

        detector = SkipButtonDetector(templates_dir=ASSETS_DIR, threshold=0.75)
        stub_capturer = _StubCapturer(make_synthetic_frame(seed=11, bright=False))
        ctrl = SkipperController(
            detector=detector,
            capturer=stub_capturer,  # type: ignore[arg-type]
            clicker=MouseClicker(dry_run=True),
        )
        srv = create_server("127.0.0.1", args.port, controller=ctrl, quiet=True)
        try:
            bound_port = srv.server_port
            self.assertGreater(bound_port, 0)
            mdns = MDNSAdvertiser(
                service_name="ephemeral-test",
                port=bound_port,
                backend="none",
                ip_address="127.0.0.1",
            )
            ctrl.mdns = mdns
            self.assertEqual(ctrl.status()["mdns"]["port"], bound_port)
            pkt = build_mdns_announcement(
                service_name="ephemeral-test",
                service_type="_yt-skip._tcp",
                hostname="fedora-box",
                ip_address="127.0.0.1",
                port=bound_port,
                txt={"path": "/skip"},
            )
            self.assertIn(struct.pack("!H", bound_port), pkt)
        finally:
            srv.server_close()

    def test_wildcard_server_accepts_ipv4_and_ipv6(self) -> None:
        detector = SkipButtonDetector(templates_dir=ASSETS_DIR, threshold=0.75)
        stub_capturer = _StubCapturer(make_synthetic_frame(seed=13, bright=True))
        ctrl = SkipperController(
            detector=detector,
            capturer=stub_capturer,  # type: ignore[arg-type]
            clicker=MouseClicker(dry_run=True),
        )
        srv = create_server("0.0.0.0", 0, controller=ctrl, quiet=True)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            port = srv.server_port
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read()), {"status": "ok"})

            if isinstance(srv, DualStackSkipperHTTPServer):
                with urlopen(f"http://[::1]:{port}/health", timeout=3) as resp6:
                    self.assertEqual(resp6.status, 200)
                    self.assertEqual(json.loads(resp6.read()), {"status": "ok"})
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)


class WaylandPortalHelpersTests(unittest.TestCase):
    def test_extract_bgr_frame_handles_packed_and_padded_strides(self) -> None:
        width, height = 13, 4
        expected = np.arange(width * height * 3, dtype=np.uint8).reshape((height, width, 3))

        packed = extract_bgr_frame(expected.tobytes(), width, height)
        self.assertTrue(np.array_equal(packed, expected))

        # GStreamer aligns each 39-byte BGR row to 40 bytes (1 byte padding per row)
        rows = expected.reshape((height, width * 3))
        padded_rows = np.pad(rows, ((0, 0), (0, 1)), mode="constant", constant_values=255)
        unpadded = extract_bgr_frame(padded_rows.tobytes(), width, height)
        self.assertEqual(unpadded.shape, (height, width, 3))
        self.assertTrue(unpadded.flags["C_CONTIGUOUS"])
        self.assertTrue(np.array_equal(unpadded, expected))

    def test_scale_coordinates_identity_and_hidpi(self) -> None:
        self.assertEqual(scale_coordinates(100, 200, (1920, 1080), None), (100.0, 200.0))
        self.assertEqual(scale_coordinates(100, 200, (1920, 1080), (1920, 1080)), (100.0, 200.0))

        lx, ly = scale_coordinates(960, 540, (1920, 1080), (1280, 720))
        self.assertAlmostEqual(lx, 640.0)
        self.assertAlmostEqual(ly, 360.0)

    def test_capturer_and_clicker_delegate_to_portal_session(self) -> None:
        expected_frame = make_synthetic_frame(seed=15, bright=True)
        clicks: list[tuple[int, int]] = []

        class _FakePortal:
            def capture(self) -> np.ndarray:
                return expected_frame

            def click(self, x: int, y: int) -> None:
                clicks.append((x, y))

        portal = _FakePortal()
        capturer = ScreenCapturer(backend="portal", portal_session=portal)
        clicker = MouseClicker(backend="portal", dry_run=False, portal_session=portal)

        self.assertEqual(capturer.active_backend, "portal")
        self.assertEqual(clicker.active_backend, "portal")
        self.assertTrue(np.array_equal(capturer.capture(), expected_frame))
        self.assertEqual(clicker.click(812, 469), "portal")
        self.assertEqual(clicks, [(812, 469)])

    def test_auto_click_skips_portal_without_remote_desktop(self) -> None:
        def screencast_only(interface: str = SCREENCAST_IFACE) -> bool:
            return interface == SCREENCAST_IFACE

        with mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}), mock.patch(
            "yt_skipper.capture.is_portal_available", screencast_only
        ), mock.patch("yt_skipper.clicker.is_portal_available", screencast_only), mock.patch(
            "shutil.which", lambda name: "/usr/bin/ydotool" if name == "ydotool" else None
        ):
            capturer = ScreenCapturer(backend="auto")
            clicker = MouseClicker(backend="auto", dry_run=False)

        self.assertEqual(capturer.active_backend, "portal")
        self.assertEqual(clicker.active_backend, "ydotool")

    def test_auto_capture_skips_grim_on_gnome(self) -> None:
        tools = {"grim": "/usr/bin/grim", "gdbus": "/usr/bin/gdbus"}
        for desktop, expected in (("ubuntu:GNOME", "gnome-dbus"), ("sway", "grim")):
            env = {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": desktop}
            with self.subTest(desktop=desktop), mock.patch.dict(os.environ, env), mock.patch(
                "yt_skipper.capture.is_portal_available", lambda interface=SCREENCAST_IFACE: False
            ), mock.patch("shutil.which", tools.get):
                self.assertEqual(ScreenCapturer(backend="auto").active_backend, expected)


if __name__ == "__main__":
    unittest.main()
