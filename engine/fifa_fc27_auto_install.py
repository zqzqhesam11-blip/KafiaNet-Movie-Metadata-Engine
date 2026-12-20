"""Safe CN PlayHub installer for FIFA 16 MOD FC 27 V2.2.

The original APK is never modified. CN PlayHub creates a separate, re-signed
APK whose Fastman92 and EAIO data roots resolve to the target app's protected
files/AndUnpr tree. The RW filesystem keeps its original app-files base so its
internal marker remains discoverable. Its embedded receiver writes
every DATA/OBB file directly into that tree; no Android/data staging or second
promotion pass is used.

No companion Android helper app is installed. The only package installed or
updated on the phone is com.ea.gp.fifaworld1 itself.
"""
from __future__ import annotations

from dataclasses import dataclass
import base64
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import tempfile
import threading
import time
import urllib.request
import zipfile
from typing import Any

from engine.android_game_storage import resolve_android_game_storage_layout
from engine.private_game_transfer import (
    PrivateGameInsufficientStorageError,
    PrivateGameTransferError,
    PrivateGameTransferSession,
)
from engine.gta_iv_auto_install import (
    _SafeGtaIvAdb,
    _require_ok,
    _result_text,
    parse_df_available_bytes,
)


FIFA_FC27_GAME_NAME = "FIFA 16 MOD FC 27 V2.2"
FIFA_FC27_PACKAGE = "com.ea.gp.fifaworld1"
FIFA_FC27_VERSION_CODE = 26
FIFA_FC27_VERSION_NAME = "3.2.113645"
FIFA_FC27_ORIGINAL_PACKAGE = "com.ea.gp.fifaworld"
FIFA_FC27_DATA1_NAME = "com.ea.gp.fifaworld1"
FIFA_FC27_DATA2_NAME = "com.ea.gp.fifaworld"
FIFA_FC27_OBB_NAME = "com.ea.gp.fifaworld"
FIFA_FC27_MIN_ANDROID_API = 19
FIFA_FC27_REQUIRED_FREE_MARGIN = 1024 * 1024 * 1024
_AOSP_TEST_KEY_LOCK = threading.Lock()
FIFA_FC27_APK_PATCH_OFFSET = 0x38304A
FIFA_FC27_APK_OLD_INSTRUCTION = bytes.fromhex("71 00 b2 03 00 00")
FIFA_FC27_APK_NEW_INSTRUCTION_PREFIX = bytes.fromhex("6e 10")  # invoke-virtual {v8}, Context.getFilesDir()
FIFA_FC27_TEST_CERT_SHA256 = "a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc"
FIFA_FC27_TEST_KEY_URL = (
    "https://android.googlesource.com/platform/build/+/refs/heads/main/"
    "target/product/security/testkey.pk8?format=TEXT"
)
FIFA_FC27_TEST_CERT_URL = (
    "https://android.googlesource.com/platform/build/+/refs/heads/main/"
    "target/product/security/testkey.x509.pem?format=TEXT"
)

_FIFA_FC27_STORAGE_LAYOUT = resolve_android_game_storage_layout(
    FIFA_FC27_PACKAGE, "fifa_fc27_private"
)
FIFA_FC27_APP_PRIVATE_ROOT = _FIFA_FC27_STORAGE_LAYOUT.protected_files_root
FIFA_FC27_FINAL_ROOT = _FIFA_FC27_STORAGE_LAYOUT.final_root
FIFA_FC27_FINAL_DATA1 = FIFA_FC27_FINAL_ROOT + "/data/" + FIFA_FC27_DATA1_NAME
FIFA_FC27_FINAL_DATA2 = FIFA_FC27_FINAL_ROOT + "/data/" + FIFA_FC27_DATA2_NAME
FIFA_FC27_FINAL_OBB = FIFA_FC27_FINAL_ROOT + "/obb/" + FIFA_FC27_OBB_NAME

_APK_PACKAGE_RE = re.compile(
    r"package:\s+name='([^']+)'\s+versionCode='(\d+)'(?:\s+versionName='([^']*)')?",
    re.IGNORECASE,
)
_CERT_SHA256_RE = re.compile(
    r"certificate SHA-256 digest:\s*([0-9a-fA-F:]+)",
    re.IGNORECASE,
)
_DUMPSYS_VERSION_CODE_RE = re.compile(r"\bversionCode=(\d+)")
_DUMPSYS_VERSION_NAME_RE = re.compile(r"\bversionName=([^\s]+)")
_DUMPSYS_DATA_DIR_RE = re.compile(r"\bdataDir=([^\s]+)")
_DU_SIZE_RE = re.compile(r"^\s*(\d+)\s+", re.MULTILINE)


@dataclass(frozen=True)
class FifaFc27TreeStats:
    path: str
    file_count: int
    total_bytes: int


@dataclass(frozen=True)
class FifaFc27Sources:
    source_root: str
    apk_path: str
    data1: FifaFc27TreeStats
    data2: FifaFc27TreeStats
    obb: FifaFc27TreeStats

    @property
    def total_files(self) -> int:
        return self.data1.file_count + self.data2.file_count + self.obb.file_count

    @property
    def total_bytes(self) -> int:
        return self.data1.total_bytes + self.data2.total_bytes + self.obb.total_bytes


@dataclass(frozen=True)
class FifaFc27DeviceProfile:
    serial: str
    model: str
    android_api: int
    abi_list: tuple[str, ...]
    free_bytes: int


@dataclass(frozen=True)
class FifaFc27SdkTools:
    sdk_root: str
    build_tools: str
    aapt: str
    zipalign: str
    apksigner: str
    java_home: str
    apktool_jar: str
    receiver_dex: str


def _normalise_sha256(value: str) -> str:
    return re.sub(r"[^0-9a-f]", "", str(value or "").casefold())


def _safe_tree_stats(path: Path, source_root: Path) -> FifaFc27TreeStats:
    raw_path = Path(path)
    if raw_path.is_symlink():
        raise ValueError("مصدر FIFA لا يقبل أن يكون رابطًا رمزيًا: " + str(raw_path))
    resolved = raw_path.resolve(strict=True)
    try:
        resolved.relative_to(source_root)
    except ValueError as exc:
        raise ValueError("مجلد FIFA المحدد خرج من جذر المصدر المسموح.") from exc
    if not resolved.is_dir() or resolved.is_symlink():
        raise ValueError(f"مصدر FIFA ليس مجلدًا عاديًا: {resolved}")

    file_count = 0
    total_bytes = 0
    for current, directory_names, file_names in os.walk(
        resolved, topdown=True, followlinks=False
    ):
        current_path = Path(current)
        for name in list(directory_names):
            child = current_path / name
            if child.is_symlink():
                raise ValueError("مصدر FIFA يحتوي رابطًا رمزيًا؛ أوقفنا النقل: " + str(child))
        for name in file_names:
            item = current_path / name
            try:
                stat_result = item.lstat()
            except OSError as exc:
                raise ValueError(f"تعذرت قراءة ملف FIFA: {item}: {exc}") from exc
            if item.is_symlink() or not item.is_file():
                raise ValueError("مصدر FIFA يحتوي عنصرًا غير عادي: " + str(item))
            file_count += 1
            total_bytes += int(stat_result.st_size)

    if file_count <= 0 or total_bytes <= 0:
        raise ValueError("أحد مجلدات FIFA فارغ؛ لم يبدأ التثبيت: " + str(resolved))
    return FifaFc27TreeStats(str(resolved), file_count, total_bytes)


def resolve_fifa_fc27_sources(source_root: str | Path) -> FifaFc27Sources:
    """Validate the exact DATA 1, DATA 2, OBB and APK layout for FC 27 V2.2."""
    root = Path(source_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("مجلد مصدر FIFA ليس مجلدًا.")

    apk = root / "FC_27_MOBILE.apk"
    data1 = root / FIFA_FC27_DATA1_NAME
    data2 = root / FIFA_FC27_DATA2_NAME
    obb = root / "obb" / FIFA_FC27_OBB_NAME

    for required in (apk, data1, data2, obb):
        if not required.exists():
            raise FileNotFoundError("ملف أو مجلد FC 27 المطلوب غير موجود: " + str(required))

    if not apk.is_file() or apk.is_symlink() or apk.stat().st_size < 10 * 1024 * 1024:
        raise ValueError("ملف FC_27_MOBILE.apk مفقود أو حجمه غير منطقي.")

    if not (data1 / "data").is_dir() or not (data1 / "files").is_dir():
        raise ValueError(
            "DATA 1 لا يطابق البنية المتوقعة؛ يجب أن يحتوي "
            "com.ea.gp.fifaworld1 على data وfiles."
        )
    if not (data2 / "data" / "sceneassets").is_dir():
        raise ValueError(
            "DATA 2 لا يحتوي data/sceneassets داخل com.ea.gp.fifaworld."
        )

    obb_files = {
        item.name.casefold()
        for item in obb.iterdir()
        if item.is_file() and item.suffix.casefold() == ".obb"
    }
    if not any(name.startswith("main.") and name.endswith(".obb") for name in obb_files):
        raise ValueError("مجلد OBB لا يحتوي ملف main.*.obb الخاص بـ FIFA.")
    if not any(name.startswith("patch.") and name.endswith(".obb") for name in obb_files):
        raise ValueError("مجلد OBB لا يحتوي ملف patch.*.obb الخاص بـ FIFA.")

    # The source APK itself must be a readable APK archive before any Android
    # command is started. The package/signature checks are repeated by aapt
    # and apksigner immediately before the install.
    try:
        with zipfile.ZipFile(apk, "r") as archive:
            names = set(archive.namelist())
            missing = sorted({"AndroidManifest.xml", "classes.dex"} - names)
            if missing:
                raise ValueError("APK FIFA ناقص العناصر التالية: " + ", ".join(missing))
            bad_member = archive.testzip()
            if bad_member:
                raise ValueError("APK FIFA تالف داخل ZIP عند: " + bad_member)
    except zipfile.BadZipFile as exc:
        raise ValueError("ملف FC_27_MOBILE.apk ليس أرشيف APK صالحًا.") from exc

    return FifaFc27Sources(
        source_root=str(root),
        apk_path=str(apk.resolve()),
        data1=_safe_tree_stats(data1, root),
        data2=_safe_tree_stats(data2, root),
        obb=_safe_tree_stats(obb, root),
    )


_FIFA_FC27_ALTERED_CONTEXT_SIGNATURE = (
    ".method public getFilesDir()Ljava/io/File;"
)
_FIFA_FC27_SETTINGS_LOADER_SIGNATURE = (
    ".method public static InitializeSettings(Landroid/content/Context;Z)V"
)
_FIFA_FC27_NOMEDIA_METHOD_DESCRIPTOR = "CheckIfDirectoryExists(ZLjava/io/File;ZZ)V"
_FIFA_FC27_UNPROTECTED_ROOT_CALL = (
    "invoke-static {v1, v2}, Lcom/fastman92/main_activity_launcher/Functions;"
    "->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;"
)
_FIFA_FC27_UNPROTECTED_ROOT_METHOD_DESCRIPTOR = "CheckIfDirectoryExists(ZLjava/io/File;ZZ)V"
_FIFA_FC27_NOMEDIA_ANCHOR = "if-eqz p2, :cond_0"
_FIFA_FC27_NOMEDIA_GUARD_INSTRUCTIONS = [
    'const-string v0, "AndUnpr"',
    "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;",
    "invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
    "move-result v0",
    "if-nez v0, :cond_0",
]
_FIFA_FC27_OLD_FILES_DIR_CALL = (
    "invoke-virtual {p0, v0}, "
    "Lcom/fastman92/main_activity_launcher/AlteredContext;"
    "->getExternalFilesDir(Ljava/lang/String;)Ljava/io/File;"
)
_FIFA_FC27_NEW_FILES_DIR_CALL = (
    "invoke-super {p0}, "
    "Landroid/content/ContextWrapper;->getFilesDir()Ljava/io/File;"
)
_FIFA_FC27_OLD_EXTERNAL_ROOT_CALL = (
    "invoke-static {}, Landroid/os/Environment;"
    "->getExternalStorageDirectory()Ljava/io/File;"
)
_FIFA_FC27_NEW_EXTERNAL_ROOT_CALL = (
    "invoke-virtual {p0}, Landroid/content/Context;"
    "->getFilesDir()Ljava/io/File;"
)
_FIFA_FC27_CONTEXT_FILES_DIR_TARGET = (
    "Landroid/content/Context;->getFilesDir()Ljava/io/File;"
)
_FIFA_FC27_STORAGE_INTERNAL_SIGNATURE = (
    ".method public static GetInternalStorageDirectory()Ljava/lang/String;"
)
_FIFA_FC27_STORAGE_HELPER_SIGNATURE = (
    ".method public static GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;"
)
_FIFA_FC27_STORAGE_HELPER_CALL = (
    "invoke-static {v0}, Lcom/ea/EAMIO/StorageDirectory;"
    "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;"
)
_FIFA_FC27_NATIVE_STORAGE_HELPER_CALL = (
    "invoke-static {p0}, Lcom/ea/EAMIO/StorageDirectory;"
    "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;"
)
_FIFA_FC27_NATIVE_GET_FILES_DIR_CALL = (
    "invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;"
)
_FIFA_FC27_EA_STORAGE_ABSOLUTE_PATH_CALL = (
    "invoke-virtual {v0}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;"
)


def _find_fifa_smali_file(decoded_dir: Path, file_name: str) -> Path:
    candidates = sorted(decoded_dir.glob(
        "smali*/com/fastman92/main_activity_launcher/" + file_name
    ))
    if len(candidates) != 1 or not candidates[0].is_file():
        raise ValueError(
            "Apktool must decode exactly one " + file_name
            + " in the Fastman92 launcher package."
        )
    return candidates[0]


def _extract_fifa_smali_method(text: str, signature: str) -> tuple[str, int, int]:
    lines = text.splitlines(keepends=True)
    starts = [
        index for index, line in enumerate(lines)
        if line.strip() == signature
    ]
    if len(starts) != 1:
        raise ValueError(
            "Expected exactly one FIFA smali method: " + signature
        )
    start = starts[0]
    ends = [
        index for index in range(start + 1, len(lines))
        if lines[index].strip() == ".end method"
    ]
    if not ends:
        raise ValueError("FIFA smali method has no .end method: " + signature)
    end = ends[0]
    return "".join(lines[start:end + 1]), start, end


def _fifa_smali_instructions(method_block: str) -> list[str]:
    instructions: list[str] = []
    for raw_line in method_block.splitlines()[1:-1]:
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith("."):
            continue
        instructions.append(line)
    return instructions


def _find_fifa_ea_smali_file(
    decoded_dir: Path,
    package_name: str,
    file_name: str,
) -> Path:
    if package_name not in {"EAMIO", "EAIO", "rwfilesystem"}:
        raise ValueError("Unsupported EA storage package: " + package_name)
    candidates = sorted(decoded_dir.glob(
        "smali*/com/ea/" + package_name + "/" + file_name
    ))
    if len(candidates) != 1 or not candidates[0].is_file():
        raise ValueError(
            "Apktool must decode exactly one com/ea/" + package_name
            + "/" + file_name + " for the FIFA internal-storage patch."
        )
    return candidates[0]


def _rewrite_fifa_fc27_storage_directory(path: Path, *, apply: bool) -> bool:
    """Route EA's internal directory into files/AndUnpr."""
    text = path.read_text(encoding="utf-8")
    helper_starts = [
        index for index, line in enumerate(text.splitlines())
        if line.strip() == _FIFA_FC27_STORAGE_HELPER_SIGNATURE
    ]
    if len(helper_starts) > 1:
        raise ValueError("StorageDirectory contains duplicate private-root helpers.")

    helper_valid = False
    helper_instructions = [
        "invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;",
        "move-result-object v0",
        "new-instance v1, Ljava/io/File;",
        'const-string v2, "AndUnpr"',
        "invoke-direct {v1, v0, v2}, Ljava/io/File;-><init>(Ljava/io/File;Ljava/lang/String;)V",
        "invoke-virtual {v1}, Ljava/io/File;->mkdirs()Z",
        "return-object v1",
    ]
    if helper_starts:
        helper_block, _, _ = _extract_fifa_smali_method(
            text, _FIFA_FC27_STORAGE_HELPER_SIGNATURE
        )
        if (
            not any(line.strip() == ".locals 3" for line in helper_block.splitlines())
            or _fifa_smali_instructions(helper_block) != helper_instructions
        ):
            raise ValueError(
                "StorageDirectory private-root helper differs from the verified "
                "files/AndUnpr implementation."
            )
        helper_valid = True
    elif "GetPrivateStorageDirectory" in text:
        raise ValueError(
            "StorageDirectory contains a partial or unrecognised private-root helper."
        )

    block, start, end = _extract_fifa_smali_method(
        text, _FIFA_FC27_STORAGE_INTERNAL_SIGNATURE
    )
    if not any(line.strip() == ".locals 1" for line in block.splitlines()):
        raise ValueError("StorageDirectory.GetInternalStorageDirectory register layout changed.")

    old = [
        "sget-object v0, Lcom/ea/EAMIO/StorageDirectory;->sActivity:Landroid/app/Activity;",
        "invoke-virtual {v0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;",
        "move-result-object v0",
        _FIFA_FC27_EA_STORAGE_ABSOLUTE_PATH_CALL,
        "move-result-object v0",
        "return-object v0",
    ]
    new = [
        "sget-object v0, Lcom/ea/EAMIO/StorageDirectory;->sActivity:Landroid/app/Activity;",
        _FIFA_FC27_STORAGE_HELPER_CALL,
        "move-result-object v0",
        _FIFA_FC27_EA_STORAGE_ABSOLUTE_PATH_CALL,
        "move-result-object v0",
        "return-object v0",
    ]
    instructions = _fifa_smali_instructions(block)
    if instructions == new:
        if not helper_valid:
            raise ValueError(
                "StorageDirectory points to the private-root helper, but the helper is missing."
            )
        return True
    if instructions != old:
        raise ValueError(
            "StorageDirectory.GetInternalStorageDirectory no longer matches the "
            "verified EA filesDir method; refusing an unsafe patch."
        )
    if not apply:
        return False

    lines = text.splitlines(keepends=True)
    replacement = (
        _FIFA_FC27_STORAGE_INTERNAL_SIGNATURE + "\n"
        "    .locals 1\n"
        "\n"
        "    sget-object v0, Lcom/ea/EAMIO/StorageDirectory;->sActivity:Landroid/app/Activity;\n"
        "\n"
        "    " + _FIFA_FC27_STORAGE_HELPER_CALL + "\n"
        "\n"
        "    move-result-object v0\n"
        "\n"
        "    " + _FIFA_FC27_EA_STORAGE_ABSOLUTE_PATH_CALL + "\n"
        "\n"
        "    move-result-object v0\n"
        "\n"
        "    return-object v0\n"
        ".end method\n"
    )
    lines[start:end + 1] = [replacement]
    updated = "".join(lines)
    if not helper_valid:
        if updated and not updated.endswith("\n"):
            updated += "\n"
        updated += (
            "\n"
            + _FIFA_FC27_STORAGE_HELPER_SIGNATURE + "\n"
            "    .locals 3\n"
            "\n"
            "    invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;\n"
            "\n"
            "    move-result-object v0\n"
            "\n"
            "    new-instance v1, Ljava/io/File;\n"
            "\n"
            '    const-string v2, "AndUnpr"\n'
            "\n"
            "    invoke-direct {v1, v0, v2}, Ljava/io/File;-><init>(Ljava/io/File;Ljava/lang/String;)V\n"
            "\n"
            "    invoke-virtual {v1}, Ljava/io/File;->mkdirs()Z\n"
            "\n"
            "    return-object v1\n"
            ".end method\n"
        )
    path.write_text(updated, encoding="utf-8")
    return True


def _rewrite_fifa_fc27_native_internal_root(
    path: Path,
    *,
    method_signature: str,
    expected_locals: str,
    apply: bool,
) -> bool:
    """Pass files/AndUnpr to EAIO native startup only."""
    text = path.read_text(encoding="utf-8")
    block, start, end = _extract_fifa_smali_method(text, method_signature)
    if not any(line.strip() == expected_locals for line in block.splitlines()):
        raise ValueError(
            method_signature + " register layout changed; refusing to patch the wrong call."
        )

    instructions = _fifa_smali_instructions(block)
    old_indices = [
        index for index, line in enumerate(instructions)
        if line == _FIFA_FC27_NATIVE_GET_FILES_DIR_CALL
    ]
    new_indices = [
        index for index, line in enumerate(instructions)
        if line == _FIFA_FC27_NATIVE_STORAGE_HELPER_CALL
    ]

    def result_register(index: int) -> str | None:
        if index + 1 >= len(instructions):
            return None
        match = re.fullmatch(
            r"move-result-object ([vp][0-9]+)", instructions[index + 1]
        )
        return match.group(1) if match else None

    if len(old_indices) == 0 and len(new_indices) == 1:
        if result_register(new_indices[0]) != "v1":
            raise ValueError(
                method_signature + " private-root helper no longer feeds v1."
            )
        return True

    if len(old_indices) != 1 or len(new_indices) != 0:
        raise ValueError(
            method_signature + " has an unexpected filesDir/private-root call count."
        )
    old_index = old_indices[0]
    if result_register(old_index) != "v1":
        raise ValueError(
            method_signature + " filesDir result no longer feeds v1."
        )
    if not apply:
        return False

    lines = text.splitlines(keepends=True)
    method_lines = lines[start:end + 1]
    raw_indices = [
        index for index, line in enumerate(method_lines)
        if line.split("#", 1)[0].strip() == _FIFA_FC27_NATIVE_GET_FILES_DIR_CALL
    ]
    if len(raw_indices) != 1:
        raise ValueError(
            method_signature + " could not uniquely locate its internal filesDir call."
        )
    line_index = raw_indices[0]
    indent = method_lines[line_index][
        :len(method_lines[line_index]) - len(method_lines[line_index].lstrip())
    ]
    method_lines[line_index] = indent + _FIFA_FC27_NATIVE_STORAGE_HELPER_CALL + "\n"
    lines[start:end + 1] = method_lines
    path.write_text("".join(lines), encoding="utf-8")
    return True



def _verify_fifa_fc27_rwfilesystem_base(path: Path) -> bool:
    """Keep RW filesystem's marker/cache base at the package files directory."""
    text = path.read_text(encoding="utf-8")
    block, _, _ = _extract_fifa_smali_method(
        text, ".method public static Startup(Landroid/app/Activity;)V"
    )
    if not any(line.strip() == ".locals 5" for line in block.splitlines()):
        raise ValueError("rwfilesystem.Startup register layout changed.")
    instructions = _fifa_smali_instructions(block)
    old_indices = [
        index for index, line in enumerate(instructions)
        if line == _FIFA_FC27_NATIVE_GET_FILES_DIR_CALL
    ]
    private_indices = [
        index for index, line in enumerate(instructions)
        if line == _FIFA_FC27_NATIVE_STORAGE_HELPER_CALL
    ]
    if len(old_indices) != 1 or private_indices:
        raise ValueError(
            "rwfilesystem.Startup must keep Activity.getFilesDir() for "
            "rwfsmarker.dat; refusing to move its internal marker root."
        )
    if old_indices[0] + 1 >= len(instructions):
        raise ValueError("rwfilesystem.Startup getFilesDir result is missing.")
    result = re.fullmatch(
        r"move-result-object ([vp][0-9]+)", instructions[old_indices[0] + 1]
    )
    if not result or result.group(1) != "v1":
        raise ValueError(
            "rwfilesystem.Startup getFilesDir result no longer feeds v1."
        )
    return True


def _rewrite_fifa_fc27_altered_context(path: Path, *, apply: bool) -> bool:
    text = path.read_text(encoding="utf-8")
    block, start, end = _extract_fifa_smali_method(
        text, _FIFA_FC27_ALTERED_CONTEXT_SIGNATURE
    )
    instructions = _fifa_smali_instructions(block)
    old = [
        "const/4 v0, 0x0",
        _FIFA_FC27_OLD_FILES_DIR_CALL,
        "move-result-object v0",
        "return-object v0",
    ]
    new = [
        _FIFA_FC27_NEW_FILES_DIR_CALL,
        "move-result-object v0",
        "return-object v0",
    ]
    if not any(line.strip() == ".locals 1" for line in block.splitlines()):
        raise ValueError("AlteredContext.getFilesDir register layout changed.")
    if instructions == new:
        return True
    if instructions != old:
        raise ValueError(
            "AlteredContext.getFilesDir no longer matches the verified "
            "external-files override; refusing an unsafe patch."
        )
    if apply:
        lines = text.splitlines(keepends=True)
        replacement = (
            ".method public getFilesDir()Ljava/io/File;\n"
            "    .locals 1\n"
            "\n"
            "    invoke-super {p0}, "
            "Landroid/content/ContextWrapper;->getFilesDir()Ljava/io/File;\n"
            "\n"
            "    move-result-object v0\n"
            "\n"
            "    return-object v0\n"
            ".end method\n"
        )
        lines[start:end + 1] = [replacement]
        path.write_text("".join(lines), encoding="utf-8")
    return True


def _rewrite_fifa_fc27_settings_loader(path: Path, *, apply: bool) -> bool:
    text = path.read_text(encoding="utf-8")
    block, start, end = _extract_fifa_smali_method(
        text, _FIFA_FC27_SETTINGS_LOADER_SIGNATURE
    )
    if not any(line.strip() == ".locals 8" for line in block.splitlines()):
        raise ValueError(
            "SettingsLoader.InitializeSettings register layout changed; "
            "the Context parameter is no longer guaranteed to use v8/p0."
        )
    instructions = _fifa_smali_instructions(block)
    old_indices = [
        index for index, line in enumerate(instructions)
        if line == _FIFA_FC27_OLD_EXTERNAL_ROOT_CALL
    ]
    context_files_dir_indices = [
        index for index, line in enumerate(instructions)
        if (
            line.startswith("invoke-virtual {")
            and _FIFA_FC27_CONTEXT_FILES_DIR_TARGET in line
        )
    ]

    def result_register(index: int) -> str | None:
        if index + 1 >= len(instructions):
            return None
        match = re.fullmatch(
            r"move-result-object ([vp][0-9]+)", instructions[index + 1]
        )
        return match.group(1) if match else None

    if len(old_indices) == 1:
        old_index = old_indices[0]
        if result_register(old_index) != "v1":
            raise ValueError(
                "SettingsLoader.InitializeSettings root call no longer feeds v1."
            )
        # This game version already has a separate Context.getFilesDir() call
        # in its non-activity branch; it must continue feeding v5 untouched.
        if (
            len(context_files_dir_indices) != 1
            or result_register(context_files_dir_indices[0]) != "v5"
        ):
            raise ValueError(
                "SettingsLoader.InitializeSettings existing filesDir branch "
                "changed; refusing to patch an unrecognised method layout."
            )
        if not apply:
            return False
        lines = text.splitlines(keepends=True)
        method_lines = lines[start:end + 1]
        matches = [
            index for index, line in enumerate(method_lines)
            if line.strip() == _FIFA_FC27_OLD_EXTERNAL_ROOT_CALL
        ]
        if len(matches) != 1:
            raise ValueError(
                "Could not uniquely locate the original settings root call."
            )
        line_index = matches[0]
        indent = method_lines[line_index][:len(method_lines[line_index]) -
                                           len(method_lines[line_index].lstrip())]
        method_lines[line_index] = (
            indent + _FIFA_FC27_NEW_EXTERNAL_ROOT_CALL + "\n"
        )
        lines[start:end + 1] = method_lines
        path.write_text("".join(lines), encoding="utf-8")
        return True

    if len(old_indices) == 0:
        if len(context_files_dir_indices) != 2:
            raise ValueError(
                "SettingsLoader.InitializeSettings must contain the patched "
                "v1 root call and the original v5 branch call exactly once."
            )
        result_registers = {
            result_register(index) for index in context_files_dir_indices
        }
        if result_registers != {"v1", "v5"}:
            raise ValueError(
                "SettingsLoader.InitializeSettings filesDir calls no longer "
                "feed the verified v1/v5 result registers."
            )
        return True

    raise ValueError(
        "SettingsLoader.InitializeSettings has an unexpected external "
        "storage root call count; refusing to patch the wrong method."
    )


def _rewrite_fifa_fc27_nomedia_guard(path: Path, *, apply: bool) -> bool:
    """Skip only the optional synchronous .nomedia check in AndUnpr mode."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    starts = [
        index for index, line in enumerate(lines)
        if (
            line.strip().startswith(".method ")
            and _FIFA_FC27_NOMEDIA_METHOD_DESCRIPTOR in line.strip()
        )
    ]
    if len(starts) != 1:
        raise ValueError(
            "Expected exactly one Fastman92 CheckIfDirectoryExists method."
        )
    start = starts[0]
    ends = [
        index for index in range(start + 1, len(lines))
        if lines[index].strip() == ".end method"
    ]
    if not ends:
        raise ValueError("CheckIfDirectoryExists has no .end method.")
    end = ends[0]
    block = "".join(lines[start:end + 1])
    if not any(line.strip() == ".locals 9" for line in block.splitlines()):
        raise ValueError(
            "CheckIfDirectoryExists register layout changed; "
            "the AndUnpr guard cannot safely use v0/v1."
        )
    if sum(1 for line in block.splitlines() if line.strip() == ":cond_0") != 1:
        raise ValueError(
            "CheckIfDirectoryExists no longer has one verified :cond_0 target."
        )

    instructions = _fifa_smali_instructions(block)
    anchor_indices = [
        index for index, instruction in enumerate(instructions)
        if instruction == _FIFA_FC27_NOMEDIA_ANCHOR
    ]
    if len(anchor_indices) != 1:
        raise ValueError(
            "CheckIfDirectoryExists no longer has one verified .nomedia gate."
        )
    anchor_index = anchor_indices[0]
    guard = _FIFA_FC27_NOMEDIA_GUARD_INSTRUCTIONS
    guard_positions = [
        index for index in range(len(instructions) - len(guard) + 1)
        if instructions[index:index + len(guard)] == guard
    ]
    if guard_positions == [anchor_index + 1]:
        return True
    if guard_positions:
        raise ValueError(
            "An AndUnpr .nomedia guard exists in an unexpected location; "
            "refusing to duplicate or move it."
        )
    if not apply:
        return False

    method_lines = lines[start:end + 1]
    raw_anchor_indices = [
        index for index, line in enumerate(method_lines)
        if line.split("#", 1)[0].strip() == _FIFA_FC27_NOMEDIA_ANCHOR
    ]
    if len(raw_anchor_indices) != 1:
        raise ValueError("Could not uniquely locate the .nomedia gate line.")
    anchor_line_index = raw_anchor_indices[0]
    indent = method_lines[anchor_line_index][
        :len(method_lines[anchor_line_index])
        - len(method_lines[anchor_line_index].lstrip())
    ]
    newline = "\r\n" if "\r\n" in text else "\n"
    injected = [
        indent + "# AndUnpr does not need this optional marker; avoid blocking the UI on shared-storage FUSE.\n",
        indent + 'const-string v0, "AndUnpr"\n',
        indent + "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;\n",
        indent + "invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z\n",
        indent + "move-result v0\n",
        indent + "if-nez v0, :cond_0\n",
    ]
    if newline != "\n":
        injected = [line.replace("\n", newline) for line in injected]
    method_lines[anchor_line_index + 1:anchor_line_index + 1] = injected
    lines[start:end + 1] = method_lines
    path.write_text("".join(lines), encoding="utf-8")
    return True



def _rewrite_fifa_fc27_private_andunpr_root(path: Path, *, apply: bool) -> bool:
    """Keep Fastman92's generated AndUnpr directory under files/AndUnpr.

    InitializeSettings already points Settings.ExternalStorageDirectory at
    Context.getFilesDir(). This changes only the root-creation lookup from
    the public external path (false) to that private base (true).
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    starts = [
        index for index, line in enumerate(lines)
        if (
            line.strip().startswith(".method ")
            and _FIFA_FC27_UNPROTECTED_ROOT_METHOD_DESCRIPTOR in line.strip()
        )
    ]
    if len(starts) != 1:
        raise ValueError(
            "Expected exactly one Fastman92 CheckIfDirectoryExists method "
            "for the private AndUnpr root."
        )
    start = starts[0]
    ends = [
        index for index in range(start + 1, len(lines))
        if lines[index].strip() == ".end method"
    ]
    if not ends:
        raise ValueError("CheckIfDirectoryExists has no .end method.")
    end = ends[0]
    block = "".join(lines[start:end + 1])
    if not any(line.strip() == ".locals 9" for line in block.splitlines()):
        raise ValueError(
            "CheckIfDirectoryExists register layout changed; "
            "refusing to redirect an unknown root."
        )

    instructions = _fifa_smali_instructions(block)
    old_pattern = [
        "invoke-virtual {p1}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;",
        "move-result-object v1",
        "const/4 v2, 0x0",
        _FIFA_FC27_UNPROTECTED_ROOT_CALL,
        "move-result-object v1",
    ]
    new_pattern = [
        "invoke-virtual {p1}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;",
        "move-result-object v1",
        "const/4 v2, 0x1",
        _FIFA_FC27_UNPROTECTED_ROOT_CALL,
        "move-result-object v1",
    ]

    def positions(pattern: list[str]) -> list[int]:
        return [
            index for index in range(len(instructions) - len(pattern) + 1)
            if instructions[index:index + len(pattern)] == pattern
        ]

    old_positions = positions(old_pattern)
    new_positions = positions(new_pattern)
    if not old_positions and len(new_positions) == 1:
        return True
    if len(old_positions) != 1 or new_positions:
        raise ValueError(
            "CheckIfDirectoryExists AndUnpr root lookup changed or is duplicated; "
            "refusing to leave or create a shared-storage root."
        )
    if not apply:
        return False

    method_lines = lines[start:end + 1]
    raw_instruction_indices = [
        index for index in range(1, len(method_lines) - 1)
        if (
            method_lines[index].split("#", 1)[0].strip()
            and not method_lines[index].split("#", 1)[0].strip().startswith(".")
        )
    ]
    constant_instruction_index = raw_instruction_indices[old_positions[0] + 2]
    original_line = method_lines[constant_instruction_index]
    newline = "\r\n" if original_line.endswith("\r\n") else "\n"
    indent = original_line[:len(original_line) - len(original_line.lstrip())]
    method_lines[constant_instruction_index] = (
        indent + "const/4 v2, 0x1" + newline
    )
    lines[start:end + 1] = method_lines
    path.write_text("".join(lines), encoding="utf-8")
    return True


def _fifa_fc27_smali_is_patched(decoded_dir: Path) -> bool:
    try:
        altered_context = _find_fifa_smali_file(
            decoded_dir, "AlteredContext.smali"
        )
        settings_loader = _find_fifa_smali_file(
            decoded_dir, "SettingsLoader.smali"
        )
        storage_directory = _find_fifa_ea_smali_file(
            decoded_dir, "EAMIO", "StorageDirectory.smali"
        )
        eaio = _find_fifa_ea_smali_file(decoded_dir, "EAIO", "EAIO.smali")
        rwfilesystem = _find_fifa_ea_smali_file(
            decoded_dir, "rwfilesystem", "rwfilesystem.smali"
        )
        return (
            _rewrite_fifa_fc27_altered_context(altered_context, apply=False)
            and _rewrite_fifa_fc27_settings_loader(settings_loader, apply=False)
            and _rewrite_fifa_fc27_nomedia_guard(settings_loader, apply=False)
            and _rewrite_fifa_fc27_private_andunpr_root(settings_loader, apply=False)
            and _rewrite_fifa_fc27_storage_directory(storage_directory, apply=False)
            and _rewrite_fifa_fc27_native_internal_root(
                eaio,
                method_signature=".method public static Startup(Landroid/app/Activity;)V",
                expected_locals=".locals 4",
                apply=False,
            )
            and _verify_fifa_fc27_rwfilesystem_base(rwfilesystem)
        )
    except (OSError, ValueError):
        return False


def _patch_fifa_fc27_smali(decoded_dir: Path) -> None:
    altered_context = _find_fifa_smali_file(
        decoded_dir, "AlteredContext.smali"
    )
    settings_loader = _find_fifa_smali_file(
        decoded_dir, "SettingsLoader.smali"
    )
    storage_directory = _find_fifa_ea_smali_file(
        decoded_dir, "EAMIO", "StorageDirectory.smali"
    )
    eaio = _find_fifa_ea_smali_file(decoded_dir, "EAIO", "EAIO.smali")
    rwfilesystem = _find_fifa_ea_smali_file(
        decoded_dir, "rwfilesystem", "rwfilesystem.smali"
    )
    _rewrite_fifa_fc27_altered_context(altered_context, apply=True)
    _rewrite_fifa_fc27_settings_loader(settings_loader, apply=True)
    _rewrite_fifa_fc27_nomedia_guard(settings_loader, apply=True)
    _rewrite_fifa_fc27_private_andunpr_root(settings_loader, apply=True)
    _rewrite_fifa_fc27_storage_directory(storage_directory, apply=True)
    _rewrite_fifa_fc27_native_internal_root(
        eaio,
        method_signature=".method public static Startup(Landroid/app/Activity;)V",
        expected_locals=".locals 4",
        apply=True,
    )
    _verify_fifa_fc27_rwfilesystem_base(rwfilesystem)
    if not _fifa_fc27_smali_is_patched(decoded_dir):
        raise ValueError(
            "FIFA Fastman92 private AndUnpr root, EAIO private root, rwfilesystem marker base and .nomedia verification failed."
        )


def _is_dex_root_patched(
    apk_path: Path,
    tools: FifaFc27SdkTools,
) -> bool:
    """Verify Fastman92, EAIO and rwfilesystem private-root edits in the actual APK."""
    try:
        with zipfile.ZipFile(apk_path, "r") as archive:
            names = set(archive.namelist())
            if "classes.dex" not in names or "classes3.dex" not in names:
                return False
            receiver_dex = archive.read("classes3.dex")
            if not receiver_dex.startswith(b"dex\n"):
                return False
        with tempfile.TemporaryDirectory(
            prefix="cnplayhub_fc27_verify_"
        ) as temporary:
            root = Path(temporary)
            ascii_apk = root / "fifa_verify.apk"
            decoded_dir = root / "decoded"
            shutil.copy2(apk_path, ascii_apk)
            java = Path(tools.java_home) / "bin" / "java.exe"
            _run_checked_tool(
                tools,
                str(java),
                [
                    "-jar", tools.apktool_jar,
                    "d", "-f",
                    "-o", str(decoded_dir),
                    str(ascii_apk),
                ],
                timeout=600,
            )
            return _fifa_fc27_smali_is_patched(decoded_dir)
    except Exception:
        return False


def _windows_hidden_flags() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _run_android_tool(
    executable: str | Path,
    arguments: list[str],
    *,
    env: dict[str, str],
    timeout: int = 300,
) -> subprocess.CompletedProcess:
    command = [str(executable), *(str(value) for value in arguments)]
    if Path(executable).suffix.casefold() == ".bat":
        # apksigner is distributed as a .bat wrapper. Use cmd.exe only for
        # that SDK-owned script; all APK and ADB paths remain separate args.
        command_line = "call " + subprocess.list2cmdline(command)
        return subprocess.run(
            command_line,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=True,
            env=env,
            creationflags=_windows_hidden_flags(),
            check=False,
        )
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
        env=env,
        creationflags=_windows_hidden_flags(),
        check=False,
    )


def _find_java_home() -> Path:
    candidates: list[Path] = []
    configured = os.environ.get("JAVA_HOME")
    if configured:
        candidates.append(Path(configured))
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    candidates.extend([
        program_files / "Android" / "Android Studio" / "jbr",
        program_files / "Android" / "Android Studio" / "jre",
        Path.home() / ".jdks",
    ])
    for candidate in candidates:
        java = candidate / "bin" / "java.exe"
        if java.is_file():
            return candidate
    java_on_path = shutil.which("java")
    if java_on_path:
        return Path(java_on_path).resolve().parent.parent
    raise FileNotFoundError(
        "تعذر العثور على Java المرفق مع Android Studio؛ يلزم Java لتوقيع APK FIFA المعدّل."
    )


def _find_android_sdk_tools() -> FifaFc27SdkTools:
    """Prefer the verified Android/Apktool/JRE bundle shipped with CN PlayHub."""
    executable_dir = Path(sys.executable).resolve().parent
    module_root = Path(__file__).resolve().parent.parent
    support_roots = [
        module_root / "android_support",
        module_root / "build" / "android_support",
        executable_dir / "_internal" / "android_support",
        executable_dir / "android_support",
    ]

    support = next(
        (
            item for item in support_roots
            if (item / "private_game_receiver" / "classes.dex").is_file()
            and (item / "red_dead_turnip" / "tools" / "apktool_3.0.3.jar").is_file()
            and (item / "red_dead_turnip" / "tools" / "jre" / "bin" / "java.exe").is_file()
        ),
        None,
    )
    if support is None:
        raise FileNotFoundError(
            "حزمة بناء استقبال الألعاب الخاصة ناقصة؛ يلزم classes.dex وApktool 3.0.3 وJRE المرفق."
        )

    tools_root = support / "red_dead_turnip" / "tools"
    bundled_build_tools = tools_root / "android-build-tools"
    roots: list[tuple[Path, Path]] = []
    if bundled_build_tools.is_dir():
        roots.append((support, bundled_build_tools))

    local_app_data = Path(
        os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    )
    sdk_roots: list[Path] = []
    for variable in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        value = os.environ.get(variable)
        if value:
            sdk_roots.append(Path(value))
    sdk_roots.append(local_app_data / "Android" / "Sdk")

    def version_key(path: Path) -> tuple[int, ...]:
        values = re.findall(r"\d+", path.name)
        return tuple(int(value) for value in values) if values else (0,)

    for sdk_root in dict.fromkeys(sdk_roots):
        build_tools = sdk_root / "build-tools"
        if not build_tools.is_dir():
            continue
        versions = sorted(
            (item for item in build_tools.iterdir() if item.is_dir()),
            key=version_key,
            reverse=True,
        )
        roots.extend((sdk_root, item) for item in versions)

    for sdk_root, version in roots:
        aapt = version / "aapt.exe"
        zipalign = version / "zipalign.exe"
        apksigner = version / "apksigner.bat"
        if aapt.is_file() and zipalign.is_file() and apksigner.is_file():
            java_home = tools_root / "jre"
            return FifaFc27SdkTools(
                sdk_root=str(sdk_root),
                build_tools=str(version),
                aapt=str(aapt),
                zipalign=str(zipalign),
                apksigner=str(apksigner),
                java_home=str(java_home),
                apktool_jar=str(tools_root / "apktool_3.0.3.jar"),
                receiver_dex=str(support / "private_game_receiver" / "classes.dex"),
            )
    raise FileNotFoundError(
        "أدوات Android Build Tools غير مكتملة؛ يلزم aapt وzipalign وapksigner المرفقة أو في SDK."
    )


def _tool_environment(tools: FifaFc27SdkTools) -> dict[str, str]:
    environment = os.environ.copy()
    environment["JAVA_HOME"] = tools.java_home
    environment["PATH"] = str(Path(tools.java_home) / "bin") + os.pathsep + environment.get("PATH", "")
    return environment


def _run_checked_tool(
    tools: FifaFc27SdkTools,
    executable: str,
    arguments: list[str],
    *,
    timeout: int = 300,
) -> str:
    result = _run_android_tool(
        executable,
        arguments,
        env=_tool_environment(tools),
        timeout=timeout,
    )
    output = "\n".join(
        value.strip()
        for value in (result.stdout, result.stderr)
        if str(value or "").strip()
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"فشل Android SDK tool ({Path(executable).name}): "
            + (output or f"exit={result.returncode}")
        )
    return output


def _extract_signer_sha256(output: str) -> str:
    match = _CERT_SHA256_RE.search(str(output or ""))
    if not match:
        raise ValueError("تعذر استخراج شهادة توقيع APK من apksigner.")
    return _normalise_sha256(match.group(1))


def _verify_apk_signature(apk: Path, tools: FifaFc27SdkTools) -> str:
    output = _run_checked_tool(
        tools,
        tools.apksigner,
        ["verify", "--verbose", "--print-certs", str(apk)],
        timeout=180,
    )
    digest = _extract_signer_sha256(output)
    if digest != FIFA_FC27_TEST_CERT_SHA256:
        raise ValueError(
            "شهادة APK ليست شهادة Android الاختبارية المطابقة لنسخة FC 27 الأصلية؛ "
            "لن نثبت تحديثًا بتوقيع مختلف."
        )
    return digest


def _verify_apk_identity(apk: Path, tools: FifaFc27SdkTools) -> None:
    output = _run_checked_tool(
        tools,
        tools.aapt,
        ["dump", "badging", str(apk)],
        timeout=90,
    )
    match = _APK_PACKAGE_RE.search(output)
    if not match:
        raise ValueError("تعذر قراءة Package ID وإصدار APK FIFA.")
    package_name, version_code, version_name = match.groups()
    if (
        package_name != FIFA_FC27_PACKAGE
        or int(version_code) != FIFA_FC27_VERSION_CODE
        or version_name != FIFA_FC27_VERSION_NAME
    ):
        raise ValueError(
            "هوية APK غير مطابقة لهذه النسخة: "
            f"{package_name} / {version_code} / {version_name}."
        )


def _ensure_aosp_test_key(tools: FifaFc27SdkTools) -> tuple[Path, Path]:
    """Serialize the shared signing-key cache across concurrent phone installs."""
    with _AOSP_TEST_KEY_LOCK:
        return _ensure_aosp_test_key_serialized(tools)


def _ensure_aosp_test_key_serialized(tools: FifaFc27SdkTools) -> tuple[Path, Path]:
    """Cache the public AOSP test key locally; accept it only by certificate pin."""
    local_app_data = Path(
        os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    )
    key_dir = local_app_data / "CNPlayHub" / "android-test-signing"
    key_dir.mkdir(parents=True, exist_ok=True)
    private_key = key_dir / "aosp-testkey.pk8"
    certificate = key_dir / "aosp-testkey.x509.pem"
    keytool = Path(tools.java_home) / "bin" / "keytool.exe"

    def certificate_matches() -> bool:
        if not certificate.is_file() or not private_key.is_file():
            return False
        result = subprocess.run(
            [str(keytool), "-printcert", "-file", str(certificate)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=_windows_hidden_flags(),
            check=False,
        )
        match = re.search(
            r"SHA256:\s*([0-9a-fA-F:]+)",
            str(result.stdout or ""),
            re.IGNORECASE,
        )
        return (
            result.returncode == 0
            and match is not None
            and _normalise_sha256(match.group(1)) == FIFA_FC27_TEST_CERT_SHA256
        )

    if certificate_matches():
        return private_key, certificate

    for path in (private_key, certificate):
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    try:
        with urllib.request.urlopen(FIFA_FC27_TEST_KEY_URL, timeout=45) as response:
            encoded_key = response.read()
        with urllib.request.urlopen(FIFA_FC27_TEST_CERT_URL, timeout=45) as response:
            encoded_cert = response.read()
        decoded_key = base64.b64decode(encoded_key.strip(), validate=True)
        decoded_cert = base64.b64decode(encoded_cert.strip(), validate=True)
        if len(decoded_key) < 512 or b"-----BEGIN CERTIFICATE-----" not in decoded_cert:
            raise ValueError("ملفات مفتاح Android الاختباري المستلمة غير مكتملة.")
        temporary_key = private_key.with_suffix(".pk8.tmp")
        temporary_cert = certificate.with_suffix(".pem.tmp")
        temporary_key.write_bytes(decoded_key)
        temporary_cert.write_bytes(decoded_cert)
        temporary_key.replace(private_key)
        temporary_cert.replace(certificate)
    except Exception as exc:
        raise RuntimeError(
            "تعذر جلب مفتاح Android الاختباري المنشور رسميًا؛ "
            "لم نغيّر APK الأصلي ولم نثبت أي ملف."
        ) from exc

    if not certificate_matches():
        raise ValueError(
            "بصمة شهادة Android الاختبارية التي تم تنزيلها لا تطابق APK الأصلي."
        )
    return private_key, certificate


def _ensure_fifa_private_receiver_manifest(manifest_path: Path) -> None:
    # Apktool's --no-res (-r) option copies AndroidManifest.xml as binary AXML.
    # This function edits decoded XML, so fail with a targeted message if a
    # future invocation accidentally leaves the binary manifest in place.
    manifest_prefix = manifest_path.read_bytes()[:64].lstrip()
    if not manifest_prefix.startswith((b"<?xml", b"<manifest")):
        raise ValueError(
            "Apktool ترك AndroidManifest.xml بصيغته الثنائية؛ "
            "يجب فك ترميز Manifest قبل تعديله (لا تستخدم -r)."
        )

    android_ns = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", android_ns)
    tree = ET.parse(manifest_path)
    root = tree.getroot()
    application = root.find("application")
    if application is None:
        raise ValueError("APK FIFA لا يحتوي عنصر application في Manifest.")

    def android_attr(element, name: str) -> str:
        return str(element.attrib.get("{" + android_ns + "}" + name, ""))

    def set_android_attr(element, name: str, value: str) -> None:
        element.set("{" + android_ns + "}" + name, value)

    permissions = {
        android_attr(item, "name")
        for item in root.findall("uses-permission")
    }
    for permission in (
        "android.permission.INTERNET",
        "android.permission.WAKE_LOCK",
        "android.permission.FOREGROUND_SERVICE",
        "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
    ):
        if permission not in permissions:
            node = ET.SubElement(root, "uses-permission")
            set_android_attr(node, "name", permission)

    metadata = None
    for node in application.findall("meta-data"):
        if android_attr(node, "name") == "com.kafianet.privategame.ROOT":
            metadata = node
            break
    if metadata is None:
        metadata = ET.SubElement(application, "meta-data")
        set_android_attr(metadata, "name", "com.kafianet.privategame.ROOT")
    set_android_attr(metadata, "value", "AndUnpr")

    activity_name = "com.kafianet.privategame.PrivateGameControlActivity"
    activity = next(
        (node for node in application.findall("activity")
         if android_attr(node, "name") == activity_name),
        None,
    )
    if activity is None:
        activity = ET.SubElement(application, "activity")
        set_android_attr(activity, "name", activity_name)
    set_android_attr(activity, "exported", "true")
    set_android_attr(activity, "permission", "android.permission.DUMP")
    set_android_attr(activity, "excludeFromRecents", "true")
    set_android_attr(activity, "noHistory", "true")
    set_android_attr(activity, "theme", "@android:style/Theme.Translucent.NoTitleBar")

    service_name = "com.kafianet.privategame.PrivateGameReceiverService"
    service = next(
        (node for node in application.findall("service")
         if android_attr(node, "name") == service_name),
        None,
    )
    if service is None:
        service = ET.SubElement(application, "service")
        set_android_attr(service, "name", service_name)
    set_android_attr(service, "exported", "false")
    set_android_attr(service, "stopWithTask", "false")
    set_android_attr(service, "foregroundServiceType", "dataSync")

    tree.write(manifest_path, encoding="utf-8", xml_declaration=True)


def _apk_has_private_receiver(apk_path: Path, expected_receiver_dex: bytes | None = None) -> bool:
    try:
        with zipfile.ZipFile(apk_path, "r") as archive:
            names = set(archive.namelist())
            if "classes3.dex" not in names:
                return False
            receiver_dex = archive.read("classes3.dex")
            if not receiver_dex.startswith(b"dex\n"):
                return False
            if expected_receiver_dex is not None and receiver_dex != expected_receiver_dex:
                return False
            manifest = archive.read("AndroidManifest.xml")
        # Apktool compiles XML into binary AXML; component validation is done
        # by aapt in the build pipeline and again after the APK is assembled.
        return bool(manifest) and len(receiver_dex) > 4096
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def patch_fifa_fc27_apk(
    source_apk: str | Path,
    *,
    tools: FifaFc27SdkTools | None = None,
) -> Path:
    """Build a signed FIFA APK with an in-package protected filesDir receiver."""
    source = Path(source_apk).expanduser().resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError("ملف APK FIFA الأصلي غير موجود: " + str(source))
    tools = tools or _find_android_sdk_tools()
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    local_app_data = Path(
        os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
    )
    output_dir = local_app_data / "CNPlayHub" / "FC27"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_apk = output_dir / (
        "FC_27_MOBILE_CNPlayHub_" + source_digest[:12] + ".apk"
    )
    receiver_dex = Path(tools.receiver_dex).read_bytes()
    if len(receiver_dex) < 4096 or not receiver_dex.startswith(b"dex\n"):
        raise ValueError("ملف مستقبل الألعاب المدمج classes.dex مفقود أو تالف.")

    if output_apk.is_file():
        try:
            already_patched = _is_dex_root_patched(output_apk, tools)
            _verify_apk_identity(output_apk, tools)
            _verify_apk_signature(output_apk, tools)
            if already_patched and _apk_has_private_receiver(output_apk, receiver_dex):
                return output_apk
        except Exception:
            pass

    private_key, certificate = _ensure_aosp_test_key(tools)
    environment = _tool_environment(tools)
    java = Path(tools.java_home) / "bin" / "java.exe"

    with tempfile.TemporaryDirectory(prefix="cnplayhub_fc27_") as temporary:
        temporary_root = Path(temporary)
        # Android SDK tools on Windows may reject non-ASCII source paths.
        source_ascii = temporary_root / "FC_27_MOBILE.original.apk"
        shutil.copy2(source, source_ascii)
        if hashlib.sha256(source_ascii.read_bytes()).hexdigest() != source_digest:
            raise RuntimeError("نسخة APK المؤقتة لا تطابق APK المصدر الأصلي.")
        _verify_apk_identity(source_ascii, tools)
        source_signer = _verify_apk_signature(source_ascii, tools)

        decoded_dir = temporary_root / "decoded"
        rebuilt_apk = temporary_root / "FC_27_MOBILE.apktool.apk"
        unsigned_apk = temporary_root / "FC_27_MOBILE_CNPlayHub.unsigned.apk"
        aligned_apk = temporary_root / "FC_27_MOBILE_CNPlayHub.aligned.apk"
        signed_apk = temporary_root / "FC_27_MOBILE_CNPlayHub.signed.apk"

        # Decode DEX to smali so both private-root overrides can be patched safely.
        _run_checked_tool(
            tools,
            str(java),
            [
                "-jar", tools.apktool_jar,
                # Do not pass -r/--no-res: Apktool then copies the binary
                # AndroidManifest.xml unchanged and ElementTree cannot edit it.
                "d", "-f",
                "-o", str(decoded_dir),
                str(source_ascii),
            ],
            timeout=600,
        )
        manifest_path = decoded_dir / "AndroidManifest.xml"
        if not manifest_path.is_file():
            raise RuntimeError("Apktool لم يُخرج AndroidManifest.xml لنسخة FIFA.")
        _ensure_fifa_private_receiver_manifest(manifest_path)
        _patch_fifa_fc27_smali(decoded_dir)

        _run_checked_tool(
            tools,
            str(java),
            ["-jar", tools.apktool_jar, "b", str(decoded_dir), "-o", str(rebuilt_apk)],
            timeout=900,
        )
        if not rebuilt_apk.is_file():
            raise RuntimeError("Apktool لم يُنتج نسخة FIFA بعد إضافة مستقبل التخزين الخاص.")

        try:
            with zipfile.ZipFile(rebuilt_apk, "r") as archive:
                names = archive.namelist()
                if len(names) != len(set(names)):
                    raise ValueError("APK FIFA أعاد أسماء ZIP مكررة بعد فك وإعادة البناء.")
                if "classes.dex" not in names:
                    raise ValueError("APK FIFA المعاد بناؤه لا يحتوي classes.dex.")
                if "classes2.dex" not in names:
                    raise ValueError("APK FIFA الأصلي فقد classes2.dex أثناء إعادة البناء.")
                if "classes3.dex" in names:
                    raise ValueError("APK FIFA المصدر يحتوي classes3.dex محجوزًا لمستقبل CN PlayHub.")
                with zipfile.ZipFile(unsigned_apk, "w") as rebuilt:
                    rebuilt.comment = archive.comment
                    for info in archive.infolist():
                        upper_name = info.filename.upper()
                        if upper_name.startswith("META-INF/") and (
                            upper_name.endswith(".SF")
                            or upper_name.endswith(".RSA")
                            or upper_name.endswith(".DSA")
                            or upper_name.endswith(".EC")
                            or upper_name == "META-INF/MANIFEST.MF"
                        ):
                            continue
                        payload = archive.read(info.filename)
                        rebuilt.writestr(info, payload)
                    rebuilt.writestr(
                        "classes3.dex",
                        receiver_dex,
                        compress_type=zipfile.ZIP_DEFLATED,
                    )
        except zipfile.BadZipFile as exc:
            raise ValueError("APK FIFA المعاد بناؤه ليس أرشيف ZIP صالحًا.") from exc

        with zipfile.ZipFile(unsigned_apk, "r") as rebuilt:
            if rebuilt.testzip():
                raise ValueError("فشل فحص ZIP بعد إضافة مستقبل FIFA الخاص.")
            if rebuilt.read("classes3.dex") != receiver_dex:
                raise ValueError("DEX مستقبل FIFA المدمج لا يطابق النسخة التي بُنيت في CI.")
        if not _is_dex_root_patched(unsigned_apk, tools):
            raise ValueError(
                "FIFA APK failed decoded-smali verification for both private filesDir patches."
            )

        _run_checked_tool(
            tools,
            tools.zipalign,
            ["-P", "16", "-f", "4", str(unsigned_apk), str(aligned_apk)],
            timeout=240,
        )
        _run_checked_tool(
            tools,
            tools.zipalign,
            ["-c", "-P", "16", "4", str(aligned_apk)],
            timeout=120,
        )
        sign_result = _run_android_tool(
            tools.apksigner,
            [
                "sign",
                "--key", str(private_key),
                "--cert", str(certificate),
                "--v1-signing-enabled", "true",
                "--v2-signing-enabled", "true",
                "--v3-signing-enabled", "true",
                "--out", str(signed_apk),
                str(aligned_apk),
            ],
            env=environment,
            timeout=300,
        )
        signing_output = "\n".join(
            value.strip()
            for value in (sign_result.stdout, sign_result.stderr)
            if str(value or "").strip()
        )
        if sign_result.returncode != 0 or not signed_apk.is_file():
            raise RuntimeError(
                "فشل توقيع نسخة FIFA المعدّلة: "
                + (signing_output or f"exit={sign_result.returncode}")
            )

        _verify_apk_identity(signed_apk, tools)
        signed_cert = _verify_apk_signature(signed_apk, tools)
        if signed_cert != source_signer:
            raise ValueError("شهادة النسخة المعدّلة لا تطابق شهادة APK الأصلية.")

        _run_checked_tool(
            tools,
            tools.aapt,
            ["dump", "xmltree", str(signed_apk), "AndroidManifest.xml"],
            timeout=120,
        )
        with zipfile.ZipFile(signed_apk, "r") as signed_archive:
            signed_receiver = signed_archive.read("classes3.dex")
        if (
            not _is_dex_root_patched(signed_apk, tools)
            or signed_receiver != receiver_dex
        ):
            raise ValueError(
                "Signed FIFA APK failed private filesDir or receiver verification."
            )

        # Publish atomically; never expose a half-written APK to a phone worker.
        temporary_output = output_apk.with_name(
            output_apk.name + "." + secrets.token_hex(8) + ".tmp"
        )
        try:
            shutil.copy2(signed_apk, temporary_output)
            _verify_apk_identity(temporary_output, tools)
            _verify_apk_signature(temporary_output, tools)
            if not _apk_has_private_receiver(temporary_output, receiver_dex):
                raise ValueError("فشل التحقق من مستقبل FIFA بعد النشر المؤقت.")
            temporary_output.replace(output_apk)
        finally:
            try:
                temporary_output.unlink()
            except FileNotFoundError:
                pass

    _verify_apk_identity(output_apk, tools)
    _verify_apk_signature(output_apk, tools)
    if not _apk_has_private_receiver(output_apk, receiver_dex):
        raise ValueError("نسخة FIFA المنشورة لا تحتوي مستقبل التخزين الخاص.")
    return output_apk

def classify_fifa_fc27_device(
    *,
    serial: str,
    model: str,
    android_api: int,
    abi_list: tuple[str, ...] | list[str],
    free_bytes: int,
    required_bytes: int,
) -> FifaFc27DeviceProfile:
    abis = tuple(
        dict.fromkeys(
            str(value).strip()
            for value in abi_list
            if str(value).strip()
        )
    )
    if int(android_api) < FIFA_FC27_MIN_ANDROID_API:
        raise ValueError(
            f"APK FC 27 يحتاج Android API {FIFA_FC27_MIN_ANDROID_API} أو أحدث؛ "
            f"الهاتف API {int(android_api)}."
        )
    if "armeabi-v7a" not in abis:
        raise ValueError(
            "تم رفض تثبيت FC 27: APK يحتوي مكتبات armeabi-v7a فقط، "
            "والهاتف لا يعلن دعم هذه المعمارية 32-بت."
        )
    if int(free_bytes) < int(required_bytes):
        raise ValueError(
            "مساحة الهاتف غير كافية لملفات FIFA المستخرجة. "
            f"المتاح {int(free_bytes) / (1024**3):.1f} GiB، "
            f"والمطلوب مع هامش الأمان {int(required_bytes) / (1024**3):.1f} GiB."
        )
    return FifaFc27DeviceProfile(
        serial=str(serial),
        model=str(model or "Android"),
        android_api=int(android_api),
        abi_list=abis,
        free_bytes=int(free_bytes),
    )


def _shell_text(adb: _SafeGtaIvAdb, *arguments: str, timeout: int = 30) -> str:
    result = adb.run(["shell", *(str(value) for value in arguments)], timeout=timeout)
    return _require_ok(result, "فشل تنفيذ أمر ADB على هاتف FIFA")


def _read_fifa_device_profile(
    adb: _SafeGtaIvAdb,
    sources: FifaFc27Sources,
    apk_path: Path,
) -> FifaFc27DeviceProfile:
    try:
        api = int(_shell_text(adb, "getprop", "ro.build.version.sdk").strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("تعذر قراءة Android API من الهاتف.") from exc

    model = _shell_text(adb, "getprop", "ro.product.model").strip() or "Android"
    abi_text = _shell_text(adb, "getprop", "ro.product.cpu.abilist").strip()
    if not abi_text:
        abi_text = ",".join(
            value for value in (
                _shell_text(adb, "getprop", "ro.product.cpu.abi").strip(),
                _shell_text(adb, "getprop", "ro.product.cpu.abilist32").strip(),
            ) if value
        )

    # The final DATA/OBB trees live under filesDir, so preflight the /data
    # partition rather than the public shared-storage mount.
    storage_df = _shell_text(adb, "df", "-k", "/data")
    free_bytes = parse_df_available_bytes(storage_df, "/data")
    required_bytes = sources.total_bytes + int(apk_path.stat().st_size) + FIFA_FC27_REQUIRED_FREE_MARGIN
    return classify_fifa_fc27_device(
        serial=adb.device,
        model=model,
        android_api=api,
        abi_list=tuple(value for value in abi_text.split(",") if value.strip()),
        free_bytes=free_bytes,
        required_bytes=required_bytes,
    )


def _package_status(adb: _SafeGtaIvAdb) -> dict[str, Any]:
    presence = adb.run(["shell", "pm", "path", FIFA_FC27_PACKAGE], timeout=30)
    output = _result_text(presence)
    package_paths = [
        line.split(":", 1)[1].strip()
        for line in str(presence.stdout or "").splitlines()
        if line.strip().startswith("package:")
    ]
    installed = presence.returncode == 0 and bool(package_paths)
    if not installed:
        return {
            "installed": False,
            "base_apk": "",
            "version_code": None,
            "version_name": "",
            "data_dir": "",
        }

    base_apk = next(
        (path for path in package_paths if path.endswith("/base.apk")),
        package_paths[0],
    )
    details = adb.run(["shell", "dumpsys", "package", FIFA_FC27_PACKAGE], timeout=30)
    detail_text = _result_text(details)
    code_match = _DUMPSYS_VERSION_CODE_RE.search(detail_text)
    name_match = _DUMPSYS_VERSION_NAME_RE.search(detail_text)
    data_match = _DUMPSYS_DATA_DIR_RE.search(detail_text)
    return {
        "installed": True,
        "base_apk": base_apk,
        "version_code": int(code_match.group(1)) if code_match else None,
        "version_name": name_match.group(1) if name_match else "",
        "data_dir": data_match.group(1) if data_match else "",
    }


def _pull_installed_base_apk(
    adb: _SafeGtaIvAdb,
    remote_apk: str,
    local_apk: Path,
) -> Path:
    result = adb.run(["pull", remote_apk, str(local_apk)], timeout=180)
    _require_ok(result, "تعذر قراءة APK المثبت للتحقق من التوقيع")
    if not local_apk.is_file() or local_apk.stat().st_size < 10 * 1024 * 1024:
        raise RuntimeError("ملف APK المثبت الذي سُحب من الهاتف ناقص.")
    return local_apk


def _ensure_fifa_apk_installed(
    adb: _SafeGtaIvAdb,
    engine: Any,
    patched_apk: Path,
    tools: FifaFc27SdkTools,
) -> None:
    package = _package_status(adb)
    if package["installed"]:
        version_code = package["version_code"]
        version_name = package["version_name"]
        data_dir = package["data_dir"]
        if version_code is None:
            raise RuntimeError("تعذر تحديد إصدار FIFA المثبت؛ لم نستبدل التطبيق.")
        if version_code > FIFA_FC27_VERSION_CODE:
            raise RuntimeError(
                "نسخة FIFA المثبتة أحدث من FC 27 V2.2؛ أوقفنا العملية لمنع الرجوع إلى إصدار أقدم."
            )
        if version_code == FIFA_FC27_VERSION_CODE and version_name != FIFA_FC27_VERSION_NAME:
            raise RuntimeError(
                "حزمة FIFA المثبتة تحمل versionCode نفسه ولكن versionName مختلف؛ "
                "لم نستبدلها حتى لا نمحو إعدادًا غير متوقع."
            )
        expected_data_dir = "/data/user/0/" + FIFA_FC27_PACKAGE
        if data_dir and data_dir != expected_data_dir:
            raise RuntimeError(
                "مسار بيانات FIFA المثبت غير متوقع؛ أوقفنا التحديث دون تغيير الهاتف: "
                + data_dir
            )

        with tempfile.TemporaryDirectory(prefix="cnplayhub_fc27_installed_") as temporary:
            installed_base = _pull_installed_base_apk(
                adb,
                package["base_apk"],
                Path(temporary) / "installed-base.apk",
            )
            installed_signer = _verify_apk_signature(installed_base, tools)
            if installed_signer != FIFA_FC27_TEST_CERT_SHA256:
                raise RuntimeError(
                    "توقيع FIFA المثبت لا يطابق APK FC 27 المصدر؛ "
                    "لم ننفذ adb install -r ولم نلمس بيانات اللعبة."
                )
            if (
                version_code == FIFA_FC27_VERSION_CODE
                and version_name == FIFA_FC27_VERSION_NAME
                and _is_dex_root_patched(installed_base, tools)
            ):
                engine.statusChanged.emit(
                    "APK FIFA الصحيح مثبت بالفعل ويستخدم جذر التخزين الخاص بالتطبيق؛ لن نعيد تثبيته."
                )
                return

        engine.statusChanged.emit("جاري تحديث FIFA بنفس شهادة التوقيع مع الحفاظ على بيانات التطبيق...")
        install_args = ["install", "-r", str(patched_apk)]
    else:
        engine.statusChanged.emit("جاري تثبيت APK FC 27 المعدّل؛ لن يتم تثبيت تطبيق مساعد...")
        install_args = ["install", str(patched_apk)]

    result = adb.run_long(install_args, timeout=1800)
    output = _result_text(result)
    if result.returncode != 0 or "success" not in output.casefold():
        raise RuntimeError("فشل تثبيت/تحديث FIFA: " + (output or "Android Package Manager لم يؤكد النجاح."))

    verified = _package_status(adb)
    if (
        not verified["installed"]
        or verified["version_code"] != FIFA_FC27_VERSION_CODE
        or verified["version_name"] != FIFA_FC27_VERSION_NAME
    ):
        raise RuntimeError("لم يتم تأكيد Package ID وإصدار FIFA بعد التثبيت.")

    with tempfile.TemporaryDirectory(prefix="cnplayhub_fc27_verify_") as temporary:
        installed_base = _pull_installed_base_apk(
            adb,
            verified["base_apk"],
            Path(temporary) / "installed-base.apk",
        )
        if _verify_apk_signature(installed_base, tools) != FIFA_FC27_TEST_CERT_SHA256:
            raise RuntimeError("التوقيع المثبت بعد التحديث لا يطابق شهادة FC 27.")
        if not _is_dex_root_patched(installed_base, tools):
            raise RuntimeError(
                "نسخة FIFA المثبتة لا تحتوي مستقبل النقل المدمج أو لا تستخدم Context.getFilesDir()."
            )

    engine.statusChanged.emit("تم تأكيد APK FIFA المعدّل وتوقيعه ومسار الحزمة.")


def _tree_summary_matches(
    summary: tuple[int, int] | None,
    local_stats: FifaFc27TreeStats,
) -> bool:
    if summary is None:
        return False
    file_count, total_bytes = summary
    return file_count >= local_stats.file_count and total_bytes >= local_stats.total_bytes


def _private_tree_matches(
    transfer: PrivateGameTransferSession,
    relative_directory: str,
    local_stats: FifaFc27TreeStats,
) -> bool:
    try:
        file_count, total_bytes = transfer.tree_summary(relative_directory)
    except PrivateGameTransferError:
        return False
    # Preserve unrelated pre-existing files; require at least every source file
    # and byte to be present in the target app's protected directory.
    return (
        file_count >= local_stats.file_count
        and total_bytes >= local_stats.total_bytes
    )


def _emit_private_game_progress(
    engine: Any,
    completed_bytes: int,
    total_bytes: int,
    file_index: int,
    file_count: int,
    file_name: str,
) -> None:
    total = max(1, int(total_bytes))
    percent = 5 + int(92 * max(0, min(total, int(completed_bytes))) / total)
    engine.progressChanged.emit(min(97, max(5, percent)), "--", "--")
    engine.statusChanged.emit(
        f"استقبال مباشر داخل FIFA: {file_name} ({file_index}/{file_count})"
    )


def run_fifa_fc27_private_install(
    *,
    engine: Any,
    device: str,
    sources: FifaFc27Sources,
) -> None:
    """Install FIFA and stream all game files directly into its protected filesDir."""
    adb = _SafeGtaIvAdb(engine, str(device))
    success = False
    message = ""
    transfer: PrivateGameTransferSession | None = None
    try:
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت FIFA قبل البدء.")

        # Re-resolve the source on the worker thread; source files remain read-only.
        current_sources = resolve_fifa_fc27_sources(sources.source_root)
        if (
            current_sources.total_files != sources.total_files
            or current_sources.total_bytes != sources.total_bytes
            or current_sources.apk_path != sources.apk_path
        ):
            raise RuntimeError(
                "تغيرت ملفات مصدر FIFA بعد الفحص الأولي؛ أوقفنا العملية وأعد الفحص."
            )
        sources = current_sources

        engine.statusChanged.emit(
            "جاري تجهيز APK FIFA بمستقبل مدمج يكتب داخل التخزين المحمي للتطبيق..."
        )
        tools = _find_android_sdk_tools()
        patched_apk = patch_fifa_fc27_apk(sources.apk_path, tools=tools)

        profile = _read_fifa_device_profile(adb, sources, patched_apk)
        engine.statusChanged.emit(
            "فحص التوافق ناجح: "
            + profile.model
            + f" / Android API {profile.android_api}"
            + " / armeabi-v7a"
            + f" / المساحة الحرة في /data {profile.free_bytes / (1024**3):.1f} GiB."
        )

        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت FIFA قبل تحديث APK.")

        # Same pinned signer permits a safe in-place package update and preserves
        # the app's private data. A signer mismatch is rejected by Package Manager;
        # CN PlayHub never uninstalls FIFA or clears its data.
        _ensure_fifa_apk_installed(adb, engine, patched_apk, tools)
        _require_ok(
            adb.run(["shell", "am", "force-stop", FIFA_FC27_PACKAGE], timeout=30),
            "تعذر إيقاف FIFA قبل بدء الاستقبال داخل filesDir",
        )
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء FIFA بعد تحديث APK وقبل بدء استقبال الملفات.")

        transfer = PrivateGameTransferSession(
            engine=engine,
            adb=adb,
            device=str(device),
            package_id=FIFA_FC27_PACKAGE,
            private_root="AndUnpr",
        )
        health = transfer.start()
        actual_root = str(health.get("root") or "").replace("\\", "/")
        expected_roots = {
            "/data/user/0/" + FIFA_FC27_PACKAGE + "/files/AndUnpr",
            "/data/data/" + FIFA_FC27_PACKAGE + "/files/AndUnpr",
        }
        if actual_root not in expected_roots:
            raise RuntimeError(
                "مستقبل FIFA أكد جذرًا داخليًا غير متوقع؛ لم نرسل أي ملف: "
                + actual_root
            )
        expected_root = actual_root
        engine.statusChanged.emit(
            "مستقبل FIFA جاهز داخل التخزين المحمي. يبدأ الآن استقبال الملفات في وجهاتها النهائية دون مجلد وسيط."
        )

        def progress(done: int, total: int, index: int, count: int, name: str) -> None:
            _emit_private_game_progress(engine, done, total, index, count, name)

        transfer_id = "fc27-" + secrets.token_hex(12)
        total_bytes = sources.total_bytes
        total_files = sources.total_files
        engine.progressChanged.emit(5, "--", "--")
        uploaded_files, planned_files = transfer.upload_trees(
            [
                (sources.data1.path, "data/" + FIFA_FC27_DATA1_NAME),
                (sources.data2.path, "data/" + FIFA_FC27_DATA2_NAME),
                (sources.obb.path, "obb/" + FIFA_FC27_OBB_NAME),
            ],
            progress_callback=progress,
            transfer_id=transfer_id,
            completed_before=0,
            total_bytes=total_bytes,
            file_index_before=0,
            total_file_count=total_files,
        )
        if uploaded_files != total_files or planned_files != total_files:
            raise RuntimeError(
                f"دفعة FIFA لم تتضمن جميع الملفات المطلوبة: {uploaded_files}/{total_files}."
            )
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء استقبال دفعة FIFA؛ الملفات المكتملة تبقى داخل وجهاتها النهائية.")

        # Verify the three destination trees in-place through the receiver that
        # owns the protected directory. No ADB shell reads or promotion copy.
        checks = (
            ("data/" + FIFA_FC27_DATA1_NAME, sources.data1, "DATA 1"),
            ("data/" + FIFA_FC27_DATA2_NAME, sources.data2, "DATA 2"),
            ("obb/" + FIFA_FC27_OBB_NAME, sources.obb, "OBB"),
        )
        for relative, local_stats, label in checks:
            if not _private_tree_matches(transfer, relative, local_stats):
                raise RuntimeError(
                    "استقبل FIFA الملفات داخل التخزين المحمي، لكن تحقق "
                    + label + " من عدد الملفات والحجم لم يكتمل. لم ننقلها إلى مجلد آخر ولم نحذف المصدر."
                )

        engine.progressChanged.emit(100, "--", "0s")
        success = True
        message = (
            "اكتمل تجهيز FIFA 16 MOD FC 27 V2.2. استقبل تطبيق FIFA نفسه "
            "DATA 1 وDATA 2 وOBB مباشرة داخل "
            + expected_root
            + "، وتم التحقق من عدد الملفات وإجمالي أحجامها في وجهاتها النهائية. "
            "لم يُستخدم Android/data أو مجلد استقبال وسيط أو تطبيق مساعد، "
            "ولم تُحذف ملفات المصدر من الكمبيوتر."
        )
        engine.statusChanged.emit(message)
    except PrivateGameInsufficientStorageError as exc:
        message = str(exc)
        engine.statusChanged.emit("توقف استقبال FIFA بسبب المساحة: " + message)
    except Exception as exc:
        message = str(exc)
        engine.statusChanged.emit("توقف تجهيز FIFA: " + message)
    finally:
        if transfer is not None:
            transfer.close()
        engine.finished.emit(success, message)

