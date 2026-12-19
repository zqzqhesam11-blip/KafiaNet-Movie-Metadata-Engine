"""CN PlayHub desktop orchestration for the KafiaNet GTA IV private-storage app.

The desktop app never writes into /data/user/0. It stages the ISO and TU8 in the
KafiaNet app-specific external install folder, then drives the app's own native
installer. The Android app writes the installed game under Context.getFilesDir().
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from engine.android_game_storage import resolve_android_game_storage_layout


GTA_IV_PACKAGE = "com.kafianet.libertyrecomp"
GTA_IV_ACTIVITY = "com.libertyrecomp.LauncherActivity"
GTA_IV_VERSION_NAME = "0.5.9.3-KafiaNet.2"
GTA_IV_VERSION_CODE = 20
_GTA_IV_STORAGE_LAYOUT = resolve_android_game_storage_layout(
    GTA_IV_PACKAGE, "gta_iv_private"
)
GTA_IV_PRIVATE_ROOT = _GTA_IV_STORAGE_LAYOUT.protected_files_root
GTA_IV_GAME_ROOT = _GTA_IV_STORAGE_LAYOUT.final_root
GTA_IV_EXTERNAL_INSTALL_ROOT = _GTA_IV_STORAGE_LAYOUT.stage_root
GTA_IV_REMOTE_ISO = GTA_IV_EXTERNAL_INSTALL_ROOT + "/CNPlayHub_GTAIV.iso"
GTA_IV_REMOTE_TU8 = GTA_IV_EXTERNAL_INSTALL_ROOT + "/CNPlayHub_GTAIV_TU8.bin"
GTA_IV_UI_DUMP = "/sdcard/cnplayhub_gtaiv_ui.xml"
GTA_IV_REQUIRED_FREE_MARGIN = 8 * 1024 * 1024 * 1024
GTA_IV_MIN_ISO_BYTES = 1024 * 1024 * 1024
GTA_IV_DEVICE_FREE_MULTIPLIER = 2
GTA_IV_INSTALL_TIMEOUT_SECONDS = 2 * 60 * 60

_SOC_TO_ADRENO = {
    "SM8150": 640,
    "SM8250": 650,
    "SM8350": 660,
    "SM8450": 730,
    "SM8475": 730,
    "SM8550": 740,
    "SM8650": 750,
}
_ADRENO_RE = re.compile(r"(?i)\badreno\s*(?:\(tm\)\s*)?([0-9]{3})(?:v[0-9]+)?\b")
_SOC_RE = re.compile(r"(?i)\b(SM[0-9]{4,5}|SDM[0-9]{3,4}|MSM[0-9]{4,5})\b")
_BOUNDS_RE = re.compile(r"^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$")


@dataclass(frozen=True)
class GtaIvSources:
    source_root: str
    iso_path: str
    update_path: str
    iso_size: int
    update_size: int


@dataclass(frozen=True)
class GtaIvDeviceProfile:
    serial: str
    model: str
    android_api: int
    abi_list: tuple[str, ...]
    soc_model: str
    gpu_model: str
    adreno_model: int | None
    data_free_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "model": self.model,
            "android_api": self.android_api,
            "abi_list": list(self.abi_list),
            "soc_model": self.soc_model,
            "gpu_model": self.gpu_model,
            "adreno_model": self.adreno_model,
            "data_free_bytes": self.data_free_bytes,
        }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_file(path: Path, source_root: Path) -> Path:
    resolved = path.resolve(strict=True)
    resolved.relative_to(source_root)
    if not resolved.is_file() or resolved.is_symlink():
        raise ValueError(f"مصدر GTA IV ليس ملفًا عادياً داخل مجلد اللعبة: {path}")
    return resolved


def resolve_gta_iv_sources(source_root: str | Path) -> GtaIvSources:
    """Find exactly one ISO and one Title Update 8 package; never guess by largest file."""
    root = Path(source_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("مجلد مصدر GTA IV ليس مجلدًا.")

    iso_candidates: list[Path] = []
    update_candidates: list[Path] = []
    for item in root.rglob("*"):
        if not item.is_file():
            continue
        lowered = item.name.casefold()
        relative = str(item.relative_to(root)).casefold()
        if item.suffix.casefold() == ".iso":
            iso_candidates.append(item)
            continue
        if (
            lowered.startswith("tu_")
            or "title update 8" in relative
            or "title update 8" in lowered
        ):
            if item.suffix.casefold() not in (".apk", ".txt", ".iso"):
                update_candidates.append(item)

    if len(iso_candidates) != 1:
        raise ValueError(
            f"يجب وجود ملف ISO واحد فقط داخل مصدر GTA IV؛ تم العثور على {len(iso_candidates)}."
        )
    if len(update_candidates) != 1:
        raise ValueError(
            "يجب وجود حزمة Title Update 8 واحدة واضحة (TU_… أو داخل مجلد Title Update 8)؛ "
            f"تم العثور على {len(update_candidates)}."
        )

    iso = _safe_file(iso_candidates[0], root)
    update = _safe_file(update_candidates[0], root)
    iso_size = iso.stat().st_size
    update_size = update.stat().st_size
    if iso_size < GTA_IV_MIN_ISO_BYTES:
        raise ValueError(f"ملف ISO صغير بصورة غير متوقعة: {iso_size} bytes.")
    if update_size < 64 * 1024:
        raise ValueError(f"ملف Title Update 8 صغير أو فارغ: {update_size} bytes.")

    return GtaIvSources(
        source_root=str(root),
        iso_path=str(iso),
        update_path=str(update),
        iso_size=iso_size,
        update_size=update_size,
    )


def verify_kafianet_gta_iv_apk(apk_path: str | Path) -> tuple[int, str]:
    """Validate the bundled APK archive and its pinned sidecar checksum."""
    apk = Path(apk_path).expanduser().resolve(strict=True)
    if not apk.is_file() or apk.stat().st_size < 5 * 1024 * 1024:
        raise ValueError(f"ملف KafiaNet GTA IV APK غير موجود أو حجمه غير صحيح: {apk}")
    with zipfile.ZipFile(apk, "r") as archive:
        names = set(archive.namelist())
        required = {
            "AndroidManifest.xml",
            "lib/arm64-v8a/libmain.so",
            "lib/arm64-v8a/libliberty_install.so",
        }
        missing = sorted(required - names)
        if missing:
            raise ValueError("APK الخاص بـ KafiaNet GTA IV ناقص: " + ", ".join(missing))
        bad_member = archive.testzip()
        if bad_member:
            raise ValueError(f"سلامة APK ZIP غير سليمة عند الملف {bad_member}.")
    expected_file = apk.with_name(apk.name + ".sha256")
    if expected_file.is_file():
        expected = expected_file.read_text(encoding="ascii").strip().split()[0].lower()
        actual = _sha256(apk)
        if not re.fullmatch(r"[0-9a-f]{64}", expected) or actual != expected:
            raise ValueError("فشل تحقق SHA-256 لملف KafiaNet GTA IV APK.")
    return apk.stat().st_size, _sha256(apk)


def parse_uiautomator_xml(xml_text: str) -> tuple[list[str], tuple[int, int] | None, bool]:
    """Return visible text, the enabled Install button center, and installed-state evidence."""
    if not str(xml_text or "").strip():
        raise ValueError("Android UIAutomator لم يُرجع شجرة واجهة.")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"تعذر تحليل شجرة واجهة GTA IV: {exc}") from exc

    texts: list[str] = []
    install_button: tuple[int, int] | None = None
    installed = False
    for node in root.iter("node"):
        label = str(node.attrib.get("text") or "").strip()
        description = str(node.attrib.get("content-desc") or "").strip()
        if label:
            texts.append(label)
        if description:
            texts.append(description)
        combined = (label + " " + description).casefold()
        if (
            "gta iv with title update 8 is installed and ready" in combined
            or "game installed. press play" in combined
        ):
            installed = True

        if (
            label in {"Install", "Install episodes"}
            and node.attrib.get("class") == "android.widget.Button"
            and node.attrib.get("enabled", "false").casefold() == "true"
            and install_button is None
        ):
            match = _BOUNDS_RE.fullmatch(str(node.attrib.get("bounds") or ""))
            if match:
                x1, y1, x2, y2 = (int(value) for value in match.groups())
                if x2 > x1 and y2 > y1:
                    install_button = ((x1 + x2) // 2, (y1 + y2) // 2)

    return texts, install_button, installed


def parse_df_available_bytes(output: str, mount_hint: str = "/data") -> int:
    """Parse the Available KiB column from Android toybox df -k output."""
    candidates: list[int] = []
    lines = str(output or "").splitlines()
    for line in lines:
        tokens = line.split()
        if mount_hint not in line or len(tokens) < 5:
            continue
        # toybox df: Filesystem 1K-blocks Used Available Use% Mounted on
        if tokens[-2].endswith("%"):
            try:
                candidates.append(int(tokens[-3]) * 1024)
            except (TypeError, ValueError):
                continue
    if not candidates:
        # Some Android builds wrap the mount column. Never parse digits from a
        # /dev/block/dm-N path as one of the numeric columns.
        for line in lines[1:]:
            tokens = line.split()
            if len(tokens) < 5 or not tokens[-2].endswith("%"):
                continue
            try:
                candidates.append(int(tokens[-3]) * 1024)
            except (TypeError, ValueError):
                continue
    if not candidates:
        raise ValueError("تعذر قراءة المساحة الحرة في التخزين الداخلي للهاتف.")
    return max(candidates)


def classify_gta_iv_device(
    *,
    serial: str,
    model: str,
    android_api: int,
    abi_list: tuple[str, ...] | list[str],
    soc_model: str,
    gpu_model: str,
    data_free_bytes: int,
    iso_size: int,
) -> GtaIvDeviceProfile:
    abi_values = tuple(
        dict.fromkeys(str(value).strip() for value in abi_list if str(value).strip())
    )
    soc_match = _SOC_RE.search(str(soc_model or ""))
    soc = soc_match.group(1).upper() if soc_match else str(soc_model or "").strip()
    gpu = str(gpu_model or "").strip()
    gpu_match = _ADRENO_RE.search(gpu)
    adreno = int(gpu_match.group(1)) if gpu_match else _SOC_TO_ADRENO.get(soc)
    if android_api < 29:
        raise ValueError(
            f"تم رفض GTA IV: يحتاج Android 10/API 29 أو أحدث؛ الهاتف API {android_api}."
        )
    if "arm64-v8a" not in abi_values:
        raise ValueError("تم رفض GTA IV: الهاتف لا يعلن دعم ARM64.")
    if adreno is None or not (600 <= adreno <= 799):
        raise ValueError(
            "تم رفض التثبيت التلقائي: لم يتم تأكيد معالج Adreno 6xx/7xx. "
            f"(SoC={soc or 'غير معروف'}, GPU={gpu or 'غير معروف'})."
        )
    minimum_free = GTA_IV_DEVICE_FREE_MULTIPLIER * int(iso_size) + GTA_IV_REQUIRED_FREE_MARGIN
    if int(data_free_bytes) < minimum_free:
        raise ValueError(
            "مساحة الهاتف غير كافية للتثبيت الآمن. "
            f"المتاح {int(data_free_bytes) / (1024**3):.1f} GiB، "
            f"والمطلوب احتياطياً {minimum_free / (1024**3):.1f} GiB على الأقل."
        )
    return GtaIvDeviceProfile(
        serial=str(serial),
        model=str(model or "Android"),
        android_api=int(android_api),
        abi_list=abi_values,
        soc_model=soc,
        gpu_model=gpu,
        adreno_model=adreno,
        data_free_bytes=int(data_free_bytes),
    )


class _SafeGtaIvAdb:
    """Isolated ADB child streams for long Windows push/install commands."""

    def __init__(self, engine: Any, device: str):
        self.engine = engine
        self.device = str(device)

    def _command(self, args: list[str]) -> list[str]:
        return [
            str(self.engine.adb),
            "-s",
            self.device,
            *(str(item) for item in args),
        ]

    @staticmethod
    def _creation_flags() -> int:
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def run(self, args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
        command = self._command(args)
        try:
            return subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=self._creation_flags(),
                close_fds=True,
                shell=False,
                check=False,
            )
        except OSError as exc:
            raise RuntimeError(
                f"تعذر تشغيل أمر ADB بأمان ({type(exc).__name__}: {exc})."
            ) from exc

    def run_long(self, args: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
        command = self._command(args)
        process = None
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=self._creation_flags(),
                close_fds=True,
                shell=False,
            )
        except OSError as exc:
            raise RuntimeError(
                f"تعذر بدء نقل GTA IV عبر ADB ({type(exc).__name__}: {exc})."
            ) from exc

        with self.engine._process_lock:
            self.engine._current_process = process
            cancelled = self.engine._cancel_event.is_set()
        if cancelled:
            try:
                process.terminate()
            except OSError:
                pass

        try:
            try:
                stdout, stderr = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    process.terminate()
                except OSError:
                    pass
                stdout, stderr = process.communicate()
                process.returncode = process.returncode or 1
            return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
        except OSError as exc:
            raise RuntimeError(
                f"انقطع أمر ADB الطويل ({type(exc).__name__}: {exc})."
            ) from exc
        finally:
            with self.engine._process_lock:
                if self.engine._current_process is process:
                    self.engine._current_process = None
    def run_push_with_progress(
        self,
        args: list[str],
        timeout: int,
        progress_callback: Any = None,
    ) -> subprocess.CompletedProcess:
        command = self._command(args)
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=self._creation_flags(),
                close_fds=True,
                shell=False,
            )
        except OSError as exc:
            raise RuntimeError(
                f"تعذر بدء نقل GTA IV عبر ADB ({type(exc).__name__}: {exc})."
            ) from exc

        with self.engine._process_lock:
            self.engine._current_process = process
        captured: list[str] = []
        recent = ""
        last_percent = -1

        def read_progress() -> None:
            nonlocal recent, last_percent
            stream = process.stdout
            if stream is None:
                return
            while True:
                character = stream.read(1)
                if not character:
                    break
                captured.append(character)
                recent = (recent + character)[-256:]
                if progress_callback is not None:
                    matches = re.findall(r"(\d{1,3})%", recent)
                    if matches:
                        percent = max(0, min(100, int(matches[-1])))
                        if percent > last_percent:
                            last_percent = percent
                            try:
                                progress_callback(percent)
                            except Exception:
                                pass

        reader = threading.Thread(
            target=read_progress,
            name="KafiaNetGtaIvAdbPushProgress",
            daemon=True,
        )
        reader.start()
        timed_out = False
        try:
            deadline = time.monotonic() + max(1, int(timeout))
            while process.poll() is None:
                if self.engine._cancel_event.is_set():
                    try:
                        process.terminate()
                    except OSError:
                        pass
                if time.monotonic() >= deadline:
                    timed_out = True
                    try:
                        process.kill()
                    except OSError:
                        pass
                    break
                time.sleep(0.2)
            process.wait()
            reader.join(timeout=15)
            if reader.is_alive() and process.stdout is not None:
                process.stdout.close()
                reader.join(timeout=2)
            output = "".join(captured)
            return subprocess.CompletedProcess(
                command,
                1 if timed_out else process.returncode,
                output,
                "ADB push timed out" if timed_out else "",
            )
        except OSError as exc:
            raise RuntimeError(
                f"انقطع نقل GTA IV عبر ADB ({type(exc).__name__}: {exc})."
            ) from exc
        finally:
            if process.stdout is not None and not process.stdout.closed:
                process.stdout.close()
            with self.engine._process_lock:
                if self.engine._current_process is process:
                    self.engine._current_process = None



def _result_text(result: subprocess.CompletedProcess) -> str:
    return "\n".join(
        str(value or "").strip()
        for value in (result.stdout, result.stderr)
        if str(value or "").strip()
    ).strip()


def _require_ok(result: subprocess.CompletedProcess, description: str) -> str:
    output = _result_text(result)
    if result.returncode != 0:
        raise RuntimeError(description + (": " + output if output else "."))
    return output


def _shell_text(adb: _SafeGtaIvAdb, *args: str, timeout: int = 20) -> str:
    result = adb.run(["shell", *args], timeout=timeout)
    return _require_ok(result, "فشل فحص الهاتف عبر ADB")


def _read_profile(adb: _SafeGtaIvAdb, sources: GtaIvSources) -> GtaIvDeviceProfile:
    try:
        api = int(_shell_text(adb, "getprop", "ro.build.version.sdk").strip())
    except (TypeError, ValueError):
        raise ValueError("تعذر قراءة Android API من الهاتف.")
    model = _shell_text(adb, "getprop", "ro.product.model").strip() or "Android"
    abi_text = _shell_text(adb, "getprop", "ro.product.cpu.abilist").strip()
    soc = _shell_text(adb, "getprop", "ro.soc.model").strip()
    if not soc:
        soc = _shell_text(adb, "getprop", "ro.board.platform").strip()
    gpu_result = adb.run(
        ["shell", "cat", "/sys/class/kgsl/kgsl-3d0/gpu_model"], timeout=10
    )
    gpu = str(gpu_result.stdout or "").strip() if gpu_result.returncode == 0 else ""
    df_text = _shell_text(adb, "df", "-k", "/data")
    free_bytes = parse_df_available_bytes(df_text, "/data")
    return classify_gta_iv_device(
        serial=adb.device,
        model=model,
        android_api=api,
        abi_list=tuple(value.strip() for value in abi_text.split(",") if value.strip()),
        soc_model=soc,
        gpu_model=gpu,
        data_free_bytes=free_bytes,
        iso_size=sources.iso_size,
    )


def _package_version(adb: _SafeGtaIvAdb) -> tuple[bool, str, str]:
    presence = adb.run(["shell", "pm", "path", GTA_IV_PACKAGE], timeout=25)
    installed = presence.returncode == 0 and "package:" in _result_text(presence)
    if not installed:
        return False, "", ""
    details = adb.run(["shell", "dumpsys", "package", GTA_IV_PACKAGE], timeout=25)
    output = _result_text(details)
    version_match = re.search(r"\bversionName=([^\s]+)", output)
    data_match = re.search(r"\bdataDir=([^\s]+)", output)
    return True, version_match.group(1) if version_match else "", data_match.group(1) if data_match else ""


def _remote_files(adb: _SafeGtaIvAdb) -> set[str]:
    result = adb.run(["shell", "ls", "-1", GTA_IV_EXTERNAL_INSTALL_ROOT], timeout=20)
    if result.returncode != 0:
        output = _result_text(result)
        lowered = output.casefold()
        if "no such file" in lowered or "not found" in lowered:
            return set()
        raise RuntimeError(
            "تعذر قراءة محتويات مجلد مصادر GTA IV المؤقت؛ أوقفت العملية بدل افتراض أن المجلد فارغ: "
            + (output or "ADB ls failed")
        )
    return {
        item.strip()
        for item in str(result.stdout or "").splitlines()
        if item.strip() and item.strip() not in (".", "..")
    }


def _remote_size(adb: _SafeGtaIvAdb, remote: str) -> int | None:
    result = adb.run(["shell", "stat", "-c", "%s", remote], timeout=15)
    if result.returncode == 0:
        match = re.search(r"\b(\d+)\b", str(result.stdout or ""))
        if match:
            return int(match.group(1))
    fallback = adb.run(["shell", "wc", "-c", remote], timeout=20)
    if fallback.returncode == 0:
        match = re.search(r"\b(\d+)\b", str(fallback.stdout or ""))
        if match:
            return int(match.group(1))
    return None


def _push_one(
    adb: _SafeGtaIvAdb,
    engine: Any,
    local_path: str,
    remote_path: str,
    expected_size: int,
    label: str,
    percent_start: int,
    percent_end: int,
) -> None:
    existing_size = _remote_size(adb, remote_path)
    if existing_size == expected_size:
        engine.progressChanged.emit(percent_end, "--", "--")
        engine.statusChanged.emit(f"تم التحقق من الملف الموجود على الهاتف: {label}")
        return
    if existing_size is not None:
        _require_ok(
            adb.run(["shell", "rm", "-f", remote_path], timeout=30),
            "تعذر حذف ملف GTA IV المؤقت غير المكتمل",
        )
    engine.statusChanged.emit(
        f"جاري إرسال {label} إلى مجلد GTA IV المؤقت على الهاتف "
        f"({expected_size / (1024**3):.2f} GiB عند الحاجة)..."
    )
    engine.progressChanged.emit(percent_start, "--", "--")
    last_mapped = percent_start

    def on_push_progress(local_percent: int) -> None:
        nonlocal last_mapped
        mapped = percent_start + int((percent_end - percent_start) * local_percent / 100)
        mapped = max(percent_start, min(percent_end, mapped))
        if mapped > last_mapped:
            last_mapped = mapped
            engine.progressChanged.emit(mapped, "--", "--")
            engine.statusChanged.emit(f"إرسال {label}: {local_percent}%")

    result = adb.run_push_with_progress(
        ["push", "-p", local_path, remote_path],
        timeout=4 * 60 * 60,
        progress_callback=on_push_progress,
    )
    output = _result_text(result)
    if result.returncode != 0:
        raise RuntimeError(
            "فشل إرسال " + label + " إلى الهاتف" + (": " + output if output else ".")
        )
    actual_size = _remote_size(adb, remote_path)
    if actual_size != expected_size:
        raise RuntimeError(
            f"حجم {label} على الهاتف لا يطابق المصدر؛ "
            f"المتوقع {expected_size} bytes، والفعلي {actual_size}."
        )
    engine.progressChanged.emit(percent_end, "--", "--")


def _dump_ui(adb: _SafeGtaIvAdb) -> tuple[list[str], tuple[int, int] | None, bool]:
    dump = adb.run(["shell", "uiautomator", "dump", GTA_IV_UI_DUMP], timeout=30)
    if dump.returncode != 0 and "dumped" not in _result_text(dump).casefold():
        raise RuntimeError("تعذر قراءة شاشة KafiaNet GTA IV عبر UIAutomator: " + _result_text(dump))
    xml = _shell_text(adb, "cat", GTA_IV_UI_DUMP, timeout=15)
    return parse_uiautomator_xml(xml)


def _tap(adb: _SafeGtaIvAdb, point: tuple[int, int]) -> None:
    x, y = point
    _require_ok(adb.run(["shell", "input", "tap", str(x), str(y)], timeout=15),
                "تعذر الضغط على زر التثبيت في KafiaNet GTA IV")


def _read_failure_logs(adb: _SafeGtaIvAdb) -> str:
    result = adb.run(["logcat", "-d", "-v", "time", "-t", "2500"], timeout=30)
    lines = [
        line
        for line in str(result.stdout or "").splitlines()
        if any(marker in line for marker in (
            "LibertyInstall", "LibertyLauncher", "DriverBridge", "AndroidRuntime"
        ))
    ]
    return "\n".join(lines[-70:])


def run_gta_iv_private_install(
    *,
    engine: Any,
    device: str,
    source_iso: str,
    source_update: str,
    bundled_apk: str,
) -> None:
    """Install/update only the KafiaNet launcher if absent, then use its private installer."""
    adb = _SafeGtaIvAdb(engine, str(device))
    success = False
    message = ""
    staged = False
    try:
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت GTA IV قبل البدء.")

        iso = Path(source_iso).expanduser().resolve(strict=True)
        update = Path(source_update).expanduser().resolve(strict=True)
        if not iso.is_file() or iso.suffix.casefold() != ".iso":
            raise ValueError("ملف قرص GTA IV المحدد ليس ISO صالحًا.")
        if not update.is_file() or iso == update:
            raise ValueError("ملف Title Update 8 المحدد غير صالح.")
        apk = Path(bundled_apk).expanduser().resolve(strict=True)
        apk_size, apk_hash = verify_kafianet_gta_iv_apk(apk)
        del apk_size, apk_hash

        sources = GtaIvSources(
            source_root=str(iso.parent),
            iso_path=str(iso),
            update_path=str(update),
            iso_size=iso.stat().st_size,
            update_size=update.stat().st_size,
        )
        profile = _read_profile(adb, sources)
        engine.statusChanged.emit(
            "فحص التوافق ناجح: "
            + profile.model
            + " / "
            + (profile.soc_model or "SoC غير معروف")
            + " / "
            + (profile.gpu_model or f"Adreno {profile.adreno_model}")
            + ". "
            + f"المساحة الحرة: {profile.data_free_bytes / (1024**3):.1f} GiB."
        )

        installed, installed_version, data_dir = _package_version(adb)
        if installed:
            if installed_version != GTA_IV_VERSION_NAME:
                raise RuntimeError(
                    "تطبيق KafiaNet GTA IV موجود بإصدار مختلف ("
                    + (installed_version or "غير معروف")
                    + "). لم أستبدله حتى لا أخاطر ببياناته أو بتوقيع الحزمة."
                )
            if data_dir != "/data/user/0/" + GTA_IV_PACKAGE:
                raise RuntimeError(
                    "مسار بيانات تطبيق KafiaNet GTA IV غير متوقع؛ أوقفت العملية دون تغيير الهاتف: "
                    + (data_dir or "غير معروف")
                )
        else:
            engine.statusChanged.emit("جاري تثبيت تطبيق KafiaNet GTA IV المستقل على الهاتف...")
            install_result = adb.run_long(["install", str(apk)], timeout=3600)
            install_output = _result_text(install_result)
            if install_result.returncode != 0 or "success" not in install_output.casefold():
                raise RuntimeError(
                    "فشل تثبيت تطبيق KafiaNet GTA IV: "
                    + (install_output or "Android Package Manager لم يؤكد النجاح.")
                )
            installed, installed_version, data_dir = _package_version(adb)
            if (
                not installed
                or installed_version != GTA_IV_VERSION_NAME
                or data_dir != "/data/user/0/" + GTA_IV_PACKAGE
            ):
                raise RuntimeError(
                    "لم يتم تأكيد حزمة KafiaNet GTA IV ومسار بياناتها بعد تثبيت APK."
                )

        # Bring up the launcher once before staging. If the private install state
        # already says Game installed, never overwrite or re-run the native installer.
        engine.statusChanged.emit("جاري فحص حالة GTA IV الحالية على الهاتف...")
        _require_ok(
            adb.run(["shell", "am", "start", "-W", "-n",
                     GTA_IV_PACKAGE + "/" + GTA_IV_ACTIVITY], timeout=60),
            "تعذر فتح مشغّل KafiaNet GTA IV",
        )
        for _ in range(40):
            if engine._cancel_event.is_set():
                raise RuntimeError("تم إلغاء تثبيت GTA IV.")
            texts, _, already_installed = _dump_ui(adb)
            if already_installed:
                success = True
                message = (
                    "GTA IV مثبتة بالفعل. أكد المشغّل الداخلي حالة GTA IV + Title Update 8؛ "
                    "لم أعد التثبيت ولم ألمس بيانات اللعبة."
                )
                engine.progressChanged.emit(100, "--", "0s")
                engine.statusChanged.emit(message)
                return
            if any("Installation failed" in text for text in texts):
                raise RuntimeError("المشغّل يعرض أن التثبيت السابق فشل:\n" + "\n".join(texts[-20:]))

            # The game status screen is ready; the next phase can stage the files.
            if any(marker in text for text in (
                "Install the game", "Choose your own ISO", "Title Update 8"
            )):
                break
            time.sleep(2)
        else:
            raise RuntimeError("لم تظهر شاشة مثبّت GTA IV؛ أوقفت النقل دون إرسال ملف ISO.")

        other_files = _remote_files(adb) - {
            Path(GTA_IV_REMOTE_ISO).name,
            Path(GTA_IV_REMOTE_TU8).name,
        }
        if other_files:
            raise RuntimeError(
                "مجلد مصادر GTA IV على الهاتف يحتوي ملفات أخرى غير تابعة لهذه العملية؛ "
                "لم أحذفها أو أستبدلها: " + ", ".join(sorted(other_files)[:12])
            )

        _require_ok(
            adb.run(["shell", "mkdir", "-p", GTA_IV_EXTERNAL_INSTALL_ROOT], timeout=30),
            "تعذر تجهيز مجلد مصادر GTA IV المؤقت",
        )
        staged = True
        _push_one(
            adb, engine, str(iso), GTA_IV_REMOTE_ISO, sources.iso_size,
            "قرص GTA IV ISO", 0, 48
        )
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت GTA IV بعد إرسال ISO.")
        _push_one(
            adb, engine, str(update), GTA_IV_REMOTE_TU8, sources.update_size,
            "Title Update 8", 48, 55
        )
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت GTA IV بعد إرسال Title Update 8.")

        # Restart only the launcher process so onCreate/onResume re-scan the
        # app-specific external install folder and auto-select the staged files.
        _require_ok(
            adb.run(["shell", "am", "force-stop", GTA_IV_PACKAGE], timeout=30),
            "تعذر إغلاق مشغّل KafiaNet قبل إعادة فحص مصادر GTA IV",
        )
        _require_ok(
            adb.run(["shell", "am", "start", "-W", "-n",
                     GTA_IV_PACKAGE + "/" + GTA_IV_ACTIVITY], timeout=60),
            "تعذر إعادة فتح مشغّل KafiaNet GTA IV",
        )

        install_button: tuple[int, int] | None = None
        for _ in range(90):
            if engine._cancel_event.is_set():
                raise RuntimeError("تم إلغاء تثبيت GTA IV قبل بدء المثبّت الداخلي.")
            texts, install_button, already_installed = _dump_ui(adb)
            if already_installed:
                success = True
                message = "GTA IV مثبتة بالفعل؛ لم أكرر التثبيت."
                return
            if any("Installation failed" in text for text in texts):
                raise RuntimeError(
                    "تعذر فحص ISO أو Title Update 8 داخل تطبيق KafiaNet:\n"
                    + "\n".join(texts[-25:])
                )
            if install_button is not None:
                break
            if any("The disc image is not supported" in text for text in texts):
                raise RuntimeError("تطبيق KafiaNet رفض صورة ISO؛ لن يبدأ نسخ بيانات غير مدعومة.")
            engine.statusChanged.emit(
                "ينتظر CN PlayHub اكتمال فحص ISO وTitle Update 8 داخل تطبيق KafiaNet..."
            )
            time.sleep(2)
        if install_button is None:
            raise RuntimeError(
                "لم يصبح زر Install جاهزًا بعد فحص المصادر. تفاصيل الشاشة:\n"
                + "\n".join(texts[-30:])
            )

        _tap(adb, install_button)
        engine.progressChanged.emit(56, "--", "--")
        engine.statusChanged.emit(
            "بدأ المثبّت الأصلي لـ GTA IV؛ يجري استخراج اللعبة داخل التخزين الداخلي المحمي..."
        )
        deadline = time.monotonic() + GTA_IV_INSTALL_TIMEOUT_SECONDS
        last_progress = -1
        while time.monotonic() < deadline:
            if engine._cancel_event.is_set():
                # Stop the app's own installer through its Cancel button if present.
                try:
                    current_texts, _, _ = _dump_ui(adb)
                    cancel_point = _find_named_button(adb, {"Cancel"})
                    if cancel_point is not None:
                        _tap(adb, cancel_point)
                except Exception:
                    pass
                raise RuntimeError("تم إلغاء تثبيت GTA IV. بقيت ملفات المصدر المؤقتة لإعادة المحاولة.")

            texts, _, installed_now = _dump_ui(adb)
            if installed_now:
                success = True
                message = (
                    "تم تثبيت GTA IV + Title Update 8 وتأكيد الحالة من مثبّت التطبيق الداخلي. "
                    "مسار بيانات اللعبة: " + GTA_IV_GAME_ROOT
                )
                engine.progressChanged.emit(100, "--", "0s")
                engine.statusChanged.emit("نجح تثبيت GTA IV في التخزين الداخلي المحمي.")
                break

            if any("Installation failed" in text for text in texts):
                detail = _read_failure_logs(adb)
                raise RuntimeError(
                    "مثبّت GTA IV أبلغ عن فشل التثبيت."
                    + ("\n" + detail if detail else "\n" + "\n".join(texts[-30:]))
                )

            for text in texts:
                match = re.search(r"\b(\d{1,3})\s*%", text)
                if match:
                    raw = max(0, min(100, int(match.group(1))))
                    mapped = min(99, 56 + int(raw * 0.43))
                    if mapped > last_progress:
                        last_progress = mapped
                        engine.progressChanged.emit(mapped, "--", "--")
            if texts:
                installing = next(
                    (item for item in texts if " of " in item and "%" in item),
                    "",
                )
                if installing:
                    engine.statusChanged.emit("تثبيت GTA IV: " + installing)
            time.sleep(5)

        if not success:
            raise RuntimeError(
                "انتهت مهلة متابعة مثبّت GTA IV دون أن يؤكد التطبيق اكتمال اللعبة. "
                "أبقيت ملفات ISO وTU8 المؤقتة حتى يمكن إعادة المحاولة."
            )

        # Remove only the two exact staging files created by this operation.
        # The protected files/LibertyRecomp/game directory is never touched.
        cleanup = adb.run(
            ["shell", "rm", "-f", GTA_IV_REMOTE_ISO, GTA_IV_REMOTE_TU8],
            timeout=45,
        )
        if cleanup.returncode != 0:
            engine.statusChanged.emit(
                "اكتمل تثبيت GTA IV، لكن تعذر حذف ملفي المصدر المؤقتين من الهاتف: "
                + _result_text(cleanup)
            )
        else:
            engine.statusChanged.emit("تم تنظيف ملفات ISO وTU8 المؤقتة بعد نجاح التثبيت.")
    except Exception as exc:
        message = str(exc)
        engine.statusChanged.emit("توقف تثبيت GTA IV: " + message)
    finally:
        engine.finished.emit(success, message)


def _find_named_button(adb: _SafeGtaIvAdb, names: set[str]) -> tuple[int, int] | None:
    try:
        xml = _shell_text(adb, "cat", GTA_IV_UI_DUMP, timeout=10)
        root = ET.fromstring(xml)
    except Exception:
        return None
    for node in root.iter("node"):
        label = str(node.attrib.get("text") or "").strip()
        if (
            label in names
            and node.attrib.get("class") == "android.widget.Button"
            and node.attrib.get("enabled", "false").casefold() == "true"
        ):
            match = _BOUNDS_RE.fullmatch(str(node.attrib.get("bounds") or ""))
            if match:
                x1, y1, x2, y2 = (int(value) for value in match.groups())
                return ((x1 + x2) // 2, (y1 + y2) // 2)
    return None
