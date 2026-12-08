# YT Ad Skipper (Android)

[![Build Android APK](https://github.com/ChernegaSergiy/yt-ad-skipper/actions/workflows/build-android.yml/badge.svg)](https://github.com/ChernegaSergiy/yt-ad-skipper/actions/workflows/build-android.yml)

A Holo UI (`@android:style/Theme.Holo`) Android remote control client for the `yt-ad-skipper` desktop daemon. It discovers your PC on the local Wi-Fi network via mDNS / DNS-SD (`_yt-skip._tcp.`) and sends HTTP skip commands so you can dismiss YouTube ads from across the room.

## Architecture

1. **Android App discovers the PC daemon** on the local network using Android `NsdManager` (`WifiManager.MulticastLock`) for the configured DNS-SD service type (default `_yt-skip._tcp.`), reading the TXT `path` attribute (default `/skip`).
2. **Optional manual fallback** uses the configured host/IP and port when mDNS is disabled or no LAN services are found.
3. **Tapping Skip Ad** dispatches `POST http://<host>:<port><skipPath>` via `HttpURLConnection`, triggering OpenCV detection and mouse click on the PC, and renders the JSON detection confidence/status on screen.

## Components

- **ui**
  - **MainActivity** — Holo UI remote screen with target PC status, **Skip Ad** trigger, host picker dialog when multiple PCs are found, **Rescan LAN**, **Check Status**, Settings launch, and About dialog
  - **SettingsActivity** — Holo `PreferenceActivity` managing preferences and broadcasting updates to `MainActivity`
- **network**
  - **MdnsDiscoveryClient** — wraps Android `NsdManager` + `MulticastLock` with serialized `resolveService()` queue
  - **SkipperApiClient** — background HTTP client for `POST /skip` and `GET /status`
- **data**
  - **DiscoveredHost** — immutable representation of a discovered or manual PC endpoint
  - **SettingsRepository** — encapsulates `SharedPreferences` access and defaults

## Settings

| Key | Default | Description |
| :--- | :--- | :--- |
| `pref_use_mdns` | `true` | Enable automatic mDNS discovery on local Wi-Fi |
| `pref_service_type` | `_yt-skip._tcp.` | DNS-SD service type advertised by the PC daemon |
| `pref_manual_host` | `""` | Fallback IP or hostname when mDNS is unavailable |
| `pref_manual_port` | `8765` | Fallback TCP port for manual connection |
| `pref_timeout_ms` | `3000` | HTTP connect/read timeout in milliseconds (`500`–`15000`) |
| `pref_haptic_feedback` | `true` | Short vibration pulse when pressing **Skip Ad** |
| `pref_keep_screen_on` | `false` | Keep the screen awake while the remote UI is open |
| `pref_debug_toasts` | `false` | Show toast popups with HTTP response details |

## Building

### Prerequisites

- Android SDK (`ANDROID_HOME`, API 34)
- Java 17 (Gradle 8.2 wrapper included)

### Build APK

```sh
cd android

# Using Gradle wrapper (recommended)
./gradlew assembleDebug

# Or using system Gradle
gradle assembleDebug
```

APK will be at: `app/build/outputs/apk/debug/app-debug.apk`

### Install on Device

```sh
adb install app/build/outputs/apk/debug/app-debug.apk
```

## Usage

1. Start the Python daemon on your Linux PC (`python3 main.py`).
2. Connect your Android phone to the same Wi-Fi network and launch **YT Ad Skipper**.
3. Wait for the PC host and `IP:port` to appear in the top status block and ActionBar subtitle (or configure a manual host in **Settings**).
4. Tap **Skip Ad** whenever an ad is playing on YouTube.

## License

This project is licensed under the CSSM Unlimited License v2.0 (CSSM-ULv2). See the [LICENSE](../LICENSE) file for details.
