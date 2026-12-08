#!/usr/bin/env python3
"""CLI entry point for the yt-ad-skipper PC daemon."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import signal
import socket
import threading

from yt_skipper.capture import ScreenCapturer
from yt_skipper.clicker import MouseClicker
from yt_skipper.detector import SkipButtonDetector
from yt_skipper.mdns import MDNSAdvertiser
from yt_skipper.portal import WaylandPortalSession
from yt_skipper.server import SkipperController, create_server


DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parent / "assets"


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    default_name = f"yt-ad-skipper-{socket.gethostname().split('.')[0]}"
    parser = argparse.ArgumentParser(
        description="Remote YouTube Skip Ad daemon using OpenCV template matching and mDNS."
    )
    parser.add_argument("--host", default="0.0.0.0", help="HTTP bind address (default: 0.0.0.0)")
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="HTTP listen port (default: 0 for auto-assigned free port)",
    )
    parser.add_argument("--name", default=default_name, help="mDNS advertised service name")
    parser.add_argument(
        "--templates",
        type=Path,
        default=DEFAULT_TEMPLATES_DIR,
        help="Directory with PNG button templates",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.75,
        help="OpenCV TM_CCOEFF_NORMED confidence threshold (0..1)",
    )
    parser.add_argument(
        "--capture-backend",
        choices=ScreenCapturer.VALID_BACKENDS,
        default="auto",
        help="Screen capture backend",
    )
    parser.add_argument(
        "--click-backend",
        choices=MouseClicker.VALID_BACKENDS,
        default="auto",
        help="Mouse click backend",
    )
    parser.add_argument(
        "--mdns-backend",
        choices=MDNSAdvertiser.VALID_BACKENDS,
        default="auto",
        help="mDNS advertisement backend",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Detect button coordinates without clicking the mouse",
    )
    parser.add_argument(
        "--once-image",
        type=Path,
        default=None,
        help="Run one detection/skip cycle on an image file and exit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    detector = SkipButtonDetector(templates_dir=args.templates, threshold=args.threshold)

    if args.once_image is not None:
        capturer = ScreenCapturer(backend="file", image_path=args.once_image)
        clicker = MouseClicker(backend=args.click_backend, dry_run=args.dry_run)
        controller = SkipperController(detector=detector, capturer=capturer, clicker=clicker)
        status_code, payload = controller.trigger_skip()
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if status_code == 200 else 1

    capturer = ScreenCapturer(backend=args.capture_backend)
    clicker = MouseClicker(backend=args.click_backend, dry_run=args.dry_run)
    portal_session = None

    try:
        if "portal" in (capturer.active_backend, clicker.active_backend):
            portal_session = WaylandPortalSession(
                enable_input=(clicker.active_backend == "portal")
            )
            if capturer.active_backend == "portal":
                capturer = ScreenCapturer(backend="portal", portal_session=portal_session)
            if clicker.active_backend == "portal":
                clicker = MouseClicker(
                    backend="portal",
                    dry_run=args.dry_run,
                    portal_session=portal_session,
                )
            portal_session.start()

        controller = SkipperController(
            detector=detector,
            capturer=capturer,
            clicker=clicker,
        )
        server = create_server(args.host, args.port, controller=controller)
        mdns = MDNSAdvertiser(
            service_name=args.name,
            port=server.server_port,
            backend=args.mdns_backend,
        )
        controller.mdns = mdns

        stop_event = threading.Event()

        def _request_shutdown(*_args: object) -> None:
            if not stop_event.is_set():
                stop_event.set()
                threading.Thread(target=server.shutdown, daemon=True).start()

        signal.signal(signal.SIGINT, _request_shutdown)
        signal.signal(signal.SIGTERM, _request_shutdown)

        mdns.start()
        print(
            json.dumps(
                {
                    "listening": f"http://{args.host}:{server.server_port}",
                    "status": controller.status(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )

        try:
            server.serve_forever()
        finally:
            mdns.stop()
            server.server_close()
    finally:
        capturer.close()
        if portal_session is not None:
            portal_session.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
