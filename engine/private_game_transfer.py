"""ADB-forwarded streaming into an installed game's own protected filesDir.

The Android-side receiver is part of the target game's APK. CN PlayHub only
starts that in-package component and forwards a loopback TCP port; it never
pushes bytes into /data/user/0 itself and never uses Android/data staging.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import stat
import secrets
import socket
import struct
import time
from pathlib import Path
from urllib.parse import urlencode
from typing import Any


PRIVATE_GAME_RECEIVER_ACTIVITY = "com.kafianet.privategame.PrivateGameControlActivity"
PRIVATE_GAME_RECEIVER_PORT = 43862
PRIVATE_GAME_TRANSFER_CHUNK_BYTES = 4 * 1024 * 1024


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
        shared_root: str = "",
    ) -> None:
        self.engine = engine
        self.adb = adb
        self.device = str(device)
        self.package_id = str(package_id)
        self.private_root = str(private_root).strip("/\\")
        self.shared_root = str(shared_root or "").replace("\\", "/").rstrip("/")
        if self.shared_root and self.shared_root != "/storage/emulated/0/AndUnpr":
            raise ValueError("مسار التخزين المشترك غير مسموح.")
        if not self.package_id or (not self.private_root and not self.shared_root):
            raise ValueError("Package ID ومسار التخزين مطلوبان.")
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
        if self.shared_root:
            expected_roots = {self.shared_root}
        else:
            expected_roots = {
                "/data/user/0/" + self.package_id + "/files/" + self.private_root,
                "/data/data/" + self.package_id + "/files/" + self.private_root,
            }
        if root not in expected_roots:
            raise PrivateGameTransferError(
                "مسار مستقبل اللعبة غير مطابق للوجهة المطلوبة: " + root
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


    def _upload_batch(
        self,
        entries: list[tuple[Path, str, int]],
        *,
        progress_callback=None,
        transfer_id: str = "",
        transfer_total_bytes: int = 0,
        transfer_completed_bytes: int = 0,
        transfer_file_index: int = 1,
        transfer_file_count: int = 1,
    ) -> dict[str, Any]:
        """Send a file group over one authenticated HTTP/ADB connection.

        Each record has a compact binary header (path length, byte length,
        global file index, UTF-8 path) followed by its raw bytes. If USB drops,
        query the receiver's in-memory checkpoint and continue at the first
        file it did not atomically commit.
        """
        if not entries:
            raise PrivateGameTransferError("لا توجد ملفات لإرسالها.")
        if self.host_port is None:
            raise PrivateGameTransferError("قناة ADB Forward غير جاهزة.")

        original_frames: list[tuple[Path, int, bytes, int]] = []
        expected_data_bytes = 0
        for offset, (source, relative, length) in enumerate(entries, 1):
            self._check_cancelled()
            if not source.is_file() or source.is_symlink():
                raise PrivateGameTransferError(
                    "ملف المصدر غير موجود أو ليس ملفًا عاديًا: " + str(source)
                )
            safe_relative = self._safe_relative_path(relative)
            actual_length = source.stat().st_size
            if actual_length != int(length):
                raise PrivateGameTransferError("حجم الملف تغير قبل بدء الإرسال: " + str(source))
            path_bytes = safe_relative.encode("utf-8")
            if not path_bytes or len(path_bytes) > 65536:
                raise PrivateGameTransferError("مسار الملف تجاوز الحد المسموح.")
            global_index = int(transfer_file_index or 1) + offset - 1
            frame_header = struct.pack(
                ">IQI", len(path_bytes), actual_length, global_index
            ) + path_bytes
            original_frames.append((source, actual_length, frame_header, global_index))
            expected_data_bytes += actual_length

        all_bytes = max(expected_data_bytes, int(transfer_total_bytes or expected_data_bytes))
        file_count = max(1, int(transfer_file_count or len(entries)))
        initial_completed = max(0, int(transfer_completed_bytes or 0))
        transfer_key = str(transfer_id or secrets.token_urlsafe(18))
        frames = list(original_frames)
        committed_in_batch_bytes = 0

        for attempt in range(2):
            self._check_cancelled()
            if not frames:
                payload = {
                    "ok": True,
                    "files": len(original_frames),
                    "bytes": expected_data_bytes,
                    "size": expected_data_bytes,
                    "skipped": False,
                    "resumed_complete": True,
                }
                if progress_callback is not None:
                    progress_callback(
                        min(all_bytes, initial_completed + expected_data_bytes),
                        all_bytes,
                        file_count,
                        file_count,
                        original_frames[-1][0].name,
                    )
                return payload

            batch_data_bytes = sum(length for _source, length, _header, _index in frames)
            wire_bytes = sum(
                len(header) + length for _source, length, header, _index in frames
            )
            start_index = frames[0][3]
            connection = http.client.HTTPConnection(
                "127.0.0.1", int(self.host_port or 0), timeout=4 * 60 * 60
            )
            sent_data = 0
            try:
                connection.putrequest("POST", "/batch")
                headers = {
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(wire_bytes),
                    "X-CNPH-Token": self.token,
                    "X-CNPH-Transfer-Id": transfer_key,
                    "X-CNPH-Transfer-Total-Bytes": str(all_bytes),
                    "X-CNPH-Transfer-Completed-Bytes": str(
                        initial_completed + committed_in_batch_bytes
                    ),
                    "X-CNPH-Transfer-File-Index": str(start_index),
                    "X-CNPH-Transfer-File-Count": str(file_count),
                    "X-CNPH-Batch-File-Count": str(len(frames)),
                    "X-CNPH-Batch-Bytes": str(batch_data_bytes),
                    "Connection": "close",
                }
                for key, value in headers.items():
                    connection.putheader(key, value)
                connection.endheaders()
                last_progress_at = 0.0

                def emit_progress(
                    done_bytes: int,
                    file_number: int,
                    file_name: str,
                    *,
                    force: bool = False,
                ) -> None:
                    nonlocal last_progress_at
                    if progress_callback is None:
                        return
                    now = time.monotonic()
                    if force or now - last_progress_at >= 0.15:
                        progress_callback(
                            min(
                                all_bytes,
                                initial_completed + committed_in_batch_bytes + done_bytes,
                            ),
                            all_bytes,
                            file_number,
                            file_count,
                            file_name,
                        )
                        last_progress_at = now

                for source, length, frame_header, global_index in frames:
                    self._check_cancelled()
                    connection.send(frame_header)
                    sent_file = 0
                    with source.open("rb") as stream:
                        while True:
                            self._check_cancelled()
                            chunk = stream.read(PRIVATE_GAME_TRANSFER_CHUNK_BYTES)
                            if not chunk:
                                break
                            connection.send(chunk)
                            sent_file += len(chunk)
                            sent_data += len(chunk)
                            emit_progress(sent_data, global_index, source.name)
                    if sent_file != length:
                        raise PrivateGameTransferError(
                            f"حجم الملف تغير أثناء الإرسال: المتوقع {length} والمُرسل {sent_file}."
                        )
                    emit_progress(sent_data, global_index, source.name)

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
                if response.status == 507 or payload.get("code") == "INSUFFICIENT_STORAGE":
                    raise PrivateGameInsufficientStorageError(
                        "INSUFFICIENT_STORAGE: "
                        + str(payload.get("error") or "لا توجد مساحة كافية.")
                    )
                if response.status not in (200, 201) or payload.get("ok") is not True:
                    raise PrivateGameTransferError(
                        str(payload.get("error") or f"فشل استقبال دفعة الملفات (HTTP {response.status}).")
                    )
                if int(payload.get("files") or 0) != len(frames):
                    raise PrivateGameTransferError("المستقبل لم يؤكد عدد الملفات الكامل للدفعة.")
                if int(payload.get("bytes") or 0) != batch_data_bytes:
                    raise PrivateGameTransferError("المستقبل لم يؤكد حجم البيانات الكامل للدفعة.")

                emit_progress(
                    batch_data_bytes,
                    original_frames[-1][3],
                    original_frames[-1][0].name,
                    force=True,
                )
                payload["files"] = len(original_frames)
                payload["bytes"] = expected_data_bytes
                payload["size"] = expected_data_bytes
                payload["skipped"] = False
                return payload
            except ConnectionError:
                if attempt:
                    raise
                self._recover_connection()
            except (OSError, http.client.HTTPException, TimeoutError) as exc:
                if attempt:
                    raise PrivateGameTransferError(
                        "تعذر إرسال دفعة الملفات إلى التخزين المحمي: " + str(exc)
                    ) from exc
                self._recover_connection()
            finally:
                connection.close()

            # The receiver keeps the last atomically completed file index while
            # its foreground service remains alive. Query only after reconnect;
            # normal transfers still use a single request for the whole batch.
            try:
                status, checkpoint = self._http_json(
                    "GET",
                    "/batch/status?" + urlencode({"transfer_id": transfer_key}),
                    timeout=20,
                )
            except (ConnectionError, PrivateGameTransferError) as exc:
                raise PrivateGameTransferError(
                    "عاد USB لكن تعذر قراءة نقطة استكمال النقل: " + str(exc)
                ) from exc
            if status != 200 or checkpoint.get("ok") is not True:
                raise PrivateGameTransferError(
                    str(checkpoint.get("error") or "تعذر قراءة نقطة استكمال دفعة الملفات.")
                )
            last_completed_index = int(
                checkpoint.get("last_completed_file_index") or 0
            )
            newly_committed = [
                frame for frame in frames if frame[3] <= last_completed_index
            ]
            if newly_committed:
                committed_in_batch_bytes += sum(frame[1] for frame in newly_committed)
            frames = [frame for frame in frames if frame[3] > last_completed_index]

        raise PrivateGameTransferError("فشل نقل دفعة الملفات بعد محاولتين.")

    def upload_files(
        self,
        files: list[tuple[str | Path, str]],
        *,
        progress_callback=None,
        transfer_id: str = "",
        transfer_total_bytes: int | None = None,
        transfer_completed_bytes: int = 0,
        transfer_file_index: int = 1,
        transfer_file_count: int | None = None,
    ) -> dict[str, Any]:
        entries: list[tuple[Path, str, int]] = []
        for source_path, relative_path in files:
            source = Path(source_path)
            if not source.is_file() or source.is_symlink():
                raise PrivateGameTransferError(
                    "ملف المصدر غير موجود أو ليس ملفًا عاديًا: " + str(source)
                )
            entries.append((
                source,
                self._safe_relative_path(relative_path),
                source.stat().st_size,
            ))
        if not entries:
            raise PrivateGameTransferError("لا توجد ملفات لإرسالها.")
        bytes_to_send = sum(length for _source, _relative, length in entries)
        return self._upload_batch(
            entries,
            progress_callback=progress_callback,
            transfer_id=transfer_id,
            transfer_total_bytes=(
                bytes_to_send if transfer_total_bytes is None
                else max(bytes_to_send, int(transfer_total_bytes))
            ),
            transfer_completed_bytes=transfer_completed_bytes,
            transfer_file_index=transfer_file_index,
            transfer_file_count=(
                len(entries) if transfer_file_count is None
                else int(transfer_file_count)
            ),
        )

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
        length = source.stat().st_size if source.is_file() else 0

        def single_progress(done: int, total: int, index: int, count: int, name: str) -> None:
            if progress_callback is not None:
                progress_callback(done - max(0, int(transfer_completed_bytes or 0)), length)

        result = self.upload_files(
            [(source_path, relative_path)],
            progress_callback=single_progress,
            transfer_id=transfer_id,
            transfer_total_bytes=max(length, int(transfer_total_bytes or length)),
            transfer_completed_bytes=transfer_completed_bytes,
            transfer_file_index=transfer_file_index,
            transfer_file_count=transfer_file_count,
        )
        result["path"] = self._safe_relative_path(relative_path)
        result["size"] = length
        result["bytes"] = length
        result["skipped"] = False
        return result


    def upload_trees(
        self,
        trees: list[tuple[str | Path, str]],
        *,
        progress_callback=None,
        transfer_id: str = "",
        completed_before: int = 0,
        total_bytes: int | None = None,
        file_index_before: int = 0,
        total_file_count: int | None = None,
    ) -> tuple[int, int]:
        entries: list[tuple[Path, str, int]] = []
        for source_root, remote_root in trees:
            source = Path(source_root).resolve(strict=True)
            if not source.is_dir():
                raise PrivateGameTransferError("مصدر اللعبة ليس مجلدًا: " + str(source))
            files: list[Path] = []
            for item in source.rglob("*"):
                if item.is_symlink():
                    raise PrivateGameTransferError(
                        "مصدر اللعبة يحتوي رابطًا رمزيًا: " + str(item)
                    )
                if item.is_file():
                    files.append(item)
            files.sort(
                key=lambda item: item.relative_to(source).as_posix().casefold()
            )
            if not files:
                raise PrivateGameTransferError("مجلد مصدر اللعبة فارغ: " + str(source))

            for item in files:
                relative = item.relative_to(source).as_posix()
                remote = self._safe_relative_path(
                    str(remote_root).rstrip("/") + "/" + relative
                )
                entries.append((item, remote, item.stat().st_size))

        if not entries:
            raise PrivateGameTransferError("لا توجد مجلدات لعبة لإرسالها.")
        bytes_to_send = sum(length for _path, _remote, length in entries)
        all_bytes = int(total_bytes if total_bytes is not None else bytes_to_send)
        all_files = int(total_file_count if total_file_count is not None else len(entries))
        self._upload_batch(
            entries,
            progress_callback=progress_callback,
            transfer_id=transfer_id,
            transfer_total_bytes=max(bytes_to_send, all_bytes),
            transfer_completed_bytes=completed_before,
            transfer_file_index=int(file_index_before) + 1,
            transfer_file_count=all_files,
        )
        return len(entries), len(entries)


    def upload_trees_streaming(
        self,
        trees: list[tuple[str | Path, str]],
        *,
        progress_callback=None,
        transfer_id: str = "",
    ) -> tuple[int, int]:
        """Stream files immediately, without a phone inventory or full source prewalk."""
        if not trees:
            raise PrivateGameTransferError("لا توجد مجلدات FIFA لإرسالها.")
        if self.host_port is None:
            raise PrivateGameTransferError("قناة ADB Forward غير جاهزة.")

        normalized_trees: list[tuple[Path, str]] = []
        for source_root, remote_root in trees:
            source = Path(source_root).resolve(strict=True)
            if not source.is_dir():
                raise PrivateGameTransferError("مصدر اللعبة ليس مجلدًا: " + str(source))
            normalized_trees.append((
                source,
                self._safe_relative_path(str(remote_root).rstrip("/")),
            ))

        transfer_key = str(transfer_id or secrets.token_urlsafe(18))
        resume_after = 0

        for attempt in range(2):
            self._check_cancelled()
            connection = http.client.HTTPConnection(
                "127.0.0.1", int(self.host_port or 0), timeout=4 * 60 * 60
            )
            file_index = 0
            sent_bytes = 0
            last_progress_at = 0.0
            pending_payload = bytearray()

            def flush_pending() -> None:
                if pending_payload:
                    send_chunk(bytes(pending_payload))
                    pending_payload.clear()

            def send_chunk(payload: bytes) -> None:
                if not payload:
                    return
                prefix = ("%X\r\n" % len(payload)).encode("ascii")
                if len(payload) <= 512 * 1024:
                    connection.send(prefix + payload + b"\r\n")
                else:
                    connection.send(prefix)
                    connection.send(payload)
                    connection.send(b"\r\n")

            def emit_progress(name: str, *, force: bool = False) -> None:
                nonlocal last_progress_at
                if progress_callback is None:
                    return
                now = time.monotonic()
                if force or now - last_progress_at >= 0.15:
                    progress_callback(sent_bytes, 0, file_index, 0, name)
                    last_progress_at = now

            try:
                connection.putrequest("POST", "/batch-stream")
                connection.putheader("Host", "127.0.0.1")
                connection.putheader("Content-Type", "application/octet-stream")
                connection.putheader("Transfer-Encoding", "chunked")
                connection.putheader("X-CNPH-Token", self.token)
                connection.putheader("X-CNPH-Transfer-Id", transfer_key)
                connection.putheader("Connection", "close")
                connection.endheaders()

                def walk_error(error: OSError) -> None:
                    raise PrivateGameTransferError(
                        "تعذرت قراءة مجلد مصدر FIFA أثناء الإرسال: " + str(error)
                    ) from error

                for source, remote_root in normalized_trees:
                    for current, directory_names, file_names in os.walk(
                        source, topdown=True, followlinks=False, onerror=walk_error
                    ):
                        self._check_cancelled()
                        current_path = Path(current)
                        for name in directory_names:
                            if (current_path / name).is_symlink():
                                raise PrivateGameTransferError(
                                    "مصدر FIFA يحتوي رابطًا رمزيًا: " + str(current_path / name)
                                )
                        directory_names.sort(key=str.casefold)
                        file_names.sort(key=str.casefold)

                        for name in file_names:
                            self._check_cancelled()
                            source_file = current_path / name
                            file_stat = source_file.stat(follow_symlinks=False)
                            if not stat.S_ISREG(file_stat.st_mode):
                                raise PrivateGameTransferError(
                                    "مصدر FIFA يحتوي عنصرًا غير عادي: " + str(source_file)
                                )
                            file_index += 1
                            if file_index <= resume_after:
                                continue

                            relative = source_file.relative_to(source).as_posix()
                            remote = self._safe_relative_path(remote_root + "/" + relative)
                            path_bytes = remote.encode("utf-8")
                            if not path_bytes or len(path_bytes) > 65536:
                                raise PrivateGameTransferError(
                                    "مسار ملف FIFA تجاوز الحد المسموح."
                                )
                            file_length = int(file_stat.st_size)
                            frame_header = struct.pack(
                                ">IQI", len(path_bytes), file_length, file_index
                            ) + path_bytes

                            if file_length <= 8 * 1024 * 1024:
                                if len(pending_payload) + len(frame_header) + file_length > 8 * 1024 * 1024:
                                    flush_pending()
                                with source_file.open("rb", buffering=0) as stream:
                                    data = stream.read(file_length)
                                    if len(data) != file_length or stream.read(1):
                                        raise PrivateGameTransferError(
                                            "تغير حجم ملف FIFA أثناء الإرسال: " + str(source_file)
                                        )
                                pending_payload.extend(frame_header)
                                pending_payload.extend(data)
                            else:
                                flush_pending()
                                with source_file.open("rb", buffering=0) as stream:
                                    remaining = file_length
                                    first_size = 8 * 1024 * 1024
                                    first = stream.read(first_size)
                                    if len(first) != first_size:
                                        raise PrivateGameTransferError(
                                            "تغير حجم ملف FIFA أثناء الإرسال: " + str(source_file)
                                        )
                                    send_chunk(frame_header + first)
                                    remaining -= len(first)
                                    while remaining:
                                        self._check_cancelled()
                                        chunk = stream.read(min(8 * 1024 * 1024, remaining))
                                        if not chunk:
                                            raise PrivateGameTransferError(
                                                "انتهى ملف FIFA قبل اكتمال إرساله: " + str(source_file)
                                            )
                                        send_chunk(chunk)
                                        remaining -= len(chunk)
                                    if stream.read(1):
                                        raise PrivateGameTransferError(
                                            "زاد حجم ملف FIFA أثناء الإرسال: " + str(source_file)
                                        )

                            sent_bytes += file_length
                            emit_progress(source_file.name)

                if file_index == 0 and resume_after == 0:
                    raise PrivateGameTransferError("مجلدات FIFA المحددة لا تحتوي ملفات.")
                flush_pending()
                connection.send(b"0\r\n\r\n")
                response = connection.getresponse()
                raw = response.read(1024 * 1024)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise PrivateGameTransferError(
                        f"رد مستقبل FIFA غير صالح (HTTP {response.status})."
                    ) from exc
                if not isinstance(payload, dict):
                    raise PrivateGameTransferError("رد مستقبل FIFA لا يحتوي JSON object.")
                if response.status == 507 or payload.get("code") == "INSUFFICIENT_STORAGE":
                    raise PrivateGameInsufficientStorageError(
                        str(payload.get("error") or "لا توجد مساحة كافية على الهاتف.")
                    )
                if response.status not in (200, 201) or payload.get("ok") is not True:
                    if response.status >= 500:
                        raise ConnectionError(
                            str(payload.get("error") or f"تعطل مستقبل FIFA (HTTP {response.status}).")
                        )
                    raise PrivateGameTransferError(
                        str(payload.get("error") or f"رفض مستقبل FIFA الدفعة (HTTP {response.status}).")
                    )
                last_completed = int(payload.get("last_completed_file_index") or file_index)
                return max(file_index, last_completed), sent_bytes
            except (OSError, http.client.HTTPException, TimeoutError, ConnectionError) as exc:
                connection.close()
                if attempt:
                    raise PrivateGameTransferError(
                        "انقطع اتصال نقل FIFA بعد محاولة الاستكمال: " + str(exc)
                    ) from exc
                self._recover_connection()
                status, checkpoint = self._http_json(
                    "GET",
                    "/batch/status?" + urlencode({"transfer_id": transfer_key}),
                    timeout=20,
                )
                if status != 200 or checkpoint.get("ok") is not True:
                    raise PrivateGameTransferError(
                        str(checkpoint.get("error") or "تعذر تحديد آخر ملف وصل كاملاً.")
                    )
                resume_after = int(checkpoint.get("last_completed_file_index") or 0)
            finally:
                connection.close()

        raise PrivateGameTransferError("تعذر إكمال نقل FIFA.")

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
        return self.upload_trees(
            [(source_root, remote_root)],
            progress_callback=progress_callback,
            transfer_id=transfer_id,
            completed_before=completed_before,
            total_bytes=total_bytes,
            file_index_before=file_index_before,
            total_file_count=total_file_count,
        )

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
