"""Discover active CN PlayHub Android receivers through DNS-SD / mDNS."""
from __future__ import annotations

import ipaddress
import json
import threading
import time
import urllib.request

from PySide6.QtCore import QObject, Signal
from zeroconf import IPVersion, ServiceBrowser, Zeroconf

SERVICE_TYPE = "_cnphrx._tcp.local."
EXPECTED_SERVICE = "CN PlayHub WiFi Receiver"
EXPECTED_PROTOCOL = 1


class _ReceiverListener:
    def __init__(self, owner):
        self.owner = owner

    def add_service(self, zeroconf, service_type, name):
        self.owner._service_seen(zeroconf, name)

    def update_service(self, zeroconf, service_type, name):
        self.owner._service_seen(zeroconf, name)

    def remove_service(self, zeroconf, service_type, name):
        self.owner._service_removed(name)


class WifiReceiverDiscovery(QObject):
    """Background mDNS discovery plus HTTP health validation and expiry."""

    devicesChanged = Signal(list)
    errorChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread = None
        self._zeroconf = None
        self._browser = None
        self._known_services = set()
        self._probing = set()
        self._next_probe = {}
        self._failures = {}
        self._devices = {}

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="CNPH-WiFi-Receiver-Discovery",
                daemon=True,
            )
            self._thread.start()

    def stop(self):
        self._stop_event.set()
        with self._lock:
            browser = self._browser
            zeroconf = self._zeroconf
            self._browser = None
            self._zeroconf = None
        if browser is not None:
            try:
                browser.cancel()
            except Exception:
                pass
        if zeroconf is not None:
            try:
                zeroconf.close()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.5)

    def _run(self):
        zeroconf = None
        browser = None
        try:
            zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
            browser = ServiceBrowser(
                zeroconf, SERVICE_TYPE, _ReceiverListener(self)
            )
            with self._lock:
                self._zeroconf = zeroconf
                self._browser = browser

            while not self._stop_event.wait(1.0):
                now = time.monotonic()
                with self._lock:
                    due = [
                        name for name in self._known_services
                        if name not in self._probing
                        and now >= self._next_probe.get(name, 0.0)
                    ]
                    for name in due:
                        self._probing.add(name)
                        self._next_probe[name] = now + 8.0
                for name in due:
                    threading.Thread(
                        target=self._resolve_and_check,
                        args=(zeroconf, name),
                        name="CNPH-WiFi-Probe",
                        daemon=True,
                    ).start()
        except Exception as exc:
            if not self._stop_event.is_set():
                self.errorChanged.emit("mDNS discovery failed: " + str(exc))
        finally:
            with self._lock:
                if self._browser is browser:
                    self._browser = None
                if self._zeroconf is zeroconf:
                    self._zeroconf = None
            if browser is not None:
                try:
                    browser.cancel()
                except Exception:
                    pass
            if zeroconf is not None:
                try:
                    zeroconf.close()
                except Exception:
                    pass

    def _service_seen(self, zeroconf, name):
        with self._lock:
            self._known_services.add(name)
            self._next_probe[name] = 0.0
            if name in self._probing:
                return
            self._probing.add(name)
        threading.Thread(
            target=self._resolve_and_check,
            args=(zeroconf, name),
            name="CNPH-WiFi-Resolve",
            daemon=True,
        ).start()

    def _service_removed(self, name):
        with self._lock:
            self._known_services.discard(name)
            self._probing.discard(name)
            self._next_probe.pop(name, None)
            self._failures.pop(name, None)
            changed = self._devices.pop(name, None) is not None
        if changed:
            self._emit_devices()

    @staticmethod
    def _health_payload(address, port):
        request = urllib.request.Request(
            f"http://{address}:{int(port)}/health",
            headers={"Accept": "application/json", "Cache-Control": "no-cache"},
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=2.0) as response:
            if response.status != 200:
                raise OSError(f"health endpoint returned HTTP {response.status}")
            payload = json.loads(response.read(16384).decode("utf-8"))
        if (
            not isinstance(payload, dict)
            or payload.get("ok") is not True
            or payload.get("service") != EXPECTED_SERVICE
            or int(payload.get("protocol") or 0) != EXPECTED_PROTOCOL
            or payload.get("mdns") not in ("_cnphrx._tcp.", "_cnphrx._tcp.local.")
            or payload.get("destination") != "/storage/emulated/0/كافية نت"
            or payload.get("storage_ready") is not True
        ):
            raise ValueError("receiver identity, destination, storage, or protocol did not match")
        return payload

    def _resolve_and_check(self, zeroconf, name):
        try:
            info = zeroconf.get_service_info(SERVICE_TYPE, name, timeout=2200)
            if info is None or not 1 <= int(info.port or 0) <= 65535:
                raise OSError("mDNS service details were not available")
            addresses = []
            for raw_address in info.parsed_addresses(IPVersion.V4Only):
                try:
                    address = ipaddress.ip_address(raw_address)
                except ValueError:
                    continue
                if (
                    isinstance(address, ipaddress.IPv4Address)
                    and address.is_private
                    and not address.is_loopback
                    and not address.is_link_local
                    and not address.is_multicast
                ):
                    addresses.append(str(address))
            if not addresses:
                raise OSError("receiver did not advertise a private IPv4 address")

            last_error = None
            for address in addresses:
                try:
                    health = self._health_payload(address, info.port)
                    model = str(health.get("device") or "Android")
                    manufacturer = str(health.get("manufacturer") or "").strip()
                    label = (manufacturer + " " + model).strip()
                    row = {
                        "serial": "wifi:" + name,
                        "type": "wifi_receiver",
                        "name": label or model,
                        "model": model,
                        "manufacturer": manufacturer,
                        "ip": address,
                        "port": int(info.port),
                        "url": f"http://{address}:{int(info.port)}",
                        "android_sdk": int(health.get("android_sdk") or 0),
                        "version": str(health.get("version") or ""),
                        "protocol": EXPECTED_PROTOCOL,
                        "auth_required": bool(health.get("auth_required", False)),
                        "service_instance": name,
                        "last_seen": time.time(),
                    }
                    with self._lock:
                        if name not in self._known_services or self._stop_event.is_set():
                            return
                        self._devices[name] = row
                        self._failures[name] = 0
                        self._next_probe[name] = time.monotonic() + 8.0
                    self._emit_devices()
                    return
                except Exception as exc:
                    last_error = exc
            raise OSError(str(last_error or "receiver health check failed"))
        except Exception:
            remove = False
            with self._lock:
                if name in self._known_services:
                    failures = self._failures.get(name, 0) + 1
                    self._failures[name] = failures
                    self._next_probe[name] = time.monotonic() + 3.0
                    if failures >= 3 and self._devices.pop(name, None) is not None:
                        remove = True
            if remove:
                self._emit_devices()
        finally:
            with self._lock:
                self._probing.discard(name)

    def _emit_devices(self):
        with self._lock:
            rows = [
                dict(item)
                for item in sorted(
                    self._devices.values(),
                    key=lambda value: (
                        str(value.get("name") or "").casefold(),
                        str(value.get("ip") or ""),
                    ),
                )
            ]
        self.devicesChanged.emit(rows)
