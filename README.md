# yt-ad-skipper

Демон для ПК (Linux), який знаходить кнопку «Пропустити» / «Skip» на YouTube за допомогою OpenCV (`TM_CCOEFF_NORMED` у кількох масштабах) і рекламує локальний HTTP-сервер керування через **mDNS / DNS-SD** (`_yt-skip._tcp.local.`).

> Клієнт (пульт) на Android у цьому репозиторії ще не доданий — реалізована лише серверна частина для ПК із mDNS-транспортом.

## Архітектура

1. **`tools/capture_templates.py`** — відкриває реальний `youtube.com` через Chrome DevTools Protocol (CDP), знаходить живу рекламу з кнопкою `.ytp-skip-ad-button`, приховує шар `<video>` і вирізає справжній PNG-шаблон кнопки для локалей `uk` і `en` (без імітації HTML/CSS):
   - `assets/skip_uk.png` («Пропустити»)
   - `assets/skip_en.png` («Skip»)
2. **`yt_skipper/detector.py`** — багатомасштабний OpenCV-детектор (`0.7x`–`1.4x`), який обрізає закруглені краї шаблону та шукає кнопку незалежно від повноекранного/віконного режиму.
3. **`yt_skipper/capture.py`** — захоплення екрана (`gnome-dbus`, `grim`, `gnome-screenshot`, `mss`, `PIL` або `--once-image` для тестування на файлі).
4. **`yt_skipper/clicker.py`** — клік мишкою по знайдених координатах (`ydotool` / `dotool` на Wayland, `xdotool` / `pyautogui` на X11, або `--dry-run`).
5. **`yt_skipper/mdns.py`** — публікація DNS-SD сервісу `_yt-skip._tcp.local.` через `avahi-publish-service`, `zeroconf` або вбудований UDP multicast (`224.0.0.251:5353`) відповідач на чистому Python.
6. **`yt_skipper/server.py` + `main.py`** — HTTP JSON API поверх стандартної бібліотеки Python (`ThreadingHTTPServer`).

## Швидкий старт

Запуск демона (рекламує `_yt-skip._tcp` у локальній мережі на порту `8765`):

```bash
python3 main.py --dry-run
```

Перевірка пошуку на окремому зображенні:

```bash
python3 main.py --once-image assets/skip_uk.png --dry-run
```

Перевірка видимості сервісу в локальній мережі (Linux / Avahi):

```bash
avahi-browse -rt _yt-skip._tcp
```

Повторне захоплення шаблонів із живої реклами на YouTube (CDP):

```bash
python3 tools/capture_templates.py --lang all --out-dir assets
```

## HTTP API

| Метод і шлях | Опис |
| :--- | :--- |
| `GET /` | Метадані сервісу та mDNS |
| `GET /health` | Перевірка стану (`{"status": "ok"}`) |
| `GET /status` | Активні бекенди, шаблони, стан mDNS та останнє виявлення |
| `POST /skip` | Зробити знімок екрана, знайти кнопку через OpenCV і клікнути |

## Нотатки для Fedora / Wayland

- Для публікації mDNS без додаткових пакетів використовується системний `avahi-publish-service` (або вбудований UDP mDNS-відповідач).
- Для реального кліку на Wayland встановіть `ydotool` або `dotool` (або запустіть із `--dry-run` для тестування розпізнавання).

## Тести

```bash
python3 -m unittest discover -s tests -v
```
