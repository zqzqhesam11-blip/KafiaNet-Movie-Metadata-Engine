"""Streaming HTTP upload client for CN PlayHub WiFi Receiver phones."""
from __future__ import annotations

import http.client
import ipaddress
import json
from pathlib import Path
from urllib.parse import urlencode


class WifiReceiverTransferError(RuntimeError):
    """A receiver upload failed or was cancelled."""


class WifiReceiverTransferCancelled(WifiReceiverTransferError):
    """The user cancelled a WiFi receiver upload."""


def upload_receiver_file(
    host,
    port,
    source_path,
    folder_name,
    subfolder="",
    cancel_event=None,
    progress_callback=None,
    *,
    transfer_id=None,
    transfer_total_bytes=None,
    transfer_completed_bytes=0,
    transfer_file_index=1,
    transfer_file_count=1,
):
    """Stream one file to /upload while retaining the selected folder hierarchy."""
    source = Path(source_path)
    if not source.is_file():
        raise WifiReceiverTransferError("مصدر الملف لم يعد متاحاً: " + str(source))

    try:
        address = ipaddress.ip_address(str(host))
        if (
            not isinstance(address, ipaddress.IPv4Address)
            or not address.is_private
            or address.is_link_local
            or address.is_multicast
        ):
            raise ValueError("receiver address must be a private IPv4 address")
        port = int(port)
        if not 1 <= port <= 65535:
            raise ValueError("invalid receiver port")
        folder = str(folder_name or "").strip()
        if (
            not folder or folder in (".", "..")
            or any(char in folder for char in ("/", "\\", ":", "\x00"))
        ):
            raise ValueError("invalid destination folder")
        nested = str(subfolder or "").replace("\\", "/")
        if any(part in (".", "..") for part in nested.split("/")):
            raise ValueError("invalid destination subfolder")
    except (TypeError, ValueError) as exc:
        raise WifiReceiverTransferError("عنوان الهاتف أو مسار مجلد الاستقبال غير صالح.") from exc

    length = source.stat().st_size
    query = urlencode({
        "folder": folder,
        "subfolder": nested,
        "name": source.name,
    })
    connection = http.client.HTTPConnection(str(address), port, timeout=120)
    sent = 0
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")
        connection.putrequest("POST", "/upload?" + query)
        connection.putheader("Content-Type", "application/octet-stream")
        connection.putheader("Content-Length", str(length))
        if transfer_id:
            safe_transfer_id = "".join(
                character for character in str(transfer_id)
                if character.isalnum() or character in "-_"
            )[:80]
            if not safe_transfer_id:
                raise WifiReceiverTransferError("معرّف جلسة النقل غير صالح.")
            total = max(length, int(transfer_total_bytes or length))
            completed = max(0, min(total, int(transfer_completed_bytes or 0)))
            count = max(1, int(transfer_file_count or 1))
            index = max(1, min(count, int(transfer_file_index or 1)))
            connection.putheader("X-CNPH-Transfer-Id", safe_transfer_id)
            connection.putheader("X-CNPH-Transfer-Total-Bytes", str(total))
            connection.putheader("X-CNPH-Transfer-Completed-Bytes", str(completed))
            connection.putheader("X-CNPH-Transfer-File-Index", str(index))
            connection.putheader("X-CNPH-Transfer-File-Count", str(count))
        connection.putheader("Connection", "close")
        connection.endheaders()

        with source.open("rb") as stream:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                connection.send(chunk)
                sent += len(chunk)
                if progress_callback is not None:
                    progress_callback(sent, length)

        if sent != length:
            raise WifiReceiverTransferError(
                f"تغير حجم الملف أثناء الإرسال: المتوقع {length} والمُرسل {sent}."
            )
        if cancel_event is not None and cancel_event.is_set():
            raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")

        response = connection.getresponse()
        raw = response.read(65536)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WifiReceiverTransferError(
                f"رد الهاتف غير صالح (HTTP {response.status})."
            ) from exc
        if response.status not in (200, 201) or payload.get("ok") is not True:
            detail = str(payload.get("error") or f"HTTP {response.status}")
            raise WifiReceiverTransferError(detail)
        if int(payload.get("bytes") or 0) != length:
            raise WifiReceiverTransferError(
                "أبلغ الهاتف عن حجم مستلم لا يطابق حجم الملف المرسل."
            )
        return payload
    except WifiReceiverTransferCancelled:
        connection.close()
        raise
    except (OSError, http.client.HTTPException, TimeoutError) as exc:
        raise WifiReceiverTransferError("تعذر إرسال " + source.name + ": " + str(exc)) from exc
    finally:
        connection.close()
