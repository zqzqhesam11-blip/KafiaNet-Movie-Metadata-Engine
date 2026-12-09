"""Serve only the bundled CN PlayHub Wi-Fi receiver APK over the local network.

The listener is owned by the desktop application lifecycle. It does not spawn a
separate Python process and never exposes the android_support directory listing.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


LOGGER = logging.getLogger("cn_playhub.wifi_receiver_apk_server")
DOWNLOAD_FILENAME = "CNPlayHubWiFiReceiver.apk"
DOWNLOAD_PATH = "/" + DOWNLOAD_FILENAME
INDEX_BODY = (
    "<!doctype html><html lang=\"ar\"><meta charset=\"utf-8\">"
    "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
    "<title>CN PlayHub</title><body>"
    "<h2>CN PlayHub Wi-Fi Receiver</h2>"
    "<p><a href=\"" + DOWNLOAD_PATH + "\">تنزيل تطبيق استقبال Wi-Fi</a></p>"
    "</body></html>"
).encode("utf-8")


class _ApkHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


class WifiReceiverApkDownloadServer:
    """Lifecycle-managed HTTP endpoint for one bundled APK file."""

    def __init__(
        self,
        apk_path: str | Path,
        *,
        host: str = "0.0.0.0",
        port: int = 8765,
    ):
        self.apk_path = Path(apk_path)
        self.host = str(host)
        self.port = int(port)
        self._server: _ApkHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.RLock()

    @staticmethod
    def _handler_for(apk_path: Path):
        class ApkRequestHandler(BaseHTTPRequestHandler):
            server_version = "CNPlayHubAPK"
            sys_version = ""

            def log_message(self, fmt, *args):
                LOGGER.info(
                    "APK HTTP %s - %s",
                    self.client_address[0],
                    fmt % args,
                )

            def _send(self, status: int, body: bytes, content_type: str, *, head: bool):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if not head and body:
                    self.wfile.write(body)

            def _client_allowed(self) -> bool:
                try:
                    address = ipaddress.ip_address(self.client_address[0])
                except ValueError:
                    return False
                return bool(address.is_private or address.is_loopback)

            def _dispatch(self, *, head: bool):
                if not self._client_allowed():
                    self._send(403, b"LAN clients only", "text/plain; charset=utf-8", head=head)
                    return

                route = urlsplit(self.path).path
                if route in ("/", "/index.html"):
                    self._send(200, INDEX_BODY, "text/html; charset=utf-8", head=head)
                    return
                if route != DOWNLOAD_PATH:
                    self._send(404, b"Not found", "text/plain; charset=utf-8", head=head)
                    return

                try:
                    file_size = apk_path.stat().st_size
                    if not apk_path.is_file():
                        raise FileNotFoundError(str(apk_path))
                except OSError:
                    self._send(404, b"APK unavailable", "text/plain; charset=utf-8", head=head)
                    return

                self.send_response(200)
                self.send_header(
                    "Content-Type", "application/vnd.android.package-archive"
                )
                self.send_header("Content-Length", str(file_size))
                self.send_header(
                    "Content-Disposition",
                    'attachment; filename="' + DOWNLOAD_FILENAME + '"',
                )
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if head:
                    return

                try:
                    with apk_path.open("rb") as source:
                        while True:
                            chunk = source.read(1024 * 128)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    LOGGER.info("APK download client disconnected: %s", self.client_address[0])
                except OSError:
                    LOGGER.exception("APK download failed for %s", self.client_address[0])

            def do_GET(self):
                self._dispatch(head=False)

            def do_HEAD(self):
                self._dispatch(head=True)

        return ApkRequestHandler

    @staticmethod
    def _local_ipv4_addresses() -> list[str]:
        addresses: set[str] = set()
        try:
            for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                candidate = ipaddress.ip_address(item[4][0])
                if isinstance(candidate, ipaddress.IPv4Address) and candidate.is_private and not candidate.is_loopback:
                    addresses.add(str(candidate))
        except OSError:
            pass

        # A UDP connect selects the default route without sending any packet.
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("192.0.2.1", 9))
            candidate = ipaddress.ip_address(probe.getsockname()[0])
            if candidate.is_private and not candidate.is_loopback:
                addresses.add(str(candidate))
        except OSError:
            pass
        finally:
            probe.close()

        return sorted(addresses)

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._server is not None and self._thread is not None and self._thread.is_alive()

    def get_download_urls(self) -> list[str]:
        with self._lock:
            server = self._server
            port = int(server.server_address[1]) if server is not None else self.port
        return [
            f"http://{address}:{port}{DOWNLOAD_PATH}"
            for address in self._local_ipv4_addresses()
        ]

    def start(self) -> list[str]:
        with self._lock:
            if self._server is not None:
                return self.get_download_urls()
            if not self.apk_path.is_file():
                raise FileNotFoundError(
                    f"Bundled Wi-Fi receiver APK was not found: {self.apk_path}"
                )

            server = _ApkHTTPServer(
                (self.host, self.port),
                self._handler_for(self.apk_path),
            )
            self.port = int(server.server_address[1])
            server.timeout = 0.25
            server.daemon_threads = True
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._serve,
                args=(server,),
                name="CNPH-WiFi-APK-HTTP",
                daemon=True,
            )
            self._server = server
            self._thread = thread
            thread.start()

        urls = self.get_download_urls()
        LOGGER.info(
            "Wi-Fi receiver APK download server started | bind=%s:%s | apk=%s | urls=%s",
            self.host,
            self.port,
            self.apk_path,
            urls,
        )
        return urls

    def _serve(self, server: _ApkHTTPServer):
        while not self._stop_event.is_set():
            try:
                server.handle_request()
            except OSError:
                if not self._stop_event.is_set():
                    LOGGER.exception("Wi-Fi receiver APK HTTP listener failed")
                break

    def stop(self):
        with self._lock:
            server = self._server
            thread = self._thread
            if server is None:
                return
            self._stop_event.set()

        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        server.server_close()

        with self._lock:
            if self._server is server:
                self._server = None
                self._thread = None

        LOGGER.info("Wi-Fi receiver APK download server stopped | port=%s", self.port)
