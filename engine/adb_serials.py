"""Classify ADB serials that represent a wireless debugging connection."""
from __future__ import annotations

import ipaddress


_MDNS_WIRELESS_CONNECT_SUFFIX = "._adb-tls-connect._tcp"


def is_wireless_adb_serial(serial: str) -> bool:
    """Return True for IP:port ADB TCP serials and Android 11+ mDNS TLS serials.

    Plain USB serials (for example RF8M92Q8EEM), emulator transports, and
    mDNS pairing service names are deliberately rejected.
    """
    value = str(serial or "").strip()
    if not value or any(character.isspace() for character in value):
        return False

    if value.startswith("adb-") and value.endswith(_MDNS_WIRELESS_CONNECT_SUFFIX):
        instance = value[:-len(_MDNS_WIRELESS_CONNECT_SUFFIX)]
        return len(instance) > len("adb-")

    host, separator, port_text = value.rpartition(":")
    if not separator or not host or not port_text:
        return False

    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]

    try:
        ipaddress.ip_address(host)
        port = int(port_text)
    except (TypeError, ValueError):
        return False

    return 1 <= port <= 65535
