"""mDNS / DNS-SD transport advertising the YouTube skipper service on LAN."""

from __future__ import annotations

import importlib.util
import shutil
import socket
import struct
import subprocess
import threading

from yt_skipper import __version__

SERVICE_TYPE = "_yt-skip._tcp"
SERVICE_TYPE_LOCAL = "_yt-skip._tcp.local."
MDNS_ADDR = "224.0.0.251"
MDNS_PORT = 5353

DNS_TYPE_A = 1
DNS_TYPE_PTR = 12
DNS_TYPE_TXT = 16
DNS_TYPE_SRV = 33
DNS_CLASS_IN = 1
DNS_CACHE_FLUSH = 0x8001


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def detect_local_ip() -> str:
    """Best-effort LAN IPv4 address detection without sending external packets."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()

    try:
        resolved = socket.gethostbyname(socket.gethostname())
        if resolved:
            return resolved
    except OSError:
        pass
    return "127.0.0.1"


def encode_dns_name(name: str) -> bytes:
    """Encode a domain or service name in DNS wire format (label length prefixes)."""
    trimmed = name.strip(".")
    if not trimmed:
        return b"\x00"
    parts = [part.encode("utf-8") for part in trimmed.split(".")]
    chunks: list[bytes] = []
    for part in parts:
        if len(part) > 63:
            raise ValueError(f"DNS label exceeds 63 bytes: {part!r}")
        chunks.append(bytes([len(part)]) + part)
    return b"".join(chunks) + b"\x00"


def encode_txt_records(txt: dict[str, str]) -> bytes:
    """Encode TXT key-value dictionary as DNS TXT character-strings."""
    if not txt:
        return b"\x00"
    chunks: list[bytes] = []
    for key, value in txt.items():
        entry = f"{key}={value}".encode("utf-8")
        if len(entry) > 255:
            raise ValueError(f"TXT record exceeds 255 bytes: {entry!r}")
        chunks.append(bytes([len(entry)]) + entry)
    return b"".join(chunks)


def _pack_rr(name: str, rtype: int, rclass: int, ttl: int, rdata: bytes) -> bytes:
    return (
        encode_dns_name(name)
        + struct.pack("!HHIH", rtype, rclass, ttl, len(rdata))
        + rdata
    )


def build_mdns_announcement(
    service_name: str,
    service_type: str,
    hostname: str,
    ip_address: str,
    port: int,
    txt: dict[str, str],
    ttl: int = 120,
) -> bytes:
    """Build an RFC 6762/6763 unsolicited mDNS announcement packet (PTR+SRV+TXT+A)."""
    base_type = service_type.rstrip(".")
    if not base_type.endswith(".local"):
        base_type = f"{base_type}.local"
    instance_fqdn = f"{service_name}.{base_type}."
    service_fqdn = f"{base_type}."
    host_fqdn = f"{hostname.removesuffix('.local').rstrip('.')}.local."

    header = struct.pack("!HHHHHH", 0, 0x8400, 0, 4, 0, 0)
    ptr_rr = _pack_rr(
        service_fqdn,
        DNS_TYPE_PTR,
        DNS_CLASS_IN,
        ttl,
        encode_dns_name(instance_fqdn),
    )
    srv_rdata = struct.pack("!HHH", 0, 0, int(port)) + encode_dns_name(host_fqdn)
    srv_rr = _pack_rr(instance_fqdn, DNS_TYPE_SRV, DNS_CACHE_FLUSH, ttl, srv_rdata)
    txt_rr = _pack_rr(
        instance_fqdn,
        DNS_TYPE_TXT,
        DNS_CACHE_FLUSH,
        ttl,
        encode_txt_records(txt),
    )
    a_rr = _pack_rr(
        host_fqdn,
        DNS_TYPE_A,
        DNS_CACHE_FLUSH,
        ttl,
        socket.inet_aton(ip_address),
    )
    return header + ptr_rr + srv_rr + txt_rr + a_rr


class MDNSAdvertiser:
    """Advertise the skipper HTTP control endpoint via mDNS / DNS-SD."""

    VALID_BACKENDS = ("auto", "avahi", "zeroconf", "udp", "none")

    def __init__(
        self,
        service_name: str,
        port: int,
        service_type: str = SERVICE_TYPE,
        backend: str = "auto",
        ip_address: str | None = None,
        txt: dict[str, str] | None = None,
    ) -> None:
        if backend not in self.VALID_BACKENDS:
            raise ValueError(f"Unsupported mDNS backend: {backend}")
        self.service_name = service_name
        self.port = int(port)
        self.service_type = service_type
        self.requested_backend = backend
        self.hostname = socket.gethostname().split(".")[0] or "yt-skipper"
        self.ip_address = ip_address or detect_local_ip()
        self.txt = txt or {
            "path": "/skip",
            "version": __version__,
            "transport": "http",
        }
        self.active_backend = self._resolve_backend(backend)
        self._active = False
        self._avahi_proc: subprocess.Popen[str] | None = None
        self._zc = None
        self._zc_info = None
        self._udp_stop = threading.Event()
        self._udp_thread: threading.Thread | None = None

    @classmethod
    def _resolve_backend(cls, backend: str) -> str:
        if backend != "auto":
            return backend
        if shutil.which("avahi-publish-service"):
            return "avahi"
        if _has_module("zeroconf"):
            return "zeroconf"
        return "udp"

    def start(self) -> None:
        """Start advertising the mDNS service."""
        if self._active or self.active_backend == "none":
            return

        if self.active_backend == "avahi":
            txt_args = [f"{k}={v}" for k, v in self.txt.items()]
            cmd = [
                "avahi-publish-service",
                self.service_name,
                self.service_type,
                str(self.port),
                *txt_args,
            ]
            self._avahi_proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            self._active = True
            return

        if self.active_backend == "zeroconf":
            from zeroconf import ServiceInfo, Zeroconf  # type: ignore

            fq_type = f"{self.service_type.rstrip('.')}.local."
            self._zc = Zeroconf()
            self._zc_info = ServiceInfo(
                fq_type,
                f"{self.service_name}.{fq_type}",
                addresses=[socket.inet_aton(self.ip_address)],
                port=self.port,
                properties=self.txt,
                server=f"{self.hostname}.local.",
            )
            self._zc.register_service(self._zc_info)
            self._active = True
            return

        if self.active_backend == "udp":
            self._udp_stop.clear()
            self._udp_thread = threading.Thread(
                target=self._run_udp_responder,
                name="yt-skip-mdns-udp",
                daemon=True,
            )
            self._udp_thread.start()
            self._active = True

    def _run_udp_responder(self) -> None:
        packet = build_mdns_announcement(
            service_name=self.service_name,
            service_type=self.service_type,
            hostname=self.hostname,
            ip_address=self.ip_address,
            port=self.port,
            txt=self.txt,
        )
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            sock.bind(("", MDNS_PORT))
            mreq = struct.pack("4sl", socket.inet_aton(MDNS_ADDR), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            sock.settimeout(1.0)
        except OSError:
            sock.close()
            return

        try:
            sock.sendto(packet, (MDNS_ADDR, MDNS_PORT))
            ticks = 0
            while not self._udp_stop.is_set():
                try:
                    data, _ = sock.recvfrom(4096)
                    if len(data) >= 12:
                        flags = struct.unpack("!H", data[2:4])[0]
                        if (flags & 0x8000) == 0:  # Standard query bit QR=0
                            sock.sendto(packet, (MDNS_ADDR, MDNS_PORT))
                except socket.timeout:
                    ticks += 1
                    if ticks >= 30:
                        ticks = 0
                        sock.sendto(packet, (MDNS_ADDR, MDNS_PORT))
                except OSError:
                    break
        finally:
            sock.close()

    def stop(self) -> None:
        """Stop mDNS advertisement and release resources."""
        if not self._active:
            return
        self._active = False

        if self._avahi_proc is not None:
            self._avahi_proc.terminate()
            try:
                self._avahi_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._avahi_proc.kill()
            self._avahi_proc = None

        if self._zc is not None:
            if self._zc_info is not None:
                try:
                    self._zc.unregister_service(self._zc_info)
                except Exception:
                    pass
            self._zc.close()
            self._zc = None
            self._zc_info = None

        if self._udp_thread is not None:
            self._udp_stop.set()
            self._udp_thread.join(timeout=2)
            self._udp_thread = None

    def info(self) -> dict[str, object]:
        """Return diagnostic summary for /status and /health responses."""
        return {
            "active": self._active,
            "backend": self.active_backend,
            "service_name": self.service_name,
            "service_type": f"{self.service_type.rstrip('.')}.local.",
            "hostname": f"{self.hostname}.local.",
            "ip": self.ip_address,
            "port": self.port,
            "txt": dict(self.txt),
        }

    def __enter__(self) -> "MDNSAdvertiser":
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()
