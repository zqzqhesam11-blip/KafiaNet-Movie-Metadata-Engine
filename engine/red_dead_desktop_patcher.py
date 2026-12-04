"""PC-side Red Dead / Mesa Turnip preparation.

Only this Red Dead-specific path calls the Ka0SGFX desktop patcher. Generic
ADBEngine installation APIs and all other game cards remain untouched.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path


RED_DEAD_PACKAGE = "com.netflix.NGP.Kamo"
MESA_SOURCE_URL = "https://gitlab.freedesktop.org/mesa/mesa.git"
TURNIP_DRIVER_ARCHIVE = "turnip-adreno640-mesa.zip"
TURNIP_BUILD_MANIFEST = "turnip-adreno640-mesa.json"
TURNIP_LIBRARY = "libvulkan_freedreno.so"
SUPPORTED_GPU_MODELS = {640}
MIN_ANDROID_API = 31
SOC_TO_ADRENO = {
    "SM8150": 640,
    "SM8150P": 640,
    "MSMNILE": 640,
}


@dataclass(frozen=True)
class RedDeadDesktopArtifacts:
    apk_paths: list[Path]
    driver_zip: Path
    config_json: str
    gpu_model: str
    gpu_raw: str
    driver_id: str
    driver_release: str
    signer_sha256: str


def _application_root() -> Path:
    frozen_root = getattr(sys, "_MEIPASS", None)
    return Path(frozen_root) if frozen_root else Path(__file__).resolve().parent.parent


def _red_dead_tools_dir() -> Path:
    return _application_root() / "red_dead_tools"


def _emit(engine, message: str) -> None:
    try:
        engine.statusChanged.emit(str(message))
    except Exception:
        pass


def _adb_text(engine, device: str, args: list[str], timeout: int = 25) -> str:
    result = engine._run(["-s", str(device), *args], timeout=timeout)
    if result.returncode != 0:
        detail = (str(result.stdout or "") + "\n" + str(result.stderr or "")).strip()
        raise RuntimeError(
            "تعذر فحص الهاتف قبل تعديل Red Dead: " + (detail or "ADB command failed")
        )
    return str(result.stdout or "").strip()


def parse_adreno_model(gpu_text: str, soc_text: str = "") -> int | None:
    raw = str(gpu_text or "")
    match = re.search(r"(?i)adreno(?:\s*\(tm\))?[^0-9]{0,24}(\d{3})", raw)
    if match:
        return int(match.group(1))
    combined_soc = str(soc_text or "").upper()
    for soc, model in SOC_TO_ADRENO.items():
        if soc in combined_soc:
            return model
    return None


def detect_red_dead_device(engine, device: str) -> tuple[int, str, str]:
    sdk = _adb_text(engine, device, ["shell", "getprop", "ro.build.version.sdk"])
    try:
        sdk_level = int(sdk.strip())
    except (TypeError, ValueError):
        raise RuntimeError("تعذر تحديد إصدار Android؛ أوقفنا تعديل Red Dead دون تخمين.")
    if sdk_level < MIN_ANDROID_API:
        raise RuntimeError(
            f"Android API {sdk_level} أقدم من الحد الأولي API {MIN_ANDROID_API} "
            "لنسخة Mesa المبنية هنا؛ لم نرسل تعريفًا غير متوافق."
        )

    abi = _adb_text(engine, device, ["shell", "getprop", "ro.product.cpu.abi"])
    if abi.strip().lower() != "arm64-v8a":
        raise RuntimeError(
            f"معمارية الهاتف {abi or 'غير معروفة'} ليست arm64-v8a؛ لم نركّب ملفات ARM64."
        )

    try:
        gpu_text = _adb_text(
            engine, device,
            ["shell", "cat", "/sys/class/kgsl/kgsl-3d0/gpu_model"],
        )
    except Exception:
        gpu_text = ""
    soc_values = []
    for prop in (
        "ro.soc.model",
        "ro.vendor.qti.soc_model",
        "ro.board.platform",
        "ro.hardware.chipname",
        "ro.hardware",
    ):
        try:
            value = _adb_text(engine, device, ["shell", "getprop", prop])
        except Exception:
            value = ""
        if value:
            soc_values.append(value)
    for sysfs_path in ("/sys/devices/soc0/machine", "/sys/devices/soc0/family"):
        try:
            value = _adb_text(engine, device, ["shell", "cat", sysfs_path])
        except Exception:
            value = ""
        if value:
            soc_values.append(value)
    soc_text = " ".join(soc_values)

    model = parse_adreno_model(gpu_text, soc_text)
    if model is None:
        raise RuntimeError(
            "لم نستطع التعرف على GPU من sysfs أو SoC؛ لم نختر تعريفًا بالحدس. "
            f"GPU='{gpu_text}' SoC='{soc_text}'"
        )
    if model not in SUPPORTED_GPU_MODELS:
        raise RuntimeError(
            f"تم اكتشاف Adreno {model}، لكن هذا البناء الأول مفعّل فقط لـ Adreno 640. "
            "لم نثبت تعريفًا لعائلة أخرى دون اختبار مستقل."
        )
    return model, gpu_text, soc_text


def _user_data_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local)
    profile = os.environ.get("USERPROFILE")
    if profile:
        return Path(profile) / "AppData" / "Local"
    raise RuntimeError("تعذر تحديد مجلد بيانات المستخدم لحفظ مفتاح توقيع Red Dead.")


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_protect(data: bytes) -> bytes:
    if os.name != "nt":
        raise RuntimeError("حماية مفتاح التوقيع DPAPI متاحة على Windows فقط.")
    crypt32 = ctypes.WinDLL("Crypt32.dll", use_last_error=True)
    kernel32 = ctypes.WinDLL("Kernel32.dll", use_last_error=True)
    source_buffer = ctypes.create_string_buffer(data)
    source = _DATA_BLOB(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = _DATA_BLOB()
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.c_wchar_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not crypt32.CryptProtectData(
        ctypes.byref(source), "KafiaNet Red Dead signing key",
        None, None, None, 0x1, ctypes.byref(output)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(output.pbData)


def _dpapi_unprotect(data: bytes) -> bytes:
    if os.name != "nt":
        raise RuntimeError("تعذر فك حماية مفتاح التوقيع خارج Windows.")
    crypt32 = ctypes.WinDLL("Crypt32.dll", use_last_error=True)
    kernel32 = ctypes.WinDLL("Kernel32.dll", use_last_error=True)
    source_buffer = ctypes.create_string_buffer(data)
    source = _DATA_BLOB(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = _DATA_BLOB()
    description = ctypes.c_wchar_p()
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), ctypes.byref(description),
        None, None, None, 0x1, ctypes.byref(output)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(output.pbData)
        if description:
            kernel32.LocalFree(description)


def _quiet_subprocess_options() -> dict:
    options = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"}
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        options["startupinfo"] = startup
    return options


def _java_runtime() -> tuple[Path, Path]:
    tools = _red_dead_tools_dir()
    java = tools / "runtime" / "bin" / "java.exe"
    keytool = tools / "runtime" / "bin" / "keytool.exe"
    if not java.is_file() or not keytool.is_file():
        raise FileNotFoundError(
            "ملفات Java runtime المدمجة مع أداة تعديل Red Dead غير موجودة. "
            "أعد بناء التطبيق من فرع ميزة Red Dead."
        )
    return java, keytool


def _get_signing_key(engine) -> tuple[Path, str, str]:
    root = _user_data_root() / "KafiaNet" / "RedDeadPatcher" / "signing"
    root.mkdir(parents=True, exist_ok=True)
    keystore = root / "red-dead-local-signing.p12"
    protected_password = root / "password.dpapi"
    alias = "kafianet-red-dead"
    java, keytool = _java_runtime()

    if keystore.exists() != protected_password.exists():
        raise RuntimeError(
            "ملف مفتاح توقيع Red Dead وملف حمايته غير متطابقين. "
            "لم ننشئ مفتاحًا بديلًا حتى لا نفقد إمكانية تحديث النسخة المعدّلة."
        )

    if not keystore.exists():
        password = secrets.token_urlsafe(32)
        temp_keystore = root / "red-dead-local-signing.pending.p12"
        command = [
            str(keytool), "-genkeypair",
            "-alias", alias,
            "-keyalg", "RSA",
            "-keysize", "3072",
            "-validity", "10000",
            "-storetype", "PKCS12",
            "-keystore", str(temp_keystore),
            "-dname", "CN=KafiaNet Red Dead Local Patch",
            "-storepass", password,
            "-keypass", password,
            "-noprompt",
        ]
        _emit(engine, "إنشاء مفتاح توقيع محلي ثابت ومحمي لحزم Red Dead...")
        result = subprocess.run(command, timeout=120, **_quiet_subprocess_options())
        if result.returncode != 0 or not temp_keystore.is_file():
            temp_keystore.unlink(missing_ok=True)
            raise RuntimeError(
                "تعذر إنشاء مفتاح توقيع Red Dead: "
                + str(result.stderr or result.stdout or "keytool failed")
            )
        try:
            encrypted = _dpapi_protect(password.encode("utf-8"))
            os.replace(temp_keystore, keystore)
            protected_password.write_bytes(encrypted)
        except Exception:
            temp_keystore.unlink(missing_ok=True)
            keystore.unlink(missing_ok=True)
            protected_password.unlink(missing_ok=True)
            raise
    else:
        password = _dpapi_unprotect(protected_password.read_bytes()).decode("utf-8")

    return keystore, password, alias


def _bundled_turnip_archive(engine) -> tuple[Path, dict]:
    tools = _red_dead_tools_dir()
    archive = tools / TURNIP_DRIVER_ARCHIVE
    manifest_path = tools / TURNIP_BUILD_MANIFEST
    if not archive.is_file() or not manifest_path.is_file():
        raise FileNotFoundError(
            "حزمة Mesa Turnip المبنية من المصدر الرسمي غير موجودة داخل التطبيق. "
            "لن ننزّل تعريفًا بديلًا من مصدر غير معتمد."
        )

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("ملف بيان بناء Mesa Turnip غير صالح: " + str(exc)) from exc

    if manifest.get("source") != MESA_SOURCE_URL:
        raise RuntimeError("مصدر Turnip داخل بيان البناء ليس مستودع Mesa الرسمي.")
    commit = str(manifest.get("mesaCommit") or "").lower()
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise RuntimeError("بصمة commit الخاصة بمصدر Mesa غير صالحة.")
    if manifest.get("asset") != TURNIP_DRIVER_ARCHIVE:
        raise RuntimeError("اسم ملف Turnip داخل بيان البناء غير متوقع.")
    if (
        manifest.get("androidApi") != MIN_ANDROID_API
        or manifest.get("abi") != "arm64-v8a"
        or manifest.get("gpuFamily") != "Qualcomm Adreno 6xx"
        or manifest.get("kernelModeDriver") != "kgsl"
    ):
        raise RuntimeError("بيان Mesa Turnip لا يطابق ملف تعريف هاتف Adreno 640 المستهدف.")

    expected_size = manifest.get("size")
    expected_sha256 = str(manifest.get("sha256") or "").lower()
    if archive.stat().st_size > 64 * 1024 * 1024:
        raise RuntimeError("حزمة Mesa Turnip تتجاوز حد مساعد Shizuku؛ أوقفنا النقل.")
    if not isinstance(expected_size, int) or expected_size <= 0:
        raise RuntimeError("حجم حزمة Mesa Turnip غير صالح.")
    if not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
        raise RuntimeError("بصمة SHA-256 لحزمة Mesa Turnip غير صالحة.")

    _emit(engine, "التحقق من حزمة Mesa Turnip المضمنة وبصمة SHA-256...")
    if archive.stat().st_size != expected_size:
        raise RuntimeError("حجم حزمة Mesa Turnip لا يطابق بيان البناء.")
    with archive.open("rb") as archive_stream:
        digest = hashlib.file_digest(archive_stream, "sha256").hexdigest()
    if digest != expected_sha256:
        raise RuntimeError("فشل تحقق SHA-256 لحزمة Mesa Turnip؛ أوقفنا التثبيت.")

    try:
        with zipfile.ZipFile(archive, "r") as package:
            names = package.namelist()
            if TURNIP_LIBRARY not in names or "meta.json" not in names:
                raise RuntimeError("حزمة Mesa Turnip لا تحتوي المكتبة أو meta.json في الجذر.")
            metadata = json.loads(package.read("meta.json").decode("utf-8"))
    except (zipfile.BadZipFile, json.JSONDecodeError, KeyError) as exc:
        raise RuntimeError("بنية حزمة Mesa Turnip غير صالحة: " + str(exc)) from exc

    if metadata.get("libraryName") != TURNIP_LIBRARY:
        raise RuntimeError("اسم مكتبة Vulkan في حزمة Mesa لا يطابق الملف المطلوب.")
    if str(metadata.get("mesaCommit") or "").lower() != commit:
        raise RuntimeError("Mesa commit داخل ZIP لا يطابق بيان البناء الخارجي.")
    return archive, manifest


def prepare_red_dead_desktop_artifacts(
    *,
    engine,
    device: str,
    source_apks: list[Path],
    package_name: str,
    work_dir: Path,
) -> RedDeadDesktopArtifacts:
    """Validate device, patch base APK and re-sign all splits on the Windows PC."""
    if package_name != RED_DEAD_PACKAGE:
        raise RuntimeError(
            f"حزمة Red Dead غير متوقعة: {package_name!r}؛ المتوقع {RED_DEAD_PACKAGE}."
        )
    if not source_apks:
        raise RuntimeError("لم نعثر على ملفات APK الأصلية الخاصة بـ Red Dead.")
    if engine._cancel_event.is_set():
        raise RuntimeError("تم إلغاء تعديل Red Dead قبل البدء.")

    model, gpu_raw, soc_raw = detect_red_dead_device(engine, device)
    _emit(engine, f"تم اكتشاف Adreno {model}؛ جاري إعداد نسخة Red Dead على الكمبيوتر.")
    driver_zip, driver_manifest = _bundled_turnip_archive(engine)

    if engine._cancel_event.is_set():
        raise RuntimeError("تم إلغاء تعديل Red Dead بعد فحص الهاتف.")
    java, _ = _java_runtime()
    patcher_jar = _red_dead_tools_dir() / "kafianet-reddead-patcher.jar"
    if not patcher_jar.is_file():
        raise FileNotFoundError(f"ملف JVM patcher غير موجود: {patcher_jar}")

    keystore, password, alias = _get_signing_key(engine)
    output_dir = work_dir / "patched_apks"
    output_dir.mkdir(parents=True, exist_ok=True)
    base_apk = Path(source_apks[0]).resolve(strict=True)
    command = [
        str(java), "-jar", str(patcher_jar), "patch",
        "--base", str(base_apk),
        "--out", str(output_dir),
        "--package", RED_DEAD_PACKAGE,
    ]
    for split in source_apks[1:]:
        command.extend(["--split", str(Path(split).resolve(strict=True))])

    env = os.environ.copy()
    env["KAFIANET_REDDEAD_KEYSTORE"] = str(keystore)
    env["KAFIANET_REDDEAD_KEYSTORE_PASSWORD"] = password
    env["KAFIANET_REDDEAD_KEYSTORE_ALIAS"] = alias
    _emit(engine, "جاري فك وتعديل base.apk وإعادة توقيع ملفات Split على الكمبيوتر...")
    if engine._cancel_event.is_set():
        raise RuntimeError("تم إلغاء تعديل Red Dead.")
    result = subprocess.run(
        command,
        timeout=900,
        env=env,
        **_quiet_subprocess_options(),
    )
    combined = (str(result.stdout or "") + "\n" + str(result.stderr or "")).strip()
    if result.returncode != 0 or "RED_DEAD_PATCH_OK" not in combined:
        raise RuntimeError(
            "فشل بناء حزمة Red Dead على الكمبيوتر؛ لم تُرسل APK إلى الهاتف.\n"
            + (combined[-6000:] or "Patcher returned no diagnostic output.")
        )

    manifest_path = output_dir / "red_dead_patch_manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError("نجح أمر patcher دون إنشاء manifest تحقق؛ أوقفنا الإرسال.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("package") != RED_DEAD_PACKAGE:
        raise RuntimeError("Package ID داخل تقرير patcher لا يطابق Red Dead.")
    signer_sha = str(manifest.get("signerSha256") or "")
    if not re.fullmatch(r"[A-Fa-f0-9]{64}", signer_sha):
        raise RuntimeError("بصمة شهادة توقيع APK الناتج غير صالحة.")

    patched_base = output_dir / str(manifest.get("base") or "")
    split_names = manifest.get("splits") or []
    patched_splits = [output_dir / str(name) for name in split_names]
    patched_apks = [patched_base, *patched_splits]
    if not patched_base.is_file() or any(not path.is_file() for path in patched_splits):
        raise RuntimeError("ملفات APK المعدّلة غير مكتملة؛ لم نبدأ نقلها للهاتف.")
    if len(patched_apks) != len(source_apks):
        raise RuntimeError("عدد ملفات APK المعدّلة لا يطابق عدد الملفات الأصلية.")

    mesa_commit = str(driver_manifest["mesaCommit"]).lower()
    driver_id = f"mesa-turnip-{mesa_commit[:12]}-adreno640"
    config = {
        "driverDir": f"/data/user/0/{RED_DEAD_PACKAGE}/files/turnip/{driver_id}",
        "driverName": TURNIP_LIBRARY,
        "hookLibDir": "",
        "enableAngle": False,
        "driverId": driver_id,
        "driverTitle": f"Mesa Turnip {mesa_commit[:12]}",
        "mode": "patch",
        "carrierPackage": "",
    }
    _emit(
        engine,
        "اكتمل تعديل APK على الكمبيوتر والتحقق من التوقيع. "
        "سيتم إرسال ملفات APK المعدّلة وتعريف Mesa المبني من المصدر فقط."
    )
    return RedDeadDesktopArtifacts(
        apk_paths=patched_apks,
        driver_zip=driver_zip,
        config_json=json.dumps(config, ensure_ascii=False, separators=(",", ":")),
        gpu_model=f"Adreno {model}",
        gpu_raw=f"{gpu_raw}; SoC={soc_raw}",
        driver_id=driver_id,
        driver_release=f"Mesa {mesa_commit[:12]}",
        signer_sha256=signer_sha,
    )
