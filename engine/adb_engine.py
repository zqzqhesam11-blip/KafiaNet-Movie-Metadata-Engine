import os
import re
import subprocess
import threading
import time
import ctypes
import json
import secrets
import shutil
import tempfile
import urllib.request
import urllib.error
import http.client
import io
from urllib.parse import quote
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QObject, Signal, Slot

try:
    from winpty import Backend, PtyProcess
except ImportError:  # The transfer executable is Windows-only; keep source imports portable.
    Backend = None
    PtyProcess = None


BASE_DIR = Path(__file__).resolve().parent.parent


class _AdbPtyOutputStream:
    """Expose a PyWinpty console stream through the read1() shape used by the ADB reader."""

    def __init__(self, pty_process):
        self._pty_process = pty_process

    def read1(self, size=4096):
        while True:
            try:
                data = self._pty_process.read(size)
            except (EOFError, OSError):
                return b""
            # PyWinpty uses an internal sentinel for an empty, non-EOF read.
            # Keep waiting; only EOFError means the terminal stream is finished.
            if not data:
                continue
            if isinstance(data, bytes):
                return data
            return str(data).encode("utf-8", errors="replace")


class _AdbPtyProcess:
    """Run adb.exe in a hidden real Windows pseudoconsole, not redirected stdout pipes."""

    def __init__(self, pty_process):
        self._pty_process = pty_process
        self.pid = int(pty_process.pid)
        self.returncode = None
        self.stdout = _AdbPtyOutputStream(pty_process)

    @classmethod
    def spawn(cls, command, cwd):
        if PtyProcess is None or Backend is None:
            raise RuntimeError("The Windows ConPTY runtime (pywinpty) is required for ADB progress.")
        pty_process = PtyProcess.spawn(
            command,
            cwd=cwd,
            env=os.environ.copy(),
            dimensions=(32, 180),
            backend=Backend.ConPTY,
        )
        return cls(pty_process)

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        try:
            if self._pty_process.isalive():
                return None
            status = self._pty_process.exitstatus
        except Exception:
            status = 1
        self.returncode = int(status) if status is not None else 1
        return self.returncode

    def wait(self):
        if self.returncode is None:
            try:
                status = self._pty_process.wait()
            except Exception:
                status = self._pty_process.exitstatus
            self.returncode = int(status) if status is not None else 1
        return self.returncode

    def terminate(self):
        if self.poll() is not None:
            return
        try:
            self._pty_process.terminate(force=True)
        except Exception as exc:
            print("ADB CONPTY TERMINATE WARNING:", exc)
        if self.poll() is None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [
                ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32
            ]
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel32.TerminateProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(0x0001, False, self.pid)
            if handle:
                try:
                    kernel32.TerminateProcess(handle, 1)
                finally:
                    kernel32.CloseHandle(handle)

    def close(self):
        try:
            self._pty_process.close(force=False)
        except Exception as exc:
            print("ADB CONPTY CLOSE WARNING:", exc)


class ADBEngine(QObject):

    progressChanged = Signal(int, str, str)
    statusChanged = Signal(str)
    finished = Signal(bool, str)
    devicesChanged = Signal(list)
    logChanged = Signal(str)

    def __init__(self):
        super().__init__()

        self.adb = self._get_adb_path()

        self._pause_event = threading.Event()
        self._pause_event.set()

        self._cancel_event = threading.Event()

        self._thread = None
        self._current_process = None
        self._process_lock = threading.Lock()
        self._process_paused = False
        self._reconnect_retry_count = 0
        self._progress_offset_bytes = 0
        self._progress_offset_percent = 0
        self._cancelled_by_user = False
        self._bridge_transfer_active = False
        self._flash_endpoint = None
        self._current_http_connection = None
        self._shizuku_cleanup_state = {}
        self._transfer_monitor_lock = threading.RLock()
        self._transfer_monitor_wakeup = threading.Event()
        self._transfer_monitor_stop = threading.Event()
        self._transfer_monitor_payload = {}
        self._transfer_monitor_endpoint = None
        self._transfer_monitor_token = ""
        self._transfer_monitor_device = ""
        self._transfer_monitor_job_id = ""
        self._transfer_monitor_thread = None

    @staticmethod
    def _result_text(result):
        """Combine captured stdout/stderr from an ADB subprocess result."""
        output = []
        for stream_name in ("stdout", "stderr"):
            value = getattr(result, stream_name, "")
            if value is None:
                continue
            text = str(value).strip()
            if text:
                output.append(text)
        return "\n".join(output)

    def _get_adb_path(self):
        # Prefer the ADB binary bundled with this application. This keeps
        # packaged builds independent of a machine-specific D:\games path.
        local_adb = BASE_DIR / "platform-tools" / "adb.exe"
        if local_adb.is_file():
            return str(local_adb)

        # Development fallback for the shared workstation installation.
        external_adb = Path(
            r"D:\games\programe files\platform-tools\adb.exe"
        )
        if external_adb.is_file():
            return str(external_adb)

        # Final fallback: allow adb.exe from PATH.
        return "adb"

    def _run(self, args, timeout=None):

        command = [
            self.adb,
            *args
        ]

        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

        return subprocess.run(
            command,
            # The GUI process may have invalid inherited standard handles after
            # ConPTY teardown. ADB one-shot commands never need parent stdin.
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            startupinfo=startupinfo,
            creationflags=0x08000000,
            timeout=timeout
        )

    def _run_install_command(self, args, timeout):
        command = [
            self.adb,
            *args
        ]
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE

        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="ignore",
            startupinfo=startupinfo,
            creationflags=0x08000000
        )
        with self._process_lock:
            self._current_process = process
            cancelled = self._cancel_event.is_set()

        if cancelled:
            process.terminate()

        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.terminate()
            stdout, stderr = process.communicate()
            process.returncode = process.returncode or 1
        finally:
            with self._process_lock:
                if self._current_process is process:
                    self._current_process = None

        return subprocess.CompletedProcess(
            command,
            process.returncode,
            stdout,
            stderr
        )

    @Slot(result=list)
    def get_devices(self):
        try:
            result = self._run(["devices"], timeout=10)
        except Exception as exc:
            print("ADB DEVICE LIST FAILED:", exc)
            self.devicesChanged.emit([])
            return []

        devices = []
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices"):
                continue

            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue

            serial = parts[0]

            def read_device_property(args):
                try:
                    property_result = self._run(args, timeout=3)
                    return property_result.stdout.strip()
                except Exception as exc:
                    print("ADB DEVICE PROPERTY WARNING:", serial, exc)
                    return ""

            model = read_device_property([
                "-s", serial, "shell", "getprop", "ro.product.model"
            ]) or "Android"
            manufacturer = read_device_property([
                "-s", serial, "shell", "getprop", "ro.product.manufacturer"
            ]) or "Android"
            device_name = read_device_property([
                "-s", serial, "shell", "settings", "get", "global", "device_name"
            ])

            if not device_name or device_name.lower() in {"null", "unknown"}:
                device_name = f"{manufacturer} {model}".strip()

            physical_id = read_device_property([
                "-s", serial, "shell", "getprop", "ro.serialno"
            ])
            if not physical_id or physical_id.casefold() in {"unknown", "null", "none", "0"}:
                physical_id = read_device_property([
                    "-s", serial, "shell", "getprop", "ro.boot.serialno"
                ])

            devices.append({
                "serial": serial,
                "physical_id": physical_id,
                "model": model,
                "manufacturer": manufacturer,
                "name": device_name
            })

        self.devicesChanged.emit(devices)
        return devices

    @staticmethod
    def _valid_wifi_ipv4(value):
        value = str(value or "").strip()
        match = re.fullmatch(r"(\d{1,3}(?:\.\d{1,3}){3})(?:/\d{1,2})?", value)
        if not match:
            return ""
        octets = [int(part) for part in match.group(1).split(".")]
        if any(part > 255 for part in octets):
            return ""
        if octets[0] in (0, 127, 169, 224, 255):
            return ""
        return match.group(1)

    @classmethod
    def _extract_wifi_ipv4(cls, output):
        """Return an IPv4 address bound to a Wi-Fi interface, never cellular data."""
        wifi_prefixes = ("wlan", "wifi", "swlan", "ap")
        for line in str(output or "").splitlines():
            tokens = line.split()
            if not tokens:
                continue

            interface = ""
            if len(tokens) >= 2 and tokens[0].rstrip(":").isdigit():
                interface = tokens[1].split("@", 1)[0]
            if interface.casefold().startswith(wifi_prefixes) and "inet" in tokens:
                index = tokens.index("inet")
                if index + 1 < len(tokens):
                    address = cls._valid_wifi_ipv4(tokens[index + 1])
                    if address:
                        return address

            # ip route show default includes a Wi-Fi interface and source IP.
            if "default" in tokens and "dev" in tokens and "src" in tokens:
                try:
                    interface = tokens[tokens.index("dev") + 1]
                    source_ip = tokens[tokens.index("src") + 1]
                except (IndexError, ValueError):
                    continue
                if interface.casefold().startswith(wifi_prefixes):
                    address = cls._valid_wifi_ipv4(source_ip)
                    if address:
                        return address
        return ""

    def _get_wifi_ipv4(self, serial):
        try:
            address_result = self._run(
                ["-s", serial, "shell", "ip", "-o", "-4", "addr", "show"],
                timeout=6,
            )
            if address_result.returncode == 0:
                address = self._extract_wifi_ipv4(address_result.stdout)
                if address:
                    return address
        except Exception as exc:
            print("LEGACY ADB WIFI ADDRESS WARNING:", type(exc).__name__, str(exc))

        try:
            route_result = self._run(
                ["-s", serial, "shell", "ip", "-4", "route", "show", "default"],
                timeout=6,
            )
            if route_result.returncode == 0:
                address = self._extract_wifi_ipv4(route_result.stdout)
                if address:
                    return address
        except Exception as exc:
            print("LEGACY ADB WIFI ROUTE WARNING:", type(exc).__name__, str(exc))

        # Older vendor builds sometimes expose the Wi-Fi lease only through getprop.
        for property_name in ("dhcp.wlan0.ipaddress", "dhcp.wlan0.ip"):
            try:
                result = self._run(
                    ["-s", serial, "shell", "getprop", property_name],
                    timeout=4,
                )
                if result.returncode == 0:
                    address = self._valid_wifi_ipv4(result.stdout)
                    if address:
                        return address
            except Exception:
                continue
        return ""

    def enable_legacy_adb_wifi(self, serial, port=5555):
        """Explicitly switch one selected Android 10-or-older/11 device to legacy ADB TCP."""
        serial = str(serial or "").strip()
        port = int(port)
        if not serial or not 1 <= port <= 65535:
            return {"ok": False, "message": "معرّف الهاتف أو منفذ الاتصال غير صالح."}

        state_result = self._run(["-s", serial, "get-state"], timeout=8)
        if (
            state_result.returncode != 0
            or str(state_result.stdout or "").strip().casefold() != "device"
        ):
            return {
                "ok": False,
                "message": "الهاتف المحدد غير متصل أو لم يمنح تصريح ADB لهذا الكمبيوتر.",
            }

        sdk_result = self._run(
            ["-s", serial, "shell", "getprop", "ro.build.version.sdk"],
            timeout=6,
        )
        try:
            sdk = int(str(sdk_result.stdout or "").strip())
        except (TypeError, ValueError):
            sdk = 0
        if sdk <= 0:
            return {
                "ok": False,
                "message": "تعذر قراءة إصدار Android من الهاتف المحدد؛ لم يتم تغيير الاتصال.",
            }
        if sdk > 29:
            return {
                "ok": False,
                "android_sdk": sdk,
                "message": (
                    "هذا الخيار مخصص للأجهزة التي تعمل بنظام Android 10 وما دونه. "
                    "استخدم إضافة QR للأجهزة الأحدث."
                ),
            }

        wifi_ip = self._get_wifi_ipv4(serial)
        if not wifi_ip:
            return {
                "ok": False,
                "android_sdk": sdk,
                "message": (
                    "لم أجد عنوان Wi-Fi للهاتف. وصّله بشبكة Wi-Fi نفسها المتصل بها "
                    "الكمبيوتر، ثم أعد الضغط على الزر."
                ),
            }

        endpoint = f"{wifi_ip}:{port}"
        if serial == endpoint:
            state_check = self._run(["-s", endpoint, "get-state"], timeout=8)
            if (
                state_check.returncode == 0
                and str(state_check.stdout or "").strip().casefold() == "device"
            ):
                return {
                    "ok": True,
                    "already_enabled": True,
                    "android_sdk": sdk,
                    "ip": wifi_ip,
                    "serial": endpoint,
                    "message": "الهاتف متصل بالفعل عبر ADB Wi-Fi؛ لا حاجة لإعادة التهيئة.",
                }

        tcp_result = self._run(
            ["-s", serial, "tcpip", str(port)],
            timeout=18,
        )
        tcp_text = self._result_text(tcp_result)
        if tcp_result.returncode != 0:
            return {
                "ok": False,
                "android_sdk": sdk,
                "ip": wifi_ip,
                "message": (
                    "تعذر تفعيل ADB عبر Wi-Fi على الهاتف المحدد. "
                    + (tcp_text or "لم يؤكد ADB نجاح أمر tcpip.")
                ),
            }

        # adbd briefly restarts when switching from USB transport to TCP mode.
        time.sleep(1.2)
        last_error = ""
        for _attempt in range(6):
            try:
                connect_result = self._run(
                    ["connect", endpoint],
                    timeout=12,
                )
                last_error = self._result_text(connect_result)
                state_check = self._run(
                    ["-s", endpoint, "get-state"],
                    timeout=8,
                )
                if (
                    state_check.returncode == 0
                    and str(state_check.stdout or "").strip().casefold() == "device"
                ):
                    return {
                        "ok": True,
                        "already_enabled": False,
                        "android_sdk": sdk,
                        "ip": wifi_ip,
                        "serial": endpoint,
                        "message": (
                            f"تم تفعيل الاتصال عبر Wi-Fi للهاتف المحدد بنجاح "
                            f"({wifi_ip}:{port}). يمكنك فصل الكابل."
                        ),
                    }
            except Exception as exc:
                last_error = str(exc)
            time.sleep(1.0)

        return {
            "ok": False,
            "android_sdk": sdk,
            "ip": wifi_ip,
            "serial": endpoint,
            "message": (
                "تم إرسال أمر تفعيل TCP/IP، لكن لم أتمكن من تأكيد اتصال الهاتف "
                "عبر Wi-Fi. تحقق من أن الهاتف والكمبيوتر على الشبكة نفسها، "
                "ثم أعد تحديث الأجهزة. "
                + (last_error or "")
            ),
        }

    @Slot(str, result="QVariantMap")
    def inspect_device_compatibility(self, serial):
        """Read actual ADB/OEM facts only; this probe never writes to the phone."""
        serial = str(serial or "").strip()
        if not serial:
            return {"ok": False, "message": "معرّف الهاتف غير محدد."}

        try:
            device_result = self._run(["devices"], timeout=8)
        except Exception as exc:
            return {"ok": False, "message": "تعذر قراءة قائمة ADB: " + str(exc)}

        device_state = ""
        for line in str(device_result.stdout or "").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0] == serial:
                device_state = parts[1]
                break
        if device_state != "device":
            reason = {
                "unauthorized": "الهاتف لم يمنح تصريح ADB لهذا الكمبيوتر؛ وافق على نافذة RSA في الهاتف.",
                "offline": "الهاتف ظاهر في ADB لكنه غير متصل حالياً.",
            }.get(device_state, "الهاتف غير ظاهر كجهاز ADB مصرح.")
            return {
                "ok": False,
                "connected": False,
                "device_state": device_state,
                "message": reason,
            }

        def shell_text(*arguments):
            try:
                result = self._run(
                    ["-s", serial, "shell", *arguments],
                    timeout=5
                )
            except Exception:
                return ""
            if getattr(result, "returncode", 1) != 0:
                return ""
            return str(getattr(result, "stdout", "") or "").strip()

        manufacturer = shell_text("getprop", "ro.product.manufacturer")
        model = shell_text("getprop", "ro.product.model")
        android_release = shell_text("getprop", "ro.build.version.release")
        android_sdk = shell_text("getprop", "ro.build.version.sdk")
        adb_identity = shell_text("id")

        uid_match = re.search(r"\buid=(\d+)", adb_identity)
        adb_uid = int(uid_match.group(1)) if uid_match else None
        if adb_uid == 0:
            identity_label = "Root (uid=0)"
        elif adb_uid == 2000:
            identity_label = "ADB Shell (uid=2000)"
        elif adb_uid is not None:
            identity_label = "UID " + str(adb_uid)
        else:
            identity_label = "تعذر قراءة هوية shell"

        def package_is_installed(package_name):
            try:
                result = self._run(
                    ["-s", serial, "shell", "pm", "path", package_name],
                    timeout=5
                )
            except Exception:
                return None
            if getattr(result, "returncode", 1) != 0:
                return False
            return "package:" in str(getattr(result, "stdout", "") or "")

        shizuku_installed = package_is_installed("moe.shizuku.privileged.api")
        helper_installed = package_is_installed("com.kafianet.shizukubridge")
        try:
            pid_result = self._run(
                ["-s", serial, "shell", "pidof", "shizuku_server"],
                timeout=4
            )
            pid_text = (
                str(getattr(pid_result, "stdout", "") or "").strip()
                if getattr(pid_result, "returncode", 1) == 0 else ""
            )
            server_pid_visible = bool(pid_text)
        except Exception:
            pid_text = ""
            server_pid_visible = False

        brand = (manufacturer + " " + model).casefold()
        if any(name in brand for name in ("xiaomi", "redmi", "poco")):
            oem_setting_name = "USB debugging (Security options)"
            oem_setting_source = "توثيق Shizuku الرسمي لأجهزة MIUI (Xiaomi/POCO)."
        elif any(name in brand for name in ("oneplus", "oppo")):
            oem_setting_name = "Permission monitoring"
            oem_setting_source = "توثيق Shizuku الرسمي لأجهزة ColorOS (OPPO/OnePlus)."
        else:
            oem_setting_name = ""
            oem_setting_source = ""

        return {
            "ok": True,
            "connected": True,
            "device_state": device_state,
            "serial": serial,
            "manufacturer": manufacturer or "غير معروف",
            "model": model or "Android",
            "android_release": android_release or "غير معروف",
            "android_sdk": android_sdk or "غير معروف",
            "adb_shell_identity": adb_identity or "غير متاح",
            "adb_shell_uid": adb_uid,
            "adb_identity_label": identity_label,
            "shizuku_installed": shizuku_installed,
            "shizuku_server_running": True if server_pid_visible else None,
            "shizuku_server_pid": pid_text,
            "helper_installed": helper_installed,
            "oem_setting_name": oem_setting_name,
            "oem_setting_source": oem_setting_source,
            "oem_setting_value_readable": False,
            "oem_setting_note": (
                "لا يستطيع ADB قراءة حالة هذا المفتاح الداخلي بصورة موثوقة؛ "
                "يجب التحقق منه يدوياً داخل إعدادات الهاتف. لم نغيّر أي إعداد."
            ),
            "message": "اكتمل فحص ADB للقراءة فقط؛ لم تُجرَ كتابة أو محاكاة لقيود نظام آخر.",
        }

    def _format_size(self, size):

        units = [
            "B",
            "KB",
            "MB",
            "GB",
            "TB"
        ]

        size = float(size)

        for unit in units:

            if size < 1024:
                return f"{size:.1f} {unit}"

            size /= 1024

        return f"{size:.1f} PB"

    def _format_time(self, seconds):

        seconds = max(int(seconds), 0)

        hours = seconds // 3600

        minutes = (seconds % 3600) // 60

        seconds = seconds % 60

        if hours:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

        return f"{minutes:02d}:{seconds:02d}"

    def _get_remote_size(self, device, remote_path):

        try:

            result = self._run(
                [
                    '-s',
                    device,
                    'shell',
                    'stat',
                    '-c',
                    '%s',
                    remote_path
                ],
                timeout=5
            )

            value = result.stdout.strip()

            if value.isdigit():
                return int(value)

        except Exception:
            pass

        return 0

    def _emit_adb_live_progress(
        self,
        line,
        completed_bytes,
        current_file_size,
        source_total_bytes,
        start_time
    ):
        match = re.search(
            r'(\d+)%\s+(\d+(?:\.\d+)?)([KMGTP]?B)/s',
            line
        )

        if not match:
            return

        percent_in_file = int(match.group(1))

        speed_value = float(match.group(2))

        speed_unit = match.group(3)

        multipliers = {
            "B": 1,
            "KB": 1024,
            "MB": 1024 ** 2,
            "GB": 1024 ** 3,
            "TB": 1024 ** 4
        }

        speed = speed_value * multipliers.get(
            speed_unit,
            1
        )

        current_bytes = (
            completed_bytes
            + (
                current_file_size
                * percent_in_file
                / 100.0
            )
        )

        percent = (
            int(current_bytes * 100 / source_total_bytes)
            if source_total_bytes > 0
            else percent_in_file
        )

        if speed > 0 and source_total_bytes > 0:
            remaining_bytes = max(
                source_total_bytes - current_bytes,
                0
            )
            remaining_seconds = int(
                remaining_bytes / speed
            )
            eta = self._format_time(remaining_seconds)
        else:
            eta = "00:00"

        self.progressChanged.emit(
            max(0, min(percent, 100)),
            self._format_size(speed) + "/s",
            eta
        )

    @staticmethod
    def _combined_native_progress_percent(offset_percent, attempt_percent):
        """Keep native ADB progress monotonic when a disconnected copy retries."""
        offset = max(0, min(int(offset_percent), 99))
        attempt = max(0, min(int(attempt_percent), 100))
        combined = offset + ((100 - offset) * attempt / 100.0)
        return max(offset, min(int(combined), 99))

    @staticmethod
    def _split_adb_output_fragments(pending):
        """Split ADB's carriage-return and newline progress rows from a PTY chunk."""
        return re.split(r"[\r\n]+", str(pending or ""))

    @staticmethod
    def _parse_adb_progress_details(line):
        """Parse legacy overall rows and modern '<remote path>: <percent>%' rows."""
        text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[78])", "", str(line or "")).strip()
        overall = re.search(r"^\[\s*(\d{1,3})%\s*\]\s*(.*)$", text)
        if overall:
            percent = max(0, min(int(overall.group(1)), 100))
            remainder = overall.group(2).strip()
            file_match = re.match(r"^(.*):\s*(\d{1,3})%\s*$", remainder)
            if file_match:
                file_path = file_match.group(1).strip().strip('"')
                file_percent = max(0, min(int(file_match.group(2)), 100))
                return percent, file_path, file_percent
            file_path = remainder.strip('"')
            return percent, (file_path or None), (percent if file_path else None)

        # Current platform-tools writes the remote destination path followed by
        # a per-file percentage. The path is mapped to the local source before
        # its size is used for a byte-weighted total.
        remote_file = re.match(r"^(.*?)\s*:\s*(\d{1,3})%\s*$", text)
        if remote_file:
            file_path = remote_file.group(1).strip().strip('"')
            file_percent = max(0, min(int(remote_file.group(2)), 100))
            if file_path:
                return None, file_path, file_percent

        # Compatibility with platform-tools that emit a per-file percent/rate.
        legacy = re.search(
            r"(?<!\d)(\d{1,3})%\s+(\d+(?:\.\d+)?)([KMGTP]?B)/s",
            text,
            re.IGNORECASE
        )
        if legacy:
            return max(0, min(int(legacy.group(1)), 100)), None, None
        return None, None, None

    @classmethod
    def _local_file_for_remote_progress(cls, source_root, destination_root, remote_path):
        """Resolve one ADB remote progress path to its exact local source file."""
        try:
            source = Path(source_root).resolve(strict=True)
            remote = PurePosixPath(
                cls._normalize_android_remote_path(remote_path)
            )
            destination = PurePosixPath(
                cls._normalize_android_remote_path(destination_root)
            )
            relative = remote.relative_to(destination)
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                return None

            if source.is_dir():
                candidate = source.joinpath(*relative.parts)
                resolved = candidate.resolve(strict=True)
                resolved.relative_to(source)
            elif source.is_file() and relative.as_posix() == source.name:
                resolved = source
            else:
                return None

            return resolved if resolved.is_file() else None
        except (OSError, RuntimeError, TypeError, ValueError):
            return None

    @staticmethod
    def _parse_adb_transfer_speed(line):
        """Return measured ADB throughput in bytes/second, when present."""
        text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[78])", "", str(line or ""))
        transfer = re.search(
            r"\(\s*(\d+)\s+bytes\s+in\s+(\d+(?:\.\d+)?)s\s*\)",
            text,
            re.IGNORECASE
        )
        if transfer:
            seconds = float(transfer.group(2))
            if seconds > 0:
                return float(transfer.group(1)) / seconds

        rate = re.search(
            r"(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB|B)/s\b",
            text,
            re.IGNORECASE
        )
        if not rate:
            return None
        multipliers = {
            "B": 1,
            "KB": 1024,
            "MB": 1024 ** 2,
            "GB": 1024 ** 3,
            "TB": 1024 ** 4,
        }
        return float(rate.group(1)) * multipliers[rate.group(2).upper()]

    def _parse_progress(self, line):

        match = re.search(
            r'(\d+)%\s+(\d+(?:\.\d+)?)([KMGTP]?B)/s',
            line
        )

        if not match:
            return

        percent = int(match.group(1))

        speed_value = float(match.group(2))

        speed_unit = match.group(3)

        multipliers = {
            "B": 1,
            "KB": 1024,
            "MB": 1024 ** 2,
            "GB": 1024 ** 3,
            "TB": 1024 ** 4
        }

        speed = speed_value * multipliers.get(
            speed_unit,
            1
        )

        self.progressChanged.emit(
            percent,
            self._format_size(speed) + "/s",
            "00:00"
        )

    def _device_is_connected(self, device):
        """Return whether ADB currently sees this serial as an online device."""
        try:
            result = self._run(["-s", device, "get-state"], timeout=5)
            return (
                result.returncode == 0
                and result.stdout.strip().lower() == "device"
            )
        except Exception as exc:
            print("ADB DEVICE STATE CHECK FAILED:", device, exc)
            return False

    def _wait_for_device_reconnect(self, device):
        self.statusChanged.emit(
            "انقطع اتصال الهاتف. الرجاء إعادة توصيله لاستمرار النسخ..."
        )

        print(
            "ADB DEVICE DISCONNECTED; WAITING:",
            device
        )

        while not self._cancel_event.is_set():
            try:
                result = subprocess.run(
                    [
                        self.adb,
                        "-s",
                        device,
                        "get-state",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )

                if (
                    result.returncode == 0
                    and result.stdout.strip().lower() == "device"
                ):
                    self.statusChanged.emit(
                        "تمت إعادة توصيل الهاتف — استكمال النسخ..."
                    )

                    print(
                        "ADB DEVICE RECONNECTED:",
                        device
                    )

                    return True

            except Exception as e:
                print(
                    "ADB RECONNECT CHECK ERROR:",
                    e
                )

            time.sleep(2.0)

        return False

    def _remote_file_exists(self, device, remote_file):
        try:
            result = subprocess.run(
                [
                    self.adb,
                    "-s",
                    device,
                    "shell",
                    "test",
                    "-f",
                    remote_file,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

            return result.returncode == 0

        except Exception as e:
            print(
                "ADB REMOTE FILE CHECK ERROR:",
                e
            )
            return None

    @staticmethod
    def _adb_source_plan(source_path, destination):
        """Choose source args/ADB target without nesting a source root.

        When the local directory basename matches the remote directory name,
        pass the directory itself to its remote parent. This keeps very large
        folders to one source argument, including Windows case-only aliases
        such as local "saved" and remote "Saved". Otherwise pass each direct
        child into the exact destination root.
        """
        remote_destination = destination.rstrip("/")
        remote_leaf = remote_destination.rsplit("/", 1)[-1]
        remote_parent = remote_destination.rsplit("/", 1)[0] or "/"

        if (
            source_path.is_dir()
            and source_path.name.casefold() == remote_leaf.casefold()
        ):
            source_alias = source_path.with_name(remote_leaf)
            if source_alias.exists():
                return [str(source_alias)], remote_parent

        if source_path.is_dir():
            return (
                [
                    str(path)
                    for path in sorted(
                        source_path.iterdir(),
                        key=lambda item: item.name.casefold()
                    )
                ],
                remote_destination
            )
        return [str(source_path)], remote_destination

    @staticmethod
    def _shell_quote(value):
        """Quote one path for Android's POSIX shell without invoking a local shell."""
        return "'" + str(value).replace("'", "'\\''") + "'"

    @classmethod
    def _adb_mkdir_command(cls, adb, device, remote_path):
        """Build one adb-shell command string, preserving spaces in the remote path."""
        return [
            str(adb),
            "-s",
            str(device),
            "shell",
            "mkdir -p " + cls._shell_quote(remote_path),
        ]

    @staticmethod
    def _normalize_android_remote_path(value):
        path = str(value or "").replace("\\\\", "/").replace("\\", "/").rstrip("/")
        if path == "/sdcard":
            return "/storage/emulated/0"
        if path.startswith("/sdcard/"):
            return "/storage/emulated/0/" + path[len("/sdcard/"):]
        return path

    @classmethod
    def _secure_mkdirs_retry_parent(cls, destination_root, adb_output):
        """Return the partially-created nested parent only for a secure_mkdirs denial."""
        match = re.search(
            r"failed to copy '([^']+)' to '([^']+)':\s*remote secure_mkdirs(?:\(\))?\s+failed:\s*([^\r\n]+)",
            str(adb_output or ""),
            flags=re.IGNORECASE,
        )
        if not match:
            return None
        reason = match.group(3).casefold()
        if not any(marker in reason for marker in (
            "operation not permitted", "permission denied", "access denied",
            "eacces", "errno 13",
        )):
            return None

        root = cls._normalize_android_remote_path(destination_root)
        target = cls._normalize_android_remote_path(match.group(2))
        if not root or not target.startswith(root + "/"):
            return None

        parent = target.rsplit("/", 1)[0]
        # Saved itself is never a retry target and is never created by this helper.
        if parent == root or not parent.startswith(root + "/"):
            return None
        return parent

    def _remote_directory_exists(self, device, remote_path):
        """Inspect a remote directory without changing its contents or permissions."""
        command = "test -d " + self._shell_quote(remote_path)
        try:
            result = self._run(
                ["-s", device, "shell", "sh", "-c", command],
                timeout=10,
            )
        except Exception as exc:
            print("ADB REMOTE DIRECTORY CHECK WARNING:", remote_path, exc)
            return False
        return result.returncode == 0

    @staticmethod
    def _combined_progress_percent(total_bytes, offset_bytes, attempt_bytes):
        """Return monotonic overall progress across reconnect retries."""
        if total_bytes <= 0:
            return 0
        transferred = min(max(offset_bytes + attempt_bytes, 0), total_bytes)
        return max(0, min(int(transferred * 100 / total_bytes), 99))

    @staticmethod
    def _relative_source_file(source_root, file_path):
        """Return a validated source-relative path for one interrupted file."""
        root = Path(source_root)
        candidate = Path(file_path)
        try:
            root_resolved = root.resolve(strict=True)
            candidate_resolved = candidate.resolve(strict=True)
            if root.is_dir():
                relative = candidate_resolved.relative_to(root_resolved)
                if not relative.parts:
                    return None
            elif candidate_resolved == root_resolved:
                relative = Path(root.name)
            else:
                return None
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                return None
            return relative.as_posix()
        except (OSError, RuntimeError, ValueError):
            return None

    @classmethod
    def _interrupted_source_file(cls, source_root, current_file_path, current_file_percent):
        """Select only the file that was still being written when ADB disconnected."""
        if not current_file_path or current_file_percent is None:
            return None
        try:
            if int(current_file_percent) >= 100:
                return None
        except (TypeError, ValueError):
            return None
        candidate = Path(current_file_path)
        if cls._relative_source_file(source_root, candidate) is None:
            return None
        return candidate if candidate.is_file() else None

    @classmethod
    def _remote_file_target_for_source_file(cls, source_root, file_path, destination):
        """Map one validated source file to its exact destination filename."""
        relative = cls._relative_source_file(source_root, file_path)
        if relative is None:
            raise ValueError("Interrupted source file is outside the transfer root.")
        base = str(destination or "").rstrip("/") or "/"
        return (base + "/" + relative) if base != "/" else ("/" + relative)

    @staticmethod
    def _synced_push_command(adb, device, sources, destination):
        """Use ADB sync to skip destination files that are not older than their source."""
        return [
            str(adb), "-s", str(device), "push", "--sync",
            *[str(source) for source in sources],
            str(destination),
        ]

    @staticmethod
    def _push_command(adb, device, sources, destination, *, sync_enabled=False):
        """Choose fast overwrite by default, or timestamp-aware sync when requested."""
        if sync_enabled:
            return ADBEngine._synced_push_command(adb, device, sources, destination)
        return [
            str(adb), "-s", str(device), "push",
            *[str(source) for source in sources],
            str(destination),
        ]

    @staticmethod
    def _is_pubg_saved_destination(destination):
        normalized = str(destination or "").replace("\\", "/").casefold()
        if normalized.startswith("/sdcard/"):
            normalized = "/storage/emulated/0/" + normalized[len("/sdcard/"):]
        normalized = normalized.rstrip("/")
        return normalized in {
            "/storage/emulated/0/android/data/com.tencent.ig/files/ue4game/shadowtrackerextra/shadowtrackerextra/saved",
            "/storage/emulated/0/android/data/com.tencent.igfit/files/ue4game/shadowtrackerextra/shadowtrackerextra/saved",
        }

    def _cleanup_small_pubg_saved_destination(self, device, remote_path):
        """Empty Saved children only when a pre-copy measurement proves <100 MiB."""
        threshold_bytes = 100 * 1024 * 1024
        try:
            result = self._run(["-s", device, "shell", "du", "-sk", remote_path], timeout=4)
        except Exception as exc:
            print("PUBG SAVED SIZE CHECK SKIPPED:", repr(exc))
            return "unavailable", 0, str(exc)
        output = (str(result.stdout or "") + "\n" + str(result.stderr or "")).strip()
        match = re.search(r"^\\s*(\\d+)\\s+", output, flags=re.MULTILINE)
        if result.returncode != 0 or not match:
            print("PUBG SAVED SIZE CHECK UNAVAILABLE:", output[:500])
            return "unavailable", 0, output
        size_bytes = int(match.group(1)) * 1024
        if size_bytes >= threshold_bytes:
            print("PUBG SAVED CLEANUP NOT NEEDED:", size_bytes, "bytes")
            return "above_threshold", size_bytes, ""
        command = (
            "find " + self._shell_quote(remote_path)
            + " -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +"
        )
        try:
            deleted = self._run(["-s", device, "shell", "sh", "-c", command], timeout=10)
        except Exception as exc:
            return "failed", size_bytes, str(exc)
        detail = (str(deleted.stdout or "") + "\\n" + str(deleted.stderr or "")).strip()
        if deleted.returncode != 0:
            return "failed", size_bytes, detail or "find/rm returned a non-zero exit code"
        print("PUBG SAVED CONTENTS CLEARED; directory retained:", remote_path, size_bytes)
        return "cleared", size_bytes, ""

    def _push_thread(
        self,
        device,
        source,
        destination,
        secure_mkdir_retry_paths=None,
        retry_file=None,
        saved_cleanup_checked=False,
        sync_enabled=False,
    ):

        process = None
        requested_source = str(source)
        requested_destination = destination
        if secure_mkdir_retry_paths is None:
            secure_mkdir_retry_paths = set()

        try:

            self.statusChanged.emit(
                "جاري نسخ الملفات..."
            )

            source_path = Path(source)

            if not source_path.exists():

                self.finished.emit(
                    False,
                    "المصدر غير موجود"
                )

                return

            # The destination is the exact root for the source contents.
            # Explicit child source arguments avoid ADB appending the source
            # directory name under an already-created destination.
            destination = destination.rstrip("/")

            # --------------------------------------------------------
            # PRE-FLIGHT DESTINATION DIRECTORY CHECK
            # PUBG Saved must already exist. Never create Saved or its parents.
            # --------------------------------------------------------
            check_path = destination.rstrip("/") or destination
            normalized_check_path = check_path.replace("\\", "/").lower()
            is_saved_destination = (
                "/android/data/" in normalized_check_path
                and normalized_check_path.rstrip("/").endswith("/saved")
            )
            permission_markers = (
                "permission denied",
                "access denied",
                "remote secure_mkdirs failed: permission denied",
                "remote open failed: permission denied",
                "remote write failed: permission denied",
                "remote mkdir failed: permission denied",
                "operation not permitted",
                "eacces",
                "errno 13",
            )
            no_space_markers = (
                "no space left on device",
                "enospc",
                "not enough space",
            )

            print("ADB DESTINATION DIRECTORY CHECK:", check_path)

            if is_saved_destination and not saved_cleanup_checked and self._is_pubg_saved_destination(check_path):
                cleanup_status, cleanup_size, cleanup_error = self._cleanup_small_pubg_saved_destination(
                    device, check_path
                )
                print("PUBG SAVED PRE-COPY CLEANUP:", cleanup_status, cleanup_size)
                if cleanup_status == "failed":
                    lowered = str(cleanup_error or "").casefold()
                    permission_markers = (
                        "permission denied", "operation not permitted", "eacces",
                        "errno 13", "access denied"
                    )
                    if any(marker in lowered for marker in permission_markers):
                        failure = (
                            "KAFIANET_ANDROID_DATA_PERMISSION_DENIED: "
                            "تعذر تنظيف محتويات PUBG Saved الصغيرة عبر ADB: " + str(cleanup_error)
                        )
                    else:
                        failure = "KAFIANET_SAVED_CLEANUP_FAILED: " + str(cleanup_error)
                    self.finished.emit(False, failure)
                    return

            if not is_saved_destination:
                # Existing non-Saved game destinations retain their current setup behavior.
                mkdir_args = self._adb_mkdir_command(
                    self.adb,
                    device,
                    check_path,
                )
                mkdir_result = subprocess.run(
                    mkdir_args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    timeout=10,
                )
                if mkdir_result.returncode != 0:
                    check_error = (
                        str(mkdir_result.stderr or "").strip()
                        or str(mkdir_result.stdout or "").strip()
                        or "mkdir failed"
                    )
                    lowered = check_error.lower()
                    if "/android/data/" in normalized_check_path and any(
                        marker in lowered for marker in permission_markers
                    ):
                        failure = "KAFIANET_ANDROID_DATA_PERMISSION_DENIED: " + check_error
                    elif any(marker in lowered for marker in no_space_markers):
                        failure = "KAFIANET_NO_SPACE: " + check_error
                    else:
                        failure = "KAFIANET_DESTINATION_PREPARE_FAILED: " + check_error
                    self.statusChanged.emit("تعذر تجهيز مجلد الوجهة")
                    self.finished.emit(False, failure)
                    return

            # Never create Saved or its parents. Do not preflight Saved with "test -d":
            # some Android builds deny shell inspection even when adb push can write.
            # Let the actual ADB push determine access; only a genuine remote write
            # denial below should activate the Shizuku fallback.
            manifest, total_bytes = self._build_direct_stream_manifest(source_path)

            progress_offset_bytes = min(
                self._progress_offset_bytes,
                total_bytes
            )
            progress_offset_percent = max(
                0,
                min(int(self._progress_offset_percent), 99)
            )

            if source_path.is_dir() and next(source_path.iterdir(), None) is None:
                self.progressChanged.emit(100, "0 B/s", "00:00")
                self.statusChanged.emit("اكتمل النسخ")
                self.finished.emit(True, "المصدر فارغ؛ تم تجهيز مجلد الوجهة")
                return

            adb_sources, adb_destination = self._adb_source_plan(
                source_path,
                destination
            )
            retry_file_path = None
            retry_file_size = 0
            retry_remote_file = ""
            if retry_file:
                retry_relative = self._relative_source_file(source_path, retry_file)
                if retry_relative:
                    retry_file_path = Path(retry_file)
                    retry_file_size = int(retry_file_path.stat().st_size)
                    retry_remote_file = self._remote_file_target_for_source_file(
                        source_path,
                        retry_file_path,
                        destination,
                    )
                    print(
                        "ADB RESUMING INTERRUPTED FILE:",
                        retry_relative,
                        "| bytes:",
                        retry_file_size,
                    )
                else:
                    print("ADB INTERRUPTED FILE RETRY SKIPPED: source path is outside the transfer root")
            if not adb_sources:
                self.progressChanged.emit(100, "0 B/s", "00:00")
                self.statusChanged.emit("اكتمل النسخ")
                self.finished.emit(True, "المصدر فارغ؛ تم تجهيز مجلد الوجهة")
                return
            print("ADB SOURCE ARGUMENT COUNT:", len(adb_sources))
            print("ADB DESTINATION ARGUMENT:", adb_destination)

            print()
            print("========================================")
            print("ADB FAST TRANSFER ENGINE")
            print("========================================")
            print("SOURCE:", source_path)
            print("DESTINATION:", destination)
            print("TOTAL SIZE:", self._format_size(total_bytes))
            print("========================================")

            self._pause_event.set()

            if retry_file_path is not None:
                # Force only the interrupted file. The normal --sync pass that
                # follows will skip files that were already completed.
                command = [
                    self.adb,
                    "-s",
                    device,
                    "push",
                    str(retry_file_path),
                    retry_remote_file,
                ]
            else:
                command = self._push_command(
                    self.adb,
                    device,
                    adb_sources,
                    adb_destination,
                    sync_enabled=sync_enabled,
                )

            print(
                "ADB FAST PUSH:",
                " ".join(command)
            )

            print(
                "STARTING DIRECT ADB TRANSFER"
            )

            # --------------------------------------------------------
            # DIRECT ADB PROCESS
            # No CMD wrapper.
            # process.pid is the real adb.exe PID.
            # --------------------------------------------------------

            process = _AdbPtyProcess.spawn(command, cwd=str(BASE_DIR))
            print("ADB OUTPUT TRANSPORT: hidden Windows ConPTY")
            print("ADB SMART-CONSOLE PROGRESS: enabled")

            # ConPTY forwards ADB's in-place console progress rows as VT output.
            stdout_chunks = []
            progress_lock = threading.Lock()
            start_time = time.monotonic()
            progress_state = {
                "bytes": 0,
                "speed": 0.0,
                "last_percent": -1,
                "speed_samples": [],
                "native_seen": False,
                "native_percent": 0,
                "native_display_percent": progress_offset_percent,
                "native_transferred_bytes": progress_offset_bytes,
                "native_file_progress_bytes": {},
                "native_speed_seen": False,
                "current_file_path": "",
                "current_file_percent": 0,
                "current_file_time": start_time,
                "file_size_cache": {},
            }

            def progress_snapshot_locked():
                if progress_state["native_seen"]:
                    # Native ADB percent describes the active full-copy attempt.
                    percent = progress_state["native_display_percent"]
                    transferred_bytes = min(
                        total_bytes,
                        max(
                            progress_offset_bytes,
                            int(progress_state["native_transferred_bytes"]),
                        ),
                    )
                else:
                    transferred_bytes = min(
                        progress_offset_bytes + progress_state["bytes"],
                        total_bytes
                    )
                    percent = self._combined_progress_percent(
                        total_bytes,
                        progress_offset_bytes,
                        progress_state["bytes"]
                    )

                percent = max(progress_state["last_percent"], percent)
                progress_state["last_percent"] = percent
                speed = progress_state["speed"]
                if progress_state["native_seen"]:
                    elapsed = max(time.monotonic() - start_time, 0.001)
                    remaining_seconds = (
                        elapsed * max(100 - percent, 0) / max(percent, 1)
                    )
                    eta = (
                        self._format_time(remaining_seconds)
                        if 0 < percent < 100
                        else "--"
                    )
                else:
                    remaining_bytes = max(total_bytes - transferred_bytes, 0)
                    eta = (
                        self._format_time(remaining_bytes / speed)
                        if speed > 0
                        else "--"
                    )
                speed_text = (
                    self._format_size(speed) + "/s"
                    if speed > 0
                    else "0 B/s"
                )
                return percent, speed_text, eta, transferred_bytes

            def emit_progress():
                with progress_lock:
                    percent, speed_text, eta, transferred = progress_snapshot_locked()
                self.progressChanged.emit(percent, speed_text, eta)
                print(
                    "ADB TRANSFER PROGRESS:",
                    f"{percent}%",
                    "|",
                    self._format_size(transferred),
                    "/",
                    self._format_size(total_bytes),
                    "|",
                    speed_text,
                    "| ETA:",
                    eta
                )

            def save_resume_progress(interrupted_file=None):
                with progress_lock:
                    _, _, _, observed_bytes = progress_snapshot_locked()

                if interrupted_file is not None:
                    if retry_file_path is not None:
                        # This is a forced single-file retry. None of its attempt
                        # bytes are committed to the resume checkpoint until success.
                        observed_bytes = progress_offset_bytes
                    else:
                        try:
                            interrupted_size = int(Path(interrupted_file).stat().st_size)
                            interrupted_percent = max(
                                0,
                                min(int(progress_state["current_file_percent"]), 99),
                            )
                            partial_bytes = int(
                                interrupted_size * interrupted_percent / 100
                            )
                            observed_bytes = max(
                                progress_offset_bytes,
                                observed_bytes - partial_bytes,
                            )
                        except (OSError, TypeError, ValueError):
                            observed_bytes = max(progress_offset_bytes, observed_bytes)

                checkpoint = min(
                    total_bytes,
                    max(progress_offset_bytes, int(observed_bytes)),
                )
                self._progress_offset_bytes = checkpoint
                self._progress_offset_percent = (
                    0 if total_bytes <= 0
                    else min(99, int(checkpoint * 100 / total_bytes))
                )
                print(
                    "ADB RESUME CHECKPOINT:",
                    self._progress_offset_percent,
                    "%",
                    "|",
                    self._format_size(checkpoint),
                    "/",
                    self._format_size(total_bytes),
                )
                return checkpoint

            def report_adb_output_line(line):
                overall_percent, file_path, file_percent = (
                    self._parse_adb_progress_details(line)
                )
                measured_speed = self._parse_adb_transfer_speed(line)

                if file_path and file_percent is not None:
                    # Legacy output may already contain a Windows local path.
                    # Current ADB reports the remote path, which must be mapped
                    # to the corresponding source file before calculating bytes.
                    try:
                        local_candidate = Path(file_path)
                        is_local_source = local_candidate.is_file()
                    except (OSError, ValueError):
                        is_local_source = False
                    if not is_local_source:
                        local_candidate = self._local_file_for_remote_progress(
                            source_path,
                            requested_destination,
                            file_path,
                        )
                    if local_candidate is None or not local_candidate.is_file():
                        print("ADB PROGRESS PATH NOT MAPPED TO SOURCE:", file_path)
                        file_path = None
                        file_percent = None
                    else:
                        file_path = str(local_candidate)

                has_file_progress = bool(file_path and file_percent is not None)
                # A speed-only summary line does not establish byte progress.
                # Wait for an ADB overall percentage or a mappable per-file percentage.
                if overall_percent is None and not has_file_progress:
                    return

                now = time.monotonic()
                with progress_lock:
                    if overall_percent is not None:
                        was_native_seen = progress_state["native_seen"]
                        progress_state["native_seen"] = True
                        progress_state["native_percent"] = max(
                            progress_state["native_percent"], overall_percent
                        )
                        if retry_file_path is not None:
                            retry_bytes = int(
                                retry_file_size * progress_state["native_percent"] / 100
                            )
                            native_bytes = min(
                                total_bytes,
                                progress_offset_bytes + retry_bytes,
                            )
                            combined_percent = (
                                0 if total_bytes <= 0
                                else min(99, int(native_bytes * 100 / total_bytes))
                            )
                            progress_state["native_transferred_bytes"] = native_bytes
                        else:
                            combined_percent = self._combined_native_progress_percent(
                                progress_offset_percent,
                                progress_state["native_percent"]
                            )
                            progress_state["native_transferred_bytes"] = min(
                                total_bytes,
                                int(total_bytes * combined_percent / 100),
                            )
                        if was_native_seen:
                            progress_state["native_display_percent"] = max(
                                progress_state["native_display_percent"],
                                combined_percent
                            )
                        else:
                            progress_state["native_display_percent"] = combined_percent
                            progress_state["last_percent"] = combined_percent

                    samples = progress_state["speed_samples"]
                    if measured_speed is not None and measured_speed > 0:
                        samples.append(measured_speed)
                        progress_state["native_speed_seen"] = True

                    if has_file_progress:
                        file_key = os.path.normcase(os.path.normpath(file_path))
                        cache = progress_state["file_size_cache"]
                        if file_key not in cache:
                            try:
                                cache[file_key] = int(Path(file_path).stat().st_size)
                            except (OSError, ValueError):
                                cache[file_key] = 0
                        file_size = int(cache[file_key])

                        is_new_file = (
                            file_key != progress_state["current_file_path"]
                        )
                        if is_new_file:
                            progress_state["current_file_path"] = file_key
                            progress_state["current_file_percent"] = 0
                            progress_state["current_file_time"] = now

                        previous_percent = progress_state["current_file_percent"]
                        previous_time = progress_state["current_file_time"]
                        if (
                            not is_new_file
                            and file_size > 0
                            and file_percent > previous_percent
                            and now > previous_time
                        ):
                            delta_bytes = (
                                file_size * (file_percent - previous_percent) / 100.0
                            )
                            elapsed = max(now - previous_time, 0.001)
                            file_speed = delta_bytes / elapsed
                            if file_speed > 0:
                                samples.append(file_speed)
                                progress_state["native_speed_seen"] = True

                        if file_percent >= previous_percent:
                            progress_state["current_file_percent"] = file_percent
                            progress_state["current_file_time"] = now

                        if file_size > 0:
                            file_progress = progress_state["native_file_progress_bytes"]
                            current_file_bytes = int(
                                file_size * max(0, min(file_percent, 100)) / 100.0
                            )
                            file_progress[file_key] = max(
                                int(file_progress.get(file_key, 0)),
                                min(file_size, current_file_bytes),
                            )
                            if overall_percent is None:
                                transferred = min(
                                    total_bytes,
                                    progress_offset_bytes + sum(file_progress.values()),
                                )
                                byte_percent = (
                                    0 if total_bytes <= 0
                                    else min(99, int(transferred * 100 / total_bytes))
                                )
                                progress_state["native_seen"] = True
                                progress_state["native_transferred_bytes"] = transferred
                                progress_state["native_display_percent"] = max(
                                    progress_state["native_display_percent"],
                                    byte_percent,
                                )
                                progress_state["last_percent"] = max(
                                    progress_state["last_percent"],
                                    progress_state["native_display_percent"],
                                )

                    if len(samples) > 8:
                        del samples[:-8]
                    if samples:
                        progress_state["speed"] = sum(samples) / len(samples)

                emit_progress()
                print("ADB NATIVE PROGRESS LINE:", line.strip())

            def drain_output(stream, chunks, channel):
                if stream is None:
                    return
                pending = ""
                try:
                    while True:
                        chunk = stream.read1(4096)
                        if not chunk:
                            break
                        chunks.append(chunk)
                        pending += chunk.decode("utf-8", errors="replace")
                        fragments = self._split_adb_output_fragments(pending)
                        pending = fragments.pop()
                        for fragment in fragments:
                            report_adb_output_line(fragment)
                    if pending:
                        report_adb_output_line(pending)
                except Exception as exc:
                    print(f"ADB {channel.upper()} DRAIN WARNING:", exc)

            with self._process_lock:
                self._current_process = process
                cancelled = self._cancel_event.is_set()

            if cancelled:
                process.terminate()

            stdout_reader = threading.Thread(
                target=drain_output,
                args=(process.stdout, stdout_chunks, "stdout"),
                name=f"ADB-ConPTY-{device}",
                daemon=True
            )
            stdout_reader.start()

            # Never estimate delivered bytes from local disk reads. These are
            # ADB's own live console rows captured through the hidden ConPTY.
            return_code = process.wait()
            stdout_reader.join(timeout=5.0)
            if stdout_reader.is_alive():
                print("ADB CONPTY OUTPUT DRAIN STILL ACTIVE; closing terminal stream")
                process.close()
                stdout_reader.join(timeout=1.0)

            stdout_text = b"".join(stdout_chunks).decode(
                "utf-8", errors="ignore"
            ).strip()
            stderr_text = ""
            # ConPTY merges console stdout/stderr into one ordered terminal stream.
            combined_output = stdout_text
            process.close()

            with self._process_lock:
                if self._current_process is process:
                    self._current_process = None

            # --------------------------------------------------------
            # SUCCESS
            # --------------------------------------------------------

            if self._cancel_event.is_set():
                self.statusChanged.emit(
                    "تم إلغاء النقل"
                )
                self.finished.emit(
                    False,
                    "تم إلغاء النسخ"
                )
                return

            if return_code == 0 and retry_file_path is not None:
                resumed_bytes = min(
                    total_bytes,
                    progress_offset_bytes + retry_file_size,
                )
                self._progress_offset_bytes = resumed_bytes
                self._progress_offset_percent = (
                    0 if total_bytes <= 0
                    else min(99, int(resumed_bytes * 100 / total_bytes))
                )
                self.statusChanged.emit(
                    "تم استكمال الملف الذي انقطع أثناء نقله؛ جارٍ متابعة بقية الملفات..."
                )
                self._push_thread(
                    device,
                    requested_source,
                    requested_destination,
                    secure_mkdir_retry_paths,
                    None,
                    True,
                    sync_enabled,
                )
                return

            if return_code == 0:

                elapsed = max(
                    time.monotonic()
                    - start_time,
                    0.001
                )

                # Use the speed measured by ADB/native file progress. Do not
                # infer throughput from source size because every source file is sent.
                average_speed = progress_state["speed"]

                progress_state["bytes"] = (
                    total_bytes
                )

                self.progressChanged.emit(
                    100,
                    self._format_size(
                        average_speed
                    ) + "/s",
                    "00:00"
                )
                self._reconnect_retry_count = 0

                self.statusChanged.emit(
                    "اكتمل النسخ"
                )

                print()
                print(
                    "========================================"
                )
                print(
                    "ADB FAST TRANSFER COMPLETE"
                )
                print(
                    "TOTAL:",
                    self._format_size(
                        total_bytes
                    )
                )
                print(
                    "TIME:",
                    self._format_time(
                        elapsed
                    )
                )
                print(
                    "AVERAGE SPEED:",
                    self._format_size(
                        average_speed
                    ) + "/s"
                )
                print(
                    "========================================"
                )

                self.finished.emit(
                    True,
                    "تم نسخ اللعبة بنجاح"
                )

                return

            # --------------------------------------------------------
            # FAILURE
            # --------------------------------------------------------

            print(
                "ADB EXIT CODE:",
                return_code
            )

            # ADB/platform-tools versions use different wording for the same
            # remote Android/data denial. Match the remote-side operation and
            # denial separately instead of relying on a small set of exact strings.
            output_lower = (combined_output or "").lower()
            remote_write_operations = (
                "remote secure_mkdirs failed",
                "remote open failed",
                "remote write failed",
                "remote mkdir failed",
                "remote could not create",
                "remote couldn't create",
                "remote failed to create",
                "failed to create remote",
                "remote create failed",
                "remote file creation failed",
            )
            remote_permission_denials = (
                "permission denied",
                "access denied",
                "operation not permitted",
                "eacces",
                "errno 13",
            )
            if (
                "/android/data/" in str(requested_destination).replace("\\", "/").lower()
                and any(marker in output_lower for marker in remote_write_operations)
                and any(marker in output_lower for marker in remote_permission_denials)
            ):
                combined_output = (
                    "KAFIANET_ANDROID_DATA_PERMISSION_DENIED: "
                    + str(combined_output or "")
                )

            if combined_output:

                print(
                    "ADB OUTPUT:",
                    combined_output
                )

            # secure_mkdirs may create a nested directory and then fail while
            # applying its metadata. Verify the Saved root and exact partial parent
            # read-only, then retry the incomplete file/tree using the selected
            # transfer mode. Sync is enabled only when the phone's Sync toggle is on.
            # Never create Saved or delete/rename phone files in this recovery path.
            retry_parent = self._secure_mkdirs_retry_parent(
                requested_destination,
                combined_output,
            )
            max_secure_mkdir_retries = 16
            if (
                retry_parent
                and retry_parent not in secure_mkdir_retry_paths
                and len(secure_mkdir_retry_paths) < max_secure_mkdir_retries
                and not self._cancel_event.is_set()
            ):
                root_exists = self._remote_directory_exists(
                    device, requested_destination
                )
                partial_parent_exists = self._remote_directory_exists(
                    device, retry_parent
                )
                connected = self._device_is_connected(device)
                if root_exists and partial_parent_exists and connected:
                    secure_mkdir_retry_paths.add(retry_parent)
                    secure_retry_file = retry_file_path
                    if secure_retry_file is None:
                        secure_retry_file = self._interrupted_source_file(
                            source_path,
                            progress_state["current_file_path"],
                            progress_state["current_file_percent"],
                        )
                    save_resume_progress(secure_retry_file)
                    self.statusChanged.emit(
                        "تم التحقق من وجود Saved والمجلد الجزئي؛ "
                        "جاري متابعة الملفات غير المكتملة مع تخطي الملفات المنسوخة."
                    )
                    print(
                        "ADB SECURE_MKDIRS FULL RETRY:",
                        retry_parent,
                        "| attempt:",
                        len(secure_mkdir_retry_paths),
                        "| mode: sync-resume",
                    )
                    retry_thread = threading.Thread(
                        target=self._push_thread,
                        args=(
                            device,
                            requested_source,
                            requested_destination,
                            secure_mkdir_retry_paths,
                            secure_retry_file,
                            True,
                            sync_enabled,
                        ),
                        name=f"ADB-secure-mkdir-full-retry-{device}",
                        daemon=True,
                    )
                    self._thread = retry_thread
                    retry_thread.start()
                    return

                print(
                    "ADB SECURE_MKDIRS FULL RETRY SKIPPED:",
                    "saved_root_exists=", root_exists,
                    "partial_parent_exists=", partial_parent_exists,
                    "connected=", connected,
                )

            # A disconnected handset often makes adb push exit with a transport error.
            # Wait for the same serial to return and retry the incomplete data using
            # the same selected transfer mode; never silently enable Sync for the user.
            stderr_lower = (combined_output or stderr_text or "").lower()
            disconnect_markers = (
                "device offline",
                "device not found",
                "no devices/emulators found",
                "device disconnected",
                "transport error",
                "connection reset",
                "connection aborted",
                "incompleteread",
                "incomplete read",
                "unexpected eof",
                "unexpected end of stream",
                "error: closed",
            )
            looks_disconnected = any(
                marker in stderr_lower
                for marker in disconnect_markers
            )
            device_connected = self._device_is_connected(device)
            if not device_connected or looks_disconnected:
                interrupted_file = retry_file_path
                if interrupted_file is None:
                    interrupted_file = self._interrupted_source_file(
                        source_path,
                        progress_state["current_file_path"],
                        progress_state["current_file_percent"],
                    )
                save_resume_progress(interrupted_file)
                if interrupted_file is not None:
                    print(
                        "ADB RESUME MODE: retry only the interrupted file, "
                        "then continue remaining files with --sync:",
                        interrupted_file,
                    )
                else:
                    print(
                        "ADB RESUME MODE: no incomplete current file identified; "
                        "continue remaining files with --sync."
                    )

                self.statusChanged.emit(
                    "انقطع اتصال الهاتف. الرجاء إعادة توصيله لاستمرار النسخ..."
                )
                print("ADB PUSH INTERRUPTED; WAITING FOR RECONNECT:", device)
                if self._wait_for_device_reconnect(device):
                    if self._cancel_event.is_set():
                        self.finished.emit(
                            False,
                            "تم إلغاء النسخ أثناء انتظار إعادة توصيل الهاتف"
                        )
                        return

                    if self._reconnect_retry_count >= 10:
                        self.finished.emit(
                            False,
                            "تكرر فشل اتصال الهاتف بعد إعادة التوصيل؛ أعد المحاولة يدويًا."
                        )
                        return
                    self._reconnect_retry_count += 1
                    self._process_paused = False
                    self._pause_event.set()
                    retry_thread = threading.Thread(
                        target=self._push_thread,
                        args=(
                            device,
                            requested_source,
                            requested_destination,
                            secure_mkdir_retry_paths,
                            interrupted_file,
                            True,
                        ),
                        name=f"ADB-push-resume-{device}",
                        daemon=True
                    )
                    self._thread = retry_thread
                    retry_thread.start()
                    return

                self.finished.emit(
                    False,
                    "تعذر استعادة اتصال الهاتف أو تم إلغاء النسخ"
                )
                return

            self.finished.emit(
                False,
                (
                    "فشل النسخ عبر ADB: "
                    + (combined_output or stderr_text)
                    if (combined_output or stderr_text)
                    else "فشل النسخ عبر ADB"
                )
            )

        except Exception as e:

            with self._process_lock:
                if self._current_process is process:
                    self._current_process = None

            print(
                "ADB FAST TRANSFER ERROR:",
                e
            )

            self.finished.emit(
                False,
                str(e)
            )


    @Slot(str, str, str, bool)
    def push(self, device, source, destination, sync_enabled=False):

        if self._thread and self._thread.is_alive():
            return

        self._pause_event.set()
        self._process_paused = False
        self._reconnect_retry_count = 0
        self._progress_offset_bytes = 0
        self._progress_offset_percent = 0

        self._cancel_event.clear()
        self._cancelled_by_user = False

        self._thread = threading.Thread(
            target=self._push_thread,
            args=(
                device,
                source,
                destination,
                None,
                None,
                False,
                bool(sync_enabled),
            ),
            daemon=True
        )

        self._thread.start()

    @Slot(str, str, str, str)
    def pull(self, device, remote_source, local_destination, comparison_root=""):
        """Pull only missing Android files, with byte-based progress reporting."""
        if self._thread and self._thread.is_alive():
            return

        self._pause_event.set()
        self._process_paused = False
        self._cancel_event.clear()
        self._cancelled_by_user = False
        self.pull_stats = {
            "copied_files": 0,
            "skipped_files": 0,
            "total_files": 0,
            "total_bytes": 0,
        }
        self._thread = threading.Thread(
            target=self._pull_thread,
            args=(device, remote_source, local_destination, comparison_root),
            name=f"KafiaNet-ADB-Pull-{device}",
            daemon=True
        )
        self._thread.start()

    def _run_pull_process(
        self,
        device,
        args,
        timeout=30 * 60,
        progress_callback=None,
    ):
        """Run one ADB pull/list command with a no-progress watchdog.

        The timeout is an inactivity limit, not a total-runtime limit. Long
        transfers may run as long as bytes or command output keep arriving.
        For a pull, progress_callback may return a changing marker (normally
        the temporary file size) so file growth resets the watchdog even when
        ADB itself writes no console output.
        """
        command = [self.adb, "-s", str(device), *[str(item) for item in args]]
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE

        process = None
        with tempfile.TemporaryFile(mode="w+b") as output_file:
            try:
                process = subprocess.Popen(
                    command,
                    stdout=output_file,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    startupinfo=startupinfo,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                with self._process_lock:
                    self._current_process = process

                last_activity = time.monotonic()
                last_output_size = 0
                last_progress_marker = None
                progress_marker_initialized = False

                while process.poll() is None:
                    if self._cancel_event.is_set():
                        process.terminate()
                        break

                    if not self._pause_event.wait(timeout=0.15):
                        continue

                    now = time.monotonic()
                    try:
                        output_size = os.fstat(output_file.fileno()).st_size
                    except OSError:
                        output_size = last_output_size
                    if output_size > last_output_size:
                        last_output_size = output_size
                        last_activity = now

                    if progress_callback is not None:
                        marker = progress_callback()
                        if marker is not None and (
                            not progress_marker_initialized
                            or marker != last_progress_marker
                        ):
                            last_progress_marker = marker
                            progress_marker_initialized = True
                            last_activity = now

                    if timeout is not None and now - last_activity >= float(timeout):
                        try:
                            process.terminate()
                        except OSError:
                            pass
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=10)

                        operation = (
                            "فحص قائمة ملفات الهاتف"
                            if args and str(args[0]).lower() == "shell"
                            else "سحب ملف من الهاتف"
                        )
                        raise TimeoutError(
                            "لم يسجل أمر ADB أي تقدم خلال آخر "
                            + self._format_time(timeout)
                            + " أثناء "
                            + operation
                            + ". أوقفنا الأمر لتجنب تعليقه؛ تحقق من اتصال الهاتف "
                            "ومساحة التخزين ثم أعد المحاولة."
                        )

                    time.sleep(0.05)

                try:
                    return_code = process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    return_code = process.wait(timeout=10)

                if progress_callback is not None and not self._cancel_event.is_set():
                    progress_callback()

                output_file.seek(0)
                output = output_file.read().decode("utf-8", errors="replace")
                return return_code, output
            finally:
                with self._process_lock:
                    if self._current_process is process:
                        self._current_process = None
                self._process_paused = False

    @classmethod
    def _parse_pull_manifest(cls, output, remote_source):
        """Parse a stat-sized, path-qualified manifest returned by Android find."""
        remote_root = PurePosixPath(
            cls._normalize_android_remote_path(remote_source)
        )
        entries = []
        seen = set()

        for raw_line in str(output or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            size_text, separator, remote_file = line.partition("|")
            if not separator or not size_text.strip().isdigit():
                raise RuntimeError(
                    "تعذر قراءة قائمة ملفات الهاتف وأحجامها؛ "
                    "أوقفنا الاسترجاع حتى لا نتخطى ملفات بالخطأ.\n"
                    + line[:300]
                )

            normalized_file = PurePosixPath(
                cls._normalize_android_remote_path(remote_file.strip())
            )
            try:
                relative = normalized_file.relative_to(remote_root)
            except ValueError as exc:
                raise RuntimeError(
                    "أعاد الهاتف مسار ملف خارج مجلد اللعبة المحدد: "
                    + remote_file.strip()
                ) from exc

            if (
                not relative.parts
                or relative.is_absolute()
                or any(part in ("", ".", "..") for part in relative.parts)
            ):
                raise RuntimeError(
                    "مسار ملف غير آمن داخل قائمة الاسترجاع: "
                    + remote_file.strip()
                )

            key = relative.as_posix().casefold()
            if key in seen:
                raise RuntimeError(
                    "قائمة الهاتف تحتوي على مسار ملف مكرر: "
                    + relative.as_posix()
                )
            seen.add(key)
            entries.append({
                "remote": remote_file.strip(),
                "relative": relative,
                "size": int(size_text.strip()),
            })

        entries.sort(key=lambda item: item["relative"].as_posix().casefold())
        return entries

    @staticmethod
    def _safe_pull_local_path(root, relative):
        """Resolve a relative Android file beneath a local root without path escape."""
        root = Path(root)
        candidate = root.joinpath(*relative.parts)
        root_resolved = root.resolve()
        parent_resolved = candidate.parent.resolve()
        try:
            parent_resolved.relative_to(root_resolved)
        except ValueError as exc:
            raise RuntimeError(
                "رفض مسار استرجاع يؤدي إلى خارج مجلد الوجهة: "
                + relative.as_posix()
            ) from exc
        return candidate

    @staticmethod
    def _publish_pull_temp_file(temporary_file, destination_file):
        """Publish a completed pull without ever replacing an existing local file."""
        try:
            os.link(str(temporary_file), str(destination_file))
            return True
        except FileExistsError:
            return False
        except OSError:
            # NTFS supports same-volume atomic rename with no replace semantics.
            if os.name == "nt":
                try:
                    os.rename(str(temporary_file), str(destination_file))
                    return True
                except FileExistsError:
                    return False

            # Portable exclusive-create fallback for filesystems without hard links.
            descriptor = None
            try:
                descriptor = os.open(
                    str(destination_file),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o666,
                )
            except FileExistsError:
                return False

            try:
                with os.fdopen(descriptor, "wb") as target:
                    descriptor = None
                    with open(temporary_file, "rb") as source:
                        shutil.copyfileobj(source, target, length=8 * 1024 * 1024)
                shutil.copystat(temporary_file, destination_file)
                return True
            except Exception:
                try:
                    destination_file.unlink()
                except OSError:
                    pass
                raise
            finally:
                if descriptor is not None:
                    os.close(descriptor)

    def _pull_thread(
        self,
        device,
        remote_source,
        local_destination,
        comparison_root="",
    ):
        temporary_files = []
        try:
            destination = Path(local_destination)
            comparison = Path(comparison_root) if comparison_root else None
            if comparison is not None and not comparison.is_dir():
                raise FileNotFoundError(
                    "مجلد المقارنة غير موجود؛ لم يبدأ النقل حتى لا يعاد نسخ "
                    "مكتبة PUBG كاملة بالخطأ: " + str(comparison)
                )

            destination.mkdir(parents=True, exist_ok=True)
            if not destination.is_dir():
                raise NotADirectoryError(
                    "وجهة استرجاع الهاتف ليست مجلدًا: " + str(destination)
                )

            remote_root = str(remote_source).rstrip("/")
            if not remote_root:
                raise ValueError("مسار مجلد اللعبة على الهاتف فارغ.")

            self.statusChanged.emit("يفحص ملفات الهاتف ويقارنها بملفات الكمبيوتر...")
            find_command = (
                "find " + self._shell_quote(remote_root)
                + " -type f -exec stat -c '%s|%n' '{}' \\;"
            )
            list_code, list_output = self._run_pull_process(
                device,
                ["shell", find_command],
                timeout=30 * 60,
            )
            if self._cancel_event.is_set():
                self.finished.emit(False, "تم إلغاء فحص ملفات الهاتف.")
                return
            if list_code != 0:
                details = str(list_output or "").strip()
                raise RuntimeError(
                    "تعذر فحص ملفات مجلد الهاتف عبر ADB؛ لم يتم نقل أي ملف."
                    + (("\n" + details[-1200:]) if details else "")
                )

            entries = self._parse_pull_manifest(list_output, remote_root)
            total_files = len(entries)
            total_bytes = sum(item["size"] for item in entries)
            self.pull_stats = {
                "copied_files": 0,
                "skipped_files": 0,
                "total_files": total_files,
                "total_bytes": total_bytes,
            }

            if not entries:
                self.progressChanged.emit(100, "0 B/s", "00:00")
                self.statusChanged.emit("مجلد الهاتف فارغ؛ لا توجد ملفات للاسترجاع.")
                self.finished.emit(
                    True,
                    "اكتمل الفحص: مجلد الهاتف فارغ، ولم يتم تغيير أي ملف."
                )
                return

            planned = []
            completed_bytes = 0
            completed_files = 0
            for item in entries:
                relative = item["relative"]
                destination_file = self._safe_pull_local_path(destination, relative)
                comparison_file = (
                    self._safe_pull_local_path(comparison, relative)
                    if comparison is not None else None
                )

                skip_reason = ""
                if comparison_file is not None and comparison_file.exists():
                    if not comparison_file.is_file():
                        raise RuntimeError(
                            "مسار المقارنة موجود لكنه ليس ملفًا: "
                            + str(comparison_file)
                        )
                    skip_reason = "موجود في مجلد PUBG الأصلي"
                elif destination_file.exists():
                    if not destination_file.is_file():
                        raise RuntimeError(
                            "مسار الاسترجاع موجود لكنه ليس ملفًا: "
                            + str(destination_file)
                        )
                    skip_reason = "موجود مسبقًا في مجلد من الهاتف"

                if skip_reason:
                    self.pull_stats["skipped_files"] += 1
                    self.logChanged.emit(
                        "تم تخطي " + relative.as_posix() + " — " + skip_reason
                    )
                else:
                    planned.append({
                        **item,
                        "destination": destination_file,
                    })

            required_bytes = sum(item["size"] for item in planned)
            copy_total_bytes = required_bytes
            copy_total_files = len(planned)
            available_bytes = shutil.disk_usage(destination).free
            if required_bytes > available_bytes:
                raise OSError(
                    "المساحة غير كافية في الكمبيوتر. المطلوب للملفات الناقصة: "
                    + self._format_size(required_bytes)
                    + "، والمتاح: "
                    + self._format_size(available_bytes)
                )

            started_at = time.monotonic()
            transferred_bytes = 0
            last_percent = 0

            def emit_pull_progress(current_file_bytes=0):
                nonlocal last_percent
                current_file_bytes = max(0, int(current_file_bytes or 0))
                done_bytes = min(
                    copy_total_bytes,
                    completed_bytes + current_file_bytes,
                )
                if copy_total_bytes > 0:
                    percent = min(int(done_bytes * 100 / copy_total_bytes), 99)
                elif copy_total_files > 0:
                    percent = min(
                        int(completed_files * 100 / copy_total_files), 99
                    )
                else:
                    percent = 0
                if done_bytes > 0 and percent == 0:
                    percent = 1
                percent = max(last_percent, percent)
                last_percent = percent

                elapsed = max(time.monotonic() - started_at, 0.001)
                speed = (transferred_bytes + current_file_bytes) / elapsed
                remaining = max(copy_total_bytes - done_bytes, 0)
                eta = remaining / speed if speed > 0 else 0
                self.progressChanged.emit(
                    percent,
                    self._format_size(speed) + "/s",
                    self._format_time(eta),
                )

            emit_pull_progress()

            for index, item in enumerate(planned, start=1):
                if self._cancel_event.is_set():
                    self.finished.emit(False, "تم إلغاء استرجاع ملفات الهاتف.")
                    return

                relative = item["relative"]
                destination_file = item["destination"]
                destination_file.parent.mkdir(parents=True, exist_ok=True)
                # Re-check immediately before pulling: never overwrite a file
                # created by another process after the initial comparison.
                if destination_file.exists():
                    if not destination_file.is_file():
                        raise RuntimeError(
                            "مسار الاسترجاع أصبح مجلدًا بدل ملف: "
                            + str(destination_file)
                        )
                    completed_bytes += item["size"]
                    completed_files += 1
                    self.pull_stats["skipped_files"] += 1
                    emit_pull_progress()
                    continue

                if comparison is not None:
                    comparison_file = self._safe_pull_local_path(
                        comparison, relative
                    )
                    if comparison_file.exists():
                        if not comparison_file.is_file():
                            raise RuntimeError(
                                "مسار المقارنة أصبح مجلدًا بدل ملف: "
                                + str(comparison_file)
                            )
                        completed_bytes += item["size"]
                        completed_files += 1
                        self.pull_stats["skipped_files"] += 1
                        emit_pull_progress()
                        continue

                descriptor, temporary_name = tempfile.mkstemp(
                    prefix=".kafianet-pull-",
                    suffix=".part",
                    dir=str(destination_file.parent),
                )
                os.close(descriptor)
                temporary_file = Path(temporary_name)
                temporary_files.append(temporary_file)
                temporary_file.unlink()

                file_size = int(item["size"])
                self.statusChanged.emit(
                    f"جاري نسخ الملف {index} من {len(planned)}: "
                    + relative.as_posix()
                )

                def report_active_file(path=temporary_file, expected=file_size):
                    try:
                        current_size = min(int(path.stat().st_size), expected)
                    except OSError:
                        current_size = 0
                    emit_pull_progress(current_size)
                    return current_size

                pull_code, pull_output = self._run_pull_process(
                    device,
                    [
                        "pull",
                        "-a",
                        item["remote"],
                        str(temporary_file),
                    ],
                    timeout=30 * 60,
                    progress_callback=report_active_file,
                )
                if self._cancel_event.is_set():
                    self.finished.emit(False, "تم إلغاء استرجاع ملفات الهاتف.")
                    return
                if pull_code != 0:
                    details = str(pull_output or "").strip()
                    raise RuntimeError(
                        "فشل سحب الملف من الهاتف: " + relative.as_posix()
                        + (("\n" + details[-1000:]) if details else "")
                    )
                if not temporary_file.is_file():
                    raise RuntimeError(
                        "لم ينشئ ADB الملف المحلي المؤقت: "
                        + relative.as_posix()
                    )
                actual_size = int(temporary_file.stat().st_size)
                if actual_size != file_size:
                    raise RuntimeError(
                        "حجم الملف المنقول لا يطابق حجم الهاتف: "
                        + relative.as_posix()
                        + f" (الهاتف: {file_size}، الكمبيوتر: {actual_size})"
                    )

                created = self._publish_pull_temp_file(
                    temporary_file, destination_file
                )
                if created:
                    self.pull_stats["copied_files"] += 1
                    transferred_bytes += file_size
                else:
                    self.pull_stats["skipped_files"] += 1

                completed_bytes += file_size
                completed_files += 1
                emit_pull_progress()

            copied_files = int(self.pull_stats["copied_files"])
            skipped_files = int(self.pull_stats["skipped_files"])
            self.progressChanged.emit(100, "0 B/s", "00:00")
            message = (
                f"اكتمل استرجاع ملفات الهاتف: {copied_files} ملف جديد، "
                f"تم تخطي {skipped_files} ملف موجود مسبقًا. الوجهة: {destination}"
            )
            self.statusChanged.emit(message)
            self.finished.emit(True, message)

        except Exception as exc:
            self.finished.emit(
                False,
                "تعذر استرجاع ملفات الهاتف: "
                + f"{type(exc).__name__}: {exc!r}"
            )
        finally:
            for temporary_file in temporary_files:
                try:
                    temporary_file.unlink(missing_ok=True)
                except OSError:
                    pass
            with self._process_lock:
                self._current_process = None
            self._process_paused = False

    @Slot(str, list)
    def install_batch(self, device, entries):
        """Install APK, APKS, split-APK and XAPK entries from a PC source folder."""
        self._cancel_event.clear()
        self._cancelled_by_user = False

        def worker():
            import re
            import shutil
            import tempfile
            import zipfile
            from pathlib import PurePosixPath

            successes = 0
            failures = []
            total = len(entries or [])
            if total == 0:
                self.finished.emit(False, "لا توجد حزم APK أو XAPK للتثبيت.")
                return

            package_pattern = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+")

            for index, entry in enumerate(entries or [], start=1):
                if self._cancel_event.is_set():
                    break

                name = str(entry.get("name") or f"تطبيق {index}")
                entry_type = str(entry.get("type") or "apk")
                apk_paths = []
                obb_targets = []
                xapk_package = ""
                temporary_directory = None
                self.statusChanged.emit(
                    f"جاري تثبيت {name} ({index}/{total})..."
                )

                try:
                    if entry_type == "apks":
                        bundle_path = str(entry.get("path") or "")
                        if not os.path.isfile(bundle_path):
                            raise FileNotFoundError("ملف APKS غير موجود: " + bundle_path)

                        temporary_directory = tempfile.mkdtemp(
                            prefix="kafianet_install_"
                        )
                        with zipfile.ZipFile(bundle_path, "r") as archive:
                            members = [
                                item for item in archive.namelist()
                                if item.lower().endswith(".apk")
                                and not item.endswith("/")
                                and not item.startswith("/")
                                and ".." not in Path(item.replace("\\", "/")).parts
                            ]
                            for member_index, member in enumerate(members, start=1):
                                target_name = (
                                    f"{member_index:03d}_"
                                    + Path(member.replace("\\", "/")).name
                                )
                                target_path = os.path.join(
                                    temporary_directory, target_name
                                )
                                with archive.open(member, "r") as source_file:
                                    with open(target_path, "wb") as target_file:
                                        shutil.copyfileobj(source_file, target_file)
                                apk_paths.append(target_path)
                        if not apk_paths:
                            raise ValueError("لا توجد ملفات APK داخل حزمة APKS.")

                    elif entry_type == "xapk":
                        bundle_path = str(entry.get("path") or "")
                        if not os.path.isfile(bundle_path):
                            raise FileNotFoundError("ملف XAPK غير موجود: " + bundle_path)

                        temporary_directory = tempfile.mkdtemp(
                            prefix="kafianet_xapk_"
                        )
                        obb_package_candidates = set()
                        obb_names = set()
                        with zipfile.ZipFile(bundle_path, "r") as archive:
                            members = archive.infolist()
                            manifest_info = next(
                                (
                                    item for item in members
                                    if not item.is_dir()
                                    and PurePosixPath(
                                        item.filename.replace("\\", "/")
                                    ).name.casefold() == "manifest.json"
                                ),
                                None,
                            )
                            manifest_package = ""
                            if manifest_info is not None:
                                if manifest_info.file_size > 1024 * 1024:
                                    raise ValueError("ملف manifest.json داخل XAPK أكبر من الحجم المتوقع.")
                                with archive.open(manifest_info, "r") as manifest_stream:
                                    manifest_data = json.loads(
                                        manifest_stream.read(1024 * 1024 + 1).decode("utf-8-sig")
                                    )
                                if not isinstance(manifest_data, dict):
                                    raise ValueError("بيانات manifest.json داخل XAPK غير صالحة.")
                                application_data = manifest_data.get("application")
                                if not isinstance(application_data, dict):
                                    application_data = {}
                                manifest_package = str(
                                    manifest_data.get("package_name")
                                    or manifest_data.get("packageName")
                                    or manifest_data.get("package")
                                    or application_data.get("package_name")
                                    or application_data.get("packageName")
                                    or ""
                                ).strip()

                            apk_index = 0
                            obb_index = 0
                            for info in members:
                                normalized_name = str(info.filename or "").replace("\\", "/")
                                member_path = PurePosixPath(normalized_name)
                                if (
                                    info.is_dir()
                                    or member_path.is_absolute()
                                    or ".." in member_path.parts
                                    or (
                                        member_path.parts
                                        and ":" in member_path.parts[0]
                                    )
                                ):
                                    continue

                                suffix = member_path.suffix.casefold()
                                if suffix not in (".apk", ".obb") or not member_path.name:
                                    continue

                                if suffix == ".apk":
                                    apk_index += 1
                                    target_path = os.path.join(
                                        temporary_directory,
                                        f"apk_{apk_index:03d}_{member_path.name}",
                                    )
                                    with archive.open(info, "r") as source_file:
                                        with open(target_path, "wb") as target_file:
                                            shutil.copyfileobj(source_file, target_file)
                                    apk_paths.append(target_path)
                                else:
                                    obb_index += 1
                                    parts = list(member_path.parts)
                                    obb_folder_index = next(
                                        (
                                            part_index for part_index, part in enumerate(parts)
                                            if part.casefold() == "obb"
                                        ),
                                        -1,
                                    )
                                    if (
                                        obb_folder_index >= 0
                                        and len(parts) > obb_folder_index + 2
                                    ):
                                        obb_package_candidates.add(
                                            parts[obb_folder_index + 1]
                                        )
                                    if member_path.name in obb_names:
                                        raise ValueError(
                                            "توجد أسماء ملفات OBB مكررة داخل حزمة XAPK."
                                        )
                                    obb_names.add(member_path.name)
                                    target_path = os.path.join(
                                        temporary_directory,
                                        f"obb_{obb_index:03d}_{member_path.name}",
                                    )
                                    with archive.open(info, "r") as source_file:
                                        with open(target_path, "wb") as target_file:
                                            shutil.copyfileobj(source_file, target_file)
                                    obb_targets.append((target_path, member_path.name))

                        if not apk_paths:
                            raise ValueError("لا توجد ملفات APK صالحة داخل حزمة XAPK.")
                        if len(obb_package_candidates) > 1:
                            raise ValueError("تحتوي حزمة XAPK على ملفات OBB لأكثر من تطبيق.")
                        xapk_package = manifest_package
                        if not xapk_package and obb_package_candidates:
                            xapk_package = next(iter(obb_package_candidates))
                        if obb_targets:
                            if not package_pattern.fullmatch(xapk_package):
                                raise ValueError(
                                    "تعذر تحديد معرّف التطبيق لنسخ ملفات OBB داخل XAPK."
                                )
                            if (
                                obb_package_candidates
                                and xapk_package not in obb_package_candidates
                            ):
                                raise ValueError(
                                    "معرّف التطبيق في manifest لا يطابق مجلد OBB داخل XAPK."
                                )

                    elif entry_type == "apk_group":
                        apk_paths = [
                            str(path) for path in (entry.get("paths") or [])
                            if os.path.isfile(str(path))
                        ]
                        if len(apk_paths) < 2:
                            raise ValueError("حزمة APK المقسمة غير مكتملة.")

                    else:
                        apk_path = str(entry.get("path") or "")
                        if not os.path.isfile(apk_path):
                            raise FileNotFoundError("ملف APK غير موجود: " + apk_path)
                        apk_paths = [apk_path]

                    if self._cancel_event.is_set():
                        break

                    if len(apk_paths) > 1:
                        command = [
                            "-s", str(device), "install-multiple", "-r",
                            *apk_paths
                        ]
                    else:
                        command = [
                            "-s", str(device), "install", "-r", apk_paths[0]
                        ]

                    result = self._run_install_command(command, timeout=3600)
                    output = (
                        str(result.stdout or "").strip()
                        + "\n"
                        + str(result.stderr or "").strip()
                    ).strip()
                    install_success = (
                        result.returncode == 0
                        and "failure" not in output.casefold()
                    )

                    if install_success and obb_targets:
                        remote_obb_directory = (
                            "/sdcard/Android/obb/" + xapk_package
                        )
                        self.statusChanged.emit(
                            f"جاري نسخ ملفات بيانات {name} إلى الهاتف..."
                        )
                        mkdir_result = self._run_install_command(
                            [
                                "-s", str(device), "shell",
                                "mkdir", "-p", remote_obb_directory,
                            ],
                            timeout=120,
                        )
                        if mkdir_result.returncode != 0:
                            install_success = False
                            output = (
                                str(mkdir_result.stderr or mkdir_result.stdout or "").strip()
                                or "تعذر إنشاء مجلد بيانات اللعبة على الهاتف."
                            )
                        else:
                            for local_obb_path, obb_name in obb_targets:
                                if self._cancel_event.is_set():
                                    install_success = False
                                    output = "تم إلغاء نسخ ملفات بيانات XAPK."
                                    break
                                push_result = self._run_install_command(
                                    [
                                        "-s", str(device), "push",
                                        local_obb_path,
                                        remote_obb_directory + "/" + obb_name,
                                    ],
                                    timeout=3600,
                                )
                                if push_result.returncode != 0:
                                    install_success = False
                                    output = (
                                        str(push_result.stderr or push_result.stdout or "").strip()
                                        or "فشل نسخ ملف OBB إلى الهاتف: " + obb_name
                                    )
                                    break

                    if install_success:
                        successes += 1
                        self.logChanged.emit(f"تم تثبيت: {name}")
                    else:
                        failures.append(
                            name + ": " + (output or "فشل أمر التثبيت")
                        )
                        self.logChanged.emit(f"فشل تثبيت: {name}")

                except Exception as exc:
                    failures.append(name + ": " + str(exc))
                    self.logChanged.emit(f"فشل تثبيت {name}: {exc}")
                finally:
                    if temporary_directory:
                        shutil.rmtree(temporary_directory, ignore_errors=True)

                completed = index
                percent = int(completed * 100 / max(total, 1))
                self.progressChanged.emit(
                    percent, "--", f"{completed}/{total}"
                )
                if self._cancel_event.is_set():
                    break

            if self._cancel_event.is_set():
                self.finished.emit(
                    False,
                    f"تم إلغاء التثبيت بعد تثبيت {successes} من {total} تطبيقات."
                )
            elif failures:
                summary = (
                    f"تم تثبيت {successes} من {total} تطبيقات، "
                    f"وفشل {len(failures)}."
                )
                self.finished.emit(False, summary + "\n" + "\n".join(failures[:8]))
            else:
                self.progressChanged.emit(100, "--", "00:00")
                self.finished.emit(
                    True,
                    f"اكتمل تثبيت جميع التطبيقات: {successes}/{total}."
                )

        threading.Thread(
            target=worker,
            name=f"KafiaNet-ADB-Install-Batch-{device}",
            daemon=True
        ).start()

    @Slot(str, str)
    def install_apks(self, device, apks_file):

        self._cancel_event.clear()

        def worker():

            import tempfile
            import zipfile

            temp_dir = None

            try:
                if not os.path.isfile(apks_file):

                    self.finished.emit(
                        False,
                        "ملف APKS غير موجود"
                    )

                    return

                self.statusChanged.emit(
                    "جاري تجهيز حزمة APKS..."
                )

                temp_dir = tempfile.mkdtemp(
                    prefix="kafia_apks_"
                )

                with zipfile.ZipFile(
                    apks_file,
                    "r"
                ) as z:

                    apk_names = [
                        name
                        for name in z.namelist()
                        if name.lower().endswith(".apk")
                    ]

                    for name in apk_names:
                        z.extract(name, temp_dir)

                apk_files = [
                    str(Path(temp_dir) / name)
                    for name in apk_names
                ]

                if not apk_files:

                    self.finished.emit(
                        False,
                        "لم توجد ملفات APK داخل APKS"
                    )

                    return

                self.statusChanged.emit(
                    "جاري تثبيت حزمة APKS..."
                )

                result = self._run_install_command(
                    [
                        "-s",
                        device,
                        "install-multiple",
                        "-r",
                        *apk_files
                    ],
                    timeout=3600
                )

                output = (
                    result.stdout.strip()
                    + "\n"
                    + result.stderr.strip()
                ).strip()

                print(
                    "ADB INSTALL-MULTIPLE:",
                    output
                )

                if result.returncode == 0:

                    self.statusChanged.emit(
                        "اكتمل التثبيت"
                    )

                    self.finished.emit(
                        True,
                        "تم تثبيت التطبيق بنجاح"
                    )

                else:

                    self.finished.emit(
                        False,
                        output or "فشل تثبيت حزمة APKS"
                    )

            except Exception as e:

                print(
                    "APKS INSTALL ERROR:",
                    e
                )

                self.finished.emit(
                    False,
                    str(e)
                )

            finally:

                if temp_dir:

                    import shutil

                    try:
                        shutil.rmtree(
                            temp_dir,
                            ignore_errors=True
                        )
                    except Exception:
                        pass

        threading.Thread(
            target=worker,
            daemon=True
        ).start()

    @Slot(str, str, str)
    def install_if_missing(self, device, apk, package_id):
        """Install MT Manager only when it is not already present."""
        self._cancel_event.clear()

        def worker():
            try:
                check = self._run(
                    ["-s", device, "shell", "pm", "path", package_id],
                    timeout=30
                )
                check_output = (
                    str(check.stdout or "")
                    + "\n"
                    + str(check.stderr or "")
                ).strip()
                is_installed = (
                    check.returncode == 0
                    and any(
                        line.strip().startswith("package:")
                        for line in str(check.stdout or "").splitlines()
                    )
                )

                if is_installed:
                    self.statusChanged.emit("MT Manager مثبت مسبقًا")
                    self.finished.emit(True, "MT Manager مثبت مسبقًا")
                    return

                if not os.path.isfile(apk):
                    self.finished.emit(
                        False,
                        "ملف MT Manager غير موجود أو مسار الشبكة غير متاح: "
                        + str(apk)
                    )
                    return

                self.statusChanged.emit("جاري تثبيت MT Manager قبل النسخ...")
                result = self._run_install_command(
                    ["-s", device, "install", "-r", apk],
                    timeout=3600
                )
                output = (
                    str(result.stdout or "").strip()
                    + "\n"
                    + str(result.stderr or "").strip()
                ).strip()
                print("ADB INSTALL MT MANAGER:", output or check_output)

                if result.returncode == 0:
                    self.statusChanged.emit("تم تجهيز MT Manager")
                    self.finished.emit(True, "تم تثبيت MT Manager قبل النسخ")
                else:
                    self.finished.emit(
                        False,
                        "تعذر تثبيت MT Manager قبل النسخ: "
                        + (output or check_output or "فشل أمر ADB install")
                    )

            except Exception as e:
                print("MT MANAGER PRE-INSTALL ERROR:", e)
                self.finished.emit(
                    False,
                    f"خطأ أثناء التحقق من MT Manager أو تثبيته: {e}"
                )

        threading.Thread(
            target=worker,
            daemon=True
        ).start()

    def force_stop_app(self, device, package_id):
        """Stop one installed game silently without opening Android Recents."""
        package_id = str(package_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", package_id):
            return False, "معرّف حزمة اللعبة غير صالح."

        installed = self._run(
            ["-s", device, "shell", "pm", "path", package_id],
            timeout=20
        )
        if (
            installed.returncode != 0
            or "package:" not in str(installed.stdout or "")
        ):
            return False, "اللعبة غير مثبتة على الهاتف."

        result = self._run(
            ["-s", device, "shell", "am", "force-stop", package_id],
            timeout=20
        )
        output = (
            str(result.stdout or "").strip()
            + "\n"
            + str(result.stderr or "").strip()
        ).strip()
        if result.returncode != 0:
            return False, output or "رفض Android أمر إغلاق اللعبة."

        return True, "تم إرسال أمر إيقاف اللعبة بصمت."


    @staticmethod
    def _version_key(value):
        """Parse the numeric release prefix (for example 13.6.0.r1086...)."""
        match = re.match(r"^\s*v?(\d+(?:\.\d+){1,2})", str(value or ""), re.IGNORECASE)
        if not match:
            return None
        parts = tuple(int(part) for part in match.group(1).split("."))
        return (parts + (0, 0, 0))[:3]

    @staticmethod
    def _build_shizuku_start_command():
        """Start Shizuku if needed, supporting 13.6 native and 13.5 legacy starters."""
        return r"""
PKG='moe.shizuku.privileged.api'

is_shizuku_running() {
    if command -v pidof >/dev/null 2>&1 && pidof shizuku_server >/dev/null 2>&1; then
        return 0
    fi
    if ps -A 2>/dev/null | awk '$NF == "shizuku_server" { found=1 } END { exit !found }'; then
        return 0
    fi
    if ps 2>/dev/null | awk '$NF == "shizuku_server" { found=1 } END { exit !found }'; then
        return 0
    fi
    return 1
}

if is_shizuku_running; then
    echo 'KAFIA_SHIZUKU_ALREADY_RUNNING'
    exit 0
fi

pm_line=$(pm path "$PKG" 2>/dev/null | head -n 1)
apk_path="${pm_line#package:}"
if [ -z "$apk_path" ] || [ "$apk_path" = "$pm_line" ]; then
    echo 'Shizuku package is not installed or pm path returned no APK.'
    exit 2
fi
apk_dir="${apk_path%/*}"
starter_exit=1
native_found=0

# Shizuku 13.6.0+: use the official native-library path pattern.
# A shell glob is intentional: Package Manager's lib directory can contain
# symlinks, which a regular-file-only search can skip.
for shizuku_lib in "$apk_dir"/lib/*/libshizuku.so; do
    [ -x "$shizuku_lib" ] || continue
    native_found=1
    echo "KAFIA_SHIZUKU_NATIVE_STARTER:$shizuku_lib"
    "$shizuku_lib"
    starter_exit=$?
    if [ "$starter_exit" -eq 0 ]; then
        for attempt in 1 2 3 4 5 6 7 8 9 10; do
            if is_shizuku_running; then
                echo 'KAFIA_SHIZUKU_STARTED'
                exit 0
            fi
            sleep 1
        done
    fi
done

# Shizuku 13.5.x and earlier: use the generated start.sh when present.
for start_script in \
    "/storage/emulated/0/Android/data/$PKG/start.sh" \
    "/sdcard/Android/data/$PKG/start.sh"; do
    [ -r "$start_script" ] || continue
    echo "KAFIA_SHIZUKU_LEGACY_STARTER:$start_script"
    sh "$start_script"
    starter_exit=$?
    if [ "$starter_exit" -eq 0 ]; then
        for attempt in 1 2 3 4 5 6 7 8 9 10; do
            if is_shizuku_running; then
                echo 'KAFIA_SHIZUKU_STARTED'
                exit 0
            fi
            sleep 1
        done
    fi
done

if [ "$native_found" -eq 0 ]; then
    echo 'No executable libshizuku.so or readable legacy start.sh was found.'
else
    echo "Shizuku starter exited with code $starter_exit but shizuku_server did not appear."
fi
exit 3
"""

    def _cleanup_shizuku_bridge(self, device, local_port=None, session_token=""):
        """Stop this transfer's helper session while keeping both apps installed."""
        state = self._shizuku_cleanup_state.pop(device, {})
        port = local_port or state.get("local_port")
        token = session_token or state.get("session_token") or ""

        if port and token:
            connection = None
            try:
                connection = http.client.HTTPConnection(
                    "127.0.0.1", int(port), timeout=8
                )
                connection.request(
                    "POST",
                    "/shutdown",
                    body=b"{}",
                    headers={
                        "X-Kafia-Token": token,
                        "Content-Type": "application/json; charset=utf-8",
                    },
                )
                response = connection.getresponse()
                response.read()
            except Exception as exc:
                print("KAFIANET SHIZUKU SHUTDOWN REQUEST WARNING:", device, exc)
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass

            # Wait for the helper to unbind its Shizuku UserService and close the
            # local server after this transfer session ends.
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                check_connection = None
                try:
                    check_connection = http.client.HTTPConnection(
                        "127.0.0.1", int(port), timeout=1
                    )
                    check_connection.request(
                        "GET",
                        "/health",
                        headers={"X-Kafia-Token": token},
                    )
                    probe = check_connection.getresponse()
                    probe.read()
                    time.sleep(0.15)
                except Exception:
                    break
                finally:
                    if check_connection is not None:
                        try:
                            check_connection.close()
                        except Exception:
                            pass

        if port:
            try:
                self._run(
                    ["-s", device, "forward", "--remove", "tcp:" + str(port)],
                    timeout=10
                )
            except Exception as exc:
                print("KAFIANET SHIZUKU FORWARD CLEANUP WARNING:", device, exc)

        self.logChanged.emit(
            "انتهت جلسة مساعد KafiaNet؛ تم الإبقاء على Shizuku ومساعد KafiaNet مثبتين للاستخدام القادم."
        )


    @Slot(str)
    def cleanup_shizuku_bridge(self, device):
        """Public cleanup hook for a setup that succeeded but could not start a copy."""
        self._cleanup_shizuku_bridge(device)

    def launch_phone_local_finalize(
        self, device, source_root, target_package, target_relative, game_name
    ):
        """Open the unified helper and hand a root copy to its on-device SAF service."""
        def worker():
            try:
                state = self._run(
                    ["-s", str(device), "get-state"],
                    timeout=12
                )
                if state.returncode != 0 or state.stdout.strip().lower() != "device":
                    raise RuntimeError(
                        "الهاتف غير متصل بعد اكتمال النسخ إلى الجذر: "
                        + self._result_text(state)
                    )

                helper_package = "com.kafianet.shizukubridge"
                package_path = self._run(
                    ["-s", str(device), "shell", "pm", "path", helper_package],
                    timeout=20
                )
                installed = (
                    package_path.returncode == 0
                    and "package:" in self._result_text(package_path)
                )
                installed_code = 0
                if installed:
                    version_result = self._run(
                        ["-s", str(device), "shell", "dumpsys", "package", helper_package],
                        timeout=20
                    )
                    version_match = re.search(
                        r"\bversionCode=(\d+)",
                        self._result_text(version_result)
                    )
                    installed_code = int(version_match.group(1)) if version_match else 0

                if installed_code < 16:
                    helper_apk = BASE_DIR / "android_support" / "CNPlayHubShizukuBridge.apk"
                    if not helper_apk.is_file():
                        raise FileNotFoundError(
                            "نسخة المساعد الموحد 1.7.2 غير موجودة داخل حزمة الكمبيوتر."
                        )
                    self.statusChanged.emit("جاري تحديث المساعد الموحد قبل النقل المحلي...")
                    install = self._run_install_command(
                        ["-s", str(device), "install", "-r", str(helper_apk)],
                        timeout=3600
                    )
                    install_output = self._result_text(install)
                    lowered_install = install_output.lower()
                    signature_conflict = (
                        "install_failed_update_incompatible" in lowered_install
                        or "signature mismatch" in lowered_install
                        or "signatures do not match" in lowered_install
                    )
                    if (
                        (install.returncode != 0 or "success" not in lowered_install)
                        and signature_conflict
                    ):
                        self.statusChanged.emit(
                            "تعارض توقيع نسخة المساعد القديمة. سنعيد تثبيت المساعد الموحد فقط؛ "
                            "قد يحتاج إذن المجلد إلى منح مرة أخرى. نسخة الجذر لن تتغير."
                        )
                        uninstall = self._run(
                            ["-s", str(device), "uninstall", helper_package],
                            timeout=120
                        )
                        uninstall_output = self._result_text(uninstall)
                        if (
                            uninstall.returncode != 0
                            and "success" not in uninstall_output.lower()
                        ):
                            raise RuntimeError(
                                "تعذر إزالة نسخة المساعد ذات التوقيع المتعارض: "
                                + (uninstall_output or "uninstall failed")
                            )
                        install = self._run_install_command(
                            ["-s", str(device), "install", "-r", str(helper_apk)],
                            timeout=3600
                        )
                        install_output = self._result_text(install)
                        lowered_install = install_output.lower()

                    if install.returncode != 0 or "success" not in lowered_install:
                        raise RuntimeError(
                            "تعذر تثبيت المساعد الموحد 1.7.2: "
                            + (install_output or "adb install failed")
                        )

                launch_args = [
                    "-s", str(device), "shell", "am", "start",
                    "-n", helper_package + "/.MainActivity",
                    "--es", "kafianet_action", "request_local_finalize",
                    "--es", "package", self._shell_quote(target_package),
                    "--es", "source_root", self._shell_quote(source_root),
                    "--es", "target_relative", self._shell_quote(target_relative),
                    "--es", "game", self._shell_quote(game_name),
                ]
                launch = self._run(launch_args, timeout=30)
                output = self._result_text(launch)
                if launch.returncode != 0 or "error:" in output.lower():
                    raise RuntimeError(
                        "تعذر فتح المساعد لطلب إذن مجلد اللعبة: "
                        + (output or "activity launch failed")
                    )

                self.statusChanged.emit(
                    "تم فتح المساعد على الهاتف. وافق على مجلد اللعبة؛ "
                    "بعد ظهور تقدم النقل المحلي يمكن فصل USB."
                )
                self.finished.emit(
                    True,
                    "اكتمل نسخ الجذر، وتم فتح مساعد KafiaNet لطلب صلاحية المجلد المحمي. "
                    "بعد الموافقة يبدأ النقل داخل الهاتف ويستمر دون اتصال الكمبيوتر. "
                    "نسخة الجذر محفوظة."
                )
            except Exception as failure:
                self.logChanged.emit(
                    "PHONE LOCAL SAF FINALIZE LAUNCH ERROR: " + repr(failure)
                )
                self.finished.emit(
                    False,
                    "اكتمل النسخ إلى الجذر وبقيت الملفات محفوظة، لكن تعذر فتح المساعد للنقل المحلي: "
                    + str(failure)
                )

        threading.Thread(
            target=worker,
            name="KafiaNet-Phone-Local-Finalize-" + str(device),
            daemon=True
        ).start()

    @Slot(str, str, str, str, str, str, str)
    def prepare_shizuku_bridge(
        self, device, shizuku_apk, helper_apk, session_token, package_name, destination, workflow=""
    ):
        """Reuse installed Shizuku/helper packages; install only packages that are absent."""
        self._cancel_event.clear()

        def worker():
            local_port = None
            cleanup_state = {
                "session_token": str(session_token or ""),
                "local_port": None,
            }
            self._shizuku_cleanup_state[device] = cleanup_state

            try:
                def package_is_installed(package_id):
                    # Presence only; no version or signature inspection.
                    try:
                        result = self._run(
                            ["-s", device, "shell", "pm", "path", package_id],
                            timeout=25
                        )
                    except Exception as exc:
                        print("SHIZUKU PACKAGE PRESENCE CHECK WARNING:", package_id, exc)
                        return False
                    return (
                        result.returncode == 0
                        and any(
                            line.strip().startswith("package:")
                            for line in str(result.stdout or "").splitlines()
                        )
                    )

                # Keep the installed companion when it is already present. If
                # Android nevertheless rejects an attempted helper install because
                # its signing certificate conflicts with the bundled helper, remove
                # only that helper package and retry once with the bundled APK.
                helper_package = "com.kafianet.shizukubridge"

                def install_apk(apk_path, package_id, label):
                    if not os.path.isfile(apk_path):
                        raise RuntimeError(
                            "ملف " + label + " غير موجود داخل حزمة KafiaNet: " + str(apk_path)
                        )
                    self.logChanged.emit("جاري تثبيت " + label + " لأنه غير مثبت...")
                    install_command = ["-s", device, "install", "-r", apk_path]
                    result = self._run_install_command(
                        install_command,
                        timeout=3600
                    )
                    output = (
                        str(result.stdout or "").strip()
                        + "\\n"
                        + str(result.stderr or "").strip()
                    ).strip()
                    detail = output.casefold()
                    helper_signature_conflict = (
                        package_id == helper_package
                        and (
                            "install_failed_update_incompatible" in detail
                            or "signature mismatch" in detail
                            or "signatures do not match" in detail
                        )
                    )
                    if (
                        (result.returncode != 0 or "success" not in detail)
                        and helper_signature_conflict
                    ):
                        self.logChanged.emit(
                            "تعذر تحديث مساعد KafiaNet بسبب اختلاف التوقيع؛ "
                            "جاري إزالة نسخة المساعد المتعارضة وإعادة تثبيت المرفق."
                        )
                        uninstall_result = self._run(
                            ["-s", device, "uninstall", helper_package],
                            timeout=120
                        )
                        uninstall_output = (
                            str(uninstall_result.stdout or "").strip()
                            + "\\n"
                            + str(uninstall_result.stderr or "").strip()
                        ).strip()
                        if (
                            uninstall_result.returncode != 0
                            and "success" not in uninstall_output.casefold()
                        ):
                            raise RuntimeError(
                                "تعذر إزالة نسخة مساعد KafiaNet ذات التوقيع المتعارض: "
                                + (uninstall_output or "uninstall failed")
                            )
                        result = self._run_install_command(
                            install_command,
                            timeout=3600
                        )
                        output = (
                            str(result.stdout or "").strip()
                            + "\\n"
                            + str(result.stderr or "").strip()
                        ).strip()
                        detail = output.casefold()

                    if result.returncode != 0 or "success" not in detail:
                        raise RuntimeError(
                            "تعذر تثبيت " + label + " عبر ADB: "
                            + (output or "install failed")
                        )

                def install_if_missing(apk_path, package_id, label):
                    if package_is_installed(package_id):
                        self.logChanged.emit(
                            label + " مثبت مسبقًا؛ سنستخدم الموجود دون فحص الإصدار أو استبداله."
                        )
                        return
                    install_apk(apk_path, package_id, label)

                def install_helper_if_outdated():
                    # The companion contains the transfer protocol, so it must
                    # be upgraded when a newer bridge API is bundled.
                    if not package_is_installed(helper_package):
                        install_apk(helper_apk, helper_package, "مساعد CN PlayHub")
                        return
                    version_result = self._run(
                        ["-s", device, "shell", "dumpsys", "package", helper_package],
                        timeout=25,
                    )
                    version_text = (
                        str(version_result.stdout or "")
                        + "\\n"
                        + str(version_result.stderr or "")
                    )
                    match = re.search(r"\bversionCode=(\d+)", version_text)
                    installed_code = int(match.group(1)) if match else 0
                    if installed_code >= 26:
                        self.logChanged.emit(
                            "مساعد KafiaNet الموحد 1.9.2 محدث؛ سنستخدم النسخة المثبتة."
                        )
                        return
                    self.logChanged.emit(
                        "جاري تحديث مساعد CN PlayHub إلى محرك النقل الأسرع وفحص الوجهة عبر Shizuku..."
                    )
                    install_apk(helper_apk, helper_package, "مساعد CN PlayHub")

                # ---- Official Shizuku manager ----
                shizuku_package = "moe.shizuku.privileged.api"
                install_if_missing(shizuku_apk, shizuku_package, "Shizuku")

                # ---- KafiaNet companion ----
                install_helper_if_outdated()

                self.logChanged.emit(
                    "تم تجهيز Shizuku والمساعد؛ جاري تشغيل خادم Shizuku..."
                )
                start_result = self._run(
                    ["-s", device, "shell", self._build_shizuku_start_command()],
                    timeout=45
                )
                start_output = (
                    str(start_result.stdout or "").strip()
                    + "\n"
                    + str(start_result.stderr or "").strip()
                ).strip()
                if start_result.returncode != 0:
                    start_lower = start_output.lower()
                    if any(marker in start_lower for marker in (
                        "permission denied", "operation not permitted", "eacces", "errno 13"
                    )):
                        raise RuntimeError(
                            "KAFIANET_SHIZUKU_OEM_PERMISSION_LIMITED: "
                            "رفض Android تشغيل خادم Shizuku بواسطة ADB Shell. "
                            + (start_output or "permission denied")
                        )
                    raise RuntimeError(
                        "KAFIANET_SHIZUKU_SERVER_START_FAILED: "
                        + (start_output or "Shizuku starter failed")
                    )
                if "KAFIA_SHIZUKU_ALREADY_RUNNING" in start_output:
                    self.logChanged.emit(
                        "خادم Shizuku يعمل بالفعل؛ استخدمنا الجلسة الحالية دون إعادة تشغيله."
                    )
                else:
                    self.logChanged.emit("تم تشغيل خادم Shizuku والتحقق من ظهوره.")

                launch_args = [
                    "-s", device, "shell", "am", "start",
                    "-n", "com.kafianet.shizukubridge/.MainActivity",
                    "--es", "token", session_token,
                    "--es", "package", package_name,
                    "--es", "destination", destination,
                ]
                if str(workflow or "").strip():
                    launch_args.extend(["--es", "workflow", str(workflow).strip()])
                launch = self._run(launch_args, timeout=30)
                launch_output = (
                    str(launch.stdout or "").strip()
                    + "\n"
                    + str(launch.stderr or "").strip()
                ).strip()
                if launch.returncode != 0 or "Error" in launch_output:
                    raise RuntimeError(
                        "تعذر فتح مساعد KafiaNet: "
                        + (launch_output or "activity launch failed")
                    )

                forward = self._run(
                    ["-s", device, "forward", "tcp:0", "tcp:18765"],
                    timeout=20
                )
                port_match = re.search(r"\b(\d{4,5})\b", str(forward.stdout or ""))
                if forward.returncode != 0 or not port_match:
                    raise RuntimeError(
                        "تعذر إنشاء نفق الاتصال مع الهاتف: "
                        + str(forward.stderr or forward.stdout or "").strip()
                    )
                local_port = int(port_match.group(1))
                cleanup_state["local_port"] = local_port

                def request_health():
                    request = urllib.request.Request(
                        "http://127.0.0.1:" + str(local_port) + "/health",
                        headers={"X-Kafia-Token": session_token},
                        method="GET"
                    )
                    with urllib.request.urlopen(request, timeout=5) as response:
                        return json.loads(response.read().decode("utf-8", errors="replace"))

                self.logChanged.emit(
                    "جاري فحص الإذن السابق لتطبيق مساعد KafiaNet..."
                )
                deadline = time.monotonic() + 16 * 60
                state_started = time.monotonic()
                last_state = None
                while time.monotonic() < deadline:
                    if self._cancel_event.is_set():
                        raise RuntimeError("تم إلغاء تهيئة Shizuku.")
                    try:
                        health = request_health()
                        state = str(health.get("state") or "")
                        if state != last_state:
                            last_state = state
                            state_started = time.monotonic()
                            labels = {
                                "permission_required": "بانتظار موافقتك على صلاحية Shizuku على الهاتف...",
                                "waiting_shizuku": "خادم Shizuku غير متصل؛ جاري انتظار تشغيله...",
                                "binding_service": "تم التحقق من الإذن؛ جاري ربط خدمة النقل.",
                                "ready_direct": "تم منح صلاحية Shizuku؛ جاري تجهيز قناة النقل.",
                                "failed": "تعذر تجهيز خدمة Shizuku؛ جاري جمع سبب الفشل.",
                            }
                            self.logChanged.emit(
                                labels.get(state, "جاري التحقق من صلاحيات النقل...")
                            )

                        if state == "service_disconnected":
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_USER_SERVICE_DISCONNECTED: "
                                + str(health.get("error") or "انقطع اتصال خدمة Shizuku.")
                            )
                        if state == "permission_required" and time.monotonic() - state_started > 15 * 60:
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_PERMISSION_TIMEOUT: "
                                "لم تصل موافقة Shizuku خلال المهلة المحددة."
                            )

                        if state == "binding_service" and time.monotonic() - state_started > 90:
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_USER_SERVICE_BIND_TIMEOUT: "
                                "انتهت مهلة ربط خدمة Shizuku؛ راجع توافق الإصدار وقيود الشركة."
                            )
                        if state == "waiting_shizuku" and time.monotonic() - state_started > 60:
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_SERVER_NOT_RUNNING: "
                                "لم يظهر خادم Shizuku بعد التشغيل؛ افتح Shizuku وتأكد من تفعيل الخدمة."
                            )

                        if health.get("ready") is True:
                            identity = str(health.get("uid") or "")
                            if "uid=2000" not in identity and "uid=0" not in identity:
                                raise RuntimeError(
                                    "هوية خدمة Shizuku غير متوقعة؛ المتوقع UID 2000 أو UID 0: "
                                    + identity
                                )
                            self.finished.emit(
                                True,
                                json.dumps(
                                    {
                                        "port": local_port,
                                        "token": session_token,
                                        "uid": identity,
                                    },
                                    ensure_ascii=False
                                )
                            )
                            return

                        if state == "failed":
                            detail = str(health.get("error") or "Shizuku helper failed")
                            lowered = detail.lower()
                            if "found multiple conflicting per-domain rules" in lowered:
                                detail = (
                                    "KAFIANET_SHIZUKU_ANDROID16_USERSERVICE_INCOMPATIBLE: "
                                    + detail
                                )
                            elif "kafianet_destination_missing" in lowered:
                                detail = "KAFIANET_DESTINATION_MISSING: " + detail
                            elif "kafianet_shizuku_user_service" in lowered:
                                detail = "KAFIANET_SHIZUKU_USER_SERVICE_FAILED: " + detail
                            elif (
                                "cannot prepare/write the game destination" in lowered
                                or "permission denied" in lowered
                                or "eacces" in lowered
                                or "operation not permitted" in lowered
                            ):
                                detail = "KAFIANET_SHIZUKU_DESTINATION_WRITE_DENIED: " + detail
                            raise RuntimeError(detail)
                    except urllib.error.URLError:
                        pass
                    time.sleep(1.0)

                raise RuntimeError(
                    "انتهت مهلة انتظار Shizuku أو موافقة إذن المساعد على الهاتف."
                )

            except Exception as exc:
                print("KAFIANET SHIZUKU PREPARE FAILED:", device, exc)
                self._cleanup_shizuku_bridge(device, local_port, session_token)
                self.finished.emit(False, str(exc))

        threading.Thread(
            target=worker,
            name=f"KafiaNet-Shizuku-Prepare-{device}",
            daemon=True
        ).start()


    def set_transfer_monitor_token(self, token):
        with self._transfer_monitor_lock:
            self._transfer_monitor_token = str(token or "")
        self._transfer_monitor_wakeup.set()

    def update_transfer_monitor(self, percent, speed, eta, status, operation):
        with self._transfer_monitor_lock:
            if not self._transfer_monitor_job_id:
                return
            self._transfer_monitor_payload = {
                "jobId": self._transfer_monitor_job_id, "state": "running", "success": False,
                "percent": max(0, min(100, int(percent))), "speed": str(speed or "--"),
                "eta": str(eta or "--"), "status": str(status or ""),
                "operation": str(operation or ""), "currentFile": "", "error": "",
            }
        self._transfer_monitor_wakeup.set()

    def finish_transfer_monitor(self, success, message):
        with self._transfer_monitor_lock:
            if not self._transfer_monitor_job_id:
                return
            terminal = "اكتمل النقل بنجاح." if success else "فشل النقل."
            self._transfer_monitor_payload = {
                "jobId": self._transfer_monitor_job_id, "state": "complete" if success else "failed",
                "success": bool(success),
                "percent": 100 if success else int(self._transfer_monitor_payload.get("percent", 0) or 0),
                "speed": str(self._transfer_monitor_payload.get("speed") or "--"),
                "eta": "00:00" if success else "--", "status": terminal,
                "operation": str(message or terminal), "currentFile": "",
                "error": "" if success else str(message or "فشل النقل."),
            }
        self._transfer_monitor_wakeup.set()

    def _transfer_monitor_request(self, local_port, token, path, method="GET", payload=None, timeout=8):
        connection = http.client.HTTPConnection("127.0.0.1", int(local_port), timeout=max(1, int(timeout)))
        try:
            body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8") if method.upper() != "GET" else None
            headers = {"X-Kafia-Token": str(token or "")}
            if body is not None:
                headers["Content-Type"] = "application/json; charset=utf-8"
            connection.request(method.upper(), path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            if response.status < 200 or response.status >= 300:
                raise RuntimeError(f"Helper monitor HTTP {response.status}: {raw.decode('utf-8', errors='replace')[:400]}")
            return json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        finally:
            connection.close()

    def start_transfer_monitor(self, device, helper_apk, job_id, game):
        """Open the installed phone helper for progress only; never make it a file writer."""
        device, helper_apk, job_id = str(device or "").strip(), str(helper_apk or ""), str(job_id or "")
        game = str(game or "نقل اللعبة")
        if not device or not job_id:
            return False
        with self._transfer_monitor_lock:
            self._transfer_monitor_device = device
            self._transfer_monitor_job_id = job_id
            self._transfer_monitor_token = secrets.token_hex(24)
            self._transfer_monitor_payload = {
                "jobId": job_id, "game": game, "state": "preparing", "success": False,
                "percent": 0, "speed": "--", "eta": "--",
                "status": "جاري تجهيز مساعد KafiaNet على الهاتف...",
                "operation": "تهيئة شاشة تقدم النقل", "currentFile": "", "error": "",
            }
        self._transfer_monitor_stop.clear()
        self._transfer_monitor_wakeup.set()

        def worker():
            local_port = None
            try:
                package_name = "com.kafianet.shizukubridge"
                installed_result = self._run(["-s", device, "shell", "pm", "path", package_name], timeout=15)
                installed = installed_result.returncode == 0 and "package:" in str(installed_result.stdout or "")
                version_code = 0
                if installed:
                    version_result = self._run(["-s", device, "shell", "dumpsys", "package", package_name], timeout=18)
                    match = re.search(r"(?m)^\s*versionCode=(\d+)", str(version_result.stdout or ""))
                    version_code = int(match.group(1)) if match else 0
                if not installed or version_code < 26:
                    if not os.path.isfile(helper_apk):
                        raise FileNotFoundError("ملف مساعد KafiaNet غير موجود داخل الحزمة: " + helper_apk)
                    install_result = self._run(["-s", device, "install", "-r", helper_apk], timeout=240)
                    install_text = self._result_text(install_result)
                    if install_result.returncode != 0 and "install_failed_update_incompatible" in install_text.casefold():
                        self.logChanged.emit("تعارض توقيع نسخة المساعد؛ يجري استبدال حزمة المساعد فقط.")
                        remove_result = self._run(["-s", device, "uninstall", package_name], timeout=45)
                        if remove_result.returncode != 0:
                            raise RuntimeError("تعذر استبدال مساعد KafiaNet القديم: " + self._result_text(remove_result))
                        install_result = self._run(["-s", device, "install", helper_apk], timeout=240)
                        install_text = self._result_text(install_result)
                    if install_result.returncode != 0 or "success" not in install_text.casefold():
                        raise RuntimeError("تعذر تثبيت مساعد KafiaNet: " + (install_text or "adb install failed"))

                with self._transfer_monitor_lock:
                    token = self._transfer_monitor_token
                launch = self._run([
                    "-s", device, "shell", "am", "start", "-n", package_name + "/.MainActivity",
                    "--es", "workflow", "desktop_transfer_monitor", "--es", "token", token,
                    "--es", "package", "com.tencent.ig", "--es", "monitor_job_id", job_id,
                    "--es", "game", game,
                ], timeout=35)
                launch_text = self._result_text(launch)
                if launch.returncode != 0 or "error:" in launch_text.casefold():
                    raise RuntimeError("تعذر فتح مساعد تقدم النقل: " + launch_text)

                forward = self._run(["-s", device, "forward", "tcp:0", "tcp:18765"], timeout=20)
                if forward.returncode != 0:
                    raise RuntimeError("تعذر إنشاء قناة تقدم النقل: " + self._result_text(forward))
                port_match = re.search(r"(?m)^\s*(\d+)\s*$", str(forward.stdout or ""))
                if not port_match:
                    raise RuntimeError("لم يرجع ADB منفذًا صالحًا لمساعد الهاتف: " + self._result_text(forward))
                local_port = int(port_match.group(1))
                if not 1 <= local_port <= 65535:
                    raise RuntimeError("منفذ قناة مساعد الهاتف خارج النطاق.")
                with self._transfer_monitor_lock:
                    self._transfer_monitor_endpoint = local_port

                deadline = time.monotonic() + 50
                health_error = None
                while time.monotonic() < deadline and not self._transfer_monitor_stop.is_set():
                    with self._transfer_monitor_lock:
                        token = self._transfer_monitor_token
                    try:
                        health = self._transfer_monitor_request(local_port, token, "/health", timeout=5)
                        if health.get("monitorWorkflow") is True and str(health.get("monitorJobId") or "") == job_id:
                            break
                        health_error = RuntimeError("مساعد الهاتف لم يدخل وضع تقدم النقل.")
                    except Exception as exc:
                        health_error = exc
                    time.sleep(0.3)
                else:
                    raise TimeoutError("لم تستجب شاشة مساعد KafiaNet: " + str(health_error or "timeout"))

                last_sent, last_sent_at, terminal_at = None, 0.0, None
                while not self._transfer_monitor_stop.is_set():
                    self._transfer_monitor_wakeup.wait(timeout=0.45)
                    self._transfer_monitor_wakeup.clear()
                    with self._transfer_monitor_lock:
                        snapshot = dict(self._transfer_monitor_payload)
                        token = self._transfer_monitor_token
                    now = time.monotonic()
                    terminal = snapshot.get("state") in ("complete", "failed")
                    if snapshot != last_sent or now - last_sent_at >= 1.5:
                        self._transfer_monitor_request(local_port, token, "/monitor/update", method="POST", payload=snapshot, timeout=8)
                        last_sent, last_sent_at = snapshot, now
                        if terminal and terminal_at is None:
                            terminal_at = now
                    if terminal_at is not None and now - terminal_at >= 1.4:
                        break
            except Exception as exc:
                print("PHONE TRANSFER MONITOR WARNING:", device, repr(exc))
                self.logChanged.emit("تعذر فتح مساعد تقدم النقل، لكن النسخ الأساسي سيستمر: " + str(exc))
            finally:
                if local_port:
                    try:
                        self._run(["-s", device, "forward", "--remove", "tcp:" + str(local_port)], timeout=8)
                    except Exception as exc:
                        print("PHONE TRANSFER MONITOR FORWARD CLEANUP WARNING:", repr(exc))
                with self._transfer_monitor_lock:
                    if self._transfer_monitor_endpoint == local_port:
                        self._transfer_monitor_endpoint = None
                self._transfer_monitor_wakeup.clear()

        thread = threading.Thread(target=worker, name="KafiaNet-Phone-Transfer-Monitor-" + device, daemon=True)
        self._transfer_monitor_thread = thread
        thread.start()
        return True

    def _flash_request_json(self, local_port, session_token, path, method="GET", payload=None, timeout=8):
        """Send an authenticated JSON request to the phone-local PUBG FLASH endpoint."""
        method = str(method or "GET").upper()
        connection = http.client.HTTPConnection(
            "127.0.0.1",
            int(local_port),
            timeout=max(1, int(timeout)),
        )
        url = "http://127.0.0.1:" + str(int(local_port)) + str(path)
        try:
            body = (
                json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
                if method != "GET" else None
            )
            headers = {"X-Kafia-Token": str(session_token or "")}
            if body is not None:
                headers["Content-Type"] = "application/json; charset=utf-8"
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            if response.status < 200 or response.status >= 300:
                detail = raw.decode("utf-8", errors="replace")[:400]
                raise urllib.error.HTTPError(
                    url,
                    response.status,
                    "PUBG FLASH helper HTTP " + str(response.status) + ": " + detail,
                    response.headers,
                    io.BytesIO(raw),
                )
            return json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        finally:
            connection.close()

    def _wait_flash_health(self, local_port, session_token, job_id, timeout=45):
        """Wait for the phone-local loopback server to bind after Android launches the helper."""
        deadline = time.monotonic() + max(5, int(timeout))
        last_error = None
        while time.monotonic() < deadline:
            if self._cancel_event.is_set():
                try:
                    self._flash_request_json(
                        local_port, session_token, "/cancel", "POST",
                        {"jobId": job_id}, timeout=8
                    )
                except Exception:
                    pass
                raise RuntimeError("تم إلغاء تجهيز مسار FLASH.")
            try:
                health = self._flash_request_json(
                    local_port, session_token, "/health", timeout=5
                )
                if health.get("flashWorkflow") is True:
                    return health
                last_error = RuntimeError("مساعد الهاتف لم يدخل وضع FLASH بعد.")
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
            time.sleep(0.35)
        raise TimeoutError("لم يستجب مساعد FLASH على الهاتف بعد فتحه: " + str(last_error or "timeout"))

    def _flash_poll_job(self, local_port, session_token, job_id, allow_shizuku_fallback=False):
        deadline = time.monotonic() + 30 * 60
        last_state = ""
        disconnected_since = None
        last_disconnect_notice = 0.0
        while time.monotonic() < deadline:
            self._pause_event.wait()
            if self._cancel_event.is_set():
                try:
                    self._flash_request_json(
                        local_port, session_token, "/cancel", "POST", {"jobId": job_id}, timeout=10
                    )
                except Exception:
                    pass
                raise RuntimeError("تم إلغاء نقل PUBG من الفلاشة.")
            try:
                status = self._flash_request_json(
                    local_port, session_token, "/status?jobId=" + quote(str(job_id), safe=""), timeout=15
                )
                disconnected_since = None
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as transport_error:
                now = time.monotonic()
                if disconnected_since is None:
                    disconnected_since = now
                if now - disconnected_since > 5 * 60:
                    raise RuntimeError(
                        "انقطع اتصال ADB اللاسلكي مع بقاء النسخ محليًا على الهاتف. "
                        "أعد الاتصال اللاسلكي ثم أعد فتح حالة النقل. " + str(transport_error)
                    )
                if now - last_disconnect_notice > 10:
                    self.statusChanged.emit(
                        "انقطع اتصال المتابعة اللاسلكية مؤقتًا؛ الملفات لا تزال تُنسخ داخل الهاتف من الفلاشة."
                    )
                    last_disconnect_notice = now
                time.sleep(1.0)
                continue
            state = str(status.get("state") or "")
            if state != last_state:
                last_state = state
                labels = {
                    "awaiting_folder": "اختر مجلد games الموجود في فلاشة OTG على الهاتف.",
                    "scanning": "جاري فحص ملفات PUBG الموجودة على الفلاشة...",
                    "running": "جاري النقل المباشر من الفلاشة إلى PUBG Saved على الهاتف.",
                    "needs_shizuku": "رفض Android صلاحية الكتابة؛ جاري تجهيز Shizuku.",
                    "complete": "اكتمل نقل PUBG من الفلاشة.",
                    "failed": "فشل نقل PUBG من الفلاشة.",
                    "cancelled": "تم إلغاء نقل PUBG من الفلاشة.",
                }
                self.statusChanged.emit(labels.get(state, "جاري تجهيز مسار FLASH..."))
            total = max(0, int(status.get("totalBytes") or 0))
            copied = max(0, int(status.get("copiedBytes") or 0))
            percent = max(0, min(100, int(status.get("percent") or 0)))
            speed_value = max(0, int(status.get("bytesPerSecond") or 0))
            speed = self._format_size(speed_value) + "/s" if speed_value else "--"
            remaining = max(0, total - copied)
            eta_seconds = int(remaining / speed_value) if speed_value else 0
            eta = (f"{eta_seconds // 3600:02d}:{(eta_seconds % 3600) // 60:02d}:{eta_seconds % 60:02d}"
                   if speed_value else "--")
            if state in ("running", "complete"):
                self.progressChanged.emit(percent, speed, eta)
            if state == "needs_shizuku" and allow_shizuku_fallback:
                return status
            if state == "complete" and status.get("success") is True:
                return status
            if state in ("failed", "cancelled"):
                raise RuntimeError(str(status.get("error") or "تعذر إكمال نقل PUBG من الفلاشة."))
            time.sleep(0.5)
        raise TimeoutError("انتهت مهلة انتظار اختيار مجلد games أو نقل ملفات PUBG من الفلاشة.")

    def start_pubg_flash_picker(
        self, device, helper_apk, session_token, job_id, destination, source_size, sync_enabled
    ):
        """Open the helper's OTG folder picker, then monitor its phone-local transfer."""
        self._cancel_event.clear()
        self._bridge_transfer_active = True

        def worker():
            local_port = None
            keep_helper_open = False
            try:
                helper_package = "com.kafianet.shizukubridge"
                installed = self._run(
                    ["-s", device, "shell", "pm", "path", helper_package], timeout=25
                )
                is_installed = installed.returncode == 0 and "package:" in self._result_text(installed)
                installed_code = 0
                if is_installed:
                    version = self._run(
                        ["-s", device, "shell", "dumpsys", "package", helper_package], timeout=25
                    )
                    match = re.search(r"\bversionCode=(\d+)", self._result_text(version))
                    installed_code = int(match.group(1)) if match else 0
                if not is_installed or installed_code < 26:
                    if not os.path.isfile(helper_apk):
                        raise FileNotFoundError("مساعد CN PlayHub المطلوب لمسار FLASH غير موجود داخل الحزمة.")
                    self.statusChanged.emit("جاري تثبيت/تحديث مساعد CN PlayHub على الهاتف...")
                    install = self._run_install_command(
                        ["-s", device, "install", "-r", helper_apk], timeout=3600
                    )
                    output = self._result_text(install)
                    lowered = output.lower()
                    signature_conflict = (
                        "install_failed_update_incompatible" in lowered
                        or "signature mismatch" in lowered
                        or "signatures do not match" in lowered
                    )
                    if (install.returncode != 0 or "success" not in lowered) and signature_conflict:
                        uninstall = self._run(
                            ["-s", device, "uninstall", helper_package], timeout=120
                        )
                        if uninstall.returncode != 0 and "success" not in self._result_text(uninstall).lower():
                            raise RuntimeError("تعذر إزالة نسخة مساعد KafiaNet ذات التوقيع المتعارض.")
                        install = self._run_install_command(
                            ["-s", device, "install", "-r", helper_apk], timeout=3600
                        )
                        output = self._result_text(install)
                        lowered = output.lower()
                    if install.returncode != 0 or "success" not in lowered:
                        raise RuntimeError("تعذر تثبيت مساعد CN PlayHub: " + (output or "adb install failed"))

                launch_args = [
                    "-s", device, "shell", "am", "start",
                    "-n", helper_package + "/.MainActivity",
                    "--es", "workflow", "pubg_otg_flash",
                    "--es", "token", session_token,
                    "--es", "package", "com.tencent.ig",
                    "--es", "destination", destination,
                    "--es", "job_id", job_id,
                    "--es", "source_size", source_size,
                    "--ez", "sync_enabled", "true" if sync_enabled else "false",
                ]
                launch = self._run(launch_args, timeout=30)
                launch_output = self._result_text(launch)
                if launch.returncode != 0 or "error:" in launch_output.lower():
                    raise RuntimeError("تعذر فتح مساعد FLASH على الهاتف: " + (launch_output or "activity launch failed"))

                forward = self._run(
                    ["-s", device, "forward", "tcp:0", "tcp:18765"], timeout=20
                )
                match = re.search(r"\b(\d{4,5})\b", str(forward.stdout or ""))
                if forward.returncode != 0 or not match:
                    raise RuntimeError("تعذر فتح قناة متابعة FLASH عبر ADB اللاسلكي: "
                                       + self._result_text(forward))
                local_port = int(match.group(1))
                self._flash_endpoint = (local_port, session_token, job_id)
                self._wait_flash_health(local_port, session_token, job_id, timeout=45)
                pause_path = "/pause" if not self._pause_event.is_set() else "/resume"
                self._flash_request_json(
                    local_port, session_token, pause_path, "POST",
                    {"jobId": job_id}, timeout=8
                )
                self.statusChanged.emit("اختر مجلد games من فلاشة OTG على الهاتف؛ سيبدأ النقل بعد الاختيار.")
                status = self._flash_poll_job(
                    local_port, session_token, job_id, allow_shizuku_fallback=True
                )
                if status.get("state") == "needs_shizuku":
                    keep_helper_open = True
                    self.finished.emit(False, "KAFIANET_FLASH_NEEDS_SHIZUKU: "
                                      + str(status.get("error") or "Android denied direct write"))
                    return
                self.progressChanged.emit(100, "اكتمل", "00:00")
                try:
                    self._flash_request_json(local_port, session_token, "/shutdown", "POST", {}, timeout=10)
                except Exception:
                    pass
                self.finished.emit(
                    True,
                    "اكتمل نقل PUBG مباشرة من فلاشة OTG إلى PUBG Saved على الهاتف. "
                    + str(status.get("copiedFiles") or status.get("totalFiles") or "")
                    + " ملفًا."
                )
            except Exception as exc:
                self.finished.emit(False, "تعذر نقل PUBG من الفلاشة: " + str(exc))
            finally:
                if local_port and not keep_helper_open:
                    try:
                        self._flash_request_json(local_port, session_token, "/shutdown", "POST", {}, timeout=5)
                    except Exception:
                        pass
                if local_port:
                    try:
                        self._run(
                            ["-s", device, "forward", "--remove", "tcp:" + str(local_port)],
                            timeout=10,
                        )
                    except Exception:
                        pass
                self._flash_endpoint = None
                self._bridge_transfer_active = False

        threading.Thread(
            target=worker, name="CNPlayHub-PUBG-OTG-FLASH-" + str(device), daemon=True
        ).start()

    def start_pubg_flash_shizuku(self, device, local_port, session_token, job_id):
        """Resume the same phone-side OTG source through the Shizuku destination writer."""
        self._cancel_event.clear()
        self._bridge_transfer_active = True
        self._flash_endpoint = (local_port, session_token, job_id)
        pause_path = "/pause" if not self._pause_event.is_set() else "/resume"
        try:
            self._flash_request_json(
                local_port, session_token, pause_path, "POST",
                {"jobId": job_id}, timeout=8
            )
        except Exception as exc:
            self.logChanged.emit("FLASH PAUSE HANDOFF WARNING: " + str(exc))

        def worker():
            try:
                accepted = self._flash_request_json(
                    local_port, session_token, "/flash/start", "POST", {"jobId": job_id}, timeout=30
                )
                if accepted.get("accepted") is not True:
                    raise RuntimeError(str(accepted.get("error") or "مساعد الهاتف رفض استكمال FLASH عبر Shizuku."))
                status = self._flash_poll_job(local_port, session_token, job_id)
                self.progressChanged.emit(100, "اكتمل", "00:00")
                self._cleanup_shizuku_bridge(device, local_port, session_token)
                self.finished.emit(
                    True,
                    "اكتمل نقل PUBG مباشرة من الفلاشة إلى PUBG Saved عبر Shizuku. "
                    + str(status.get("copiedFiles") or status.get("totalFiles") or "")
                    + " ملفًا."
                )
            except Exception as exc:
                try:
                    self._flash_request_json(
                        local_port, session_token, "/cancel", "POST", {"jobId": job_id}, timeout=10
                    )
                except Exception:
                    pass
                self._cleanup_shizuku_bridge(device, local_port, session_token)
                self.finished.emit(False, "فشل استكمال نقل PUBG عبر Shizuku: " + str(exc))
            finally:
                self._flash_endpoint = None
                self._bridge_transfer_active = False

        threading.Thread(
            target=worker, name="CNPlayHub-PUBG-OTG-SHIZUKU-" + str(device), daemon=True
        ).start()

    @Slot(str, str, str, str, str, str)
    def prepare_shizuku_bridge(
        self, device, shizuku_apk, helper_apk, session_token, package_name, destination, workflow=""
    ):
        """Reuse installed Shizuku/helper packages; install only packages that are absent."""
        self._cancel_event.clear()

        def worker():
            local_port = None
            cleanup_state = {
                "session_token": str(session_token or ""),
                "local_port": None,
            }
            self._shizuku_cleanup_state[device] = cleanup_state

            try:
                def package_is_installed(package_id):
                    # Presence only; no version or signature inspection.
                    try:
                        result = self._run(
                            ["-s", device, "shell", "pm", "path", package_id],
                            timeout=25
                        )
                    except Exception as exc:
                        print("SHIZUKU PACKAGE PRESENCE CHECK WARNING:", package_id, exc)
                        return False
                    return (
                        result.returncode == 0
                        and any(
                            line.strip().startswith("package:")
                            for line in str(result.stdout or "").splitlines()
                        )
                    )

                # Keep the installed companion when it is already present. If
                # Android nevertheless rejects an attempted helper install because
                # its signing certificate conflicts with the bundled helper, remove
                # only that helper package and retry once with the bundled APK.
                helper_package = "com.kafianet.shizukubridge"

                def install_apk(apk_path, package_id, label):
                    if not os.path.isfile(apk_path):
                        raise RuntimeError(
                            "ملف " + label + " غير موجود داخل حزمة KafiaNet: " + str(apk_path)
                        )
                    self.logChanged.emit("جاري تثبيت " + label + " لأنه غير مثبت...")
                    install_command = ["-s", device, "install", "-r", apk_path]
                    result = self._run_install_command(
                        install_command,
                        timeout=3600
                    )
                    output = (
                        str(result.stdout or "").strip()
                        + "\\n"
                        + str(result.stderr or "").strip()
                    ).strip()
                    detail = output.casefold()
                    helper_signature_conflict = (
                        package_id == helper_package
                        and (
                            "install_failed_update_incompatible" in detail
                            or "signature mismatch" in detail
                            or "signatures do not match" in detail
                        )
                    )
                    if (
                        (result.returncode != 0 or "success" not in detail)
                        and helper_signature_conflict
                    ):
                        self.logChanged.emit(
                            "تعذر تحديث مساعد KafiaNet بسبب اختلاف التوقيع؛ "
                            "جاري إزالة نسخة المساعد المتعارضة وإعادة تثبيت المرفق."
                        )
                        uninstall_result = self._run(
                            ["-s", device, "uninstall", helper_package],
                            timeout=120
                        )
                        uninstall_output = (
                            str(uninstall_result.stdout or "").strip()
                            + "\\n"
                            + str(uninstall_result.stderr or "").strip()
                        ).strip()
                        if (
                            uninstall_result.returncode != 0
                            and "success" not in uninstall_output.casefold()
                        ):
                            raise RuntimeError(
                                "تعذر إزالة نسخة مساعد KafiaNet ذات التوقيع المتعارض: "
                                + (uninstall_output or "uninstall failed")
                            )
                        result = self._run_install_command(
                            install_command,
                            timeout=3600
                        )
                        output = (
                            str(result.stdout or "").strip()
                            + "\\n"
                            + str(result.stderr or "").strip()
                        ).strip()
                        detail = output.casefold()

                    if result.returncode != 0 or "success" not in detail:
                        raise RuntimeError(
                            "تعذر تثبيت " + label + " عبر ADB: "
                            + (output or "install failed")
                        )

                def install_if_missing(apk_path, package_id, label):
                    if package_is_installed(package_id):
                        self.logChanged.emit(
                            label + " مثبت مسبقًا؛ سنستخدم الموجود دون فحص الإصدار أو استبداله."
                        )
                        return
                    install_apk(apk_path, package_id, label)

                def install_helper_if_outdated():
                    # The companion contains the transfer protocol, so it must
                    # be upgraded when a newer bridge API is bundled.
                    if not package_is_installed(helper_package):
                        install_apk(helper_apk, helper_package, "مساعد CN PlayHub")
                        return
                    version_result = self._run(
                        ["-s", device, "shell", "dumpsys", "package", helper_package],
                        timeout=25,
                    )
                    version_text = (
                        str(version_result.stdout or "")
                        + "\\n"
                        + str(version_result.stderr or "")
                    )
                    match = re.search(r"\bversionCode=(\d+)", version_text)
                    installed_code = int(match.group(1)) if match else 0
                    if installed_code >= 26:
                        self.logChanged.emit(
                            "مساعد KafiaNet الموحد 1.9.2 محدث؛ سنستخدم النسخة المثبتة."
                        )
                        return
                    self.logChanged.emit(
                        "جاري تحديث مساعد CN PlayHub إلى محرك النقل الأسرع وفحص الوجهة عبر Shizuku..."
                    )
                    install_apk(helper_apk, helper_package, "مساعد CN PlayHub")

                # ---- Official Shizuku manager ----
                shizuku_package = "moe.shizuku.privileged.api"
                install_if_missing(shizuku_apk, shizuku_package, "Shizuku")

                # ---- KafiaNet companion ----
                install_helper_if_outdated()

                self.logChanged.emit(
                    "تم تجهيز Shizuku والمساعد؛ جاري تشغيل خادم Shizuku..."
                )
                start_result = self._run(
                    ["-s", device, "shell", self._build_shizuku_start_command()],
                    timeout=45
                )
                start_output = (
                    str(start_result.stdout or "").strip()
                    + "\n"
                    + str(start_result.stderr or "").strip()
                ).strip()
                if start_result.returncode != 0:
                    start_lower = start_output.lower()
                    if any(marker in start_lower for marker in (
                        "permission denied", "operation not permitted", "eacces", "errno 13"
                    )):
                        raise RuntimeError(
                            "KAFIANET_SHIZUKU_OEM_PERMISSION_LIMITED: "
                            "رفض Android تشغيل خادم Shizuku بواسطة ADB Shell. "
                            + (start_output or "permission denied")
                        )
                    raise RuntimeError(
                        "KAFIANET_SHIZUKU_SERVER_START_FAILED: "
                        + (start_output or "Shizuku starter failed")
                    )
                if "KAFIA_SHIZUKU_ALREADY_RUNNING" in start_output:
                    self.logChanged.emit(
                        "خادم Shizuku يعمل بالفعل؛ استخدمنا الجلسة الحالية دون إعادة تشغيله."
                    )
                else:
                    self.logChanged.emit("تم تشغيل خادم Shizuku والتحقق من ظهوره.")

                launch_args = [
                    "-s", device, "shell", "am", "start",
                    "-n", "com.kafianet.shizukubridge/.MainActivity",
                    "--es", "token", session_token,
                    "--es", "package", package_name,
                    "--es", "destination", destination,
                ]
                if workflow:
                    launch_args.extend(["--es", "workflow", str(workflow)])
                launch = self._run(launch_args, timeout=30)
                launch_output = (
                    str(launch.stdout or "").strip()
                    + "\n"
                    + str(launch.stderr or "").strip()
                ).strip()
                if launch.returncode != 0 or "Error" in launch_output:
                    raise RuntimeError(
                        "تعذر فتح مساعد KafiaNet: "
                        + (launch_output or "activity launch failed")
                    )

                forward = self._run(
                    ["-s", device, "forward", "tcp:0", "tcp:18765"],
                    timeout=20
                )
                port_match = re.search(r"\b(\d{4,5})\b", str(forward.stdout or ""))
                if forward.returncode != 0 or not port_match:
                    raise RuntimeError(
                        "تعذر إنشاء نفق الاتصال مع الهاتف: "
                        + str(forward.stderr or forward.stdout or "").strip()
                    )
                local_port = int(port_match.group(1))
                cleanup_state["local_port"] = local_port

                def request_health():
                    request = urllib.request.Request(
                        "http://127.0.0.1:" + str(local_port) + "/health",
                        headers={"X-Kafia-Token": session_token},
                        method="GET"
                    )
                    with urllib.request.urlopen(request, timeout=5) as response:
                        return json.loads(response.read().decode("utf-8", errors="replace"))

                self.logChanged.emit(
                    "جاري فحص الإذن السابق لتطبيق مساعد KafiaNet..."
                )
                deadline = time.monotonic() + 16 * 60
                state_started = time.monotonic()
                last_state = None
                while time.monotonic() < deadline:
                    if self._cancel_event.is_set():
                        raise RuntimeError("تم إلغاء تهيئة Shizuku.")
                    try:
                        health = request_health()
                        state = str(health.get("state") or "")
                        if state != last_state:
                            last_state = state
                            state_started = time.monotonic()
                            labels = {
                                "permission_required": "بانتظار موافقتك على صلاحية Shizuku على الهاتف...",
                                "waiting_shizuku": "خادم Shizuku غير متصل؛ جاري انتظار تشغيله...",
                                "binding_service": "تم التحقق من الإذن؛ جاري ربط خدمة النقل.",
                                "ready_direct": "تم منح صلاحية Shizuku؛ جاري تجهيز قناة النقل.",
                                "failed": "تعذر تجهيز خدمة Shizuku؛ جاري جمع سبب الفشل.",
                            }
                            self.logChanged.emit(
                                labels.get(state, "جاري التحقق من صلاحيات النقل...")
                            )

                        if state == "service_disconnected":
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_USER_SERVICE_DISCONNECTED: "
                                + str(health.get("error") or "انقطع اتصال خدمة Shizuku.")
                            )
                        if state == "permission_required" and time.monotonic() - state_started > 15 * 60:
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_PERMISSION_TIMEOUT: "
                                "لم تصل موافقة Shizuku خلال المهلة المحددة."
                            )

                        if state == "binding_service" and time.monotonic() - state_started > 90:
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_USER_SERVICE_BIND_TIMEOUT: "
                                "انتهت مهلة ربط خدمة Shizuku؛ راجع توافق الإصدار وقيود الشركة."
                            )
                        if state == "waiting_shizuku" and time.monotonic() - state_started > 60:
                            raise RuntimeError(
                                "KAFIANET_SHIZUKU_SERVER_NOT_RUNNING: "
                                "لم يظهر خادم Shizuku بعد التشغيل؛ افتح Shizuku وتأكد من تفعيل الخدمة."
                            )

                        if health.get("ready") is True:
                            identity = str(health.get("uid") or "")
                            if "uid=2000" not in identity and "uid=0" not in identity:
                                raise RuntimeError(
                                    "هوية خدمة Shizuku غير متوقعة؛ المتوقع UID 2000 أو UID 0: "
                                    + identity
                                )
                            self.finished.emit(
                                True,
                                json.dumps(
                                    {
                                        "port": local_port,
                                        "token": session_token,
                                        "uid": identity,
                                    },
                                    ensure_ascii=False
                                )
                            )
                            return

                        if state == "failed":
                            detail = str(health.get("error") or "Shizuku helper failed")
                            lowered = detail.lower()
                            if "found multiple conflicting per-domain rules" in lowered:
                                detail = (
                                    "KAFIANET_SHIZUKU_ANDROID16_USERSERVICE_INCOMPATIBLE: "
                                    + detail
                                )
                            elif "kafianet_destination_missing" in lowered:
                                detail = "KAFIANET_DESTINATION_MISSING: " + detail
                            elif "kafianet_shizuku_user_service" in lowered:
                                detail = "KAFIANET_SHIZUKU_USER_SERVICE_FAILED: " + detail
                            elif (
                                "cannot prepare/write the game destination" in lowered
                                or "permission denied" in lowered
                                or "eacces" in lowered
                                or "operation not permitted" in lowered
                            ):
                                detail = "KAFIANET_SHIZUKU_DESTINATION_WRITE_DENIED: " + detail
                            raise RuntimeError(detail)
                    except urllib.error.URLError:
                        pass
                    time.sleep(1.0)

                raise RuntimeError(
                    "انتهت مهلة انتظار Shizuku أو موافقة إذن المساعد على الهاتف."
                )

            except Exception as exc:
                print("KAFIANET SHIZUKU PREPARE FAILED:", device, exc)
                self._cleanup_shizuku_bridge(device, local_port, session_token)
                self.finished.emit(False, str(exc))

        threading.Thread(
            target=worker,
            name=f"KafiaNet-Shizuku-Prepare-{device}",
            daemon=True
        ).start()

    @staticmethod
    def _iter_file_chunks_exact(source, expected_size, chunk_size=4 * 1024 * 1024):
        """Yield exactly the scanned byte count and reject files changed mid-transfer."""
        remaining = int(expected_size)
        if remaining < 0 or chunk_size <= 0:
            raise ValueError("Invalid exact-stream size or chunk size")
        while remaining:
            block = source.read(min(int(chunk_size), remaining))
            if not block:
                raise EOFError(
                    "Source file was truncated during transfer; "
                    + str(remaining) + " bytes were still expected."
                )
            if len(block) > remaining:
                raise RuntimeError("Source reader returned more bytes than requested.")
            remaining -= len(block)
            yield block

        if source.read(1):
            raise RuntimeError(
                "Source file grew during transfer; refusing to commit a partial snapshot."
            )

    @staticmethod
    def _build_direct_stream_manifest(source_path):
        """Build a fast metadata-only file list for transfer progress and streaming."""
        source_root = Path(source_path).expanduser()
        if not source_root.exists():
            raise FileNotFoundError("مصدر النسخ غير موجود: " + str(source_root))
        files = []
        if source_root.is_dir():
            for candidate in source_root.rglob("*"):
                if candidate.is_symlink():
                    raise RuntimeError("لا يسمح بنقل رابط رمزي من المصدر: " + str(candidate))
                if candidate.is_file():
                    files.append((candidate, candidate.relative_to(source_root).as_posix()))
        elif source_root.is_file():
            files.append((source_root, source_root.name))
        else:
            raise RuntimeError("مصدر النسخ ليس ملفًا أو مجلدًا صالحًا.")

        files.sort(key=lambda item: item[1].casefold())
        manifest, total_bytes = [], 0
        for local_file, relative_path in files:
            before = local_file.stat()
            size = int(before.st_size)
            modified_ms = int(before.st_mtime * 1000)
            if (
                not relative_path or relative_path.startswith("/")
                or ".." in Path(relative_path).parts
                or "\n" in relative_path or "\r" in relative_path
            ):
                raise RuntimeError("مسار ملف غير آمن داخل مصدر النسخ: " + relative_path)
            manifest.append((local_file, relative_path, size, modified_ms))
            total_bytes += size
        return manifest, total_bytes

    def _resume_shizuku_bridge_after_reconnect(
        self, device, previous_port, session_token, destination
    ):
        """Re-establish Shizuku and its forwarded channel after the same device reconnects."""
        if not self._device_is_connected(device):
            if not self._wait_for_device_reconnect(device):
                raise RuntimeError("تعذر استعادة اتصال الهاتف لاستكمال النقل عبر Shizuku.")

        if self._cancel_event.is_set():
            raise RuntimeError("تم إلغاء النقل أثناء انتظار إعادة توصيل الهاتف.")

        start_result = self._run(
            ["-s", device, "shell", self._build_shizuku_start_command()],
            timeout=45,
        )
        start_output = (
            str(start_result.stdout or "").strip()
            + "\n"
            + str(start_result.stderr or "").strip()
        ).strip()
        if start_result.returncode != 0:
            raise RuntimeError(
                "KAFIANET_SHIZUKU_RECONNECT_SERVER_FAILED: "
                + (start_output or "تعذر إعادة تشغيل خادم Shizuku.")
            )

        package_match = re.search(
            r"/android/data/([^/]+)",
            str(destination or "").replace("\\", "/"),
            re.IGNORECASE,
        )
        if not package_match:
            raise RuntimeError(
                "KAFIANET_SHIZUKU_RECONNECT_PACKAGE_UNKNOWN: "
                "تعذر استخراج Package ID من مسار Android/data."
            )
        package_name = package_match.group(1)

        launch = self._run(
            [
                "-s", device, "shell", "am", "start",
                "-n", "com.kafianet.shizukubridge/.MainActivity",
                "--es", "token", session_token,
                "--es", "package", package_name,
                "--es", "destination", destination,
            ],
            timeout=30,
        )
        launch_output = (
            str(launch.stdout or "").strip()
            + "\n"
            + str(launch.stderr or "").strip()
        ).strip()
        if launch.returncode != 0 or "Error" in launch_output:
            raise RuntimeError(
                "KAFIANET_SHIZUKU_RECONNECT_HELPER_FAILED: "
                + (launch_output or "تعذر إعادة فتح مساعد KafiaNet.")
            )

        try:
            self._run(
                ["-s", device, "forward", "--remove", f"tcp:{int(previous_port)}"],
                timeout=15,
            )
        except Exception as exc:
            print("SHIZUKU OLD FORWARD REMOVE WARNING:", device, exc)

        forward = self._run(
            ["-s", device, "forward", "tcp:0", "tcp:18765"],
            timeout=20,
        )
        forward_output = str(forward.stdout or "").strip()
        port_match = re.search(r"\b(\d{4,5})\b", forward_output)
        if forward.returncode != 0 or not port_match:
            raise RuntimeError(
                "KAFIANET_SHIZUKU_RECONNECT_FORWARD_FAILED: "
                + str(forward.stderr or forward.stdout or "").strip()
            )
        local_port = int(port_match.group(1))
        health_url = f"http://127.0.0.1:{local_port}/health"
        deadline = time.monotonic() + 16 * 60
        last_state = ""
        while time.monotonic() < deadline:
            if self._cancel_event.is_set():
                raise RuntimeError("تم إلغاء النقل أثناء إعادة تشغيل مساعد Shizuku.")
            try:
                request = urllib.request.Request(
                    health_url,
                    headers={"X-Kafia-Token": session_token},
                    method="GET",
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    health = json.loads(
                        response.read().decode("utf-8", errors="replace")
                    )
                state = str(health.get("state") or "")
                if state != last_state:
                    last_state = state
                    self.logChanged.emit(
                        "استعادة مساعد Shizuku: "
                        + {
                            "permission_required": "بانتظار موافقة Shizuku على الهاتف...",
                            "waiting_shizuku": "بانتظار خادم Shizuku...",
                            "binding_service": "إعادة ربط خدمة النقل...",
                            "ready_direct": "تمت استعادة خدمة النقل...",
                            "failed": "فشلت تهيئة خدمة النقل...",
                        }.get(state, state or "جاري التحقق...")
                    )
                if health.get("ready") is True:
                    identity = str(health.get("uid") or "")
                    if "uid=2000" not in identity and "uid=0" not in identity:
                        raise RuntimeError(
                            "هوية Shizuku بعد إعادة الاتصال غير متوقعة: " + identity
                        )
                    cleanup_state = self._shizuku_cleanup_state.get(device)
                    if cleanup_state is not None:
                        cleanup_state["local_port"] = local_port
                    return local_port
                if state == "failed":
                    raise RuntimeError(
                        "KAFIANET_SHIZUKU_RECONNECT_HELPER_FAILED: "
                        + str(health.get("error") or "فشل مساعد Shizuku بعد إعادة الاتصال.")
                    )
            except urllib.error.URLError:
                pass
            time.sleep(1.0)

        raise RuntimeError(
            "انتهت مهلة استعادة مساعد Shizuku أو انتظار موافقته بعد إعادة توصيل الهاتف."
        )

    @Slot(str, str, str, str, str, str, str)
    def copy_via_shizuku_bridge(
        self, device, local_port, session_token, job_id,
        source_path, destination, target_relative
    ):
        """Stream files once from the PC straight into the final Android/data folder."""
        if not self._bridge_transfer_active:
            self._cancel_event.clear()
        source_root = Path(source_path)
        # Preserve the caller-supplied path until the Shizuku identity preflight
        # returns a verified canonical path. Error/reconnect handling can run
        # before that request succeeds, so the worker must always have a path.
        requested_destination = str(destination or "")

        def worker():
            destination = requested_destination
            self._bridge_transfer_active = True
            resume_handoff = False
            cleanup_done = False
            base_url = "http://127.0.0.1:" + str(local_port)
            forwarded_port = int(local_port)
            try:
                def request_json(path, method="GET", payload=None, timeout=30):
                    data = None
                    headers = {"X-Kafia-Token": session_token}
                    if payload is not None:
                        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        headers["Content-Type"] = "application/json; charset=utf-8"
                    request = urllib.request.Request(
                        base_url + path,
                        data=data,
                        headers=headers,
                        method=method
                    )
                    with urllib.request.urlopen(request, timeout=timeout) as response:
                        raw = response.read().decode("utf-8", errors="replace")
                        return json.loads(raw) if raw else {}

                destination_check = request_json(
                    "/destination/check",
                    method="POST",
                    payload={"destination": destination},
                    timeout=30
                )
                if destination_check.get("exists") is not True:
                    detail = str(destination_check.get("error") or destination_check.get("path") or destination)
                    if destination_check.get("missing") is True:
                        raise RuntimeError(
                            "KAFIANET_SHIZUKU_DESTINATION_MISSING: "
                            + destination + " | " + detail
                        )
                    raise RuntimeError(
                        "KAFIANET_SHIZUKU_DESTINATION_ACCESS_DENIED: "
                        + destination + " | " + detail
                    )
                if destination_check.get("isDirectory") is not True:
                    detail = str(destination_check.get("path") or destination)
                    raise RuntimeError(
                        "KAFIANET_SHIZUKU_DESTINATION_NOT_DIRECTORY: " + detail
                    )
                # Use the canonical path returned by the Shizuku UID check,
                # not the ADB-visible alias which may be filtered by Android.
                destination = str(destination_check.get("path") or destination)
                print(
                    "SHIZUKU DESTINATION VERIFIED:",
                    destination_check.get("path") or destination,
                    "| canWrite hint:",
                    destination_check.get("canWrite"),
                )

                if self._is_pubg_saved_destination(destination):
                    cleanup = request_json(
                        "/destination/clear-small-saved",
                        method="POST",
                        payload={"destination": destination, "thresholdBytes": 100 * 1024 * 1024},
                        timeout=15,
                    )
                    if cleanup.get("ok") is not True:
                        raise RuntimeError(
                            "KAFIANET_SHIZUKU_SAVED_CLEANUP_FAILED: "
                            + str(cleanup.get("error") or cleanup)
                        )
                    print(
                        "SHIZUKU PUBG SAVED PRE-COPY CLEANUP:",
                        cleanup.get("cleaned"), cleanup.get("sizeBytes"), cleanup.get("reason", "")
                    )

                # Preflight the destination and perform the bounded Saved cleanup
                # before scanning the potentially large PC source directory.
                files, total_bytes = self._build_direct_stream_manifest(source_root)
                total_files = len(files)

                accepted = request_json(
                    "/stream/start",
                    method="POST",
                    payload={
                        "jobId": job_id,
                        "destination": destination,
                        "totalBytes": total_bytes,
                        "totalFiles": total_files
                    },
                    timeout=30
                )
                if accepted.get("accepted") is not True:
                    raise RuntimeError(
                        str(accepted.get("error") or "رفض Shizuku بدء النقل المباشر.")
                    )

                skipped_paths = set()
                skipped_bytes = 0
                skipped_files = 0
                sync_batch_size = 256
                for offset in range(0, total_files, sync_batch_size):
                    batch = files[offset:offset + sync_batch_size]
                    sync_result = request_json(
                        "/stream/check",
                        method="POST",
                        payload={
                            "jobId": job_id,
                            "files": [
                                {
                                    "path": relative_path,
                                    "size": file_size,
                                    "modifiedMs": modified_ms,
                                }
                                for _, relative_path, file_size, modified_ms in batch
                            ],
                        },
                        timeout=60,
                    )
                    if sync_result.get("ok") is not True:
                        raise RuntimeError(
                            "KAFIANET_SHIZUKU_FILE_SYNC_CHECK_FAILED: "
                            + str(sync_result.get("error") or "تعذر فحص الملفات الموجودة.")
                        )
                    for relative_path in (sync_result.get("skipped") or []):
                        skipped_paths.add(str(relative_path))
                    skipped_files += int(sync_result.get("skippedFiles") or 0)
                    skipped_bytes += int(sync_result.get("skippedBytes") or 0)

                known_paths = {relative_path for _, relative_path, _, _ in files}
                if not skipped_paths.issubset(known_paths):
                    raise RuntimeError("KAFIANET_SHIZUKU_FILE_SYNC_CHECK_FAILED: helper returned an unknown source path")
                if len(skipped_paths) != skipped_files:
                    raise RuntimeError("KAFIANET_SHIZUKU_FILE_SYNC_CHECK_FAILED: skipped-file count mismatch")
                expected_skipped_bytes = sum(
                    file_size
                    for _, relative_path, file_size, _ in files
                    if relative_path in skipped_paths
                )
                if expected_skipped_bytes != skipped_bytes:
                    raise RuntimeError("KAFIANET_SHIZUKU_FILE_SYNC_CHECK_FAILED: skipped-byte count mismatch")

                files_to_send = [item for item in files if item[1] not in skipped_paths]
                print(
                    "SHIZUKU DIRECT STREAM STARTED:",
                    device, total_files, total_bytes,
                    "| skipped:", skipped_files, "files /", skipped_bytes, "bytes",
                    "| pending:", len(files_to_send),
                )
                started = time.monotonic()
                confirmed_bytes = skipped_bytes
                sent_bytes = 0
                last_emit = 0.0
                last_percent = -1

                def emit_progress(active_bytes=0):
                    nonlocal last_emit, last_percent
                    now = time.monotonic()
                    if now - last_emit < 0.12 and active_bytes:
                        return
                    last_emit = now
                    completed = min(total_bytes, confirmed_bytes + max(active_bytes, 0))
                    percent = (
                        99 if total_bytes <= 0
                        else min(99, int(completed * 100 / total_bytes))
                    )
                    elapsed = max(now - started, 0.001)
                    speed = sent_bytes / elapsed
                    remaining = max(total_bytes - completed, 0)
                    eta = (
                        self._format_time(int(remaining / speed))
                        if speed > 0 and remaining > 0 else "--"
                    )
                    if percent != last_percent or active_bytes == 0:
                        self.progressChanged.emit(
                            percent,
                            self._format_size(speed) + "/s",
                            eta
                        )
                        last_percent = percent

                for index, (local_file, relative_path, file_size, modified_ms) in enumerate(files_to_send, start=1):
                    if self._cancel_event.is_set():
                        raise RuntimeError("تم إلغاء النسخ المباشر عبر Shizuku.")
                    self._pause_event.wait()

                    encoded_relative = quote(relative_path, safe="")
                    connection = http.client.HTTPConnection(
                        "127.0.0.1",
                        forwarded_port,
                        timeout=6 * 60 * 60
                    )
                    file_sent = 0
                    with self._process_lock:
                        self._current_http_connection = connection
                    try:
                        connection.putrequest("POST", "/stream/file")
                        connection.putheader("X-Kafia-Token", session_token)
                        connection.putheader("X-Kafia-Job", job_id)
                        connection.putheader("X-Kafia-Relative", encoded_relative)
                        connection.putheader("X-Kafia-Size", str(file_size))
                        connection.putheader("X-Kafia-Modified", str(modified_ms))
                        connection.putheader("Content-Type", "application/octet-stream")
                        connection.putheader("Content-Length", str(file_size))
                        connection.endheaders()

                        with local_file.open("rb") as source:
                            for block in self._iter_file_chunks_exact(
                                source, file_size, 4 * 1024 * 1024
                            ):
                                if self._cancel_event.is_set():
                                    raise RuntimeError(
                                        "تم إلغاء النسخ أثناء إرسال: " + relative_path
                                    )
                                self._pause_event.wait()
                                connection.send(block)
                                file_sent += len(block)
                                sent_bytes += len(block)
                                emit_progress(file_sent)
                        response = connection.getresponse()
                        raw = response.read().decode("utf-8", errors="replace")
                        payload = json.loads(raw) if raw else {}
                        if response.status < 200 or response.status >= 300:
                            raise RuntimeError(
                                str(payload.get("error") or response.reason or "HTTP stream failed")
                            )
                        if payload.get("accepted") is not True:
                            raise RuntimeError(
                                str(payload.get("error") or "رفض Shizuku كتابة الملف داخل مجلد اللعبة.")
                            )
                    finally:
                        connection.close()
                        with self._process_lock:
                            if self._current_http_connection is connection:
                                self._current_http_connection = None

                    confirmed_bytes += file_size
                    emit_progress(0)

                final_status = request_json(
                    "/stream/finish",
                    method="POST",
                    payload={"jobId": job_id},
                    timeout=30
                )
                if final_status.get("state") != "complete" or final_status.get("success") is not True:
                    raise RuntimeError(
                        str(final_status.get("error") or "لم يؤكد Shizuku اكتمال جميع ملفات الوجهة.")
                    )

                self.progressChanged.emit(100, self._format_size(sent_bytes / max(time.monotonic() - started, 0.001)) + "/s", "00:00")
                self._cleanup_shizuku_bridge(device, forwarded_port, session_token)
                self.finished.emit(
                    True,
                    "اكتمل النقل المباشر إلى مجلد اللعبة عبر Shizuku. "
                    + str(final_status.get("copiedFiles") or total_files)
                    + " ملفًا، وتم تخطي "
                    + str(final_status.get("skippedFiles") or skipped_files)
                    + " ملفًا مطابقًا للحجم وتاريخ التعديل، دون مجلد وسيط."
                )
            except Exception as exc:
                print("KAFIANET SHIZUKU DIRECT STREAM FAILED:", device, exc)
                try:
                    request_json(
                        "/cancel",
                        method="POST",
                        payload={"jobId": job_id},
                        timeout=15
                    )
                except Exception:
                    pass

                transport_text = str(exc).lower()
                transport_markers = (
                    "device offline",
                    "device not found",
                    "no devices/emulators found",
                    "device disconnected",
                    "transport error",
                    "connection reset",
                    "connection aborted",
                    "connection refused",
                    "incompleteread",
                    "incomplete read",
                    "unexpected eof",
                    "unexpected end of stream",
                    "broken pipe",
                    "remote end closed",
                    "forcibly closed",
                    "timed out",
                    "socket",
                )
                disconnected = False
                if not self._cancel_event.is_set():
                    disconnected = not self._device_is_connected(device)
                looks_like_transport_loss = (
                    disconnected
                    or any(marker in transport_text for marker in transport_markers)
                )

                cleanup_state = self._shizuku_cleanup_state.get(device)
                resume_attempts = int(
                    (cleanup_state or {}).get("resume_attempts", 0)
                )
                if (
                    looks_like_transport_loss
                    and not self._cancel_event.is_set()
                    and resume_attempts < 10
                ):
                    try:
                        if cleanup_state is not None:
                            cleanup_state["resume_attempts"] = resume_attempts + 1
                        self.statusChanged.emit(
                            "انقطع اتصال الهاتف أثناء Shizuku. "
                            "سيُعاد الاتصال ثم تُستأنف الملفات غير المكتملة..."
                        )
                        print(
                            "SHIZUKU RESUME MODE:",
                            device,
                            "| attempt:",
                            resume_attempts + 1,
                            "| previous job:",
                            job_id,
                        )
                        resumed_port = self._resume_shizuku_bridge_after_reconnect(
                            device,
                            forwarded_port,
                            session_token,
                            destination,
                        )
                        if cleanup_state is not None:
                            cleanup_state["local_port"] = resumed_port
                        # Reuse the same helper session but create a fresh job.
                        # Its next batched size+mtime pass will skip every file
                        # already committed and resend only incomplete/changed files.
                        # Transfer cleanup ownership before starting the new worker,
                        # so a very fast all-files-skipped resume cannot race this flag.
                        resume_handoff = True
                        try:
                            self.copy_via_shizuku_bridge(
                                device,
                                str(resumed_port),
                                session_token,
                                secrets.token_hex(12),
                                source_path,
                                destination,
                                target_relative,
                            )
                        except Exception:
                            resume_handoff = False
                            raise
                        return
                    except Exception as resume_error:
                        exc = RuntimeError(
                            str(exc)
                            + "\\nتعذرت استعادة نقل Shizuku تلقائيًا: "
                            + str(resume_error)
                        )

                if looks_like_transport_loss and resume_attempts >= 10:
                    exc = RuntimeError(
                        str(exc)
                        + "\\nتكرر انقطاع اتصال الهاتف 10 مرات؛ أعد المحاولة يدويًا."
                    )
                self._cleanup_shizuku_bridge(device, forwarded_port, session_token)
                cleanup_done = True
                self.finished.emit(False, str(exc))
            finally:
                if not resume_handoff:
                    if not cleanup_done:
                        self._cleanup_shizuku_bridge(device, forwarded_port, session_token)
                    self._bridge_transfer_active = False

        threading.Thread(
            target=worker,
            name=f"KafiaNet-Shizuku-DirectStream-{device}",
            daemon=True
        ).start()



    @Slot(str)
    def install(self, device, apk):

        self._cancel_event.clear()

        def worker():

            try:
                if not os.path.isfile(apk):

                    self.finished.emit(
                        False,
                        "ملف APK غير موجود"
                    )

                    return

                self.statusChanged.emit(
                    "جاري تثبيت التطبيق..."
                )

                result = self._run_install_command(
                    [
                        "-s",
                        device,
                        "install",
                        "-r",
                        apk
                    ],
                    timeout=3600
                )

                output = (
                    result.stdout.strip()
                    + "\n"
                    + result.stderr.strip()
                ).strip()

                print("ADB INSTALL:", output)

                if result.returncode == 0:

                    self.statusChanged.emit(
                        "اكتمل التثبيت"
                    )

                    self.finished.emit(
                        True,
                        "تم تثبيت التطبيق بنجاح"
                    )

                else:

                    self.finished.emit(
                        False,
                        output or "فشل تثبيت التطبيق"
                    )

            except Exception as e:

                self.finished.emit(
                    False,
                    str(e)
                )

        threading.Thread(
            target=worker,
            daemon=True
        ).start()

    @Slot(str, str)
    def uninstall(self, device, package_id):
        """Remove a selected game's Android package without blocking the UI."""
        self._cancel_event.clear()

        def worker():
            try:
                check = self._run(
                    ["-s", device, "shell", "pm", "path", package_id],
                    timeout=30
                )
                if (
                    check.returncode != 0
                    or "package:" not in str(check.stdout or "")
                ):
                    self.finished.emit(False, "التطبيق غير مثبت على الهاتف.")
                    return

                self.statusChanged.emit("جاري إزالة تثبيت اللعبة...")
                result = self._run_install_command(
                    ["-s", device, "uninstall", package_id],
                    timeout=300
                )
                output = (
                    str(result.stdout or "").strip()
                    + "\n"
                    + str(result.stderr or "").strip()
                ).strip()
                print("ADB UNINSTALL:", device, package_id, output)

                if result.returncode == 0 and "failure" not in output.casefold():
                    self.statusChanged.emit("تمت إزالة تثبيت اللعبة")
                    self.finished.emit(True, "تمت إزالة تثبيت اللعبة بنجاح.")
                else:
                    self.finished.emit(
                        False,
                        output or "فشل أمر إزالة تثبيت اللعبة عبر ADB."
                    )
            except Exception as exc:
                self.finished.emit(False, f"خطأ أثناء إزالة تثبيت اللعبة: {exc}")

        threading.Thread(
            target=worker,
            name=f"KafiaNet-ADB-Uninstall-{device}",
            daemon=True
        ).start()

    def _suspend_current_process(self):

        with self._process_lock:
            process = self._current_process

        if process is None:
            return False

        if process.poll() is not None:
            return False

        try:

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ntdll = ctypes.WinDLL("ntdll")

            PROCESS_SUSPEND_RESUME = 0x0800

            OpenProcess = kernel32.OpenProcess
            OpenProcess.argtypes = [
                ctypes.c_uint32,
                ctypes.c_int,
                ctypes.c_uint32
            ]
            OpenProcess.restype = ctypes.c_void_p

            CloseHandle = kernel32.CloseHandle
            CloseHandle.argtypes = [ctypes.c_void_p]
            CloseHandle.restype = ctypes.c_int

            NtSuspendProcess = ntdll.NtSuspendProcess
            NtSuspendProcess.argtypes = [ctypes.c_void_p]
            NtSuspendProcess.restype = ctypes.c_long

            handle = OpenProcess(
                PROCESS_SUSPEND_RESUME,
                False,
                process.pid
            )

            if not handle:
                error = ctypes.get_last_error()
                print("PAUSE OPENPROCESS ERROR:", error)
                return False

            status = NtSuspendProcess(handle)

            CloseHandle(handle)

            if status == 0:

                self._process_paused = True

                print(
                    "ADB PROCESS PAUSED:",
                    process.pid
                )

                return True

            print(
                "NT SUSPEND ERROR:",
                status
            )

        except Exception as e:

            print(
                "PAUSE PROCESS ERROR:",
                e
            )

        return False

    def _resume_current_process(self):

        with self._process_lock:
            process = self._current_process

        if process is None:
            return False

        try:

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ntdll = ctypes.WinDLL("ntdll")

            PROCESS_SUSPEND_RESUME = 0x0800

            OpenProcess = kernel32.OpenProcess
            OpenProcess.argtypes = [
                ctypes.c_uint32,
                ctypes.c_int,
                ctypes.c_uint32
            ]
            OpenProcess.restype = ctypes.c_void_p

            CloseHandle = kernel32.CloseHandle
            CloseHandle.argtypes = [ctypes.c_void_p]
            CloseHandle.restype = ctypes.c_int

            NtResumeProcess = ntdll.NtResumeProcess
            NtResumeProcess.argtypes = [ctypes.c_void_p]
            NtResumeProcess.restype = ctypes.c_long

            handle = OpenProcess(
                PROCESS_SUSPEND_RESUME,
                False,
                process.pid
            )

            if not handle:
                error = ctypes.get_last_error()
                print("RESUME OPENPROCESS ERROR:", error)
                return False

            status = NtResumeProcess(handle)

            CloseHandle(handle)

            if status == 0:

                self._process_paused = False

                print(
                    "ADB PROCESS RESUMED:",
                    process.pid
                )

                return True

            print(
                "NT RESUME ERROR:",
                status
            )

        except Exception as e:

            print(
                "RESUME PROCESS ERROR:",
                e
            )

        return False

    @Slot(result=bool)
    def pause(self):

        if self._process_paused:
            return True

        with self._process_lock:
            process = self._current_process

        if process is None or process.poll() is not None:
            if self._bridge_transfer_active:
                self._pause_event.clear()
                endpoint = self._flash_endpoint
                if endpoint:
                    try:
                        self._flash_request_json(
                            endpoint[0], endpoint[1], "/pause", "POST",
                            {"jobId": endpoint[2]}, timeout=8
                        )
                    except Exception as exc:
                        self.logChanged.emit("FLASH PAUSE REQUEST WARNING: " + str(exc))
                self.statusChanged.emit("تم إيقاف النقل عبر Shizuku مؤقتًا")
                return True

            self.statusChanged.emit(
                "لا توجد عملية نقل يمكن إيقافها مؤقتًا الآن"
            )
            return False

        if self._suspend_current_process():

            self._pause_event.clear()

            self.statusChanged.emit(
                "تم إيقاف النقل مؤقتًا"
            )
            return True

        else:

            self.statusChanged.emit(
                "تعذر إيقاف النقل مؤقتًا"
            )
            return False

    @Slot(result=bool)
    def resume(self):

        process = self._current_process

        if process is None or process.poll() is not None:
            if self._bridge_transfer_active:
                endpoint = self._flash_endpoint
                if endpoint:
                    try:
                        self._flash_request_json(
                            endpoint[0], endpoint[1], "/resume", "POST",
                            {"jobId": endpoint[2]}, timeout=8
                        )
                    except Exception as exc:
                        self.logChanged.emit("FLASH RESUME REQUEST WARNING: " + str(exc))
                self._pause_event.set()
                self.statusChanged.emit("تم استئناف النقل عبر Shizuku")
                return True

            self._pause_event.set()
            self.statusChanged.emit(
                "لا توجد عملية نقل جارية"
            )
            return False

        if self._process_paused:

            if self._resume_current_process():

                self._pause_event.set()

                self.statusChanged.emit(
                    "تم استئناف النقل..."
                )
                return True

            else:

                self.statusChanged.emit(
                    "تعذر استئناف النقل"
                )
                return False

        else:

            self._pause_event.set()

            self.statusChanged.emit(
                "تم استئناف النقل..."
            )
            return True

    @Slot()
    def cancel(self):

        print("ADB CANCEL REQUESTED")

        self._cancelled_by_user = True

        self._cancel_event.set()

        self._pause_event.set()

        flash_endpoint = self._flash_endpoint
        if flash_endpoint:
            def cancel_phone_flash():
                try:
                    self._flash_request_json(
                        flash_endpoint[0], flash_endpoint[1], "/cancel", "POST",
                        {"jobId": flash_endpoint[2]}, timeout=8
                    )
                except Exception as exc:
                    print("FLASH PHONE-SIDE CANCEL WARNING:", exc)
            threading.Thread(
                target=cancel_phone_flash,
                name="CNPlayHub-PUBG-FLASH-CANCEL",
                daemon=True,
            ).start()

        with self._process_lock:
            process = self._current_process
            http_connection = self._current_http_connection

        if http_connection is not None:
            try:
                http_connection.close()
                print("SHIZUKU DIRECT STREAM CONNECTION CLOSED")
            except Exception as e:
                print("SHIZUKU STREAM CANCEL WARNING:", e)

        if process is not None:

            try:

                if self._process_paused:

                    self._resume_current_process()

                if process.poll() is None:

                    process.terminate()

                    print(
                        "ADB PROCESS TERMINATED:",
                        process.pid
                    )

            except Exception as e:

                print(
                    "CANCEL ERROR:",
                    e
                )

        self._process_paused = False
