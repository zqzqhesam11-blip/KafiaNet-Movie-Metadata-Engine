"""Fast CN PlayHub installer for FIFA (FC Mobile).

Fastman92 and EAIO keep their original shared-storage paths. DATA 1, DATA 2 and
OBB are streamed together through one ADB TAR pipe into /storage/emulated/0/AndUnpr.
There is no device-side staging directory, Sync pass, or post-transfer tree scan.
The only smali change skips the optional .nomedia check for AndUnpr.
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
import tarfile
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from typing import Any

from engine.gta_iv_auto_install import (
    _SafeGtaIvAdb,
    _require_ok,
    _result_text,
    parse_df_available_bytes,
)


FIFA_FC27_GAME_NAME = "FIFA (FC Mobile)"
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

FIFA_FC27_FINAL_ROOT = "/storage/emulated/0/AndUnpr"
FIFA_FC27_FINAL_DATA = FIFA_FC27_FINAL_ROOT + "/data"
FIFA_FC27_FINAL_OBB = FIFA_FC27_FINAL_ROOT + "/obb"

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
    fast_transfer: bool = False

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


def _fast_tree_stats(path: Path, source_root: Path) -> FifaFc27TreeStats:
    """Validate the selected directory itself without walking its file tree."""
    raw_path = Path(path)
    if raw_path.is_symlink():
        raise ValueError("مصدر FIFA لا يقبل أن يكون رابطًا رمزيًا: " + str(raw_path))
    resolved = raw_path.resolve(strict=True)
    try:
        resolved.relative_to(source_root)
    except ValueError as exc:
        raise ValueError("مجلد FIFA المحدد خرج من جذر المصدر المسموح.") from exc
    if not resolved.is_dir() or resolved.is_symlink():
        raise ValueError("مصدر FIFA ليس مجلدًا عاديًا: " + str(resolved))
    return FifaFc27TreeStats(str(resolved), 0, 0)


def resolve_fifa_fc27_sources(
    source_root: str | Path, *, fast_transfer: bool = False
) -> FifaFc27Sources:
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

    stats = _fast_tree_stats if fast_transfer else _safe_tree_stats
    return FifaFc27Sources(
        source_root=str(root),
        apk_path=str(apk.resolve()),
        data1=stats(data1, root),
        data2=stats(data2, root),
        obb=stats(obb, root),
        fast_transfer=bool(fast_transfer),
    )


_FIFA_FC27_SETTINGS_LOADER_SIGNATURE = (
    ".method public static InitializeSettings(Landroid/content/Context;Z)V"
)
_FIFA_FC27_NOMEDIA_METHOD_DESCRIPTOR = "CheckIfDirectoryExists(ZLjava/io/File;ZZ)V"
_FIFA_FC27_UNPROTECTED_ROOT_CALL = (
    "invoke-static {v1, v2}, Lcom/fastman92/main_activity_launcher/Functions;"
    "->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;"
)
_FIFA_FC27_NOMEDIA_ANCHOR = "if-eqz p2, :cond_0"
_FIFA_FC27_NOMEDIA_GUARD_INSTRUCTIONS = [
    'const-string v0, "AndUnpr"',
    "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;",
    "invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
    "move-result v0",
    "if-nez v0, :cond_0",
]
_FIFA_FC27_NATIVE_GET_FILES_DIR_CALL = (
    "invoke-virtual {p0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;"
)

# Verification-only token for rejecting the former EA private-storage redirect.
# It is never inserted into the APK; shared Fastman92/AndUnpr paths stay unchanged.
_FIFA_FC27_NATIVE_STORAGE_HELPER_CALL = (
    "invoke-static {p0}, Lcom/ea/EAMIO/StorageDirectory;"
    "->GetPrivateStorageDirectory(Landroid/app/Activity;)Ljava/io/File;"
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


def _extract_fifa_smali_method_by_descriptor(
    text: str, descriptor: str
) -> tuple[str, int, int]:
    """Find one smali method by its name+descriptor, regardless of visibility flags."""
    lines = text.splitlines(keepends=True)
    starts = [
        index for index, line in enumerate(lines)
        if line.strip().startswith(".method ") and descriptor in line.strip()
    ]
    if len(starts) != 1:
        raise ValueError(
            "Expected exactly one FIFA smali method with descriptor: " + descriptor
        )
    start = starts[0]
    ends = [
        index for index in range(start + 1, len(lines))
        if lines[index].strip() == ".end method"
    ]
    if not ends:
        raise ValueError("FIFA smali method has no .end method: " + descriptor)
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


def _rewrite_fifa_fc27_nomedia_guard(path: Path, *, apply: bool) -> bool:
    """Skip only the optional synchronous .nomedia check in AndUnpr mode."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    block, start, end = _extract_fifa_smali_method_by_descriptor(
        text, _FIFA_FC27_NOMEDIA_METHOD_DESCRIPTOR
    )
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



def _verify_fifa_fc27_original_roots(decoded_dir: Path) -> bool:
    """Reject private filesDir overrides; preserve the game's original shared root."""
    altered = _find_fifa_smali_file(decoded_dir, "AlteredContext.smali")
    settings = _find_fifa_smali_file(decoded_dir, "SettingsLoader.smali")
    storage = _find_fifa_ea_smali_file(decoded_dir, "EAMIO", "StorageDirectory.smali")
    eaio = _find_fifa_ea_smali_file(decoded_dir, "EAIO", "EAIO.smali")
    rwfilesystem = _find_fifa_ea_smali_file(decoded_dir, "rwfilesystem", "rwfilesystem.smali")

    altered_block, _, _ = _extract_fifa_smali_method(
        altered.read_text(encoding="utf-8"),
        ".method public getFilesDir()Ljava/io/File;",
    )
    if _fifa_smali_instructions(altered_block) != [
        "const/4 v0, 0x0",
        "invoke-virtual {p0, v0}, Lcom/fastman92/main_activity_launcher/AlteredContext;->getExternalFilesDir(Ljava/lang/String;)Ljava/io/File;",
        "move-result-object v0",
        "return-object v0",
    ]:
        raise ValueError("AlteredContext no longer uses FIFA's original external-files root.")

    settings_text = settings.read_text(encoding="utf-8")
    init_block, _, _ = _extract_fifa_smali_method(
        settings_text, _FIFA_FC27_SETTINGS_LOADER_SIGNATURE
    )
    init_instructions = _fifa_smali_instructions(init_block)
    if init_instructions.count(
        "invoke-static {}, Landroid/os/Environment;->getExternalStorageDirectory()Ljava/io/File;"
    ) != 1:
        raise ValueError("SettingsLoader no longer uses the original shared external-storage root.")
    context_files_calls = [
        i for i, item in enumerate(init_instructions)
        if item == "invoke-virtual {p0}, Landroid/content/Context;->getFilesDir()Ljava/io/File;"
    ]
    if len(context_files_calls) != 1 or context_files_calls[0] + 1 >= len(init_instructions):
        raise ValueError("SettingsLoader's original filesDir branch changed.")
    if init_instructions[context_files_calls[0] + 1] != "move-result-object v5":
        raise ValueError("SettingsLoader's original filesDir branch no longer feeds v5.")

    root_block, _, _ = _extract_fifa_smali_method_by_descriptor(
        settings_text, _FIFA_FC27_NOMEDIA_METHOD_DESCRIPTOR
    )
    root_instructions = _fifa_smali_instructions(root_block)
    original_root_pattern = [
        "invoke-virtual {p1}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;",
        "move-result-object v1",
        "const/4 v2, 0x0",
        _FIFA_FC27_UNPROTECTED_ROOT_CALL,
        "move-result-object v1",
    ]
    if sum(
        root_instructions[i:i + len(original_root_pattern)] == original_root_pattern
        for i in range(len(root_instructions) - len(original_root_pattern) + 1)
    ) != 1:
        raise ValueError("Fastman92 AndUnpr lookup is not the original shared-root path.")

    storage_text = storage.read_text(encoding="utf-8")
    if "GetPrivateStorageDirectory" in storage_text:
        raise ValueError("Unexpected EA private-root helper remains in StorageDirectory.")
    storage_block, _, _ = _extract_fifa_smali_method(
        storage_text, ".method public static GetInternalStorageDirectory()Ljava/lang/String;"
    )
    if _fifa_smali_instructions(storage_block) != [
        "sget-object v0, Lcom/ea/EAMIO/StorageDirectory;->sActivity:Landroid/app/Activity;",
        "invoke-virtual {v0}, Landroid/app/Activity;->getFilesDir()Ljava/io/File;",
        "move-result-object v0",
        "invoke-virtual {v0}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;",
        "move-result-object v0",
        "return-object v0",
    ]:
        raise ValueError("EA StorageDirectory no longer matches the original APK method.")

    eaio_text = eaio.read_text(encoding="utf-8")
    if "GetPrivateStorageDirectory" in eaio_text:
        raise ValueError("Unexpected EA private-root call remains in EAIO.")
    eaio_block, _, _ = _extract_fifa_smali_method(
        eaio_text, ".method public static Startup(Landroid/app/Activity;)V"
    )
    if _fifa_smali_instructions(eaio_block).count(_FIFA_FC27_NATIVE_GET_FILES_DIR_CALL) != 1:
        raise ValueError("EAIO.Startup no longer uses the original Activity.getFilesDir() call.")

    _verify_fifa_fc27_rwfilesystem_base(rwfilesystem)
    return True


def _fifa_fc27_smali_is_patched(decoded_dir: Path) -> bool:
    try:
        settings_loader = _find_fifa_smali_file(decoded_dir, "SettingsLoader.smali")
        return (
            _rewrite_fifa_fc27_nomedia_guard(settings_loader, apply=False)
            and _verify_fifa_fc27_original_roots(decoded_dir)
        )
    except (OSError, ValueError):
        return False


def _patch_fifa_fc27_smali(decoded_dir: Path) -> None:
    settings_loader = _find_fifa_smali_file(decoded_dir, "SettingsLoader.smali")
    _verify_fifa_fc27_original_roots(decoded_dir)
    _rewrite_fifa_fc27_nomedia_guard(settings_loader, apply=True)
    if not _fifa_fc27_smali_is_patched(decoded_dir):
        raise ValueError(
            "FIFA .nomedia guard verification failed or an original shared-storage path changed."
        )


def _is_dex_root_patched(
    apk_path: Path,
    tools: FifaFc27SdkTools,
) -> bool:
    """Verify only the AndUnpr .nomedia guard and unchanged original shared roots in the APK."""
    try:
        with zipfile.ZipFile(apk_path, "r") as archive:
            names = set(archive.namelist())
            if "classes.dex" not in names or "classes2.dex" not in names:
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
            if (item / "red_dead_turnip" / "tools" / "apktool_3.0.3.jar").is_file()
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


def patch_fifa_fc27_apk(
    source_apk: str | Path,
    *,
    tools: FifaFc27SdkTools | None = None,
) -> Path:
    """Build a signed FIFA APK with only the AndUnpr .nomedia guard patched."""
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
    output_apk = output_dir / ("FC_27_MOBILE_NOMEDIA_ONLY_" + source_digest[:12] + ".apk")

    # If the selected source is already the exact AndUnpr/.nomedia-patched
    # build, return it unchanged instead of decoding and patching it again.
    try:
        if _is_dex_root_patched(source, tools):
            _verify_apk_identity(source, tools)
            _verify_apk_signature(source, tools)
            return source
    except Exception:
        pass

    if output_apk.is_file():
        try:
            if _is_dex_root_patched(output_apk, tools):
                _verify_apk_identity(output_apk, tools)
                _verify_apk_signature(output_apk, tools)
                return output_apk
        except Exception:
            pass

    private_key, certificate = _ensure_aosp_test_key(tools)
    environment = _tool_environment(tools)
    java = Path(tools.java_home) / "bin" / "java.exe"

    with tempfile.TemporaryDirectory(prefix="cnplayhub_fc27_") as temporary:
        temporary_root = Path(temporary)
        source_ascii = temporary_root / "FC_27_MOBILE.original.apk"
        shutil.copy2(source, source_ascii)
        if hashlib.sha256(source_ascii.read_bytes()).hexdigest() != source_digest:
            raise RuntimeError("نسخة APK المؤقتة لا تطابق APK المصدر الأصلي.")
        _verify_apk_identity(source_ascii, tools)
        source_signer = _verify_apk_signature(source_ascii, tools)

        decoded_dir = temporary_root / "decoded"
        rebuilt_apk = temporary_root / "FC_27_MOBILE.apktool.apk"
        unsigned_apk = temporary_root / "FC_27_MOBILE_NOMEDIA_ONLY.unsigned.apk"
        aligned_apk = temporary_root / "FC_27_MOBILE_NOMEDIA_ONLY.aligned.apk"
        signed_apk = temporary_root / "FC_27_MOBILE_NOMEDIA_ONLY.signed.apk"

        _run_checked_tool(
            tools, str(java),
            ["-jar", tools.apktool_jar, "d", "-f", "-o", str(decoded_dir), str(source_ascii)],
            timeout=600,
        )
        _patch_fifa_fc27_smali(decoded_dir)

        _run_checked_tool(
            tools, str(java),
            ["-jar", tools.apktool_jar, "b", str(decoded_dir), "-o", str(rebuilt_apk)],
            timeout=900,
        )
        if not rebuilt_apk.is_file():
            raise RuntimeError("Apktool لم يُنتج APK FIFA بعد تعديل فحص .nomedia.")

        try:
            with zipfile.ZipFile(rebuilt_apk, "r") as archive:
                names = archive.namelist()
                if len(names) != len(set(names)):
                    raise ValueError("APK FIFA أعاد أسماء ZIP مكررة بعد فك وإعادة البناء.")
                if "classes.dex" not in names or "classes2.dex" not in names:
                    raise ValueError("APK FIFA المعاد بناؤه فقد أحد ملفات DEX الأصلية.")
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
                        rebuilt.writestr(info, archive.read(info.filename))
        except zipfile.BadZipFile as exc:
            raise ValueError("APK FIFA المعاد بناؤه ليس أرشيف ZIP صالحًا.") from exc

        with zipfile.ZipFile(unsigned_apk, "r") as rebuilt:
            if rebuilt.testzip():
                raise ValueError("فشل فحص ZIP بعد تعديل .nomedia.")
        if not _is_dex_root_patched(unsigned_apk, tools):
            raise ValueError("APK FIFA لم يجتز تحقق .nomedia والمسار الأصلي.")

        _run_checked_tool(
            tools, tools.zipalign,
            ["-P", "16", "-f", "4", str(unsigned_apk), str(aligned_apk)],
            timeout=240,
        )
        _run_checked_tool(
            tools, tools.zipalign,
            ["-c", "-P", "16", "4", str(aligned_apk)],
            timeout=120,
        )
        sign_result = _run_android_tool(
            tools.apksigner,
            [
                "sign", "--key", str(private_key), "--cert", str(certificate),
                "--v1-signing-enabled", "true", "--v2-signing-enabled", "true",
                "--v3-signing-enabled", "true", "--out", str(signed_apk),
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
        if _verify_apk_signature(signed_apk, tools) != source_signer:
            raise ValueError("شهادة النسخة المعدّلة لا تطابق شهادة APK الأصلية.")
        _run_checked_tool(
            tools, tools.aapt, ["dump", "xmltree", str(signed_apk), "AndroidManifest.xml"],
            timeout=120,
        )
        if not _is_dex_root_patched(signed_apk, tools):
            raise ValueError("نسخة FIFA الموقعة لم تجتز تحقق .nomedia والمسار الأصلي.")

        temporary_output = output_apk.with_name(
            output_apk.name + "." + secrets.token_hex(8) + ".tmp"
        )
        try:
            shutil.copy2(signed_apk, temporary_output)
            _verify_apk_identity(temporary_output, tools)
            _verify_apk_signature(temporary_output, tools)
            if not _is_dex_root_patched(temporary_output, tools):
                raise ValueError("فشل التحقق من نسخة FIFA المؤقتة قبل النشر.")
            temporary_output.replace(output_apk)
        finally:
            try:
                temporary_output.unlink()
            except FileNotFoundError:
                pass

    _verify_apk_identity(output_apk, tools)
    _verify_apk_signature(output_apk, tools)
    if not _is_dex_root_patched(output_apk, tools):
        raise ValueError("نسخة FIFA المنشورة لم تجتز تحقق .nomedia والمسار الأصلي.")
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

    # Fast-transfer mode deliberately avoids a recursive source-size scan and
    # a pre-transfer capacity inventory. Android reports ENOSPC directly if the
    # target storage cannot accept the incoming files.
    if sources.fast_transfer:
        free_bytes = 0
        required_bytes = 0
    else:
        storage_df = _shell_text(adb, "df", "-k", "/storage/emulated/0")
        free_bytes = parse_df_available_bytes(storage_df, "/storage/emulated")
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
                    "APK FIFA الصحيح مثبت بالفعل مع تجاوز .nomedia فقط والمسار الأصلي؛ لن نعيد تثبيته."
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
                "نسخة FIFA المثبتة لا تحتوي تعديل .nomedia المطلوب أو غيّرت مسار التخزين الأصلي."
            )

    engine.statusChanged.emit("تم تأكيد APK FIFA المعدّل وتوقيعه ومسار الحزمة.")



@dataclass(frozen=True)
class FifaFc27TransferEntry:
    source: Path
    archive_path: str
    size: int
    mode: int
    mtime: int
    is_directory: bool = False


def _build_fifa_fc27_transfer_manifest(
    sources: FifaFc27Sources,
) -> tuple[list[FifaFc27TransferEntry], int, int]:
    """Build one lightweight metadata manifest for a single streamed TAR transfer."""
    source_root = Path(sources.source_root).resolve(strict=True)
    roots = (
        (Path(sources.data1.path), "data/" + FIFA_FC27_DATA1_NAME),
        (Path(sources.data2.path), "data/" + FIFA_FC27_DATA2_NAME),
        (Path(sources.obb.path), "obb/" + FIFA_FC27_OBB_NAME),
    )
    entries: list[FifaFc27TransferEntry] = []
    total_files = 0
    total_bytes = 0

    def raise_walk_error(error: OSError) -> None:
        raise error

    for raw_root, archive_root in roots:
        if raw_root.is_symlink():
            raise ValueError("مصدر FIFA لا يقبل رابطًا رمزيًا: " + str(raw_root))
        root = raw_root.resolve(strict=True)
        try:
            root.relative_to(source_root)
        except ValueError as exc:
            raise ValueError("مجلد FIFA خرج من جذر المصدر المسموح.") from exc
        if not root.is_dir() or root.is_symlink():
            raise ValueError("مصدر FIFA ليس مجلدًا عاديًا: " + str(root))

        root_stat = root.stat()
        entries.append(FifaFc27TransferEntry(
            source=root,
            archive_path=archive_root,
            size=0,
            mode=int(root_stat.st_mode) & 0o777,
            mtime=int(root_stat.st_mtime),
            is_directory=True,
        ))

        for current, directory_names, file_names in os.walk(
            root,
            topdown=True,
            followlinks=False,
            onerror=raise_walk_error,
        ):
            current_path = Path(current)
            directory_names.sort(key=str.casefold)
            file_names.sort(key=str.casefold)

            for name in directory_names:
                directory = current_path / name
                try:
                    item_stat = directory.lstat()
                except OSError as exc:
                    raise ValueError("تعذرت قراءة مجلد FIFA: {0}: {1}".format(directory, exc)) from exc
                if directory.is_symlink() or not directory.is_dir():
                    raise ValueError("مصدر FIFA يحتوي رابطًا أو مجلدًا غير عادي: " + str(directory))
                relative = directory.relative_to(root).as_posix()
                entries.append(FifaFc27TransferEntry(
                    source=directory,
                    archive_path=archive_root + "/" + relative,
                    size=0,
                    mode=int(item_stat.st_mode) & 0o777,
                    mtime=int(item_stat.st_mtime),
                    is_directory=True,
                ))

            for name in file_names:
                item = current_path / name
                try:
                    item_stat = item.lstat()
                except OSError as exc:
                    raise ValueError("تعذرت قراءة ملف FIFA: {0}: {1}".format(item, exc)) from exc
                if item.is_symlink() or not item.is_file():
                    raise ValueError("مصدر FIFA يحتوي رابطًا أو ملفًا غير عادي: " + str(item))
                relative = item.relative_to(root).as_posix()
                size = int(item_stat.st_size)
                entries.append(FifaFc27TransferEntry(
                    source=item,
                    archive_path=archive_root + "/" + relative,
                    size=size,
                    mode=int(item_stat.st_mode) & 0o777,
                    mtime=int(item_stat.st_mtime),
                    is_directory=False,
                ))
                total_files += 1
                total_bytes += size

    entries.sort(key=lambda entry: entry.archive_path.casefold())
    if total_files <= 0 or total_bytes <= 0:
        raise ValueError("مجلدات FIFA لا تحتوي بيانات قابلة للإرسال.")
    return entries, total_files, total_bytes


class _FifaFc27CountingReader:
    def __init__(self, source, on_read, cancel_check):
        self.source = source
        self.on_read = on_read
        self.cancel_check = cancel_check
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        if self.cancel_check():
            raise RuntimeError("تم إلغاء إرسال FIFA.")
        block = self.source.read(size)
        if block:
            self.bytes_read += len(block)
            self.on_read(len(block))
        return block


def _write_fifa_fc27_tar_stream(
    output_stream,
    entries: list[FifaFc27TransferEntry],
    *,
    total_bytes: int,
    progress_callback=None,
    cancel_check=None,
) -> int:
    """Write a plain TAR stream; no archive file is created on either device."""
    should_cancel = cancel_check or (lambda: False)
    total_files = sum(1 for entry in entries if not entry.is_directory)
    sent_bytes = 0
    file_index = 0
    last_file_name = ""

    archive = tarfile.open(
        fileobj=output_stream,
        mode="w|",
        format=tarfile.PAX_FORMAT,
        bufsize=4 * 1024 * 1024,
    )
    archive.copybufsize = 4 * 1024 * 1024
    try:
        for entry in entries:
            if should_cancel():
                raise RuntimeError("تم إلغاء إرسال FIFA.")
            info = tarfile.TarInfo(entry.archive_path)
            info.mode = (entry.mode & 0o777) or (0o755 if entry.is_directory else 0o644)
            info.mtime = max(0, int(entry.mtime))
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""

            if entry.is_directory:
                info.name = entry.archive_path.rstrip("/") + "/"
                info.type = tarfile.DIRTYPE
                info.size = 0
                archive.addfile(info)
                continue

            file_index += 1
            last_file_name = entry.archive_path

            def count_bytes(amount: int) -> None:
                nonlocal sent_bytes
                sent_bytes += int(amount)
                if progress_callback is not None:
                    progress_callback(
                        sent_bytes,
                        file_index,
                        total_files,
                        entry.archive_path,
                        False,
                    )

            info.type = tarfile.REGTYPE
            info.size = int(entry.size)
            with entry.source.open("rb") as source_file:
                reader = _FifaFc27CountingReader(
                    source_file,
                    count_bytes,
                    should_cancel,
                )
                archive.addfile(info, reader)
            if reader.bytes_read != entry.size:
                raise RuntimeError(
                    "تغير حجم ملف FIFA أثناء الإرسال: " + entry.archive_path
                )

        if sent_bytes != int(total_bytes):
            raise RuntimeError(
                "حجم تدفق FIFA لا يطابق القائمة: {0}/{1} بايت.".format(
                    sent_bytes, int(total_bytes)
                )
            )
    finally:
        archive.close()

    if progress_callback is not None:
        progress_callback(
            sent_bytes,
            total_files,
            total_files,
            last_file_name,
            True,
        )
    return sent_bytes


def _stream_fifa_fc27_to_andunpr(
    adb: _SafeGtaIvAdb,
    engine: Any,
    sources: FifaFc27Sources,
) -> None:
    """Send DATA 1, DATA 2 and OBB through one raw ADB shell/TAR stream."""
    engine.progressChanged.emit(3, "--", "--")
    engine.statusChanged.emit(
        "تجهيز قائمة أسماء وأحجام الملفات لقياس تقدم تدفق FIFA الواحد؛ دون فحص محتوى أو Sync."
    )
    entries, total_files, total_bytes = _build_fifa_fc27_transfer_manifest(sources)
    command = adb._command([
        "shell", "-T", "toybox", "tar", "-xof", "-", "-C", FIFA_FC27_FINAL_ROOT
    ])
    print("FIFA TAR STREAM FILES:", total_files)
    print("FIFA TAR STREAM BYTES:", total_bytes)
    print("FIFA TAR ADB COMMAND:", " ".join(command))

    process = None
    reader = None
    monitor = None
    monitor_stop = threading.Event()
    monitor_state = {"cancelled": False, "timed_out": False}
    captured = bytearray()
    max_output_bytes = 256 * 1024
    process_lock = getattr(engine, "_process_lock", None)
    started_at = time.monotonic()
    last_emit_at = 0.0
    last_sample_at = started_at
    last_sample_bytes = 0
    speed_samples: list[float] = []
    last_percent = 3

    def collect_output() -> None:
        stream = process.stdout if process is not None else None
        if stream is None:
            return
        while True:
            chunk = stream.read1(64 * 1024)
            if not chunk:
                break
            captured.extend(chunk)
            if len(captured) > max_output_bytes:
                del captured[:len(captured) - max_output_bytes]

    def watch_process() -> None:
        deadline = started_at + 4 * 60 * 60
        while not monitor_stop.wait(0.2):
            if process is None or process.poll() is not None:
                return
            if engine._cancel_event.is_set():
                monitor_state["cancelled"] = True
                try:
                    process.terminate()
                except OSError:
                    pass
                return
            if time.monotonic() >= deadline:
                monitor_state["timed_out"] = True
                try:
                    process.kill()
                except OSError:
                    pass
                return

    def emit_progress(
        done_bytes: int,
        file_index: int,
        file_count: int,
        file_name: str,
        force: bool = False,
    ) -> None:
        nonlocal last_emit_at, last_sample_at, last_sample_bytes, last_percent
        now = time.monotonic()
        if not force and now - last_emit_at < 0.2:
            return

        elapsed = now - last_sample_at
        if elapsed > 0:
            instantaneous = max(0.0, (done_bytes - last_sample_bytes) / elapsed)
            if instantaneous > 0:
                speed_samples.append(instantaneous)
                if len(speed_samples) > 5:
                    del speed_samples[:-5]
            last_sample_at = now
            last_sample_bytes = done_bytes

        speed = sum(speed_samples) / len(speed_samples) if speed_samples else 0.0
        if speed > 0:
            remaining_seconds = max(0.0, (total_bytes - done_bytes) / speed)
            hours = int(remaining_seconds // 3600)
            minutes = int((remaining_seconds % 3600) // 60)
            seconds = int(remaining_seconds % 60)
            eta_text = "{0:02d}:{1:02d}:{2:02d}".format(hours, minutes, seconds)
            speed_text = "{0:.1f} MiB/s".format(speed / (1024 * 1024))
        else:
            eta_text = "--"
            speed_text = "--"

        mapped = 3 + round(97 * min(total_bytes, max(0, done_bytes)) / total_bytes)
        mapped = min(99, max(last_percent, mapped))
        last_percent = mapped
        engine.progressChanged.emit(mapped, speed_text, eta_text)
        engine.statusChanged.emit(
            "FIFA عبر تدفق واحد إلى AndUnpr: {0:.1f}/{1:.1f} MiB | "
            "{2} | {3} | ملف {4}/{5}: {6}".format(
                done_bytes / (1024 * 1024),
                total_bytes / (1024 * 1024),
                speed_text,
                eta_text,
                file_index,
                file_count,
                file_name,
            )
        )
        last_emit_at = now

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=64 * 1024,
            creationflags=adb._creation_flags(),
            close_fds=True,
            shell=False,
        )
        if process_lock is not None:
            with process_lock:
                engine._current_process = process
        reader = threading.Thread(
            target=collect_output,
            name="KafiaNetFifaTarAdbOutput",
            daemon=True,
        )
        reader.start()
        monitor = threading.Thread(
            target=watch_process,
            name="KafiaNetFifaTarAdbMonitor",
            daemon=True,
        )
        monitor.start()

        if process.stdin is None:
            raise RuntimeError("تعذر فتح قناة ADB لإرسال تدفق FIFA.")
        _write_fifa_fc27_tar_stream(
            process.stdin,
            entries,
            total_bytes=total_bytes,
            progress_callback=emit_progress,
            cancel_check=lambda: bool(engine._cancel_event.is_set()),
        )
        process.stdin.flush()
        process.stdin.close()

        try:
            return_code = process.wait(timeout=4 * 60 * 60)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait(timeout=30)
            raise RuntimeError("انتهت مهلة إنهاء استقبال تدفق FIFA على الهاتف.") from exc
        finally:
            monitor_stop.set()
            if monitor is not None:
                monitor.join(timeout=2)

        if monitor_state["timed_out"]:
            raise RuntimeError("انتهت مهلة إرسال تدفق FIFA إلى الهاتف.")
        if monitor_state["cancelled"] or engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء إرسال FIFA.")

        if reader is not None:
            reader.join(timeout=15)
        if reader is not None and reader.is_alive() and process.stdout is not None:
            process.stdout.close()
            reader.join(timeout=2)

        output = captured.decode("utf-8", errors="replace").strip()
        if return_code != 0:
            lowered = output.casefold()
            if "no space left on device" in lowered or "enospc" in lowered:
                raise RuntimeError("لا توجد مساحة كافية في AndUnpr لاستقبال ملفات FIFA.")
            raise RuntimeError(
                "فشل استخراج تدفق FIFA مباشرة داخل AndUnpr: "
                + (output or "ADB TAR exit code {0}".format(return_code))
            )

        engine.progressChanged.emit(100, "0 MiB/s", "00:00")
        engine.statusChanged.emit(
            "اكتمل تدفق FIFA الواحد إلى " + FIFA_FC27_FINAL_ROOT
            + "؛ الملفات استُخرجت مباشرة في وجهاتها النهائية."
        )
    except Exception as exc:
        monitor_stop.set()
        if monitor is not None:
            monitor.join(timeout=2)
        if process is not None and process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=5)
            except Exception:
                try:
                    process.kill()
                    process.wait(timeout=10)
                except Exception:
                    pass
        if reader is not None:
            reader.join(timeout=15)
        output = captured.decode("utf-8", errors="replace").strip()
        lowered = output.casefold()
        if monitor_state["timed_out"]:
            raise RuntimeError("انتهت مهلة إرسال تدفق FIFA إلى الهاتف.") from exc
        if engine._cancel_event.is_set() or monitor_state["cancelled"]:
            raise RuntimeError("تم إلغاء إرسال FIFA.") from exc
        if "no space left on device" in lowered or "enospc" in lowered:
            raise RuntimeError("لا توجد مساحة كافية في AndUnpr لاستقبال ملفات FIFA.") from exc
        if output:
            raise RuntimeError("فشل استخراج تدفق FIFA مباشرة داخل AndUnpr: " + output) from exc
        raise
    finally:
        monitor_stop.set()
        if monitor is not None:
            monitor.join(timeout=2)
        if process is not None:
            if process.stdin is not None and not process.stdin.closed:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            if process.stdout is not None and not process.stdout.closed:
                try:
                    process.stdout.close()
                except OSError:
                    pass
            if process_lock is not None:
                with process_lock:
                    if getattr(engine, "_current_process", None) is process:
                        engine._current_process = None


def run_fifa_fc27_private_install(
    *,
    engine: Any,
    device: str,
    sources: FifaFc27Sources,
    sync_enabled: bool = False,
) -> None:
    """Install FIFA and push DATA 1, DATA 2 and OBB directly into AndUnpr."""
    adb = _SafeGtaIvAdb(engine, str(device))
    success = False
    message = ""
    # FIFA file transfer is intentionally always direct overwrite. The
    # device-wide Sync preference is not used for this dedicated installer.
    del sync_enabled
    try:
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت FIFA قبل البدء.")

        current_sources = resolve_fifa_fc27_sources(
            sources.source_root, fast_transfer=True
        )
        if (
            current_sources.apk_path != sources.apk_path
            or current_sources.data1.path != sources.data1.path
            or current_sources.data2.path != sources.data2.path
            or current_sources.obb.path != sources.obb.path
        ):
            raise RuntimeError("تغيرت مسارات مصدر FIFA بعد اختيارها؛ أوقفنا النقل.")

        engine.statusChanged.emit(
            "جاري تجهيز APK FIFA؛ ستُنقل DATA 1 وDATA 2 وOBB معًا في تدفق واحد إلى AndUnpr."
        )
        tools = _find_android_sdk_tools()
        patched_apk = patch_fifa_fc27_apk(sources.apk_path, tools=tools)

        profile = _read_fifa_device_profile(adb, current_sources, patched_apk)
        engine.statusChanged.emit(
            "توافق FIFA: " + profile.model
            + f" / Android API {profile.android_api} / armeabi-v7a. "
            "سيبدأ تدفق واحد دون Sync أو فحص محتوى أو فحص مساحة مسبق؛ "
            "سيُجهز مرسل الملفات قائمة المسارات والأحجام لحساب التقدم."
        )

        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت FIFA قبل تحديث APK.")

        _ensure_fifa_apk_installed(adb, engine, patched_apk, tools)
        _require_ok(
            adb.run(["shell", "am", "force-stop", FIFA_FC27_PACKAGE], timeout=30),
            "تعذر إيقاف FIFA قبل استعادة ملفات DATA وOBB",
        )
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء FIFA بعد تحديث APK وقبل نقل الملفات.")

        # Create the final folders in place. No .CNPlayHubInstall staging
        # directory, no promotion, and no --sync pass.
        _require_ok(
            adb.run(
                ["shell", "mkdir", "-p", FIFA_FC27_FINAL_DATA, FIFA_FC27_FINAL_OBB],
                timeout=30,
            ),
            "تعذر تجهيز مجلد AndUnpr النهائي",
        )

        _stream_fifa_fc27_to_andunpr(adb, engine, current_sources)
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تدفق FIFA إلى AndUnpr.")

        # A successful TAR process exit is the completion signal. Do not run find/du,
        # remote tree summaries, file checksums, or a second promotion pass.
        success = True
        message = (
            "اكتمل إرسال FIFA في تدفق TAR واحد مباشرة إلى "
            + FIFA_FC27_FINAL_ROOT
            + "؛ دون مجلد استقبال مؤقت أو Sync أو نقل منفصل لكل ملف."
        )
        engine.progressChanged.emit(100, "--", "0s")
        engine.statusChanged.emit(message)
    except Exception as exc:
        message = str(exc)
        engine.statusChanged.emit("توقف إرسال FIFA: " + message)
    finally:
        engine.finished.emit(success, message)
