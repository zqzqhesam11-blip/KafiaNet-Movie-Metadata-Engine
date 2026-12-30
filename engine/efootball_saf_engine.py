from __future__ import annotations

import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QObject, Signal, Slot


BASE_DIR = Path(__file__).resolve().parents[1]
HELPER_PACKAGE = "com.kafianet.shizukubridge"
HELPER_ACTIVITY = HELPER_PACKAGE + "/.EFootballActivity"
HELPER_APK_NAME = "CNPlayHubShizukuBridge.apk"
SERVER_PORT = 18766
EXPECTED_PROVIDER_AUTHORITY = "com.ziru.official.MTDataFilesProvider"
CHUNK_SIZE = 1024 * 1024
PROGRESS_POLL_BYTES = 8 * CHUNK_SIZE
READY_TIMEOUT_SECONDS = 15 * 60
RECONNECT_POLL_SECONDS = 2


class TransferConnectionLost(ConnectionError):
    """The device-side SAF stream was interrupted and can be resumed."""


class EFootballSAFEngine(QObject):
    """Direct PC-to-Ziru_27 SAF writer; independent from ADB push and Shizuku."""

    progressChanged = Signal(int, str, str)
    statusChanged = Signal(str)
    finished = Signal(bool, str)
    logChanged = Signal(str)

    def __init__(self):
        super().__init__()
        bundled_adb = BASE_DIR / "platform-tools" / "adb.exe"
        path_adb = shutil.which("adb")
        self.adb = str(bundled_adb) if bundled_adb.is_file() else (path_adb or "adb")
        self._thread = None
        self._cancel_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._connection_lock = threading.RLock()
        self._active_connections = set()
        self._forwarded_port = None

    @staticmethod
    def _hidden_creation_flags():
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def _run_adb(self, device, *args, timeout=30):
        command = [self.adb, "-s", str(device), *[str(item) for item in args]]
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=self._hidden_creation_flags(),
            timeout=timeout,
        )

    @staticmethod
    def _result_text(result):
        return (
            str(result.stdout or "").strip()
            + "\n"
            + str(result.stderr or "").strip()
        ).strip()

    def _check_cancelled(self):
        if self._cancel_event.is_set():
            raise InterruptedError("تم إلغاء نقل eFootball بطلب المستخدم.")

    def _wait_while_paused(self):
        while not self._pause_event.wait(0.2):
            self._check_cancelled()
        self._check_cancelled()

    def _set_connection(self, connection):
        with self._connection_lock:
            self._active_connections.add(connection)

    def _clear_connection(self, connection):
        with self._connection_lock:
            self._active_connections.discard(connection)

    def _ensure_helper(self, device):
        state = self._run_adb(device, "get-state", timeout=12)
        if state.returncode != 0 or state.stdout.strip().lower() != "device":
            raise RuntimeError(
                "اتصال ADB بالهاتف غير جاهز: "
                + (self._result_text(state) or "device is not authorized")
            )

        package_path = self._run_adb(
            device, "shell", "pm", "path", HELPER_PACKAGE, timeout=15
        )
        installed = (
            package_path.returncode == 0
            and "package:" in self._result_text(package_path)
        )
        if installed:
            version = self._run_adb(
                device, "shell", "dumpsys", "package", HELPER_PACKAGE, timeout=20
            )
            version_text = self._result_text(version)
            match = re.search(r"\bversionCode=(\d+)", version_text)
            installed_code = int(match.group(1)) if match else 0
            if installed_code >= 27:
                return

        apk = BASE_DIR / "android_support" / HELPER_APK_NAME
        if not apk.is_file():
            raise FileNotFoundError(
                "ملف مساعد KafiaNet الموحد غير موجود داخل حزمة البرنامج: " + str(apk)
            )
        self.statusChanged.emit("جاري تجهيز مساعد KafiaNet الموحد على الهاتف...")
        installed_result = self._run_adb(
            device, "install", "-r", str(apk), timeout=360
        )
        install_text = self._result_text(installed_result)
        lowered_install = install_text.lower()
        signature_conflict = (
            "install_failed_update_incompatible" in lowered_install
            or "signature mismatch" in lowered_install
            or "signatures do not match" in lowered_install
        )
        if (
            (installed_result.returncode != 0 or "success" not in lowered_install)
            and signature_conflict
        ):
            self.statusChanged.emit(
                "توقيع مساعد KafiaNet القديم مختلف. سنعيد تثبيت المساعد الموحد فقط؛ "
                "قد تحتاج إلى اختيار مساحة eFootball مرة أخرى."
            )
            uninstall = self._run_adb(
                device, "uninstall", HELPER_PACKAGE, timeout=120
            )
            uninstall_text = self._result_text(uninstall)
            if uninstall.returncode != 0 and "success" not in uninstall_text.lower():
                raise RuntimeError(
                    "تعذر إزالة نسخة المساعد الموحد ذات التوقيع القديم: "
                    + (uninstall_text or "adb uninstall failed")
                )
            installed_result = self._run_adb(
                device, "install", "-r", str(apk), timeout=360
            )
            install_text = self._result_text(installed_result)
            lowered_install = install_text.lower()

        if installed_result.returncode != 0 or "success" not in lowered_install:
            raise RuntimeError(
                "تعذر تثبيت مساعد KafiaNet الموحد: "
                + (install_text or "adb install failed")
            )

    def _launch_helper(self, device, token):
        result = self._run_adb(
            device,
            "shell", "am", "start",
            "-n", HELPER_ACTIVITY,
            "--es", "token", token,
            timeout=30,
        )
        output = self._result_text(result)
        if result.returncode != 0 or "error:" in output.lower():
            raise RuntimeError(
                "تعذر فتح مساحة eFootball داخل مساعد KafiaNet الموحد: " + (output or "activity launch failed")
            )

    def _create_forward(self, device):
        result = self._run_adb(
            device, "forward", "tcp:0", f"tcp:{SERVER_PORT}", timeout=20
        )
        output = self._result_text(result)
        matches = re.findall(r"(?<!\d)(\d{4,5})(?!\d)", output)
        if result.returncode != 0 or not matches:
            raise RuntimeError(
                "تعذر إنشاء نفق ADB المحلي إلى مساعد eFootball: "
                + (output or "adb forward did not return a local port")
            )
        port = int(matches[-1])
        if not 1024 <= port <= 65535:
            raise RuntimeError("أعاد ADB رقم منفذ محليًا غير صالح: " + str(port))
        self._forwarded_port = port
        return port

    def _api_json(self, port, token, path, payload=None, timeout=10):
        body = None
        headers = {"X-Kafia-Token": token}
        method = "GET"
        if payload is not None:
            method = "POST"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
            headers["Content-Length"] = str(len(body))

        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        self._set_connection(connection)
        try:
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                raw = response.read()
            except (OSError, http.client.HTTPException, TimeoutError) as exc:
                raise TransferConnectionLost(str(exc) or "SAF connection lost") from exc
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise RuntimeError(
                    f"مساعد eFootball أعاد استجابة غير مفهومة ({response.status}): "
                    + repr(raw[:250])
                ) from exc
            if response.status != 200:
                if data.get("retryable") is True:
                    raise TransferConnectionLost(
                        str(data.get("error") or "تم قطع تدفق الملف؛ سيعاد استئنافه.")
                    )
                raise RuntimeError(
                    str(data.get("error") or f"SAF helper HTTP {response.status}")
                )
            return data
        finally:
            self._clear_connection(connection)
            connection.close()

    def _wait_for_writable_tree(self, port, token):
        self.statusChanged.emit("اختر مساحة eFootball ثم مجلد data على الهاتف.")
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        last_status = 0.0
        while time.monotonic() < deadline:
            self._check_cancelled()
            try:
                health = self._api_json(port, token, "/health", timeout=5)
                authority = str(health.get("authority") or "")
                root_name = str(health.get("rootName") or "")
                if authority and authority != EXPECTED_PROVIDER_AUTHORITY:
                    raise RuntimeError(
                        "تم اختيار مزوّد تخزين غير متوقع. المطلوب مساحة Ziru_27: "
                        + EXPECTED_PROVIDER_AUTHORITY
                    )
                if bool(health.get("ready")):
                    if root_name.casefold() != "data":
                        raise RuntimeError(
                            "تم منح صلاحية لمجلد غير data. أعد اختيار eFootball / data."
                        )
                    if authority != EXPECTED_PROVIDER_AUTHORITY:
                        raise RuntimeError(
                            "صلاحية SAF ليست من مزوّد مساحة Ziru_27 الصحيح."
                        )
                    if health.get("writeProbe") is not True:
                        raise RuntimeError(
                            "لم ينجح اختبار الكتابة داخل مساحة eFootball؛ أوقفنا النقل."
                        )
                    self.statusChanged.emit(
                        "تم التحقق من مساحة eFootball وصلاحية الكتابة؛ جاري بدء النسخ المباشر..."
                    )
                    return
            except (OSError, http.client.HTTPException, json.JSONDecodeError):
                pass
            time.sleep(1.0)
        raise TimeoutError(
            "لم يتم اختيار مجلد eFootball/data قبل انتهاء مهلة الانتظار."
        )

    def _collect_source_files(self, source):
        if not source.is_dir():
            raise FileNotFoundError("مصدر eFootball غير موجود: " + str(source))
        files = []
        for root, directories, names in os.walk(source, followlinks=False):
            root_path = Path(root)
            directories[:] = [
                name for name in directories
                if not (root_path / name).is_symlink()
            ]
            for name in names:
                candidate = root_path / name
                if candidate.is_file() and not candidate.is_symlink():
                    files.append(candidate)
        files.sort(key=lambda item: str(item.relative_to(source)).casefold())
        return files

    @staticmethod
    def _format_speed(bytes_per_second):
        value = max(0.0, float(bytes_per_second))
        units = ("B/s", "KB/s", "MB/s", "GB/s")
        index = 0
        while value >= 1024.0 and index < len(units) - 1:
            value /= 1024.0
            index += 1
        return f"{value:.1f} {units[index]}"

    @staticmethod
    def _progress_percent(transferred_bytes, total_bytes, file_index, total_files):
        """Return whole-tree progress from transferred bytes, not file count."""
        total = max(0, int(total_bytes))
        transferred = max(0, int(transferred_bytes))
        if total > 0:
            transferred = min(transferred, total)
            return max(0, min(99, int(transferred * 100 / total)))
        count = max(1, int(total_files))
        completed = max(0, min(count, int(file_index) + 1))
        return max(0, min(99, int(completed * 100 / count)))

    @staticmethod
    def _format_eta(seconds):
        seconds = max(0, int(seconds))
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        seconds = seconds % 60
        if hours:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"

    def _stream_file(self, port, token, job_id, source_root, file_path,
                     index, total_files, started_at, total_bytes=0):
        relative = file_path.relative_to(source_root).as_posix()
        content_length = file_path.stat().st_size
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        self._set_connection(connection)
        sent = 0
        last_progress_poll_bytes = 0
        try:
            try:
                connection.putrequest("POST", "/file")
                connection.putheader("X-Kafia-Token", token)
                connection.putheader("X-Kafia-Job", job_id)
                connection.putheader("X-Kafia-Relative", quote(relative, safe=""))
                connection.putheader("Content-Type", "application/octet-stream")
                connection.putheader("Content-Length", str(content_length))
                connection.endheaders()
            except (OSError, http.client.HTTPException, TimeoutError) as exc:
                raise TransferConnectionLost(str(exc) or "SAF stream could not start") from exc

            with file_path.open("rb") as source_file:
                while sent < content_length:
                    self._wait_while_paused()
                    block = source_file.read(min(CHUNK_SIZE, content_length - sent))
                    if not block:
                        raise EOFError(
                            "تغير ملف المصدر أو انتهى قبل اكتمال إرساله: " + relative
                        )
                    try:
                        connection.send(block)
                    except (OSError, http.client.HTTPException, TimeoutError) as exc:
                        raise TransferConnectionLost(
                            str(exc) or "اتصال الهاتف انقطع أثناء إرسال الملف."
                        ) from exc
                    sent += len(block)

                    # Poll only after a small acknowledged window to avoid thousands
                    # of extra local HTTP requests during multi-gigabyte transfers.
                    if (
                        sent - last_progress_poll_bytes >= PROGRESS_POLL_BYTES
                        or sent == content_length
                    ):
                        status = self._api_json(port, token, "/progress", timeout=12)
                        last_progress_poll_bytes = sent
                        if str(status.get("jobError") or "").strip():
                            raise RuntimeError(str(status["jobError"]))
                        acknowledged = max(0, int(status.get("completedBytes") or 0))
                        percent = self._progress_percent(
                            acknowledged, total_bytes, index, total_files
                        )
                        elapsed = max(0.001, time.monotonic() - started_at)
                        speed_bytes = acknowledged / elapsed
                        if total_bytes > 0 and speed_bytes > 0:
                            eta = self._format_eta(
                                max(0, total_bytes - acknowledged) / speed_bytes
                            )
                        else:
                            eta = "--"
                        self.progressChanged.emit(
                            percent, self._format_speed(speed_bytes), eta
                        )

            try:
                response = connection.getresponse()
                raw = response.read()
            except (OSError, http.client.HTTPException, TimeoutError) as exc:
                raise TransferConnectionLost(
                    str(exc) or "انقطع اتصال الهاتف قبل تأكيد حفظ الملف."
                ) from exc
            try:
                result = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise TransferConnectionLost(
                    "انقطع اتصال الهاتف قبل استلام تأكيد حفظ الملف."
                ) from exc
            if response.status != 200 or not result.get("accepted"):
                if result.get("retryable") is True:
                    raise TransferConnectionLost(
                        str(result.get("error") or "سيُعاد إرسال الملف بعد عودة الاتصال.")
                    )
                raise RuntimeError(
                    str(result.get("error") or f"فشل حفظ ملف eFootball: {relative}")
                )
            received = result.get("receivedBytes")
            if received is not None and int(received) != sent:
                raise RuntimeError(
                    f"لم يستقبل مساعد SAF كل بايتات الملف: {relative}"
                )
            return sent
        finally:
            self._clear_connection(connection)
            try:
                connection.close()
            except Exception:
                pass

    def _wait_for_device_reconnect(self, device):
        self.statusChanged.emit("انقطع اتصال الهاتف؛ ينتظر CN PlayHub عودة الاتصال للمتابعة.")
        last_notice = 0.0
        while not self._cancel_event.is_set():
            try:
                state = self._run_adb(device, "get-state", timeout=6)
                if (
                    state.returncode == 0
                    and str(state.stdout or "").strip().casefold() == "device"
                ):
                    return str(device)
            except Exception:
                pass
            now = time.monotonic()
            if now - last_notice >= 20:
                self.statusChanged.emit("الهاتف غير متصل. أعد توصيله وسيستمر النقل من الملف الحالي.")
                last_notice = now
            self._cancel_event.wait(RECONNECT_POLL_SECONDS)
        self._check_cancelled()
        return str(device)

    def _resume_bridge(self, device, old_port, token, job_id,
                       total_files, total_bytes, sync_enabled):
        try:
            if old_port is not None:
                self._run_adb(
                    device, "forward", "--remove", f"tcp:{old_port}", timeout=10
                )
        except Exception:
            pass

        device = self._wait_for_device_reconnect(device)
        self.statusChanged.emit("عاد اتصال الهاتف؛ يجري استئناف النقل.")
        self._ensure_helper(device)
        self._launch_helper(device, token)
        port = self._create_forward(device)
        self._wait_for_writable_tree(port, token)
        resumed = self._api_json(
            port, token, "/start",
            {
                "jobId": job_id,
                "fileCount": total_files,
                "totalBytes": total_bytes,
                "syncEnabled": bool(sync_enabled),
            },
            timeout=30,
        )
        if not resumed.get("accepted"):
            raise RuntimeError(
                str(resumed.get("error") or "تعذر استئناف جلسة eFootball بعد عودة الهاتف.")
            )
        return device, port

    def _remove_helper_after_transfer(self, device):
        self.statusChanged.emit("اكتمل النقل؛ يجري إغلاق المساعد وإزالته من الهاتف.")
        last_error = ""
        for _attempt in range(3):
            self._check_cancelled()
            try:
                state = self._run_adb(device, "get-state", timeout=15)
                state_text = self._result_text(state).strip().casefold()
                if state.returncode != 0 or state_text != "device":
                    device = self._wait_for_device_reconnect(device)
                    continue

                self._run_adb(
                    device, "shell", "am", "force-stop", HELPER_PACKAGE, timeout=15
                )
                result = self._run_adb(
                    device, "uninstall", HELPER_PACKAGE, timeout=120
                )
                result_text = self._result_text(result).casefold()
                check = self._run_adb(
                    device, "shell", "pm", "path", HELPER_PACKAGE, timeout=15
                )
                check_text = self._result_text(check).casefold()
                if check.returncode == 0 and "package:" not in check_text:
                    return
                if any(marker in check_text for marker in (
                    "device offline", "device not found", "no devices/emulators found",
                    "cannot connect", "connection refused",
                )):
                    device = self._wait_for_device_reconnect(device)
                    continue
                if result.returncode == 0 and "success" in result_text:
                    last_error = "Android still reports the helper package as installed."
                else:
                    last_error = (
                        self._result_text(result)
                        or self._result_text(check)
                        or "adb uninstall failed"
                    )
            except (OSError, subprocess.SubprocessError, TransferConnectionLost) as exc:
                last_error = str(exc)
                device = self._wait_for_device_reconnect(device)
        raise RuntimeError(
            "اكتمل نقل eFootball لكن تعذرت إزالة تطبيق المساعد من الهاتف: "
            + (last_error or "uninstall failed")
        )
    def _run_transfer(self, device, source_value, destination, sync_enabled=False):
        job_started = False
        job_id = ""
        token = secrets.token_hex(24)
        port = None
        try:
            source = Path(source_value).resolve()
            if str(destination) != "SAF://eFootball/data":
                raise ValueError(
                    "وجهة eFootball غير معروفة. تم إيقاف النقل لحماية ملفات اللعبة."
                )
            files = self._collect_source_files(source)
            if not files:
                raise RuntimeError("مجلد data في مصدر eFootball لا يحتوي ملفات قابلة للنسخ.")
            total_bytes = sum(max(0, int(file_path.stat().st_size)) for file_path in files)

            self.statusChanged.emit("تهيئة قناة eFootball.")
            self._ensure_helper(device)
            self._launch_helper(device, token)
            port = self._create_forward(device)
            self._wait_for_writable_tree(port, token)
            self._check_cancelled()

            job_id = uuid.uuid4().hex
            started = self._api_json(
                port, token, "/start",
                {
                    "jobId": job_id,
                    "fileCount": len(files),
                    "totalBytes": total_bytes,
                    "syncEnabled": bool(sync_enabled),
                },
                timeout=30,
            )
            if not started.get("accepted"):
                raise RuntimeError(
                    str(started.get("error") or "رفض مساعد eFootball بدء النقل.")
                )
            job_started = True
            self.statusChanged.emit("جاري نقل eFootball.")
            start_time = time.monotonic()
            wire_bytes = 0
            skipped_files = 0

            for index, file_path in enumerate(files):
                self._wait_while_paused()
                stat = file_path.stat()
                relative_path = file_path.relative_to(source).as_posix()
                file_size = max(0, int(stat.st_size))

                while True:
                    try:
                        phone_state = self._api_json(
                            port, token, "/progress", timeout=12
                        )
                        if str(phone_state.get("jobError") or "").strip():
                            raise RuntimeError(str(phone_state["jobError"]))

                        # If the phone committed the file before the transport
                        # dropped, its persisted count prevents a duplicate copy.
                        if int(phone_state.get("copiedFiles") or 0) > index:
                            break

                        skip = False
                        if sync_enabled:
                            existing = self._api_json(
                                port, token, "/exists",
                                {
                                    "jobId": job_id,
                                    "relativePath": relative_path,
                                    "size": file_size,
                                    "modifiedTimeMs": int(stat.st_mtime_ns // 1_000_000),
                                },
                                timeout=30,
                            )
                            if existing.get("accepted") is not True:
                                raise RuntimeError(
                                    str(existing.get("error") or "تعذر فحص ملف eFootball قبل المزامنة.")
                                )
                            skip = bool(existing.get("skip"))

                        if not skip:
                            wire_bytes += self._stream_file(
                                port, token, job_id, source, file_path,
                                index, len(files), start_time, total_bytes,
                            )
                        else:
                            skipped_files += 1

                        phone_state = self._api_json(
                            port, token, "/progress", timeout=12
                        )
                        if int(phone_state.get("copiedFiles") or 0) <= index:
                            raise RuntimeError(
                                "الهاتف لم يؤكد اكتمال الملف بعد إرساله: " + relative_path
                            )
                        break
                    except TransferConnectionLost:
                        device, port = self._resume_bridge(
                            device, port, token, job_id,
                            len(files), total_bytes, sync_enabled,
                        )
                        # The next pass checks the phone's committed-file count.
                        # An interrupted partial .part file is discarded on the phone.
                        continue

                phone_state = self._api_json(port, token, "/progress", timeout=12)
                completed_bytes = max(0, int(phone_state.get("completedBytes") or 0))
                elapsed = max(0.001, time.monotonic() - start_time)
                speed_bytes = wire_bytes / elapsed
                percent = self._progress_percent(
                    completed_bytes, total_bytes, index, len(files)
                )
                if total_bytes > 0 and speed_bytes > 0:
                    eta = self._format_eta(
                        max(0, total_bytes - completed_bytes) / speed_bytes
                    )
                elif completed_bytes >= total_bytes:
                    eta = "00:00"
                else:
                    eta = "--"
                self.progressChanged.emit(
                    percent, self._format_speed(speed_bytes), eta
                )

            while True:
                try:
                    finished = self._api_json(
                        port, token, "/finish", {"jobId": job_id}, timeout=30
                    )
                    break
                except TransferConnectionLost:
                    device, port = self._resume_bridge(
                        device, port, token, job_id,
                        len(files), total_bytes, sync_enabled,
                    )

            job_started = False
            if not finished.get("success"):
                raise RuntimeError(
                    str(finished.get("error") or "أبلغ مساعد eFootball عن نقل غير مكتمل.")
                )
            copied = int(finished.get("copiedFiles") or 0)
            skipped_files = int(finished.get("skippedFiles") or skipped_files)
            if copied != len(files):
                raise RuntimeError(
                    f"عدد الملفات المستلمة غير مكتمل: {copied}/{len(files)}"
                )

            elapsed = max(0.001, time.monotonic() - start_time)
            self.progressChanged.emit(100, self._format_speed(wire_bytes / elapsed), "00:00")
            self._remove_helper_after_transfer(device)
            self.statusChanged.emit("اكتمل نقل eFootball.")
            self.finished.emit(
                True,
                f"اكتمل نقل eFootball بنجاح: {copied} ملف."
            )
        except InterruptedError as exc:
            self.finished.emit(False, str(exc))
        except Exception as exc:
            self.logChanged.emit("EFOOTBALL SAF TRANSFER ERROR: " + repr(exc))
            self.finished.emit(False, "فشل نقل eFootball: " + str(exc))
        finally:
            if job_started and job_id and port is not None:
                try:
                    self._api_json(port, token, "/finish", {"jobId": job_id}, timeout=10)
                except Exception:
                    pass
            with self._connection_lock:
                connections = list(self._active_connections)
                self._active_connections.clear()
            for connection in connections:
                try:
                    connection.close()
                except Exception:
                    pass
            if port is not None:
                try:
                    self._run_adb(
                        device, "forward", "--remove", f"tcp:{port}", timeout=15
                    )
                except Exception as exc:
                    self.logChanged.emit("EFOOTBALL SAF FORWARD CLEANUP WARNING: " + str(exc))

    @Slot(str, str, str, bool)
    def push(self, device, source, destination, sync_enabled=False):
        if self._thread and self._thread.is_alive():
            self.statusChanged.emit("توجد عملية eFootball قيد التنفيذ على هذا الهاتف.")
            return
        self._cancel_event.clear()
        self._pause_event.set()
        self._thread = threading.Thread(
            target=self._run_transfer,
            args=(str(device), str(source), str(destination), bool(sync_enabled)),
            name="EFootball-Ziru27-SAF-" + str(device),
            daemon=True,
        )
        self._thread.start()

    @Slot(result=bool)
    def pause(self):
        if not (self._thread and self._thread.is_alive()):
            return False
        self._pause_event.clear()
        self.statusChanged.emit("تم إيقاف نقل eFootball مؤقتًا.")
        return True

    @Slot(result=bool)
    def resume(self):
        if not (self._thread and self._thread.is_alive()):
            return False
        self._pause_event.set()
        self.statusChanged.emit("استؤنف نقل eFootball.")
        return True

    @Slot()
    def cancel(self):
        self._cancel_event.set()
        self._pause_event.set()
        with self._connection_lock:
            connections = list(self._active_connections)
        for connection in connections:
            try:
                connection.close()
            except Exception:
                pass
