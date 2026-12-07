#!/usr/bin/env python3
"""Capture real YouTube Skip button templates from live youtube.com via Chrome CDP."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request


VIDEO_IDS: tuple[str, ...] = (
    "kJQP7kiw5Fk",
    "0e3GPea1Tyg",
    "9bZkp7q19f0",
    "JGwWNGJdvx8",
    "YQHsXMglC9A",
    "fJ9rUzIMcZQ",
    "RgKAFK5djSk",
    "OPf0YbXqDm0",
    "CevxZvSJLk8",
    "60ItHLz5WEA",
    "e-ORhEE9VVg",
    "hT_nvWreIhg",
    "kffacxfA7G4",
    "SlPhMPnQ58k",
)

LANG_CONFIG: dict[str, dict[str, str]] = {
    "uk": {
        "filename": "skip_uk.png",
        "chrome_lang": "uk",
        "hl": "uk",
        "gl": "UA",
        "expected": "пропустити",
    },
    "en": {
        "filename": "skip_en.png",
        "chrome_lang": "en-US",
        "hl": "en",
        "gl": "US",
        "expected": "skip",
    },
}

SKIP_BUTTON_SELECTOR = (
    ".ytp-skip-ad-button, .ytp-ad-skip-button-modern, .ytp-ad-skip-button"
)

PROBE_JS = f"""(() => {{
    const player = document.querySelector("#movie_player");
    const video = document.querySelector("video");
    const skip = document.querySelector("{SKIP_BUTTON_SELECTOR}");
    const preview = document.querySelector(".ytp-preview-ad, .ytp-ad-preview-container, .ytp-skip-ad");
    let skipInfo = null;
    if (skip) {{
        const st = getComputedStyle(skip);
        const r = skip.getBoundingClientRect();
        skipInfo = {{
            text: (skip.innerText || "").trim(),
            display: st.display,
            visibility: st.visibility,
            opacity: parseFloat(st.opacity || "0"),
            rect: {{ x: r.x, y: r.y, width: r.width, height: r.height }}
        }};
    }}
    return JSON.stringify({{
        url: location.href,
        adShowing: !!(player && player.classList.contains("ad-showing")),
        currentTime: video ? video.currentTime : null,
        duration: video && Number.isFinite(video.duration) ? video.duration : null,
        hasPreview: !!preview,
        skip: skipInfo
    }});
}})()"""


class CDPClient:
    """Minimal pure-stdlib Chrome DevTools Protocol WebSocket client."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        if not parsed.hostname or not parsed.port:
            raise ValueError(f"Invalid CDP WebSocket URL: {ws_url}")
        self._sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {parsed.path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}:{parsed.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise EOFError("WebSocket handshake closed unexpectedly")
            buf += chunk
        self._buf = buf.split(b"\r\n\r\n", 1)[1]
        self._msg_id = 0

    def _read_exact(self, size: int) -> bytes:
        while len(self._buf) < size:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise EOFError("CDP WebSocket connection closed")
            self._buf += chunk
        out, self._buf = self._buf[:size], self._buf[size:]
        return out

    def _read_frame(self) -> tuple[int, bytes]:
        chunks: list[bytes] = []
        first_opcode = 0
        while True:
            b1, b2 = self._read_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            if opcode != 0:
                first_opcode = opcode
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            if (b2 & 0x80) != 0:
                mask = self._read_exact(4)
                raw = bytearray(self._read_exact(length))
                for i in range(length):
                    raw[i] ^= mask[i % 4]
                payload = bytes(raw)
            else:
                payload = self._read_exact(length)
            chunks.append(payload)
            if fin:
                return first_opcode, b"".join(chunks)

    def send(self, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
        self._msg_id += 1
        target_id = self._msg_id
        body = json.dumps({"id": target_id, "method": method, "params": params or {}}).encode("utf-8")

        header = bytearray([0x81])
        length = len(body)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
        self._sock.sendall(bytes(header) + masked)

        while True:
            opcode, payload = self._read_frame()
            if opcode == 8:
                raise EOFError("CDP target closed WebSocket")
            if opcode == 9:  # Ping -> Pong
                continue
            if opcode == 1:
                data = json.loads(payload.decode("utf-8"))
                if data.get("id") == target_id:
                    if "error" in data:
                        raise RuntimeError(f"CDP {method} failed: {data['error']}")
                    return data

    def evaluate(self, expression: str, await_promise: bool = False) -> object:
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
        )
        outer = res.get("result", {})
        if isinstance(outer, dict) and "exceptionDetails" in outer:
            raise RuntimeError(f"CDP JS exception: {outer['exceptionDetails']}")
        return outer.get("result", {}).get("value")

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_cdp_ws(port: int, timeout: float = 15.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as resp:
                pages = json.loads(resp.read().decode("utf-8"))
                for page in pages:
                    if page.get("type") == "page" and page.get("webSocketDebuggerUrl"):
                        return str(page["webSocketDebuggerUrl"])
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("Timed out waiting for Chrome DevTools Protocol endpoint")


def _is_skip_ready(probe: dict[str, object], expected_substr: str) -> bool:
    skip = probe.get("skip")
    if not isinstance(skip, dict):
        return False
    rect = skip.get("rect")
    if not isinstance(rect, dict):
        return False
    text = str(skip.get("text") or "").lower()
    display = str(skip.get("display") or "none")
    visibility = str(skip.get("visibility") or "hidden")
    opacity = float(skip.get("opacity") or 0.0)
    return (
        float(rect.get("width", 0.0)) > 20.0
        and float(rect.get("height", 0.0)) > 15.0
        and display != "none"
        and visibility != "hidden"
        and opacity >= 0.9
        and expected_substr in text
    )


def capture_live_template(
    lang: str,
    out_dir: Path,
    timeout: float = 90.0,
    save_full_frame_dir: Path | None = None,
) -> tuple[Path, tuple[int, int], str, str]:
    """Launch Chrome on youtube.com and capture a live Skip Ad button PNG."""
    cfg = LANG_CONFIG[lang]
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise RuntimeError("google-chrome binary not found in PATH")

    port = _find_free_port()
    profile_dir = tempfile.mkdtemp(prefix=f"yt_skip_cdp_{lang}_")
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1280,720",
            "--force-device-scale-factor=1",
            "--mute-audio",
            "--autoplay-policy=no-user-gesture-required",
            f"--lang={cfg['chrome_lang']}",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    cdp: CDPClient | None = None
    try:
        ws_url = _wait_for_cdp_ws(port)
        cdp = CDPClient(ws_url, timeout=20.0)
        cdp.send("Page.enable")
        cdp.send("Network.enable")
        cdp.send(
            "Network.setCookie",
            {
                "name": "PREF",
                "value": f"hl={cfg['hl']}&gl={cfg['gl']}",
                "domain": ".youtube.com",
                "path": "/",
                "secure": True,
            },
        )
        cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1280, "height": 720, "deviceScaleFactor": 1, "mobile": False},
        )

        deadline = time.monotonic() + timeout
        vid_idx = 0
        while time.monotonic() < deadline:
            vid = VIDEO_IDS[vid_idx % len(VIDEO_IDS)]
            vid_idx += 1
            watch_url = f"https://www.youtube.com/watch?v={vid}&hl={cfg['hl']}&persist_hl=1"
            cdp.send("Page.navigate", {"url": watch_url})
            time.sleep(3.5)

            raw_probe = cdp.evaluate(PROBE_JS)
            if not raw_probe:
                continue
            probe = json.loads(str(raw_probe))
            if not probe.get("adShowing"):
                continue

            dur = probe.get("duration")
            has_preview = bool(probe.get("hasPreview"))
            if dur is not None and float(dur) < 9.5 and not has_preview and not probe.get("skip"):
                continue

            ad_wait_end = min(deadline, time.monotonic() + 12.0)
            while time.monotonic() < ad_wait_end:
                if _is_skip_ready(probe, cfg["expected"]):
                    cdp.evaluate(
                        "(() => { const v = document.querySelector('video'); if (v) v.pause(); })()"
                    )
                    if save_full_frame_dir is not None:
                        save_full_frame_dir.mkdir(parents=True, exist_ok=True)
                        full_shot = cdp.send("Page.captureScreenshot", {"format": "png"})
                        full_b64 = str(full_shot["result"]["data"])
                        (save_full_frame_dir / f"full_{lang}.png").write_bytes(
                            base64.b64decode(full_b64)
                        )

                    cdp.send(
                        "Emulation.setDefaultBackgroundColorOverride",
                        {"color": {"r": 0, "g": 0, "b": 0, "a": 0}},
                    )
                    rect_json = cdp.evaluate(
                        f"""new Promise((resolve) => {{
                            const btn = document.querySelector("{SKIP_BUTTON_SELECTOR}");
                            const ancestors = new Set();
                            for (let cur = btn.parentElement; cur; cur = cur.parentElement) {{
                                ancestors.add(cur);
                            }}
                            for (const el of document.querySelectorAll("*")) {{
                                if (el !== btn && !btn.contains(el) && !ancestors.has(el)) {{
                                    if (el.style && typeof el.style.setProperty === "function") {{
                                        el.style.setProperty("visibility", "hidden", "important");
                                    }}
                                }}
                            }}
                            for (const anc of ancestors) {{
                                if (anc.style && typeof anc.style.setProperty === "function") {{
                                    anc.style.setProperty("background", "transparent", "important");
                                    anc.style.setProperty("background-image", "none", "important");
                                    anc.style.setProperty("box-shadow", "none", "important");
                                }}
                            }}
                            requestAnimationFrame(() => requestAnimationFrame(() => {{
                                const r = btn.getBoundingClientRect();
                                resolve(JSON.stringify({{
                                    x: r.x,
                                    y: r.y,
                                    width: r.width,
                                    height: r.height,
                                    text: (btn.innerText || "").trim(),
                                    url: location.href
                                }}));
                            }}));
                        }})""",
                        await_promise=True,
                    )
                    meta = json.loads(str(rect_json))
                    shot = cdp.send(
                        "Page.captureScreenshot",
                        {
                            "format": "png",
                            "omitBackground": True,
                            "clip": {
                                "x": meta["x"],
                                "y": meta["y"],
                                "width": meta["width"],
                                "height": meta["height"],
                                "scale": 1,
                            },
                        },
                    )
                    cdp.send("Emulation.setDefaultBackgroundColorOverride", {})
                    out_dir.mkdir(parents=True, exist_ok=True)
                    out_path = out_dir / cfg["filename"]
                    out_path.write_bytes(base64.b64decode(str(shot["result"]["data"])))
                    size = (int(round(meta["width"])), int(round(meta["height"])))
                    return out_path, size, str(meta["text"]), str(meta["url"])

                time.sleep(0.5)
                raw_next = cdp.evaluate(PROBE_JS)
                if not raw_next:
                    break
                probe = json.loads(str(raw_next))
                if not probe.get("adShowing"):
                    break

        raise RuntimeError(
            f"Timed out after {timeout:.0f}s waiting for a live skippable ad ({lang}) on YouTube."
        )
    finally:
        if cdp is not None:
            cdp.close()
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lang",
        choices=("all", "uk", "en"),
        default="all",
        help="Template language(s) to capture from live YouTube.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("assets"),
        help="Destination directory for captured PNG templates.",
    )
    parser.add_argument(
        "--save-full-frame-dir",
        type=Path,
        default=None,
        help="Optional directory to also save untouched 1280x720 YouTube ad frames.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=90.0,
        help="Maximum seconds to wait per language for a skippable ad.",
    )
    args = parser.parse_args(argv)

    targets = ("uk", "en") if args.lang == "all" else (args.lang,)
    for lang in targets:
        path, size, text, url = capture_live_template(
            lang=lang,
            out_dir=args.out_dir,
            timeout=args.timeout,
            save_full_frame_dir=args.save_full_frame_dir,
        )
        print(f"Captured {path} ({size[0]}x{size[1]}) text={text!r} from {url}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
