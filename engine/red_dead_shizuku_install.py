"""Red Dead-only Shizuku APK installer.

This backend is intentionally independent from ADBEngine.install(),
install_batch(), and install_apks(). Generic game installation continues
to use the original ADB commands.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import traceback
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from engine.red_dead_turnip_profile import (
    RED_DEAD_PACKAGE,
    probe_red_dead_device,
    red_dead_install_mode,
)
from engine.red_dead_turnip_patcher import prepare_red_dead_turnip_install_set
from engine.red_dead_pc_workspace import (
    list_verified_installed_red_dead_apks,
    pull_installed_red_dead_apks,
)


class _RedDeadAdbFacade:
    """Use explicit Windows child streams for Red Dead's background ADB work.

    The regular ADB engine is shared by the transfer UI and its workers.
    Red Dead runs additional probes from its own Python thread, so this narrow
    facade avoids reusing GUI STARTUPINFO/standard handles without changing
    the generic ADB engine or its transfer behaviour.
    """

    def __init__(self, engine):
        self._engine = engine

    def __getattr__(self, name):
        return getattr(self._engine, name)

    def _command(self, args):
        return [str(self._engine.adb), *(str(item) for item in args)]

    @staticmethod
    def _creation_flags():
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _run(self, args, timeout=None):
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
                "Red Dead ADB command could not start safely "
                f"({type(exc).__name__}: {exc}); command={command!r}"
            ) from exc

    def _run_install_command(self, args, timeout):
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
                "Red Dead ADB install/push process could not start safely "
                f"({type(exc).__name__}: {exc}); command={command!r}"
            ) from exc

        with self._engine._process_lock:
            self._engine._current_process = process
            cancelled = self._engine._cancel_event.is_set()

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
            return subprocess.CompletedProcess(
                command,
                process.returncode,
                stdout,
                stderr,
            )
        except OSError as exc:
            raise RuntimeError(
                "Red Dead ADB install/push pipe failed "
                f"({type(exc).__name__}: {exc}); command={command!r}"
            ) from exc
        finally:
            with self._engine._process_lock:
                if self._engine._current_process is process:
                    self._engine._current_process = None


def _safe_member(raw: str) -> PurePosixPath | None:
    normalized = str(raw or "").replace("\\", "/")
    member = PurePosixPath(normalized)
    if member.is_absolute() or not member.parts:
        return None
    if any(part in ("", ".", "..") for part in member.parts):
        return None
    return member


def _red_dead_install_apk_filename(local_path: str | Path, index: int, total: int) -> str:
    """Return the package-manager session entry name for a Red Dead APK split."""
    if total < 1 or index < 0 or index >= total:
        raise ValueError("Invalid Red Dead APK split position.")
    if index == 0:
        return "base.apk"

    name = Path(local_path).name
    # Strip only the staging prefixes introduced by our PC-side extraction and
    # read-only phone-pull workspaces. Keep the APK's actual split filename.
    name = re.sub(r"^(?:source|apk|split)_\d+_", "", name, flags=re.IGNORECASE)
    if name.casefold() in ("base.apk", "base-master.apk"):
        raise ValueError(f"Unexpected second base APK in Red Dead split set: {name}")
    if not re.fullmatch(r"[A-Za-z0-9._-]+\.apk", name, flags=re.IGNORECASE):
        raise ValueError(f"Invalid Red Dead APK split filename: {name!r}")
    return name


def _extract_packages(source_path: str, work_dir: Path):
    source = Path(str(source_path or "")).resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError(f"Red Dead install file not found: {source}")

    suffix = source.suffix.casefold()
    if suffix == ".apk":
        return [source], []

    if suffix not in (".apks", ".xapk"):
        raise ValueError("Red Dead installer accepts APK, APKS, or XAPK files.")

    apk_entries = []
    obb_paths = []
    seen_obb_names = set()
    with zipfile.ZipFile(source, "r") as archive:
        apk_index = 0
        for info in archive.infolist():
            if info.is_dir():
                continue
            member = _safe_member(info.filename)
            if member is None:
                continue
            member_suffix = member.suffix.casefold()
            if member_suffix == ".apk":
                apk_index += 1
                local = work_dir / f"apk_{apk_index:03d}_{member.name}"
                with archive.open(info, "r") as reader, local.open("wb") as writer:
                    shutil.copyfileobj(reader, writer)
                apk_entries.append((member.as_posix().casefold(), local))
            elif member_suffix == ".obb" and suffix == ".xapk":
                obb_name = member.name
                if obb_name.casefold() in seen_obb_names:
                    raise ValueError(f"Duplicate Red Dead OBB filename: {obb_name}")
                seen_obb_names.add(obb_name.casefold())
                local = work_dir / f"obb_{len(obb_paths) + 1:03d}_{obb_name}"
                with archive.open(info, "r") as reader, local.open("wb") as writer:
                    shutil.copyfileobj(reader, writer)
                obb_paths.append((obb_name, local))

    apk_entries.sort(key=lambda item: (
        not (item[0].endswith("/base.apk") or item[0] == "base.apk"
             or item[0].endswith("/base-master.apk") or item[0] == "base-master.apk"),
        item[0],
    ))
    apk_paths = [item[1] for item in apk_entries]
    if not apk_paths or len(apk_paths) > 32:
        raise ValueError("Red Dead package must contain between 1 and 32 APK split files.")
    for apk in apk_paths:
        if not apk.is_file() or apk.stat().st_size <= 0:
            raise ValueError(f"Invalid or empty Red Dead APK split: {apk}")
    return apk_paths, obb_paths


def _preflight_red_dead_device(engine, device: str):
    """Read-only compatibility gate shared by helper preparation and game install."""
    profile = probe_red_dead_device(engine, str(device))
    install_mode = red_dead_install_mode(profile)
    if install_mode == "reject":
        api_label = str(profile.android_api) if profile.android_api is not None else "غير معروف"
        abi_label = profile.primary_abi or "غير معروف"
        soc_label = profile.soc_model or "غير معروف"
        gpu_label = profile.gpu_evidence or "غير معروف"
        raise RuntimeError(
            "تم رفض تثبيت Red Dead: لم تجتز المنصة أو الشريحة أو معالج الرسوميات فحص التوافق الآمن. "
            + f"(Android API={api_label}, ABI={abi_label}, SoC={soc_label}, GPU={gpu_label}). "
            + profile.reason
        )
    return profile, install_mode


def prepare_red_dead_shizuku_bridge(
    *,
    engine,
    device: str,
    shizuku_apk: str,
    helper_apk: str,
    session_token: str,
    package_name: str,
    destination: str,
) -> None:
    """Upgrade the companion RPC only for Red Dead, then reuse the existing Shizuku setup."""
    def worker():
        helper_package = "com.kafianet.shizukubridge"
        try:
            if engine._cancel_event.is_set():
                raise RuntimeError("تم إلغاء تجهيز Shizuku لتثبيت Red Dead.")

            # Reject incompatible phones before installing/updating the Shizuku helper APK.
            adb = _RedDeadAdbFacade(engine)
            _preflight_red_dead_device(adb, str(device))

            presence = adb._run(
                ["-s", str(device), "shell", "pm", "path", helper_package],
                timeout=25,
            )
            installed = (
                presence.returncode == 0
                and "package:" in (
                    str(presence.stdout or "") + "\n" + str(presence.stderr or "")
                )
            )
            installed_code = 0
            if installed:
                version = adb._run(
                    ["-s", str(device), "shell", "dumpsys", "package", helper_package],
                    timeout=25,
                )
                version_text = str(version.stdout or "") + "\n" + str(version.stderr or "")
                match = re.search(r"\bversionCode=(\d+)", version_text)
                installed_code = int(match.group(1)) if match else 0

            if installed_code < 21:
                bundled_helper = Path(str(helper_apk or "")).resolve()
                if not bundled_helper.is_file():
                    raise FileNotFoundError(
                        "ملف مساعد Red Dead Shizuku 1.7.5 غير موجود: " + str(bundled_helper)
                    )

                def install_helper():
                    result = adb._run_install_command(
                        ["-s", str(device), "install", "-r", str(bundled_helper)],
                        timeout=3600,
                    )
                    output = (
                        str(result.stdout or "").strip()
                        + "\n"
                        + str(result.stderr or "").strip()
                    ).strip()
                    return result, output, output.casefold()

                engine.statusChanged.emit(
                    "جاري تجهيز إضافة تثبيت Red Dead داخل مساعد Shizuku..."
                )
                result, output, lowered = install_helper()
                signature_conflict = any(marker in lowered for marker in (
                    "install_failed_update_incompatible",
                    "signature mismatch",
                    "signatures do not match",
                ))
                if (
                    (result.returncode != 0 or "success" not in lowered)
                    and signature_conflict
                ):
                    engine.statusChanged.emit(
                        "جاري استبدال إصدار مساعد Shizuku القديم لإضافة Red Dead فقط..."
                    )
                    removed = adb._run(
                        ["-s", str(device), "uninstall", helper_package],
                        timeout=120,
                    )
                    removed_text = (
                        str(removed.stdout or "").strip()
                        + "\n"
                        + str(removed.stderr or "").strip()
                    ).strip()
                    if removed.returncode != 0 and "success" not in removed_text.casefold():
                        raise RuntimeError(
                            "تعذر استبدال مساعد Shizuku لتثبيت Red Dead: "
                            + (removed_text or "uninstall failed")
                        )
                    result, output, lowered = install_helper()

                if result.returncode != 0 or "success" not in lowered:
                    raise RuntimeError(
                        "تعذر تحديث مساعد Shizuku لإضافة تثبيت Red Dead: "
                        + (output or "install failed")
                    )

                verify = adb._run(
                    ["-s", str(device), "shell", "dumpsys", "package", helper_package],
                    timeout=25,
                )
                verified_text = str(verify.stdout or "") + "\n" + str(verify.stderr or "")
                verified_match = re.search(r"\bversionCode=(\d+)", verified_text)
                verified_code = int(verified_match.group(1)) if verified_match else 0
                if verified_code < 21:
                    raise RuntimeError(
                        "لم يتم تأكيد تحديث مساعد Shizuku إلى إصدار Red Dead RPC 1.7.5."
                    )

            if engine._cancel_event.is_set():
                raise RuntimeError("تم إلغاء تجهيز Shizuku لتثبيت Red Dead.")

            # Existing ADBEngine Shizuku setup is reused unchanged.
            # Its generic package-presence gate sees v1.7.5 already installed.
            adb.prepare_shizuku_bridge(
                device,
                str(shizuku_apk),
                str(helper_apk),
                str(session_token),
                str(package_name),
                str(destination),
            )
        except Exception as exc:
            print("RED DEAD SHIZUKU PREPARATION FAILED:", device, exc)
            print("RED DEAD SHIZUKU PREPARATION TRACEBACK:", traceback.format_exc())
            engine.finished.emit(False, str(exc))

    threading.Thread(
        target=worker,
        name="KafiaNet-RedDead-Shizuku-Prepare-" + str(device),
        daemon=True,
    ).start()


def run_red_dead_shizuku_install(
    *,
    engine,
    device: str,
    apk_path: str,
    install_type: str,
    package_name: str,
    install_id: str,
    port: int,
    token: str,
    sync_enabled: bool = False,
) -> None:
    """Install Red Dead through the existing helper's Shizuku package-manager RPC."""
    adb = _RedDeadAdbFacade(engine)
    stage_root = "/data/local/tmp/cnplayhub_install/" + str(install_id)
    stage_created = False
    success = False
    message = ""
    temporary = tempfile.TemporaryDirectory(prefix="kafianet_red_dead_")
    try:
        if not port or not token:
            raise ValueError("Red Dead Shizuku session is not ready.")
        if not re.fullmatch(r"[a-fA-F0-9]{24}", str(install_id or "")):
            raise ValueError("Invalid Red Dead install session id.")

        # Re-check compatibility before pulling an installed APK or staging/pushing game files.
        profile, install_mode = _preflight_red_dead_device(adb, str(device))

        if install_mode == "original":
            engine.statusChanged.emit(
                "الشريحة مدرجة رسميًا لدى Rockstar والمنصة ARM64/API مؤهلة؛ "
                "سيُثبت APK الأصلي فقط دون تعديل Turnip."
            )
        else:
            support_labels = {
                "mesa_upstream_device_entry_unvalidated": "Mesa A6xx؛ إدخال يحتاج اختبارًا عتاديًا",
                "mesa_upstream_adreno_6xx": "Mesa Turnip A6xx",
                "mesa_upstream_adreno_7xx": "Mesa Turnip A7xx",
                "community_experimental": "مسار تجريبي من Banners-Turnip",
            }
            support_label = support_labels.get(
                profile.support_level,
                "مستوى دعم غير محدد",
            )
            engine.statusChanged.emit(
                "تم التعرف على GPU واختيار مسار Turnip: "
                + str(profile.driver_variant)
                + " ("
                + support_label
                + "). فحص CI لا يضمن تشغيل اللعبة على هذا الهاتف؛ يلزم اختبار فعلي."
            )

        work_root = Path(temporary.name)
        source_path = str(apk_path or "").strip()
        if not source_path or source_path.casefold() in ("installed", "@installed"):
            engine.statusChanged.emit(
                "جاري سحب base.apk وتقسيمات Red Dead المثبتة إلى الكمبيوتر فقط؛ "
                "لن تُسحب ملفات اللعبة أو بياناتها..."
            )
            pulled = pull_installed_red_dead_apks(
                adb,
                str(device),
                work_root / "red_dead_installed_source",
                package_name=RED_DEAD_PACKAGE,
            )
            source_path = pulled.workspace_dir
            engine.statusChanged.emit(
                f"اكتمل سحب {len(pulled.files)} ملف APK إلى الكمبيوتر "
                f"({pulled.total_bytes} bytes) دون لمس بيانات اللعبة."
            )

        if install_mode == "turnip":
            patch_set = prepare_red_dead_turnip_install_set(
                source_path,
                work_root / "red_dead_pc_patch",
                profile,
            )
            if not patch_set.patched:
                raise RuntimeError(
                    "فشل التحقق من تعديل Turnip؛ تم إيقاف التثبيت دون الرجوع إلى APK الأصلية. "
                    + patch_set.reason
                )
            apk_paths = [Path(item) for item in patch_set.apk_paths]
            obb_files = [(name, Path(path)) for name, path in patch_set.obb_files]
            engine.statusChanged.emit(
                "اكتمل بناء Red Dead المعدّلة وتوقيع base/splits والتحقق منها على الكمبيوتر؛ "
                "جاري تجهيزها للإرسال إلى الهاتف..."
            )
        else:
            source_candidate = Path(source_path).expanduser()
            if source_candidate.is_dir():
                apk_paths = [
                    Path(item)
                    for item in list_verified_installed_red_dead_apks(source_candidate)
                ]
                obb_files = []
            else:
                apk_paths, obb_files = _extract_packages(source_path, work_root)

        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت Red Dead.")

        mkdir = adb._run(
            ["-s", str(device), "shell", "mkdir", "-p", stage_root],
            timeout=30,
        )
        if mkdir.returncode != 0:
            detail = str(mkdir.stderr or mkdir.stdout or "").strip()
            raise RuntimeError("تعذر تجهيز ملفات Red Dead المؤقتة: " + detail)
        stage_created = True

        remote_apk_names = [
            _red_dead_install_apk_filename(local, index, len(apk_paths))
            for index, local in enumerate(apk_paths)
        ]
        if len({name.casefold() for name in remote_apk_names}) != len(remote_apk_names):
            raise ValueError("Red Dead APK set contains duplicate package split filenames.")

        remote_apks = []
        for index, (local, safe_name) in enumerate(zip(apk_paths, remote_apk_names), start=1):
            if engine._cancel_event.is_set():
                raise RuntimeError("تم إلغاء تثبيت Red Dead.")
            remote = f"{stage_root}/{safe_name}"
            engine.statusChanged.emit(
                f"جاري إرسال ملفات Red Dead إلى الهاتف ({index}/{len(apk_paths)})..."
            )
            pushed = adb._run_install_command(
                ["-s", str(device), "push", str(local), remote],
                timeout=3600,
            )
            if pushed.returncode != 0:
                detail = (
                    str(pushed.stderr or "").strip()
                    + "\n"
                    + str(pushed.stdout or "").strip()
                ).strip()
                raise RuntimeError(
                    "تعذر إرسال ملف تثبيت Red Dead: " + (detail or local.name)
                )
            remote_apks.append(remote)

        payload = {
            "installId": str(install_id),
            "apkPaths": remote_apks,
            "replace": True,
            "packageName": RED_DEAD_PACKAGE,
        }
        request = urllib.request.Request(
            f"http://127.0.0.1:{int(port)}/red-dead/install",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "X-Kafia-Token": str(token),
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )
        engine.statusChanged.emit(
            "جاري تثبيت Red Dead بواسطة Android Package Manager عبر Shizuku..."
        )
        try:
            with urllib.request.urlopen(request, timeout=3600) as response:
                raw = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Red Dead Shizuku install HTTP {exc.code}: {detail}") from exc

        result = json.loads(raw) if raw else {}
        output = str(result.get("output") or result.get("error") or "").strip()
        if result.get("success") is not True:
            raise RuntimeError(output or "فشل تثبيت Red Dead عبر Shizuku.")

        if obb_files:
            if not package_name:
                raise RuntimeError("تعذر تحديد Package ID الخاص بملفات OBB في Red Dead.")
            obb_root = f"/sdcard/Android/obb/{package_name}"
            mkdir_obb = adb._run(
                ["-s", str(device), "shell", "mkdir", "-p", obb_root],
                timeout=30,
            )
            if mkdir_obb.returncode != 0:
                detail = str(mkdir_obb.stderr or mkdir_obb.stdout or "").strip()
                raise RuntimeError("تم تثبيت Red Dead لكن تعذر تجهيز مجلد OBB: " + detail)
            for original_name, local in obb_files:
                if engine._cancel_event.is_set():
                    raise RuntimeError("تم إلغاء نسخ ملفات OBB الخاصة بـ Red Dead.")
                remote_obb = f"{obb_root}/{original_name}"
                obb_push = (
                    ["-s", str(device), "push", "--sync", str(local), remote_obb]
                    if sync_enabled
                    else ["-s", str(device), "push", str(local), remote_obb]
                )
                pushed = adb._run_install_command(
                    obb_push,
                    timeout=3600,
                )
                if pushed.returncode != 0:
                    detail = (
                        str(pushed.stderr or "").strip()
                        + "\n"
                        + str(pushed.stdout or "").strip()
                    ).strip()
                    raise RuntimeError(
                        "تم تثبيت Red Dead لكن تعذر نسخ ملف OBB: "
                        + (detail or original_name)
                    )

        success = True
        clean_replacement = bool(result.get("cleanInstallPerformed"))
        if clean_replacement:
            engine.statusChanged.emit(
                "تمت إزالة نسخة Red Dead السابقة فقط بسبب تعارض توقيع Netflix، "
                "ثم تثبيت النسخة المعدّلة كتثبيت نظيف."
            )
            message = (
                "تم استبدال نسخة Red Dead السابقة بتثبيت نظيف بسبب اختلاف شهادة التوقيع.\n"
                + (output or "تم تثبيت Red Dead بنجاح عبر Shizuku.")
            )
        else:
            message = output or "تم تثبيت Red Dead بنجاح عبر Shizuku."
        engine.statusChanged.emit("اكتمل تثبيت Red Dead عبر Shizuku.")
    except Exception as exc:
        message = str(exc)
        print("RED DEAD SHIZUKU INSTALL FAILED:", device, message)
        print("RED DEAD SHIZUKU INSTALL TRACEBACK:", traceback.format_exc())
    finally:
        temporary.cleanup()
        if stage_created:
            try:
                adb._run(
                    ["-s", str(device), "shell", "rm", "-rf", stage_root],
                    timeout=30,
                )
            except Exception as cleanup_error:
                print("RED DEAD INSTALL STAGING CLEANUP WARNING:", device, cleanup_error)
        try:
            engine.cleanup_shizuku_bridge(device)
        except Exception as cleanup_error:
            print("RED DEAD SHIZUKU BRIDGE CLEANUP WARNING:", device, cleanup_error)
        engine.finished.emit(success, message)
