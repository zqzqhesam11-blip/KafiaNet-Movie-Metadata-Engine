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
CHUNK_SIZE = 4 * 1024 * 1024
READY_TIMEOUT_SECONDS = 15 * 60
RECONNECT_TIMEOUT_SECONDS = 12 * 60 * 60


class EFootballSAFEngine(QObject):
    """Direct PC-to-Ziru_27 SAF writer; independent from ADB push and Shizuku."""

    progressChanged = Signal(int, str, str)
    statusChanged = Signal(str)
    finished = Signal(bool, str)
    logChanged = Signal(str)
    storageReady = Signal()

    def __init__(self):
        super().__init__()
        bundled_adb = BASE_DIR / "platform-tools" / "adb.exe"
        path_adb = shutil.which("adb")
        self.adb = str(bundled_adb) if bundled_adb.is_file() else (path_adb or "adb")
        self._thread = None
        self._cancel_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._connection_lock = threading.Lock()
        self._active_connection = None
        self._forwarded_port = None
        self._forwarded_ports = set()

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
            self._active_connection = connection

    def _clear_connection(self, connection):
        with self._connection_lock:
            if self._active_connection is connection:
                self._active_connection = None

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
        result = self._run_adb(device, "forward", "tcp:0", f"tcp:{SERVER_PORT}", timeout=20)
        output = self._result_text(result)
        matches = re.findall(r"(?<!\d)(\d{4,5})(?!\d)", output)
        if result.returncode != 0 or not matches:
            raise RuntimeError(output or "ADB forwarding is not ready")
        port = int(matches[-1])
        if not 1024 <= port <= 65535:
            raise RuntimeError("ADB returned an invalid forwarding port")
        self._forwarded_port = port
        self._forwarded_ports.add(port)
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
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise RuntimeError(
                    f"مساعد eFootball أعاد استجابة غير مفهومة ({response.status}): "
                    + repr(raw[:250])
                ) from exc
            if response.status != 200:
                raise RuntimeError(
                    str(data.get("error") or f"SAF helper HTTP {response.status}")
                )
            return data
        finally:
            self._clear_connection(connection)
            connection.close()

    @staticmethod
    def _is_transport_error(error):
        return isinstance(error, (OSError, http.client.HTTPException, TimeoutError,
                                  subprocess.TimeoutExpired, ConnectionError))

    def _wait_for_phone(self, device, token, job_id, previous_port=None):
        deadline = time.monotonic() + RECONNECT_TIMEOUT_SECONDS
        last_status = 0.0
        if previous_port is not None:
            self._forwarded_ports.add(int(previous_port))
        while time.monotonic() < deadline:
            self._check_cancelled()
            try:
                state = self._run_adb(device, "get-state", timeout=8)
                if state.returncode == 0 and state.stdout.strip().lower() == "device":
                    try:
                        port = self._create_forward(device)
                        health = self._api_json(port, token, "/health", timeout=8)
                        active_job = str(health.get("activeJob") or "")
                        finished_job = str(health.get("lastFinishedJobId") or "")
                        if job_id and finished_job == job_id:
                            return port, health
                        if job_id and active_job not in ("", job_id):
                            raise RuntimeError("يوجد نقل آخر نشط على الهاتف.")
                        return port, health
                    except Exception:
                        pass
            except Exception:
                pass
            now = time.monotonic()
            if now - last_status >= 15:
                self.statusChanged.emit("بانتظار إعادة اتصال الهاتف...")
                last_status = now
            time.sleep(2.0)
        raise TimeoutError("لم يعد الهاتف متصلًا؛ لم نعلن اكتمال النقل.")

    def _wait_for_writable_tree(self, device, port, token):
        self.statusChanged.emit("اختر مجلد data داخل مساحة eFootball على الهاتف.")
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        last_status = 0.0
        while time.monotonic() < deadline:
            self._check_cancelled()
            try:
                health = self._api_json(port, token, "/health", timeout=5)
                authority = str(health.get("authority") or "")
                root_name = str(health.get("rootName") or "")
                if authority and authority != EXPECTED_PROVIDER_AUTHORITY:
                    raise RuntimeError("مساحة التخزين المحددة ليست مساحة eFootball المطلوبة.")
                if bool(health.get("ready")):
                    if root_name.casefold() != "data" or authority != EXPECTED_PROVIDER_AUTHORITY:
                        raise RuntimeError("يجب اختيار مجلد eFootball / data الصحيح.")
                    if health.get("writeProbe") is not True:
                        raise RuntimeError("تعذر التحقق من صلاحية الكتابة في مجلد data.")
                    return port
            except Exception as exc:
                if not self._is_transport_error(exc):
                    raise
                port, _ = self._wait_for_phone(device, token, "", previous_port=port)
            now = time.monotonic()
            if now - last_status >= 20:
                self.statusChanged.emit("بانتظار اختيار التخزين...")
                last_status = now
            time.sleep(1.0)
        raise TimeoutError("لم يكتمل اختيار مساحة eFootball.")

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

    def _api_chunk(self, port, token, job_id, relative_path, offset, payload):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=45)
        self._set_connection(connection)
        try:
            connection.request(
                "POST", "/file/chunk", body=payload,
                headers={
                    "X-Kafia-Token": token,
                    "X-Kafia-Job": job_id,
                    "X-Kafia-Relative": quote(relative_path, safe=""),
                    "X-Kafia-Offset": str(int(offset)),
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(payload)),
                },
            )
            response = connection.getresponse()
            raw = response.read()
            data = json.loads(raw.decode("utf-8"))
            if response.status not in (200, 400, 409):
                raise RuntimeError(str(data.get("error") or "تعذر إرسال جزء الملف."))
            return data
        finally:
            self._clear_connection(connection)
            connection.close()

    def _reconnect_and_read_state(self, device, token, job_id, relative_path, port):
        port, health = self._wait_for_phone(device, token, job_id, previous_port=port)
        if str(health.get("lastFinishedJobId") or "") == job_id:
            result = health.get("lastFinishResult")
            return port, {"finished": True, "result": result if isinstance(result, dict) else {}}
        state = self._api_json(port, token, "/file/state", {
            "jobId": job_id, "relativePath": relative_path,
        }, timeout=15)
        return port, {"finished": False, "state": state}

    def _progress_values(self, transferred, total, wire_bytes, started_at):
        elapsed = max(0.001, time.monotonic() - started_at)
        speed_bytes = wire_bytes / elapsed
        percent = self._progress_percent(transferred, total, 0, 1)
        eta = self._format_eta(max(0, total - transferred) / speed_bytes) if speed_bytes > 0 else "--"
        return percent, self._format_speed(speed_bytes), eta

    def _install_helper_cleanup_and_launch_game(self, device, token, job_id, port):
        # Cleanup and launch are deliberately after the phone confirms /finish.
        port, _ = self._wait_for_phone(device, token, job_id, previous_port=port)
        self._run_adb(device, "shell", "am", "force-stop", HELPER_PACKAGE, timeout=25)
        uninstall = self._run_adb(device, "uninstall", HELPER_PACKAGE, timeout=120)
        uninstall_text = self._result_text(uninstall).casefold()
        if uninstall.returncode != 0 and "success" not in uninstall_text and "unknown package" not in uninstall_text:
            self.logChanged.emit("EFOOTBALL HELPER CLEANUP: " + (self._result_text(uninstall) or "uninstall failed"))
        launch = self._run_adb(
            device, "shell", "am", "start",
            "-a", "android.intent.action.MAIN",
            "-c", "android.intent.category.LAUNCHER",
            "-p", "com.ziru.official",
            timeout=45,
        )
        if launch.returncode != 0:
            self.logChanged.emit("EFOOTBALL GAME AUTO-LAUNCH: " + (self._result_text(launch) or "launch failed"))

    def _run_transfer(self, device, source_value, destination, sync_enabled=False):
        job_started = False
        job_succeeded = False
        job_id = uuid.uuid4().hex
        token = secrets.token_hex(24)
        port = None
        try:
            source = Path(source_value).resolve()
            if str(destination) != "SAF://eFootball/data":
                raise ValueError("وجهة eFootball غير معروفة؛ لم يبدأ النقل.")
            files = self._collect_source_files(source)
            if not files:
                raise RuntimeError("مجلد data لا يحتوي ملفات قابلة للنسخ.")
            file_sizes = [max(0, int(path.stat().st_size)) for path in files]
            total_bytes = sum(file_sizes)

            self._ensure_helper(device)
            self._launch_helper(device, token)
            try:
                port = self._create_forward(device)
            except Exception:
                port, _ = self._wait_for_phone(device, token, "")
            port = self._wait_for_writable_tree(device, port, token)
            self._check_cancelled()
            self.storageReady.emit()

            start_payload = {
                "jobId": job_id,
                "fileCount": len(files),
                "totalBytes": total_bytes,
                "syncEnabled": bool(sync_enabled),
            }
            while True:
                try:
                    started = self._api_json(port, token, "/start", start_payload, timeout=20)
                    break
                except Exception as exc:
                    if not self._is_transport_error(exc):
                        raise
                    port, health = self._wait_for_phone(device, token, job_id, previous_port=port)
                    if str(health.get("lastFinishedJobId") or "") == job_id:
                        started = {"accepted": True, "state": "finished"}
                        break
            if not started.get("accepted"):
                raise RuntimeError(str(started.get("error") or "تعذر بدء نقل eFootball."))
            if started.get("state") == "finished":
                finished = health.get("lastFinishResult") or {}
                if not finished.get("success"):
                    raise RuntimeError(str(finished.get("error") or "الهاتف لم يؤكد اكتمال النقل."))
                job_succeeded = True
                self._install_helper_cleanup_and_launch_game(device, token, job_id, port)
                self.progressChanged.emit(100, "0 B/s", "00:00")
                self.finished.emit(True, "اكتمل نقل eFootball وفتح اللعبة.")
                return
            job_started = True

            start_time = time.monotonic()
            completed_bytes = 0
            wire_bytes = 0

            for index, file_path in enumerate(files):
                self._wait_while_paused()
                stat = file_path.stat()
                relative_path = file_path.relative_to(source).as_posix()
                file_size = max(0, int(stat.st_size))

                if sync_enabled:
                    while True:
                        try:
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
                            break
                        except Exception as exc:
                            if not self._is_transport_error(exc):
                                raise
                            port, recovered = self._reconnect_and_read_state(
                                device, token, job_id, relative_path, port
                            )
                            if recovered["finished"]:
                                raise RuntimeError("الهاتف أنهى العملية قبل إكمال قائمة المصدر.")
                            continue
                    if existing.get("accepted") is not True:
                        raise RuntimeError(str(existing.get("error") or "تعذر التحقق من الملف الموجود."))
                    if existing.get("skip"):
                        completed_bytes += file_size
                        percent, speed, eta = self._progress_values(
                            completed_bytes, total_bytes, wire_bytes, start_time
                        )
                        self.progressChanged.emit(percent, speed, eta)
                        continue

                while True:
                    try:
                        state = self._api_json(
                            port, token, "/file/begin",
                            {"jobId": job_id, "relativePath": relative_path, "size": file_size},
                            timeout=20,
                        )
                        break
                    except Exception as exc:
                        if not self._is_transport_error(exc):
                            raise
                        port, recovered = self._reconnect_and_read_state(
                            device, token, job_id, relative_path, port
                        )
                        if recovered["finished"]:
                            raise RuntimeError("الهاتف أنهى النقل أثناء تجهيز الملف.")
                        state = recovered["state"]
                        if state.get("missing"):
                            continue
                        break

                if not state.get("accepted"):
                    raise RuntimeError(str(state.get("error") or "تعذر تجهيز الملف للكتابة."))
                if state.get("complete"):
                    completed_bytes += file_size
                    percent, speed, eta = self._progress_values(
                        completed_bytes, total_bytes, wire_bytes, start_time
                    )
                    self.progressChanged.emit(percent, speed, eta)
                    continue

                offset = max(0, int(state.get("nextOffset") or 0))
                if offset > file_size:
                    raise RuntimeError("موضع استكمال الملف تجاوز حجمه.")

                with file_path.open("rb") as source_file:
                    while offset < file_size:
                        self._wait_while_paused()
                        source_file.seek(offset)
                        block = source_file.read(min(CHUNK_SIZE, file_size - offset))
                        if not block:
                            raise EOFError("تعذر قراءة ملف المصدر كاملًا.")
                        try:
                            ack = self._api_chunk(port, token, job_id, relative_path, offset, block)
                        except Exception as exc:
                            if not self._is_transport_error(exc):
                                raise
                            port, recovered = self._reconnect_and_read_state(
                                device, token, job_id, relative_path, port
                            )
                            if recovered["finished"]:
                                raise RuntimeError("الهاتف أنهى النقل أثناء استكمال الملف.")
                            remote_state = recovered["state"]
                            if remote_state.get("complete"):
                                offset = file_size
                            else:
                                offset = int(remote_state.get("nextOffset") or 0)
                                if offset < 0 or offset > file_size:
                                    raise RuntimeError("موضع الاستكمال المعاد من الهاتف غير صالح.")
                            percent, speed, eta = self._progress_values(
                                completed_bytes + offset, total_bytes, wire_bytes, start_time
                            )
                            self.progressChanged.emit(percent, speed, eta)
                            continue

                        if not ack.get("accepted"):
                            if ack.get("nextOffset") is None:
                                raise RuntimeError(str(ack.get("error") or "رفض الهاتف جزء الملف."))
                            offset = int(ack.get("nextOffset") or 0)
                            continue
                        next_offset = int(ack.get("nextOffset") or (offset + len(block)))
                        if next_offset <= offset or next_offset > file_size:
                            raise RuntimeError("موضع الاستكمال الذي أعاده الهاتف غير صالح.")
                        wire_bytes += next_offset - offset
                        offset = next_offset
                        percent, speed, eta = self._progress_values(
                            completed_bytes + offset, total_bytes, wire_bytes, start_time
                        )
                        self.progressChanged.emit(percent, speed, eta)

                while True:
                    try:
                        committed = self._api_json(
                            port, token, "/file/commit",
                            {"jobId": job_id, "relativePath": relative_path},
                            timeout=30,
                        )
                        if committed.get("accepted") and committed.get("complete"):
                            break
                        if not committed.get("accepted"):
                            raise RuntimeError(str(committed.get("error") or "تعذر تثبيت الملف المكتمل."))
                        break
                    except Exception as exc:
                        if not self._is_transport_error(exc):
                            raise
                        port, recovered = self._reconnect_and_read_state(
                            device, token, job_id, relative_path, port
                        )
                        if recovered["finished"]:
                            raise RuntimeError("الهاتف أنهى العملية قبل تأكيد الملف.")
                        state = recovered["state"]
                        if state.get("complete"):
                            break
                        if int(state.get("nextOffset") or 0) != file_size:
                            raise RuntimeError("لم يصل الملف إلى حجمه الكامل بعد إعادة الاتصال.")
                completed_bytes += file_size
                percent, speed, eta = self._progress_values(
                    completed_bytes, total_bytes, wire_bytes, start_time
                )
                self.progressChanged.emit(percent, speed, eta)

            while True:
                try:
                    finished = self._api_json(
                        port, token, "/finish", {"jobId": job_id}, timeout=30
                    )
                    break
                except Exception as exc:
                    if not self._is_transport_error(exc):
                        raise
                    port, health = self._wait_for_phone(device, token, job_id, previous_port=port)
                    if str(health.get("lastFinishedJobId") or "") == job_id:
                        finished = health.get("lastFinishResult") or {}
                        break
            if not finished.get("success"):
                raise RuntimeError(str(finished.get("error") or "الهاتف لم يؤكد اكتمال جميع الملفات."))
            if int(finished.get("copiedFiles") or 0) != len(files):
                raise RuntimeError("عدد الملفات المكتملة لا يطابق المصدر.")

            job_started = False
            job_succeeded = True
            self.progressChanged.emit(
                100,
                self._format_speed(wire_bytes / max(0.001, time.monotonic() - start_time)),
                "00:00",
            )
            self._install_helper_cleanup_and_launch_game(device, token, job_id, port)
            self.finished.emit(True, "اكتمل نقل eFootball وفتح اللعبة.")

        except InterruptedError as exc:
            self.finished.emit(False, str(exc))
        except Exception as exc:
            self.logChanged.emit("EFOOTBALL SAF TRANSFER ERROR: " + repr(exc))
            self.finished.emit(False, "تعذر إكمال نقل eFootball: " + str(exc))
        finally:
            if job_started and not job_succeeded and port is not None:
                try:
                    self._api_json(port, token, "/cancel", {"jobId": job_id}, timeout=10)
                except Exception:
                    pass
            for forwarded in list(self._forwarded_ports):
                try:
                    self._run_adb(device, "forward", "--remove", f"tcp:{forwarded}", timeout=10)
                except Exception:
                    pass
            self._forwarded_ports.clear()
            self._forwarded_port = None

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
            connection = self._active_connection
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
