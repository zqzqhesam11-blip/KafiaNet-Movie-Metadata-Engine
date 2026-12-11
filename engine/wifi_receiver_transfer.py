"""Streaming HTTP upload client for CN PlayHub Wi-Fi Receiver phones."""
from __future__ import annotations

import http.client
import ipaddress
import json
from pathlib import Path
from urllib.parse import urlencode


class WifiReceiverTransferError(RuntimeError):
    """A receiver upload failed or was cancelled."""


class WifiReceiverTransferCancelled(WifiReceiverTransferError):
    """The user cancelled a Wi-Fi receiver upload."""


class WifiReceiverConnectionError(WifiReceiverTransferError):
    """The phone receiver is temporarily unreachable."""


class WifiReceiverInsufficientStorageError(WifiReceiverTransferError):
    """The receiver explicitly reported insufficient phone storage."""


def _decode_json_response(response):
    try:
        raw = response.read(65536)
    except (OSError, http.client.HTTPException, TimeoutError) as exc:
        raise WifiReceiverConnectionError("انقطع الاتصال قبل استلام رد الهاتف.") from exc
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WifiReceiverTransferError(
            f"رد الهاتف غير صالح (HTTP {response.status})."
        ) from exc
    if not isinstance(payload, dict):
        raise WifiReceiverTransferError("رد الهاتف لا يحتوي بيانات نقل صالحة.")
    return payload


def _storage_failure(status, payload):
    detail = str(payload.get("error") or "").casefold()
    code = str(payload.get("code") or "").upper()
    markers = (
        "no space left on device",
        "not enough free space",
        "not enough space",
        "insufficient storage",
        "insufficient space",
        "storage is full",
        "storage full",
        "enospc",
        "errno 28",
    )
    return status == 507 or code == "INSUFFICIENT_STORAGE" or any(
        marker in detail for marker in markers
    )


def _validate_upload_request(host, port, folder_name, subfolder):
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
        raise WifiReceiverTransferError(
            "عنوان الهاتف أو مسار مجلد الاستقبال غير صالح."
        ) from exc
    return str(address), port, folder, nested


def _request_destination_check(host, port, query):
    connection = http.client.HTTPConnection(host, port, timeout=15)
    try:
        try:
            connection.request(
                "GET",
                "/upload/check?" + query,
                headers={"Accept": "application/json", "Connection": "close"},
            )
            response = connection.getresponse()
        except (OSError, http.client.HTTPException, TimeoutError) as exc:
            raise WifiReceiverConnectionError(
                "انقطع الاتصال بالهاتف أثناء التحقق من الملف."
            ) from exc
        payload = _decode_json_response(response)
        if _storage_failure(response.status, payload):
            raise WifiReceiverInsufficientStorageError(
                "INSUFFICIENT_STORAGE: "
                + str(payload.get("error") or "Not enough free space")
            )
        if response.status == 404:
            raise WifiReceiverTransferError(
                "تطبيق الاستقبال على الهاتف قديم. حدّث CN PlayHub Wi-Fi Receiver حتى يدعم تخطي الملفات الموجودة."
            )
        if response.status != 200 or payload.get("ok") is not True:
            raise WifiReceiverTransferError(
                str(payload.get("error") or f"فشل فحص الوجهة (HTTP {response.status}).")
            )
        return payload
    finally:
        connection.close()


def _transfer_headers(
    transfer_id,
    length,
    transfer_total_bytes,
    transfer_completed_bytes,
    transfer_file_index,
    transfer_file_count,
):
    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(length),
        "Connection": "close",
    }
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
        headers.update({
            "X-CNPH-Transfer-Id": safe_transfer_id,
            "X-CNPH-Transfer-Total-Bytes": str(total),
            "X-CNPH-Transfer-Completed-Bytes": str(completed),
            "X-CNPH-Transfer-File-Index": str(index),
            "X-CNPH-Transfer-File-Count": str(count),
        })
    return headers


def _confirm_existing_file_skipped(
    host, port, query, folder, nested, source_name,
    transfer_id, transfer_total_bytes, transfer_completed_bytes,
    transfer_file_index, transfer_file_count,
):
    connection = http.client.HTTPConnection(host, port, timeout=30)
    try:
        headers = _transfer_headers(
            transfer_id, 0, transfer_total_bytes, transfer_completed_bytes,
            transfer_file_index, transfer_file_count,
        )
        try:
            connection.request(
                "POST", "/upload?" + query, body=b"", headers=headers
            )
            response = connection.getresponse()
        except (OSError, http.client.HTTPException, TimeoutError) as exc:
            raise WifiReceiverConnectionError(
                "انقطع الاتصال بالهاتف أثناء تأكيد تخطي الملف الموجود."
            ) from exc
        payload = _decode_json_response(response)
        if _storage_failure(response.status, payload):
            raise WifiReceiverInsufficientStorageError(
                "INSUFFICIENT_STORAGE: "
                + str(payload.get("error") or "Not enough free space")
            )
        if response.status == 404:
            raise WifiReceiverTransferError(
                "تطبيق الاستقبال على الهاتف قديم. حدّث CN PlayHub Wi-Fi Receiver."
            )
        if response.status not in (200, 201) or payload.get("ok") is not True:
            raise WifiReceiverTransferError(
                str(payload.get("error") or f"تعذر تأكيد تخطي الملف (HTTP {response.status}).")
            )
        return {
            "ok": True,
            "skipped": True,
            "name": str(payload.get("name") or source_name),
            "bytes": 0,
            "path": str(payload.get("path") or ""),
            "folder": folder,
            "relative_subfolder": nested,
        }
    finally:
        connection.close()


def _upload_receiver_file_once(
    host, port, source, folder, nested, cancel_event, progress_callback,
    transfer_id, transfer_total_bytes, transfer_completed_bytes,
    transfer_file_index, transfer_file_count,
):
    try:
        length = source.stat().st_size
    except OSError as exc:
        raise WifiReceiverTransferError(
            "تعذر قراءة معلومات ملف المصدر " + source.name + ": " + str(exc)
        ) from exc
    query = urlencode({"folder": folder, "subfolder": nested, "name": source.name})
    check = _request_destination_check(host, port, query)
    if check.get("exists"):
        return _confirm_existing_file_skipped(
            host, port, query, folder, nested, source.name,
            transfer_id, transfer_total_bytes, transfer_completed_bytes,
            transfer_file_index, transfer_file_count,
        )
    available_bytes = check.get("free_bytes")
    if available_bytes is not None:
        try:
            available_bytes = max(0, int(available_bytes))
        except (TypeError, ValueError) as exc:
            raise WifiReceiverTransferError(
                "أرسل الهاتف قيمة غير صالحة للمساحة المتاحة."
            ) from exc
        if available_bytes < length:
            raise WifiReceiverInsufficientStorageError(
                "INSUFFICIENT_STORAGE: Not enough free space "
                f"(needed {length} bytes, available {available_bytes} bytes)"
            )

    connection = http.client.HTTPConnection(host, port, timeout=120)
    sent = 0
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")
        connection.putrequest("POST", "/upload?" + query)
        for header, value in _transfer_headers(
            transfer_id, length, transfer_total_bytes,
            transfer_completed_bytes, transfer_file_index, transfer_file_count,
        ).items():
            connection.putheader(header, value)
        try:
            connection.endheaders()
        except (OSError, http.client.HTTPException, TimeoutError) as exc:
            raise WifiReceiverConnectionError(
                "تعذر إنشاء اتصال الرفع بالهاتف."
            ) from exc

        try:
            stream = source.open("rb")
        except OSError as exc:
            raise WifiReceiverTransferError(
                "تعذر فتح ملف المصدر " + source.name + ": " + str(exc)
            ) from exc
        with stream:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")
                try:
                    chunk = stream.read(1024 * 1024)
                except OSError as exc:
                    raise WifiReceiverTransferError(
                        "تعذر قراءة ملف المصدر " + source.name + ": " + str(exc)
                    ) from exc
                if not chunk:
                    break
                try:
                    connection.send(chunk)
                except (OSError, http.client.HTTPException, TimeoutError) as exc:
                    raise WifiReceiverConnectionError(
                        "انقطع الاتصال أثناء إرسال " + source.name + "."
                    ) from exc
                sent += len(chunk)
                if progress_callback is not None:
                    progress_callback(sent, length)

        if sent != length:
            raise WifiReceiverTransferError(
                f"تغير حجم الملف أثناء الإرسال: المتوقع {length} والمُرسل {sent}."
            )
        if cancel_event is not None and cancel_event.is_set():
            raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")

        try:
            response = connection.getresponse()
        except (OSError, http.client.HTTPException, TimeoutError) as exc:
            raise WifiReceiverConnectionError(
                "انقطع اتصال الهاتف قبل تأكيد حفظ " + source.name + "."
            ) from exc
        payload = _decode_json_response(response)
        if _storage_failure(response.status, payload):
            raise WifiReceiverInsufficientStorageError(
                "INSUFFICIENT_STORAGE: "
                + str(payload.get("error") or "Not enough free space")
            )
        if response.status not in (200, 201) or payload.get("ok") is not True:
            raise WifiReceiverTransferError(
                str(payload.get("error") or f"HTTP {response.status}")
            )
        if payload.get("skipped") is True:
            payload["bytes"] = 0
            return payload
        if int(payload.get("bytes") or 0) != length:
            raise WifiReceiverTransferError(
                "أبلغ الهاتف عن حجم مستلم لا يطابق حجم الملف المرسل."
            )
        payload["skipped"] = False
        return payload
    finally:
        connection.close()


def upload_receiver_file(
    host, port, source_path, folder_name, subfolder="",
    cancel_event=None, progress_callback=None, *,
    transfer_id=None, transfer_total_bytes=None, transfer_completed_bytes=0,
    transfer_file_index=1, transfer_file_count=1, reconnect_callback=None,
):
    """Retry only this file after a connection loss; completed files stay intact."""
    source = Path(source_path)
    if not source.is_file():
        raise WifiReceiverTransferError("مصدر الملف لم يعد متاحاً: " + str(source))
    address, port, folder, nested = _validate_upload_request(
        host, port, folder_name, subfolder
    )
    while True:
        try:
            return _upload_receiver_file_once(
                address, port, source, folder, nested, cancel_event,
                progress_callback, transfer_id, transfer_total_bytes,
                transfer_completed_bytes, transfer_file_index, transfer_file_count,
            )
        except WifiReceiverConnectionError as exc:
            if reconnect_callback is None:
                raise
            if cancel_event is not None and cancel_event.is_set():
                raise WifiReceiverTransferCancelled(
                    "تم إلغاء الإرسال أثناء انتظار اتصال الهاتف."
                ) from exc
            connection = reconnect_callback(exc)
            if isinstance(connection, dict):
                address = str(connection.get("ip") or address)
                port = int(connection.get("port") or port)
            elif isinstance(connection, (tuple, list)) and len(connection) == 2:
                address = str(connection[0] or address)
                port = int(connection[1] or port)
            elif connection is False:
                raise
            address, port, folder, nested = _validate_upload_request(
                address, port, folder, nested
            )
