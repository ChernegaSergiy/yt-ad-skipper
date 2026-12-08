"""XDG Desktop Portal ScreenCast + RemoteDesktop session for GNOME Wayland."""

from __future__ import annotations

import os
from pathlib import Path
import threading
import time
import uuid

import numpy as np


PORTAL_BUS_NAME = "org.freedesktop.portal.Desktop"
PORTAL_OBJECT_PATH = "/org/freedesktop/portal/desktop"
SCREENCAST_IFACE = "org.freedesktop.portal.ScreenCast"
REMOTEDESKTOP_IFACE = "org.freedesktop.portal.RemoteDesktop"
REQUEST_IFACE = "org.freedesktop.portal.Request"
SESSION_IFACE = "org.freedesktop.portal.Session"

BTN_LEFT = 0x110  # Linux input-event-codes.h left mouse button
DEFAULT_TOKEN_PATH = Path.home() / ".cache" / "yt-ad-skipper" / "portal_restore_token"


def extract_bgr_frame(data: bytes | bytearray | memoryview, width: int, height: int) -> np.ndarray:
    """Convert raw BGR buffer (possibly row-padded by GStreamer) into contiguous HxWx3 uint8 array."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid frame dimensions: {width}x{height}")
    raw = np.frombuffer(data, dtype=np.uint8)
    min_row = width * 3
    if raw.size < min_row * height:
        raise ValueError(f"Buffer too small ({raw.size} bytes) for {width}x{height} BGR frame")
    stride = raw.size // height
    if stride < min_row or stride * height > raw.size:
        raise ValueError(f"Unexpected BGR buffer size {raw.size} for {width}x{height}")
    rows = raw[: stride * height].reshape((height, stride))
    return np.ascontiguousarray(rows[:, :min_row].reshape((height, width, 3)))


def scale_coordinates(
    x: float,
    y: float,
    frame_size: tuple[int, int] | None,
    stream_size: tuple[int, int] | None,
) -> tuple[float, float]:
    """Map physical PipeWire frame pixels to logical portal stream coordinates."""
    if (
        not frame_size
        or not stream_size
        or frame_size[0] <= 0
        or frame_size[1] <= 0
        or stream_size[0] <= 0
        or stream_size[1] <= 0
        or frame_size == stream_size
    ):
        return float(x), float(y)
    return (
        float(x) * (stream_size[0] / float(frame_size[0])),
        float(y) * (stream_size[1] / float(frame_size[1])),
    )


def is_portal_available(interface: str = SCREENCAST_IFACE) -> bool:
    """Return True if PyGObject, GStreamer pipewiresrc, and the Desktop Portal `interface` are reachable.

    The portal frontend exports only interfaces that its backend implements, so this rejects
    e.g. RemoteDesktop on xdg-desktop-portal-wlr, which provides ScreenCast only.
    """
    try:
        import gi

        gi.require_version("Gio", "2.0")
        gi.require_version("GLib", "2.0")
        gi.require_version("Gst", "1.0")
        from gi.repository import Gio, GLib, Gst

        Gst.init(None)
        if Gst.ElementFactory.find("pipewiresrc") is None:
            return False

        conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = conn.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (PORTAL_BUS_NAME,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        if not res.unpack()[0]:
            return False

        conn.call_sync(
            PORTAL_BUS_NAME,
            PORTAL_OBJECT_PATH,
            "org.freedesktop.DBus.Properties",
            "Get",
            GLib.Variant("(ss)", (interface, "version")),
            GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        return True
    except Exception:
        return False


class WaylandPortalSession:
    """Manages a combined XDG Desktop Portal ScreenCast + RemoteDesktop session."""

    def __init__(
        self,
        enable_input: bool = True,
        restore_token_path: Path | None = DEFAULT_TOKEN_PATH,
    ) -> None:
        self.enable_input = bool(enable_input)
        self.restore_token_path = restore_token_path

        self._lock = threading.Lock()
        self._first_frame_event = threading.Event()
        self._latest_frame: np.ndarray | None = None
        self._frame_size: tuple[int, int] | None = None
        self._stream_size: tuple[int, int] | None = None
        self._node_id: int | None = None
        self._session_handle: str | None = None
        self._pw_fd: int | None = None
        self._pipeline = None
        self._appsink = None
        self._conn = None
        self._sender_prefix = ""
        self._loop = None
        self._loop_thread: threading.Thread | None = None
        self._started = False

    def _load_restore_token(self) -> str | None:
        if self.restore_token_path is None or not self.restore_token_path.is_file():
            return None
        token = self.restore_token_path.read_text(encoding="utf-8").strip()
        return token or None

    def _save_restore_token(self, token: str | None) -> None:
        if not token or self.restore_token_path is None:
            return
        self.restore_token_path.parent.mkdir(parents=True, exist_ok=True)
        self.restore_token_path.write_text(token, encoding="utf-8")
        try:
            os.chmod(self.restore_token_path, 0o600)
        except OSError:
            pass

    def _new_token(self, prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:12]}"

    def _call_portal_request(
        self,
        iface: str,
        method: str,
        params_variant,
        handle_token: str,
        timeout: float = 120.0,
    ) -> dict[str, object]:
        from gi.repository import Gio

        req_path = f"/org/freedesktop/portal/desktop/request/{self._sender_prefix}/{handle_token}"
        done = threading.Event()
        outcome: dict[str, object] = {}

        def _on_response(_conn, _sender, _path, _iface, _signal, parameters, *_user_data) -> None:
            response_code, results = parameters.unpack()
            outcome["code"] = int(response_code)
            outcome["results"] = results
            done.set()

        sub_id = self._conn.signal_subscribe(
            PORTAL_BUS_NAME,
            REQUEST_IFACE,
            "Response",
            req_path,
            None,
            Gio.DBusSignalFlags.NO_MATCH_RULE,
            _on_response,
        )
        try:
            self._conn.call_sync(
                PORTAL_BUS_NAME,
                PORTAL_OBJECT_PATH,
                iface,
                method,
                params_variant,
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
            )
            if not done.wait(timeout):
                raise RuntimeError(f"Timed out waiting for portal response to {iface}.{method}")
        finally:
            self._conn.signal_unsubscribe(sub_id)

        code = int(outcome.get("code", 2))
        if code != 0:
            raise RuntimeError(
                f"Portal request {iface}.{method} rejected or cancelled (code={code})"
            )
        results = outcome.get("results")
        return results if isinstance(results, dict) else {}

    def start(self, timeout: float = 120.0) -> None:
        """Authorize portal session (if needed) and start PipeWire frame stream."""
        with self._lock:
            if self._started:
                return

        try:
            import gi

            gi.require_version("Gio", "2.0")
            gi.require_version("GLib", "2.0")
            gi.require_version("Gst", "1.0")
            from gi.repository import Gio, GLib, Gst
        except Exception as exc:
            raise RuntimeError(
                "PyGObject and GStreamer are required for XDG Desktop Portal Wayland support."
            ) from exc

        Gst.init(None)
        if Gst.ElementFactory.find("pipewiresrc") is None:
            raise RuntimeError("GStreamer element 'pipewiresrc' is not available.")

        try:
            self._loop = GLib.MainLoop()
            loop_ready = threading.Event()

            def _run_loop() -> None:
                GLib.idle_add(loop_ready.set)
                self._loop.run()

            self._loop_thread = threading.Thread(
                target=_run_loop, name="yt-skip-portal-glib", daemon=True
            )
            self._loop_thread.start()
            loop_ready.wait(timeout=5.0)

            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            unique_name = self._conn.get_unique_name() or ""
            self._sender_prefix = unique_name.lstrip(":").replace(".", "_")

            restore_token = self._load_restore_token()

            if self.enable_input:
                req_tok = self._new_token("rd_sess")
                sess_tok = self._new_token("sess")
                res = self._call_portal_request(
                    REMOTEDESKTOP_IFACE,
                    "CreateSession",
                    GLib.Variant(
                        "(a{sv})",
                        (
                            {
                                "handle_token": GLib.Variant("s", req_tok),
                                "session_handle_token": GLib.Variant("s", sess_tok),
                            },
                        ),
                    ),
                    req_tok,
                    timeout=timeout,
                )
                self._session_handle = str(res["session_handle"])

                dev_tok = self._new_token("rd_dev")
                dev_opts: dict[str, object] = {
                    "handle_token": GLib.Variant("s", dev_tok),
                    "types": GLib.Variant("u", 2),  # pointer only
                    "persist_mode": GLib.Variant("u", 2),  # persistent until revoked
                }
                if restore_token:
                    dev_opts["restore_token"] = GLib.Variant("s", restore_token)
                self._call_portal_request(
                    REMOTEDESKTOP_IFACE,
                    "SelectDevices",
                    GLib.Variant("(oa{sv})", (self._session_handle, dev_opts)),
                    dev_tok,
                    timeout=timeout,
                )

                src_tok = self._new_token("sc_src")
                self._call_portal_request(
                    SCREENCAST_IFACE,
                    "SelectSources",
                    GLib.Variant(
                        "(oa{sv})",
                        (
                            self._session_handle,
                            {
                                "handle_token": GLib.Variant("s", src_tok),
                                "types": GLib.Variant("u", 1),  # monitor
                                "multiple": GLib.Variant("b", False),
                                "cursor_mode": GLib.Variant("u", 1),  # hidden
                            },
                        ),
                    ),
                    src_tok,
                    timeout=timeout,
                )

                start_tok = self._new_token("rd_start")
                start_res = self._call_portal_request(
                    REMOTEDESKTOP_IFACE,
                    "Start",
                    GLib.Variant(
                        "(osa{sv})",
                        (self._session_handle, "", {"handle_token": GLib.Variant("s", start_tok)}),
                    ),
                    start_tok,
                    timeout=timeout,
                )
            else:
                req_tok = self._new_token("sc_sess")
                sess_tok = self._new_token("sess")
                res = self._call_portal_request(
                    SCREENCAST_IFACE,
                    "CreateSession",
                    GLib.Variant(
                        "(a{sv})",
                        (
                            {
                                "handle_token": GLib.Variant("s", req_tok),
                                "session_handle_token": GLib.Variant("s", sess_tok),
                            },
                        ),
                    ),
                    req_tok,
                    timeout=timeout,
                )
                self._session_handle = str(res["session_handle"])

                src_tok = self._new_token("sc_src")
                src_opts: dict[str, object] = {
                    "handle_token": GLib.Variant("s", src_tok),
                    "types": GLib.Variant("u", 1),
                    "multiple": GLib.Variant("b", False),
                    "cursor_mode": GLib.Variant("u", 1),
                    "persist_mode": GLib.Variant("u", 2),
                }
                if restore_token:
                    src_opts["restore_token"] = GLib.Variant("s", restore_token)
                self._call_portal_request(
                    SCREENCAST_IFACE,
                    "SelectSources",
                    GLib.Variant("(oa{sv})", (self._session_handle, src_opts)),
                    src_tok,
                    timeout=timeout,
                )

                start_tok = self._new_token("sc_start")
                start_res = self._call_portal_request(
                    SCREENCAST_IFACE,
                    "Start",
                    GLib.Variant(
                        "(osa{sv})",
                        (self._session_handle, "", {"handle_token": GLib.Variant("s", start_tok)}),
                    ),
                    start_tok,
                    timeout=timeout,
                )

            if "restore_token" in start_res and isinstance(start_res["restore_token"], str):
                self._save_restore_token(start_res["restore_token"])

            streams = start_res.get("streams")
            if not streams:
                raise RuntimeError("Portal session did not return any ScreenCast stream.")
            node_id, stream_props = streams[0]
            self._node_id = int(node_id)
            if isinstance(stream_props, dict) and "size" in stream_props:
                sw, sh = stream_props["size"]
                self._stream_size = (int(sw), int(sh))

            empty_fds = Gio.UnixFDList.new()
            _reply, out_fds = self._conn.call_with_unix_fd_list_sync(
                PORTAL_BUS_NAME,
                PORTAL_OBJECT_PATH,
                SCREENCAST_IFACE,
                "OpenPipeWireRemote",
                GLib.Variant("(oa{sv})", (self._session_handle, {})),
                GLib.VariantType("(h)"),
                Gio.DBusCallFlags.NONE,
                5000,
                empty_fds,
                None,
            )
            if out_fds is None or out_fds.get_length() < 1:
                raise RuntimeError("Failed to obtain PipeWire remote FD from ScreenCast portal.")
            self._pw_fd = int(out_fds.steal_fds()[0])

            pipeline_desc = (
                f"pipewiresrc fd={self._pw_fd} path={self._node_id} "
                "do-timestamp=true keepalive-time=1000 ! "
                "videoconvert ! video/x-raw,format=BGR ! "
                "appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false"
            )
            self._pipeline = Gst.parse_launch(pipeline_desc)
            self._appsink = self._pipeline.get_by_name("sink")
            self._appsink.connect("new-sample", self._on_new_sample)

            state_ret = self._pipeline.set_state(Gst.State.PLAYING)
            if state_ret == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError("Failed to start GStreamer PipeWire capture pipeline.")

            with self._lock:
                self._started = True
        except Exception:
            self.close()
            raise

    def _on_new_sample(self, sink) -> int:
        from gi.repository import Gst

        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK

        caps = sample.get_caps()
        buf = sample.get_buffer()
        if caps is None or buf is None:
            return Gst.FlowReturn.OK

        struct = caps.get_structure(0)
        ok_w, width = struct.get_int("width")
        ok_h, height = struct.get_int("height")
        if not ok_w or not ok_h:
            return Gst.FlowReturn.OK

        mapped, map_info = buf.map(Gst.MapFlags.READ)
        if not mapped:
            return Gst.FlowReturn.OK
        try:
            frame = extract_bgr_frame(map_info.data, int(width), int(height))
            with self._lock:
                self._latest_frame = frame
                self._frame_size = (int(width), int(height))
            self._first_frame_event.set()
        finally:
            buf.unmap(map_info)
        return Gst.FlowReturn.OK

    def capture(self, timeout: float = 5.0) -> np.ndarray:
        """Return latest BGR screenshot frame from the PipeWire ScreenCast stream."""
        if not self._started:
            self.start()
        if not self._first_frame_event.wait(timeout):
            raise RuntimeError("Timed out waiting for first frame from PipeWire ScreenCast.")
        with self._lock:
            if self._latest_frame is None:
                raise RuntimeError("No frame captured from PipeWire ScreenCast.")
            return self._latest_frame.copy()

    def click(self, x: int, y: int) -> None:
        """Move pointer to (x, y) and inject left mouse click via RemoteDesktop portal."""
        if not self.enable_input:
            raise RuntimeError("Portal session was started without RemoteDesktop input permission.")
        if not self._started:
            self.start()
        if self._conn is None or self._session_handle is None or self._node_id is None:
            raise RuntimeError("Portal session is not active.")

        from gi.repository import Gio, GLib

        with self._lock:
            frame_size = self._frame_size
            stream_size = self._stream_size

        lx, ly = scale_coordinates(x, y, frame_size, stream_size)

        self._conn.call_sync(
            PORTAL_BUS_NAME,
            PORTAL_OBJECT_PATH,
            REMOTEDESKTOP_IFACE,
            "NotifyPointerMotionAbsolute",
            GLib.Variant("(oa{sv}udd)", (self._session_handle, {}, self._node_id, lx, ly)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        time.sleep(0.03)
        self._conn.call_sync(
            PORTAL_BUS_NAME,
            PORTAL_OBJECT_PATH,
            REMOTEDESKTOP_IFACE,
            "NotifyPointerButton",
            GLib.Variant("(oa{sv}iu)", (self._session_handle, {}, BTN_LEFT, 1)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        time.sleep(0.03)
        self._conn.call_sync(
            PORTAL_BUS_NAME,
            PORTAL_OBJECT_PATH,
            REMOTEDESKTOP_IFACE,
            "NotifyPointerButton",
            GLib.Variant("(oa{sv}iu)", (self._session_handle, {}, BTN_LEFT, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )

    def close(self) -> None:
        """Stop GStreamer pipeline, close PipeWire FD, and tear down portal session."""
        with self._lock:
            self._started = False
            pipeline = self._pipeline
            self._pipeline = None
            self._appsink = None
            pw_fd = self._pw_fd
            self._pw_fd = None
            session_handle = self._session_handle
            self._session_handle = None
            conn = self._conn
            self._conn = None
            loop = self._loop
            self._loop = None
            thread = self._loop_thread
            self._loop_thread = None

        if pipeline is not None:
            try:
                from gi.repository import Gst

                pipeline.set_state(Gst.State.NULL)
            except Exception:
                pass

        if pw_fd is not None:
            try:
                os.close(pw_fd)
            except OSError:
                pass

        if conn is not None and session_handle:
            try:
                from gi.repository import Gio

                conn.call_sync(
                    PORTAL_BUS_NAME,
                    session_handle,
                    SESSION_IFACE,
                    "Close",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                )
            except Exception:
                pass

        if loop is not None:
            try:
                loop.quit()
            except Exception:
                pass

        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
