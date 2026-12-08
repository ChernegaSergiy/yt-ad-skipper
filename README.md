[![Stand With Ukraine](https://raw.githubusercontent.com/vshymanskyy/StandWithUkraine/main/banner-direct-single.svg)](https://stand-with-ukraine.pp.ua)

# yt-ad-skipper

[![CI](https://github.com/ChernegaSergiy/yt-ad-skipper/actions/workflows/ci.yml/badge.svg)](https://github.com/ChernegaSergiy/yt-ad-skipper/actions/workflows/ci.yml)
[![License: CSSM Unlimited License v2.0](https://img.shields.io/badge/License-CSSM%20Unlimited%20License%20v2.0-blue.svg?logo=opensourceinitiative)](LICENSE)

A Linux desktop daemon that locates the YouTube "Пропустити" / "Skip" button using OpenCV (`TM_CCOEFF_NORMED` across multiple scales) and advertises a local HTTP control server over **mDNS / DNS-SD** (`_yt-skip._tcp.local.`), paired with a Holo UI Android remote control app in [`android/`](android/).

## Features

- **Multi-Scale OpenCV Alpha-Mask Detection**: Locates Ukrainian ("Пропустити") and English ("Skip") YouTube buttons across window sizes and fullscreen scaling (`0.7x`–`1.4x`) while ignoring transparent outer corners.
- **Authentic Live-Captured Templates**: Captures real `.ytp-skip-ad-button` RGBA PNG templates directly from live `youtube.com` via Chrome DevTools Protocol with no HTML/CSS imitation.
- **Zero-Configuration mDNS / DNS-SD Discovery**: Advertises `_yt-skip._tcp.local.` over the local Wi-Fi network via `avahi-publish-service`, `zeroconf`, or a pure-Python UDP multicast responder.
- **Wayland & X11 Support**: Works across Linux desktop sessions using pluggable screen capture (`gnome-dbus`, `grim`, `gnome-screenshot`, `mss`, `PIL`) and input (`ydotool`, `dotool`, `xdotool`, `pyautogui`, `--dry-run`) backends.
- **Lightweight HTTP JSON API**: Built purely on Python's standard library (`ThreadingHTTPServer`) exposing `/health`, `/status`, and `POST /skip`.
- **Android Holo UI Remote Client**: Dedicated Android app in [`android/`](android/) with automatic `NsdManager` mDNS discovery, manual host/port fallback, haptic feedback, and English/Ukrainian UI.

## Architecture

1. **`tools/capture_templates.py`** — opens live `youtube.com` via Chrome DevTools Protocol (CDP), waits for an active ad with `.ytp-skip-ad-button`, hides surrounding layers without altering the button DOM, and captures transparent RGBA PNG templates via `omitBackground` for `uk` and `en` locales (without HTML/CSS imitation):
   - `assets/skip_uk.png` ("Пропустити")
   - `assets/skip_en.png` ("Skip")
2. **`yt_skipper/detector.py`** — multi-scale OpenCV detector (`0.7x`–`1.4x`) using alpha-mask template matching (`TM_CCOEFF_NORMED` with `mask=`) so transparent outer corners are ignored regardless of background color or window/fullscreen scaling.
3. **`yt_skipper/capture.py` & `yt_skipper/portal.py`** — screen capture backends (`portal` via XDG ScreenCast + PipeWire on GNOME Wayland, `gnome-dbus`, `grim`, `gnome-screenshot`, `mss`, `PIL`, or `--once-image`).
4. **`yt_skipper/clicker.py` & `yt_skipper/portal.py`** — mouse click automation at detected coordinates (`portal` via XDG RemoteDesktop on Wayland, `ydotool` / `dotool`, `xdotool` / `pyautogui`, or `--dry-run`).
5. **`yt_skipper/mdns.py`** — DNS-SD service advertisement for `_yt-skip._tcp.local.` using `avahi-publish-service`, `zeroconf`, or a built-in pure-Python UDP multicast (`224.0.0.251:5353`) responder.
6. **`yt_skipper/server.py` + `main.py`** — HTTP JSON API built on Python's standard library (`ThreadingHTTPServer`).

## Quick Start

Start the daemon (binds an auto-assigned free port by default and advertises it via `_yt-skip._tcp` on the LAN; pass `--port <N>` to pin a specific port):

```bash
python3 main.py --dry-run
```

Test detection against a single image file:

```bash
python3 main.py --once-image assets/skip_uk.png --dry-run
```

Verify local mDNS service discovery (Linux / Avahi):

```bash
avahi-browse -rt _yt-skip._tcp
```

Re-capture button templates from live YouTube ads (CDP):

```bash
python3 tools/capture_templates.py --lang all --out-dir assets
```

## HTTP API

| Method & Path | Description |
| :--- | :--- |
| `GET /` | Service and mDNS metadata |
| `GET /health` | Health check (`{"status": "ok"}`) |
| `GET /status` | Active backends, loaded templates, mDNS state, and last detection |
| `POST /skip` | Capture screen, detect the Skip button via OpenCV, and click it |

## Android Client

The Holo UI (`@android:style/Theme.Holo`) Android remote application lives in [`android/`](android/):

- Automatically discovers `_yt-skip._tcp.` daemons on the local Wi-Fi network via Android `NsdManager`, with manual host/port fallback in Settings.
- Features a minimal Holo remote screen (**Skip Ad**, **Rescan LAN**, **Check Status**), Settings (`PreferenceActivity`), and an About dialog.
- Builds locally with `cd android && ./gradlew assembleDebug` (and automatically via the `Build Android APK` GitHub Actions workflow).

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/android-searching.png" width="240" alt="Searching for the daemon via mDNS"><br>mDNS discovery</td>
    <td align="center"><img src="docs/screenshots/android-skip-result.png" width="240" alt="Skip Ad result from the daemon"><br>Skip Ad result</td>
    <td align="center"><img src="docs/screenshots/android-settings.png" width="240" alt="Settings screen"><br>Settings</td>
    <td align="center"><img src="docs/screenshots/android-ukrainian.png" width="240" alt="Ukrainian UI"><br>Ukrainian UI</td>
  </tr>
</table>

<p align="center"><img src="docs/screenshots/android-landscape.png" width="640" alt="Landscape layout"><br>Landscape layout</p>

## Fedora / Wayland Notes

- On GNOME Wayland, both screen capture and mouse clicks run natively without root/sudo through the **XDG Desktop Portal** (`ScreenCast` + `RemoteDesktop` + PipeWire via PyGObject/GStreamer), saving a persistent restore token under `~/.cache/yt-ad-skipper/portal_restore_token` after first approval.
- System `avahi-publish-service` (or the built-in UDP mDNS responder) is used to advertise mDNS with no extra third-party packages required.
- Alternative Wayland tools (`grim`, `ydotool`, `dotool`) remain supported via `--capture-backend` and `--click-backend`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Contributing

Contributions are welcome and appreciated! Here's how you can contribute:

1. Fork the project
2. Create your feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit your changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

Please make sure to update tests as appropriate and adhere to the existing coding style.

## License

This project is licensed under the CSSM Unlimited License v2.0 (CSSM-ULv2). See the [LICENSE](LICENSE) file for details.
