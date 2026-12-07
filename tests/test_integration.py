"""Integration tests verifying end-to-end detection on real YouTube screenshots."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import cv2

from yt_skipper.capture import ScreenCapturer
from yt_skipper.clicker import MouseClicker
from yt_skipper.detector import SkipButtonDetector
from yt_skipper.mdns import MDNSAdvertiser
from yt_skipper.server import SkipperController, create_server


REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

# Real DOM getBoundingClientRect() values captured alongside the screenshots.
UK_BUTTON_BOX = (731.5, 453.203125, 135.75, 36.0)
EN_BUTTON_BOX = (782.03125, 453.203125, 85.21875, 36.0)


def _assert_point_inside_box(
    test_case: unittest.TestCase,
    x: int | None,
    y: int | None,
    box: tuple[float, float, float, float],
) -> None:
    test_case.assertIsNotNone(x)
    test_case.assertIsNotNone(y)
    bx, by, bw, bh = box
    test_case.assertGreaterEqual(x, int(bx))
    test_case.assertLessEqual(x, int(bx + bw))
    test_case.assertGreaterEqual(y, int(by))
    test_case.assertLessEqual(y, int(by + bh))


class RealYouTubeScreenshotIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.detector = SkipButtonDetector(templates_dir=ASSETS_DIR, threshold=0.75)

    def test_detects_skip_button_on_real_ukrainian_youtube_screenshot(self) -> None:
        capturer = ScreenCapturer(
            backend="file", image_path=FIXTURES_DIR / "youtube_ad_uk.png"
        )
        frame = capturer.capture()
        res = self.detector.detect(frame)

        self.assertTrue(res.found)
        self.assertEqual(res.template, "skip_uk")
        self.assertGreaterEqual(res.confidence, 0.75)
        _assert_point_inside_box(self, res.x, res.y, UK_BUTTON_BOX)

    def test_detects_skip_button_on_real_english_youtube_screenshot(self) -> None:
        capturer = ScreenCapturer(
            backend="file", image_path=FIXTURES_DIR / "youtube_ad_en.png"
        )
        frame = capturer.capture()
        res = self.detector.detect(frame)

        self.assertTrue(res.found)
        self.assertEqual(res.template, "skip_en")
        self.assertGreaterEqual(res.confidence, 0.75)
        _assert_point_inside_box(self, res.x, res.y, EN_BUTTON_BOX)

    def test_detects_real_youtube_button_when_window_resized(self) -> None:
        capturer = ScreenCapturer(
            backend="file", image_path=FIXTURES_DIR / "youtube_ad_uk.png"
        )
        base = capturer.capture()
        h, w = base.shape[:2]

        for factor in (0.8, 1.25):
            with self.subTest(scale=factor):
                interp = cv2.INTER_AREA if factor < 1.0 else cv2.INTER_CUBIC
                resized = cv2.resize(
                    base,
                    (int(round(w * factor)), int(round(h * factor))),
                    interpolation=interp,
                )
                res = self.detector.detect(resized)
                self.assertTrue(res.found)
                self.assertEqual(res.template, "skip_uk")
                self.assertGreaterEqual(res.confidence, 0.75)
                scaled_box = tuple(v * factor for v in UK_BUTTON_BOX)
                _assert_point_inside_box(self, res.x, res.y, scaled_box)  # type: ignore[arg-type]

    def test_no_false_positive_on_real_youtube_without_ad(self) -> None:
        capturer = ScreenCapturer(
            backend="file", image_path=FIXTURES_DIR / "youtube_no_ad.png"
        )
        frame = capturer.capture()
        res = self.detector.detect(frame)

        self.assertFalse(res.found)

    def test_http_server_and_cli_on_real_youtube_screenshots(self) -> None:
        uk_capturer = ScreenCapturer(
            backend="file", image_path=FIXTURES_DIR / "youtube_ad_uk.png"
        )
        ctrl = SkipperController(
            detector=self.detector,
            capturer=uk_capturer,
            clicker=MouseClicker(dry_run=True),
            mdns=MDNSAdvertiser(
                service_name="integration-skipper",
                port=8765,
                backend="none",
                ip_address="127.0.0.1",
            ),
        )
        srv = create_server("127.0.0.1", 0, controller=ctrl, quiet=True)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        try:
            port = srv.server_port
            req = Request(f"http://127.0.0.1:{port}/skip", method="POST", data=b"")
            with urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                body = json.loads(resp.read())
                self.assertTrue(body["ok"])
                self.assertEqual(body["detection"]["template"], "skip_uk")
                _assert_point_inside_box(
                    self,
                    body["detection"]["x"],
                    body["detection"]["y"],
                    UK_BUTTON_BOX,
                )

            ctrl.capturer = ScreenCapturer(
                backend="file", image_path=FIXTURES_DIR / "youtube_no_ad.png"
            )
            req_miss = Request(f"http://127.0.0.1:{port}/skip", method="POST", data=b"")
            with self.assertRaises(HTTPError) as ctx:
                urlopen(req_miss, timeout=3)
            self.assertEqual(ctx.exception.code, 404)
            miss_body = json.loads(ctx.exception.read())
            self.assertFalse(miss_body["ok"])
            self.assertEqual(miss_body["reason"], "skip_button_not_found")
            ctx.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "main.py"),
                "--once-image",
                str(FIXTURES_DIR / "youtube_ad_en.png"),
                "--dry-run",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        cli_payload = json.loads(proc.stdout)
        self.assertTrue(cli_payload["ok"])
        self.assertTrue(cli_payload["detection"]["found"])
        self.assertEqual(cli_payload["detection"]["template"], "skip_en")
        _assert_point_inside_box(
            self,
            cli_payload["detection"]["x"],
            cli_payload["detection"]["y"],
            EN_BUTTON_BOX,
        )


if __name__ == "__main__":
    unittest.main()
