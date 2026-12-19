"""ADB-forwarded streaming into an installed game's own protected filesDir.

The Android-side receiver is part of the target game's APK. CN PlayHub only
starts that in-package component and forwards a loopback TCP port; it never
pushes bytes into /data/user/0 itself and never uses Android/data staging.
"""
from __future__ import annotations

import http.client
import json
import re
import secrets
import socket
import time
from pathlib import Path
from urllib.parse import urlencode
from typing import Any


PRIVATE_GAME_RECEIVER_ACTIVITY = "com.kafianet.privategame.PrivateGameControlActivity"
PRIVATE_GAME_RECEIVER_PORT = 43862


class PrivateGameTransferError(RuntimeError):
    """The target game's private receiver rejected or failed a transfer."""


class PrivateGameInsufficientStorageError(PrivateGameTransferError):
    """The target app's protected data partition has insufficient free space."""


def _result_text(result: Any) -> str:
    return "\n".join(
        value.strip()
        for value in (getattr(result, "stdout", ""), getattr(result, "stderr", ""))
        if str(value or "").strip()
    )


class PrivateGameTransferSession:
    """Own one authenticated receiver session inside the selected game package."""

    def __init__(
        self,
        *,
        engine: Any,
        adb: Any,
        device: str,
        package_id: str,
        private_root: str,
    ) -> None:
        self.engine = engine
        self.adb = adb
        self.device = str(device)
        self.package_id = str(package_id)
        self.private_root = str(private_root).strip("/\\")
        if not self.package_id or not self.private_root:
            raise ValueError("Package ID ومسار التخزين الخاص مطلوبان.")
        self.token = secrets.token_urlsafe(36)
        self.host_port: int | None = None
        self.started = False
        self.control_started = False

    def _check_cancelled(self) -> None:
        event = getattr(self.engine, "_cancel_event", None)
        if event is not None and event.is_set():
            raise PrivateGameTransferError("تم إلغاء نقل الملفات إلى التخزين الخاص.")

    def _control_activity(self, command: str) -> None:
        args = [
            "shell", "am", "start", "-W", "-n",
            self.package_id + "/" + PRIVATE_GAME_RECEIVER_ACTIVITY,
            "--es", "command", command,
        ]
        if command == "start":
            args.extend(["--es", "token", self.token])
        result = self.adb.run_long(args, timeout=90)
        output = _result_text(result)
        if result.returncode != 0 or "Status: ok" not in output:
            raise PrivateGameTransferError(
                "تعذر تشغيل مستقبل النقل المدمج في "
                + self.package_id + ": " + (output or "Android لم يؤكد فتح مكوّن الاستقبال.")
            )
        self.control_started = command == "start"

    def _forward(self) -> None:
        result = self.adb.run(
            ["forward", "tcp:0", f"tcp:{PRIVATE_GAME_RECEIVER_PORT}"],
            timeout=30,
        )
        output = _result_text(result)
        if result.returncode != 0:
            raise PrivateGameTransferError(
                "تعذر إنشاء ADB Forward إلى مستقبل اللعبة: "
                + (output or "adb forward failed")
            )
        match = re.search(r"(?m)^\s*(\d{1,5})\s*$", output)
        if not match:
            raise PrivateGameTransferError(
                "لم يرجع ADB رقم منفذ محلي صالحًا: " + (output or "empty output")
            )
        port = int(match.group(1))
        if not 1 <= port <= 65535:
            raise PrivateGameTransferError("ADB Forward أعاد منفذًا خارج النطاق.")
        self.host_port = port

    def _http_json(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        timeout: int = 60,
    ) -> tuple[int, dict[str, Any]]:
        if self.host_port is None:
            raise PrivateGameTransferError("قناة ADB Forward غير جاهزة.")
        connection = http.client.HTTPConnection("127.0.0.1", self.host_port, timeout=timeout)
        request_headers = {
            "Accept": "application/json",
            "X-CNPH-Token": self.token,
            "Connection": "close",
        }
        if headers:
            request_headers.update(headers)
        try:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            raw = response.read(1024 * 1024)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PrivateGameTransferError(
                    f"رد مستقبل اللعبة غير صالح (HTTP {response.status})."
                ) from exc
            if not isinstance(payload, dict):
                raise PrivateGameTransferError("رد مستقبل اللعبة لا يحتوي JSON object.")
            return int(response.status), payload
        except (OSError, http.client.HTTPException, TimeoutError) as exc:
            raise ConnectionError("انقطع الاتصال بمستقبل التخزين الخاص: " + str(exc)) from exc
        finally:
            connection.close()

    def _health(self) -> dict[str, Any]:
        status, payload = self._http_json("GET", "/health", timeout=10)
        if (
            status != 200
            or payload.get("ok") is not True
            or payload.get("service") != "CN PlayHub Private Game Receiver"
            or int(payload.get("protocol") or 0) != 1
            or payload.get("package") != self.package_id
            or payload.get("storage_ready") is not True
        ):
            raise PrivateGameTransferError(
                "هوية مستقبل اللعبة أو حزمة Android أو جذر التخزين المحمي غير مطابق."
            )
        root = str(payload.get("root") or "").replace("\\", "/")
        expected_roots = {
            "/data/user/0/" + self.package_id + "/files/" + self.private_root,
            "/data/data/" + self.package_id + "/files/" + self.private_root,
        }
        if root not in expected_roots:
            raise PrivateGameTransferError(
                "مستقبل اللعبة لا يكتب في filesDir المحمي المتوقع: " + root
            )
        return payload

    def _wait_for_health(self) -> dict[str, Any]:
        last_error: Exception | None = None
        for _ in range(30):
            self._check_cancelled()
            try:
                result = self._health()
                self.started = True
                return result
            except (ConnectionError, PrivateGameTransferError) as exc:
                last_error = exc
                time.sleep(0.5)
        raise PrivateGameTransferError(
            "لم يصبح مستقبل اللعبة جاهزًا على منفذ ADB Forward: "
            + str(last_error or "timeout")
        )

    def start(self) -> dict[str, Any]:
        if self.started and self.host_port is not None:
            return self._health()
        self._check_cancelled()
        try:
            self._control_activity("start")
            self._forward()
            return self._wait_for_health()
        except Exception:
            self.close()
            raise

    def _recover_connection(self) -> None:
        if self.host_port is not None:
            self.adb.run(["forward", "--remove", f"tcp:{self.host_port}"], timeout=15)
            self.host_port = None
        self._check_cancelled()
        self._control_activity("start")
        self._forward()
        self._wait_for_health()

    @staticmethod
    def _safe_relative_path(value: str) -> str:
        normalized = str(value or "").replace("\\", "/")
        parts = normalized.split("/")
        if (
            not normalized
            or normalized.startswith("/")
            or normalized.endswith("/")
            or any(part in ("", ".", "..") for part in parts)
            or any("\x00" in part or ":" in part for part in parts)
        ):
            raise PrivateGameTransferError("مسار الملف النسبي إلى اللعبة غير آمن.")
        return "/".join(parts)

    def upload_file(
        self,
        source_path: str | Path,
        relative_path: str,
        *,
        progress_callback=None,
        transfer_id: str = "",
        transfer_total_bytes: int = 0,
        transfer_completed_bytes: int = 0,
        transfer_file_index: int = 1,
        transfer_file_count: int = 1,
    ) -> dict[str, Any]:
        source = Path(source_path)
        if not source.is_file() or source.is_symlink():
            raise PrivateGameTransferError("ملف المصدر غير موجود أو ليس ملفًا عاديًا: " + str(source))
        relative = self._safe_relative_path(relative_path)
        length = source.stat().st_size
        query = urlencode({"path": relative})

        for attempt in range(2):
            self._check_cancelled()
            try:
                status, check = self._http_json(
                    "GET", "/upload/check?" + query, timeout=60
                )
                if status != 200 or check.get("ok") is not True:
                    raise PrivateGameTransferError(
                        str(check.get("error") or f"فشل فحص الملف (HTTP {status}).")
                    )
                if check.get("exists"):
                    existing_size = int(check.get("size") or 0)
                    if existing_size != length:
                        raise PrivateGameTransferError(
                            "يوجد ملف بالاسم نفسه داخل تخزين اللعبة لكن حجمه مختلف؛ "
                            "حافظنا عليه ولم نستبدله: " + relative
                        )
                    return {
                        "ok": True, "skipped": True, "name": source.name,
                        "bytes": 0, "size": existing_size, "path": check.get("path", ""),
                    }
                free_bytes = int(check.get("free_bytes") or 0)
                if free_bytes < length:
                    raise PrivateGameInsufficientStorageError(
                        "INSUFFICIENT_STORAGE: المساحة الحرة داخل التخزين المحمي غير كافية "
                        f"(المطلوب {length} بايت والمتاح {free_bytes} بايت)."
                    )

                connection = http.client.HTTPConnection(
                    "127.0.0.1", int(self.host_port or 0), timeout=120
                )
                sent = 0
                try:
                    connection.putrequest("POST", "/upload?" + query)
                    headers = {
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(length),
                        "X-CNPH-Token": self.token,
                        "X-CNPH-Transfer-Id": transfer_id or "private-game",
                        "X-CNPH-Transfer-Total-Bytes": str(max(length, int(transfer_total_bytes or length))),
                        "X-CNPH-Transfer-Completed-Bytes": str(max(0, int(transfer_completed_bytes or 0))),
                        "X-CNPH-Transfer-File-Index": str(max(1, int(transfer_file_index or 1))),
                        "X-CNPH-Transfer-File-Count": str(max(1, int(transfer_file_count or 1))),
                        "Connection": "close",
                    }
                    for key, value in headers.items():
                        connection.putheader(key, value)
                    connection.endheaders()
                    with source.open("rb") as stream:
                        while True:
                            self._check_cancelled()
                            chunk = stream.read(1024 * 1024)
                            if not chunk:
                                break
                            connection.send(chunk)
                            sent += len(chunk)
                            if progress_callback is not None:
                                progress_callback(sent, length)
                    if sent != length:
                        raise PrivateGameTransferError(
                            f"حجم الملف تغير أثناء الإرسال: المتوقع {length} والمُرسل {sent}."
                        )
                    response = connection.getresponse()
                    raw = response.read(1024 * 1024)
                    try:
                        payload = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise PrivateGameTransferError(
                            f"رد استقبال الملف غير صالح (HTTP {response.status})."
                        ) from exc
                    if not isinstance(payload, dict):
                        raise PrivateGameTransferError("رد استقبال الملف غير صالح.")
                    if response.status == 507 or payload.get("code") == "INSUFFICIENT_STORAGE":
                        raise PrivateGameInsufficientStorageError(
                            "INSUFFICIENT_STORAGE: "
                            + str(payload.get("error") or "لا توجد مساحة كافية.")
                        )
                    if response.status not in (200, 201) or payload.get("ok") is not True:
                        raise PrivateGameTransferError(
                            str(payload.get("error") or f"فشل استقبال الملف (HTTP {response.status}).")
                        )
                    if payload.get("skipped") is True:
                        if int(payload.get("size") or 0) != length:
                            raise PrivateGameTransferError("الملف الموجود لا يطابق حجم المصدر.")
                        return payload
                    if int(payload.get("bytes") or 0) != length or int(payload.get("size") or 0) != length:
                        raise PrivateGameTransferError(
                            "المستقبل لم يؤكد كتابة الحجم الكامل للملف في التخزين المحمي."
                        )
                    return payload
                finally:
                    connection.close()
            except ConnectionError:
                if attempt:
                    raise
                self._recover_connection()
            except (OSError, http.client.HTTPException, TimeoutError) as exc:
                if attempt:
                    raise PrivateGameTransferError(
                        "تعذر إرسال الملف إلى التخزين المحمي: " + str(exc)
                    ) from exc
                self._recover_connection()
        raise PrivateGameTransferError("فشل نقل الملف بعد محاولتين.")

    def upload_tree(
        self,
        source_root: str | Path,
        remote_root: str,
        *,
        label: str,
        progress_callback=None,
        transfer_id: str = "",
        completed_before: int = 0,
        total_bytes: int | None = None,
        file_index_before: int = 0,
        total_file_count: int | None = None,
    ) -> tuple[int, int]:
        source = Path(source_root).resolve(strict=True)
        if not source.is_dir():
            raise PrivateGameTransferError("مصدر اللعبة ليس مجلدًا: " + str(source))
        files: list[Path] = []
        for item in source.rglob("*"):
            if item.is_symlink():
                raise PrivateGameTransferError("مصدر اللعبة يحتوي رابطًا رمزيًا: " + str(item))
            if item.is_file():
                files.append(item)
        files.sort(key=lambda item: item.relative_to(source).as_posix().casefold())
        if not files:
            raise PrivateGameTransferError("مجلد مصدر اللعبة فارغ: " + str(source))

        sizes = {item: item.stat().st_size for item in files}
        bytes_in_tree = sum(sizes.values())
        all_bytes = int(total_bytes if total_bytes is not None else bytes_in_tree)
        all_files = int(total_file_count if total_file_count is not None else len(files))
        completed_bytes = int(completed_before)
        transferred_files = 0
        start_index = int(file_index_before)

        for index, item in enumerate(files, 1):
            self._check_cancelled()
            relative = item.relative_to(source).as_posix()
            remote = self._safe_relative_path(
                str(remote_root).rstrip("/") + "/" + relative
            )
            source_size = sizes[item]
            last_file_sent = 0

            def on_file_progress(sent: int, length: int) -> None:
                nonlocal last_file_sent
                current = completed_bytes + sent
                if progress_callback is not None:
                    progress_callback(
                        min(all_bytes, current),
                        all_bytes,
                        start_index + index,
                        all_files,
                        item.name,
                    )
                last_file_sent = sent

            result = self.upload_file(
                item,
                remote,
                progress_callback=on_file_progress,
                transfer_id=transfer_id,
                transfer_total_bytes=all_bytes,
                transfer_completed_bytes=completed_bytes,
                transfer_file_index=start_index + index,
                transfer_file_count=all_files,
            )
            if result.get("skipped") is not True:
                transferred_files += 1
            completed_bytes += source_size
            if progress_callback is not None:
                progress_callback(
                    min(all_bytes, completed_bytes),
                    all_bytes,
                    start_index + index,
                    all_files,
                    item.name,
                )
        return transferred_files, len(files)

    def tree_summary(self, relative_directory: str) -> tuple[int, int]:
        relative = self._safe_relative_path(relative_directory)
        status, payload = self._http_json(
            "GET", "/tree/summary?" + urlencode({"path": relative}), timeout=300
        )
        if status != 200 or payload.get("ok") is not True:
            raise PrivateGameTransferError(
                str(payload.get("error") or f"تعذر التحقق من مجلد اللعبة (HTTP {status}).")
            )
        return int(payload.get("files") or 0), int(payload.get("bytes") or 0)

    def delete_file(self, relative_path: str) -> None:
        relative = self._safe_relative_path(relative_path)
        status, payload = self._http_json(
            "DELETE", "/file?" + urlencode({"path": relative}), timeout=60
        )
        if status not in (200, 404) or payload.get("ok") is not True:
            raise PrivateGameTransferError(
                str(payload.get("error") or f"تعذر حذف ملف إدخال اللعبة (HTTP {status}).")
            )

    def close(self) -> None:
        if self.host_port is not None:
            try:
                self.adb.run(
                    ["forward", "--remove", f"tcp:{self.host_port}"], timeout=15
                )
            except Exception:
                pass
            self.host_port = None
        if self.control_started:
            try:
                self._control_activity("stop")
            except Exception:
                pass
        self.control_started = False
        self.started = False

    def __enter__(self) -> "PrivateGameTransferSession":
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
