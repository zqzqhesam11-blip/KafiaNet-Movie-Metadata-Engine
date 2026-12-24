"""FIFA FC 27 root-storage installer with stored archives and deferred on-device extraction."""
from __future__ import annotations

from dataclasses import dataclass
import base64
import hashlib
import json
import os
import stat
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from typing import Any

from engine.gta_iv_auto_install import (
    _SafeGtaIvAdb,
    _require_ok,
    _result_text,
    parse_df_available_bytes,
)
from engine.private_game_transfer import (
    PrivateGameInsufficientStorageError,
    PrivateGameTransferError,
    PrivateGameTransferSession,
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

FIFA_FC27_PRIVATE_ROOT = "AndUnpr"
FIFA_FC27_RECEIVER_ROOT = "shared:AndUnpr"
FIFA_FC27_FINAL_ROOT = "/storage/emulated/0/AndUnpr"
FIFA_FC27_ARCHIVE_STAGING_DIRECTORY = "._cnph_fc27_archives"
FIFA_FC27_ARCHIVE_MAX_BYTES = 1024 * 1024 * 1024
FIFA_FC27_ARCHIVE_FORMAT = "CNPH_FC27_STORED_ARCHIVE_V1"
FIFA_FC27_ARCHIVE_CACHE_FORMAT = "CNPH_FC27_ARCHIVE_CACHE_V1"
FIFA_FC27_ARCHIVE_CACHE_FILENAME = ".cnph_fc27_archive_cache.json"
FIFA_FC27_ARCHIVE_COPY_BUFFER_BYTES = 8 * 1024 * 1024
FIFA_FC27_PERMISSION_WAIT_SECONDS = 300
FIFA_FC27_PERMISSION_POLL_SECONDS = 1.0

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

def _collect_fifa_transfer_archive_sources(
    sources: FifaFc27Sources,
) -> tuple[list[tuple[Path, str, int, int]], str, int]:
    """Enumerate FIFA source files and fingerprint path/size/mtime without reading payloads."""
    source_trees = (
        (Path(sources.data1.path), "data/" + FIFA_FC27_DATA1_NAME),
        (Path(sources.data2.path), "data/" + FIFA_FC27_DATA2_NAME),
        (Path(sources.obb.path), "obb/" + FIFA_FC27_OBB_NAME),
    )
    file_sources: list[tuple[Path, str, int, int]] = []
    fingerprint = hashlib.sha256()
    total_bytes = 0

    for tree_root, remote_root in source_trees:
        if not tree_root.is_dir():
            raise FileNotFoundError("مجلد FIFA غير موجود لإنشاء الأرشيف: " + str(tree_root))
        for current, directory_names, file_names in os.walk(
            tree_root, topdown=True, followlinks=False
        ):
            current_path = Path(current)
            directory_names.sort(key=str.casefold)
            file_names.sort(key=str.casefold)
            for name in directory_names:
                child = current_path / name
                if child.is_symlink():
                    raise ValueError("مصدر FIFA يحتوي رابطًا رمزيًا: " + str(child))
            for name in file_names:
                source = current_path / name
                if source.is_symlink() or not source.is_file():
                    raise ValueError("عنصر FIFA ليس ملفًا عاديًا: " + str(source))
                metadata = source.stat()
                relative = remote_root + "/" + source.relative_to(tree_root).as_posix()
                size = int(metadata.st_size)
                mtime_ns = int(metadata.st_mtime_ns)
                fingerprint.update(relative.encode("utf-8"))
                fingerprint.update(b"\0")
                fingerprint.update(str(size).encode("ascii"))
                fingerprint.update(b":")
                fingerprint.update(str(mtime_ns).encode("ascii"))
                fingerprint.update(b"\n")
                file_sources.append((source, relative, size, mtime_ns))
                total_bytes += size

    if not file_sources:
        raise ValueError("لا توجد ملفات FIFA لإنشاء الأرشيفات.")
    return file_sources, fingerprint.hexdigest(), total_bytes


def _load_fifa_transfer_archive_cache(
    output_dir: Path,
    sources: FifaFc27Sources,
    *,
    archive_max_bytes: int,
    source_fingerprint: str,
    source_file_count: int,
    source_bytes: int,
) -> list[Path] | None:
    """Reuse completed local archives only when source metadata and ZIP structure still match."""
    cache_path = output_dir / FIFA_FC27_ARCHIVE_CACHE_FILENAME
    if not cache_path.is_file() or cache_path.is_symlink():
        return None

    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        if (
            cache.get("format") != FIFA_FC27_ARCHIVE_CACHE_FORMAT
            or cache.get("source_root") != str(Path(sources.source_root).resolve())
            or int(cache.get("archive_max_bytes") or 0) != int(archive_max_bytes)
            or cache.get("source_fingerprint") != source_fingerprint
            or int(cache.get("source_file_count") or -1) != source_file_count
            or int(cache.get("source_bytes") or -1) != source_bytes
        ):
            return None

        records = cache.get("archives")
        if not isinstance(records, list) or not records:
            return None
        if int(cache.get("archive_count") or 0) != len(records):
            return None

        archives: list[Path] = []
        for index, record in enumerate(records, 1):
            expected_name = "archive-{0:06d}.zip".format(index)
            if not isinstance(record, dict) or record.get("name") != expected_name:
                return None
            archive_path = output_dir / expected_name
            if not archive_path.is_file() or archive_path.is_symlink():
                return None
            if archive_path.stat().st_size != int(record.get("size") or -1):
                return None

            with zipfile.ZipFile(archive_path, "r") as archive:
                infos = archive.infolist()
                names = [item.filename for item in infos]
                if len(names) != len(set(names)) or "manifest.json" not in names:
                    return None
                archive_manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
                if (
                    archive_manifest.get("format") != FIFA_FC27_ARCHIVE_FORMAT
                    or int(archive_manifest.get("index") or 0) != index
                ):
                    return None

                entries = archive_manifest.get("entries")
                if not isinstance(entries, list) or len(entries) != int(record.get("files") or -1):
                    return None
                payload_names: set[str] = set()
                info_by_name = {item.filename: item for item in infos}
                for entry in entries:
                    if not isinstance(entry, dict):
                        return None
                    payload_name = str(entry.get("payload") or "")
                    expected_size = int(entry.get("size", -1))
                    payload_info = info_by_name.get(payload_name)
                    if (
                        not payload_name.startswith("payload/")
                        or payload_info is None
                        or payload_info.is_dir()
                        or payload_info.compress_type != zipfile.ZIP_STORED
                        or payload_info.file_size != expected_size
                        or payload_name in payload_names
                    ):
                        return None
                    payload_names.add(payload_name)
                if (
                    len(payload_names) != len(entries)
                    or len(infos) != len(entries) + 1
                    or info_by_name["manifest.json"].compress_type != zipfile.ZIP_STORED
                ):
                    return None

            archives.append(archive_path)
        return archives
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, zipfile.BadZipFile):
        return None


def _create_fifa_transfer_archives(
    sources: FifaFc27Sources,
    destination_dir: str | Path,
    *,
    archive_max_bytes: int = FIFA_FC27_ARCHIVE_MAX_BYTES,
    cache_status: dict[str, Any] | None = None,
) -> list[Path]:
    """Create ZIP_STORED archives once in the game folder, then reuse them until sources change.

    Archives stay under <source_root>/archive. Source files are kept whole,
    without splitting source files. A metadata-only fingerprint (relative path,
    byte length and last-write timestamp) prevents needless re-reading and
    rebuilding on repeat transfers. ZIP payloads are never Deflated or split.
    """
    limit = int(archive_max_bytes)
    if limit < 1:
        raise ValueError("حجم أرشيف FIFA يجب أن يكون أكبر من صفر.")
    output_dir = Path(destination_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if cache_status is not None:
        cache_status.clear()
        cache_status["reused"] = False

    file_sources, source_fingerprint, source_bytes = _collect_fifa_transfer_archive_sources(sources)
    cached_archives = _load_fifa_transfer_archive_cache(
        output_dir,
        sources,
        archive_max_bytes=limit,
        source_fingerprint=source_fingerprint,
        source_file_count=len(file_sources),
        source_bytes=source_bytes,
    )
    if cached_archives is not None:
        if cache_status is not None:
            cache_status.update({
                "reused": True,
                "archive_count": len(cached_archives),
                "source_file_count": len(file_sources),
                "source_bytes": source_bytes,
                "archive_dir": str(output_dir),
            })
        return cached_archives

    # Only remove files generated by this archive builder. Other user files in
    # the selected archive directory are preserved.
    for candidate in output_dir.iterdir():
        if candidate.is_file() and (
            re.fullmatch(r"archive-[0-9]{6}\.zip", candidate.name)
            or re.fullmatch(r"archive-[0-9]{6}\.zip\.tmp", candidate.name)
            or candidate.name == FIFA_FC27_ARCHIVE_CACHE_FILENAME
            or candidate.name == FIFA_FC27_ARCHIVE_CACHE_FILENAME + ".tmp"
        ):
            candidate.unlink()

    plans: list[list[tuple[Path, str, int, int]]] = []
    current_plan: list[tuple[Path, str, int, int]] = []
    current_bytes = 0

    def flush_plan() -> None:
        nonlocal current_plan, current_bytes
        if current_plan:
            plans.append(current_plan)
        current_plan = []
        current_bytes = 0

    for item in file_sources:
        size = item[2]
        if current_plan and current_bytes + size > limit:
            flush_plan()
        current_plan.append(item)
        current_bytes += size
        # Oversized single files are written intact into their own archive.
        if size > limit or current_bytes >= limit:
            flush_plan()
    flush_plan()

    archives: list[Path] = []
    archive_records: list[dict[str, Any]] = []
    for archive_index, plan in enumerate(plans, 1):
        archive_name = "archive-{0:06d}.zip".format(archive_index)
        archive_path = output_dir / archive_name
        temporary_path = output_dir / (archive_name + ".tmp")
        manifest_entries: list[dict[str, Any]] = []
        for entry_index, (_source, relative_path, size, _mtime_ns) in enumerate(plan, 1):
            manifest_entries.append({
                "path": relative_path,
                "payload": "payload/{0:06d}.bin".format(entry_index),
                "size": size,
            })
        archive_manifest = {
            "format": FIFA_FC27_ARCHIVE_FORMAT,
            "index": archive_index,
            "entries": manifest_entries,
        }

        try:
            with zipfile.ZipFile(
                temporary_path,
                mode="w",
                compression=zipfile.ZIP_STORED,
                allowZip64=True,
            ) as archive:
                archive.writestr(
                    "manifest.json",
                    json.dumps(
                        archive_manifest, ensure_ascii=False, separators=(",", ":")
                    ).encode("utf-8"),
                    compress_type=zipfile.ZIP_STORED,
                )
                for entry_index, (source, _relative_path, size, expected_mtime_ns) in enumerate(plan, 1):
                    before = source.stat()
                    if int(before.st_size) != size or int(before.st_mtime_ns) != expected_mtime_ns:
                        raise RuntimeError("تغير ملف FIFA أثناء إنشاء الأرشيف: " + str(source))
                    payload_name = "payload/{0:06d}.bin".format(entry_index)
                    info = zipfile.ZipInfo(payload_name)
                    info.compress_type = zipfile.ZIP_STORED
                    info.file_size = size
                    with source.open("rb") as input_stream:
                        with archive.open(info, mode="w", force_zip64=True) as output_stream:
                            shutil.copyfileobj(
                                input_stream,
                                output_stream,
                                length=FIFA_FC27_ARCHIVE_COPY_BUFFER_BYTES,
                            )
                    after = source.stat()
                    if int(after.st_size) != size or int(after.st_mtime_ns) != expected_mtime_ns:
                        raise RuntimeError("تغير ملف FIFA أثناء إنشاء الأرشيف: " + str(source))
            os.replace(temporary_path, archive_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()

        archives.append(archive_path)
        archive_records.append({
            "name": archive_name,
            "size": archive_path.stat().st_size,
            "files": len(plan),
        })

    cache = {
        "format": FIFA_FC27_ARCHIVE_CACHE_FORMAT,
        "source_root": str(Path(sources.source_root).resolve()),
        "archive_max_bytes": limit,
        "source_fingerprint": source_fingerprint,
        "source_file_count": len(file_sources),
        "source_bytes": source_bytes,
        "archive_count": len(archives),
        "archives": archive_records,
    }
    cache_path = output_dir / FIFA_FC27_ARCHIVE_CACHE_FILENAME
    cache_temporary_path = output_dir / (FIFA_FC27_ARCHIVE_CACHE_FILENAME + ".tmp")
    try:
        cache_temporary_path.write_text(
            json.dumps(cache, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(cache_temporary_path, cache_path)
    finally:
        if cache_temporary_path.exists():
            cache_temporary_path.unlink()

    if cache_status is not None:
        cache_status.update({
            "reused": False,
            "archive_count": len(archives),
            "source_file_count": len(file_sources),
            "source_bytes": source_bytes,
            "archive_dir": str(output_dir),
        })
    return archives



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


_FIFA_SMALI_CONTROL_LABEL_RE = re.compile(
    r":(?:cond|goto|pswitch|sswitch|try_start|try_end|catch|array_data|packed-switch|sparse-switch)_[A-Za-z0-9_$.-]+"
)


def _normalise_fifa_smali_branch_labels(instructions: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Compare Smali control flow without relying on label names regenerated by Apktool."""
    names: dict[str, str] = {}

    def replace(match: re.Match[str]) -> str:
        original = match.group(0)
        if original not in names:
            names[original] = f":label_{len(names)}"
        return names[original]

    return tuple(_FIFA_SMALI_CONTROL_LABEL_RE.sub(replace, str(item)) for item in instructions)


def _fifa_smali_branch_matches(
    instructions: list[str] | tuple[str, ...],
    expected: tuple[str, ...],
) -> bool:
    actual = tuple(instructions[:len(expected)])
    return (
        len(actual) == len(expected)
        and _normalise_fifa_smali_branch_labels(actual)
        == _normalise_fifa_smali_branch_labels(expected)
    )


def _fifa_smali_private_branch_markers_present(
    instructions: list[str] | tuple[str, ...],
    branch: tuple[str, ...],
) -> bool:
    markers = (branch[0], branch[1], branch[5], branch[10], branch[13], branch[14])
    return sum(1 for marker in markers if marker in instructions) >= 2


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




_FIFA_FC27_PRIVATE_FUNCTION_BRANCH = (
    'const-string v0, "AndUnpr"',
    "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;",
    "invoke-virtual {v0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
    "move-result v0",
    "if-eqz v0, :cond_cnph_external_root",
    "sget-object v0, Lcom/fastman92/main_activity_launcher/SettingsLoader;->context:Landroid/content/Context;",
    "if-eqz v0, :cond_cnph_private_context_missing",
    "invoke-virtual {v0}, Landroid/content/Context;->getApplicationContext()Landroid/content/Context;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_private_context_missing",
    "const/4 v2, 0x0",
    ":cond_cnph_unwrap_private_context",
    "instance-of v1, v0, Landroid/content/ContextWrapper;",
    "if-eqz v1, :cond_cnph_private_context_base",
    "add-int/lit8 v2, v2, 0x1",
    "const/16 v1, 0x8",
    "if-gt v2, v1, :cond_cnph_private_context_missing",
    "check-cast v0, Landroid/content/ContextWrapper;",
    "invoke-virtual {v0}, Landroid/content/ContextWrapper;->getBaseContext()Landroid/content/Context;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_private_context_missing",
    "goto :cond_cnph_unwrap_private_context",
    ":cond_cnph_private_context_base",
    "invoke-virtual {v0}, Landroid/content/Context;->getFilesDir()Ljava/io/File;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_private_context_missing",
    "new-instance v1, Ljava/io/File;",
    'const-string v2, "AndUnpr"',
    "invoke-direct {v1, v0, v2}, Ljava/io/File;-><init>(Ljava/io/File;Ljava/lang/String;)V",
    "invoke-virtual {v1}, Ljava/io/File;->mkdirs()Z",
    "invoke-virtual {v1}, Ljava/io/File;->getAbsolutePath()Ljava/lang/String;",
    "move-result-object v0",
    "return-object v0",
    ":cond_cnph_private_context_missing",
    "const/4 v0, 0x0",
    "return-object v0",
    ":cond_cnph_external_root",
)


_FIFA_FC27_PRIMARY_ROOT_METHOD_SIGNATURE = (
    ".method public static GetPrimaryExternalStorageDirectoryFile()Ljava/io/File;"
)
_FIFA_FC27_PRIMARY_ROOT_METHOD_INSTRUCTIONS = (
    "sget-object v0, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;",
    'const-string v1, "AndUnpr"',
    "invoke-virtual {v1, v0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
    "move-result v0",
    "if-eqz v0, :cond_cnph_external_root",
    "const/4 v0, 0x0",
    "const/4 v1, 0x0",
    "invoke-static {v0, v1}, Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_external_root",
    "new-instance v1, Ljava/io/File;",
    "invoke-direct {v1, v0}, Ljava/io/File;-><init>(Ljava/lang/String;)V",
    "invoke-virtual {v1}, Ljava/io/File;->getParentFile()Ljava/io/File;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_external_root",
    "return-object v0",
    ":cond_cnph_external_root",
    "sget-object v0, Lcom/fastman92/main_activity_launcher/Settings;->ExternalStorageDirectory:Ljava/lang/String;",
    "if-eqz v0, :cond_cnph_no_external_root",
    "new-instance v0, Ljava/io/File;",
    "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->ExternalStorageDirectory:Ljava/lang/String;",
    "invoke-direct {v0, v1}, Ljava/io/File;-><init>(Ljava/lang/String;)V",
    "return-object v0",
    ":cond_cnph_no_external_root",
    "const/4 v0, 0x0",
    "return-object v0",
)
_FIFA_FC27_EFFECTIVE_ROOT_CALL = (
    "invoke-static {}, Lcom/ea/gp/fifaworld/fifa;"
    "->GetPrimaryExternalStorageDirectoryFile()Ljava/io/File;"
)
_FIFA_FC27_EXTERNAL_ROOT_CALL = (
    "invoke-static {}, Lcom/fastman92/main_activity_launcher/Environment;"
    "->getExternalStorageDirectory()Ljava/io/File;"
)
_FIFA_FC27_ENVIRONMENT_PRIVATE_ROOT_BRANCH = (
    "sget-object v0, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;",
    'const-string v1, "AndUnpr"',
    "invoke-virtual {v1, v0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z",
    "move-result v0",
    "if-eqz v0, :cond_cnph_environment_shared_root",
    "const/4 v0, 0x0",
    "const/4 v1, 0x0",
    "invoke-static {v0, v1}, Lcom/fastman92/main_activity_launcher/Functions;->getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_environment_shared_root",
    "new-instance v1, Ljava/io/File;",
    "invoke-direct {v1, v0}, Ljava/io/File;-><init>(Ljava/lang/String;)V",
    "invoke-virtual {v1}, Ljava/io/File;->getParentFile()Ljava/io/File;",
    "move-result-object v0",
    "if-eqz v0, :cond_cnph_environment_shared_root",
    "return-object v0",
    ":cond_cnph_environment_shared_root",
)


def _find_fifa_class_smali_file(decoded_dir: Path, relative_path: str) -> Path:
    candidates = sorted(decoded_dir.glob("smali*/" + relative_path))
    if len(candidates) != 1 or not candidates[0].is_file():
        raise ValueError("Apktool must decode exactly one " + relative_path + " file.")
    return candidates[0]


def _ensure_fifa_primary_root_method(path: Path, *, apply: bool) -> bool:
    text = path.read_text(encoding="utf-8")
    if _FIFA_FC27_PRIMARY_ROOT_METHOD_SIGNATURE in text:
        block, _, _ = _extract_fifa_smali_method(
            text, _FIFA_FC27_PRIMARY_ROOT_METHOD_SIGNATURE
        )
        if _normalise_fifa_smali_branch_labels(
            _fifa_smali_instructions(block)
        ) == _normalise_fifa_smali_branch_labels(
            _FIFA_FC27_PRIMARY_ROOT_METHOD_INSTRUCTIONS
        ):
            return True
        raise ValueError("FIFA effective primary-root helper exists with unexpected instructions.")
    if not apply:
        return False
    method = (
        "\n.method public static GetPrimaryExternalStorageDirectoryFile()Ljava/io/File;\n"
        "    .locals 3\n"
        "    .line 371\n"
        + "".join("    " + instruction + "\n" for instruction in _FIFA_FC27_PRIMARY_ROOT_METHOD_INSTRUCTIONS)
        + ".end method\n"
    )
    path.write_text(text.rstrip() + "\n" + method, encoding="utf-8")
    return True


def _rewrite_fifa_smali_method_call(
    path: Path,
    signature: str,
    old_call: str,
    new_call: str,
    expected_count: int,
    *,
    apply: bool,
) -> bool:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    block, start, end = _extract_fifa_smali_method(text, signature)
    instructions = _fifa_smali_instructions(block)
    old_count = instructions.count(old_call)
    new_count = instructions.count(new_call)
    if old_count == 0 and new_count == expected_count:
        return True
    if old_count != expected_count or new_count:
        raise ValueError("FIFA method call count changed or was only partially patched: " + signature)
    if not apply:
        return False

    method_lines = lines[start:end + 1]
    replaced = 0
    output: list[str] = []
    for line in method_lines:
        if line.strip() == old_call:
            indent = line[:len(line) - len(line.lstrip())]
            newline = "\r\n" if line.endswith("\r\n") else "\n"
            output.append(indent + new_call + newline)
            replaced += 1
        else:
            output.append(line)
    if replaced != expected_count:
        raise ValueError("FIFA method source-line replacement count changed: " + signature)
    lines[start:end + 1] = output
    path.write_text("".join(lines), encoding="utf-8")
    return True


def _fifa_private_root_calls_are_patched(
    path: Path,
    replacements: tuple[tuple[str, int], ...],
) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
        for signature, expected_count in replacements:
            block, _, _ = _extract_fifa_smali_method(text, signature)
            instructions = _fifa_smali_instructions(block)
            if instructions.count(_FIFA_FC27_EFFECTIVE_ROOT_CALL) != expected_count:
                return False
            if _FIFA_FC27_EXTERNAL_ROOT_CALL in instructions:
                return False
        return True
    except (OSError, ValueError):
        return False


_FIFA_FC27_FIFA_ROOT_REPLACEMENTS = (
    (".method public static GetPrimaryExternalStorageDirectoryRoot()Ljava/lang/String;", 1),
    (".method appHasLocalData()Z", 2),
    (".method expansionFilesDelivered()Z", 1),
)
_FIFA_FC27_HELPER_ROOT_REPLACEMENTS = (
    (".method public static getFilesystemRoot(Ljava/lang/String;)Ljava/io/File;", 1),
    (".method public static getSaveFilePath(Landroid/content/Context;)Ljava/lang/String;", 1),
    (".method public static isFilenameValid(Ljava/lang/String;)Z", 1),
)
# The Fastman92 expansion-file scanner is an AndUnpr path consumer too.
# Its direct Android Environment call bypasses our storage-mode-aware wrapper.
_FIFA_FC27_ANDROID_EXTERNAL_ROOT_CALL = (
    "invoke-static {}, Landroid/os/Environment;->getExternalStorageDirectory()Ljava/io/File;"
)
_FIFA_FC27_FUNCTION_EXTERNAL_ROOT_REPLACEMENTS = (
    (".method static getAPKExpansionFiles(Landroid/content/Context;II)[Ljava/lang/String;", 1),
)




def _rewrite_fifa_private_root_method(
    path: Path,
    signature: str,
    expected_locals: str,
    branch: tuple[str, ...],
    *,
    apply: bool,
) -> bool:
    """Redirect one Fastman92 AndUnpr root lookup without overriding Context.getFilesDir()."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    block, start, end = _extract_fifa_smali_method(text, signature)
    if not any(line.strip() == expected_locals for line in block.splitlines()):
        raise ValueError("FIFA private-root method register layout changed: " + signature)

    instructions = _fifa_smali_instructions(block)
    if _fifa_smali_branch_matches(instructions, branch):
        return True
    if _fifa_smali_private_branch_markers_present(instructions, branch):
        raise ValueError("FIFA private-root branch is partial or misplaced: " + signature)
    if not apply:
        return False

    method_lines = lines[start:end + 1]
    line_index = next(
        (index for index, line in enumerate(method_lines) if line.strip().startswith(".line ")),
        None,
    )
    if line_index is None:
        raise ValueError("FIFA private-root method has no source-line anchor: " + signature)
    anchor = method_lines[line_index]
    indent = anchor[:len(anchor) - len(anchor.lstrip())]
    newline = "\r\n" if "\r\n" in text else "\n"
    method_lines[line_index:line_index] = [
        indent + instruction + newline for instruction in branch
    ]
    lines[start:end + 1] = method_lines
    path.write_text("".join(lines), encoding="utf-8")
    return True


def _patch_fifa_fc27_private_root_redirects(decoded_dir: Path) -> None:
    functions = _find_fifa_smali_file(decoded_dir, "Functions.smali")
    _rewrite_fifa_private_root_method(
        functions,
        ".method public static getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;",
        ".locals 4",
        _FIFA_FC27_PRIVATE_FUNCTION_BRANCH,
        apply=True,
    )

    for signature, expected_count in _FIFA_FC27_FUNCTION_EXTERNAL_ROOT_REPLACEMENTS:
        _rewrite_fifa_smali_method_call(
            functions,
            signature,
            _FIFA_FC27_ANDROID_EXTERNAL_ROOT_CALL,
            _FIFA_FC27_EXTERNAL_ROOT_CALL,
            expected_count,
            apply=True,
        )

    fifa = _find_fifa_class_smali_file(decoded_dir, "com/ea/gp/fifaworld/fifa.smali")
    _ensure_fifa_primary_root_method(fifa, apply=True)

    environment = _find_fifa_smali_file(decoded_dir, "Environment.smali")
    _rewrite_fifa_private_root_method(
        environment,
        ".method public static getExternalStorageDirectory()Ljava/io/File;",
        ".locals 2",
        _FIFA_FC27_ENVIRONMENT_PRIVATE_ROOT_BRANCH,
        apply=True,
    )

    for signature, expected_count in _FIFA_FC27_FIFA_ROOT_REPLACEMENTS:
        _rewrite_fifa_smali_method_call(
            fifa, signature, _FIFA_FC27_EXTERNAL_ROOT_CALL,
            _FIFA_FC27_EFFECTIVE_ROOT_CALL, expected_count, apply=True,
        )

    helpers = _find_fifa_class_smali_file(
        decoded_dir, "com/google/android/vending/expansion/downloader/Helpers.smali"
    )
    for signature, expected_count in _FIFA_FC27_HELPER_ROOT_REPLACEMENTS:
        _rewrite_fifa_smali_method_call(
            helpers, signature, _FIFA_FC27_EXTERNAL_ROOT_CALL,
            _FIFA_FC27_EFFECTIVE_ROOT_CALL, expected_count, apply=True,
        )


def _fifa_fc27_private_root_redirects_are_patched(decoded_dir: Path) -> bool:
    try:
        functions = _find_fifa_smali_file(decoded_dir, "Functions.smali")
        function_block, _, _ = _extract_fifa_smali_method(
            functions.read_text(encoding="utf-8"),
            ".method public static getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;",
        )
        if not _fifa_smali_branch_matches(
            _fifa_smali_instructions(function_block),
            _FIFA_FC27_PRIVATE_FUNCTION_BRANCH,
        ):
            return False

        for signature, expected_count in _FIFA_FC27_FUNCTION_EXTERNAL_ROOT_REPLACEMENTS:
            expansion_block, _, _ = _extract_fifa_smali_method(
                functions.read_text(encoding="utf-8"), signature
            )
            expansion_instructions = _fifa_smali_instructions(expansion_block)
            if expansion_instructions.count(_FIFA_FC27_EXTERNAL_ROOT_CALL) != expected_count:
                return False
            if _FIFA_FC27_ANDROID_EXTERNAL_ROOT_CALL in expansion_instructions:
                return False

        fifa = _find_fifa_class_smali_file(decoded_dir, "com/ea/gp/fifaworld/fifa.smali")
        if not _ensure_fifa_primary_root_method(fifa, apply=False):
            return False
        if not _fifa_private_root_calls_are_patched(fifa, _FIFA_FC27_FIFA_ROOT_REPLACEMENTS):
            return False

        environment = _find_fifa_smali_file(decoded_dir, "Environment.smali")
        environment_block, _, _ = _extract_fifa_smali_method(
            environment.read_text(encoding="utf-8"),
            ".method public static getExternalStorageDirectory()Ljava/io/File;",
        )
        if not _fifa_smali_branch_matches(
            _fifa_smali_instructions(environment_block),
            _FIFA_FC27_ENVIRONMENT_PRIVATE_ROOT_BRANCH,
        ):
            return False

        helpers = _find_fifa_class_smali_file(
            decoded_dir, "com/google/android/vending/expansion/downloader/Helpers.smali"
        )
        return _fifa_private_root_calls_are_patched(helpers, _FIFA_FC27_HELPER_ROOT_REPLACEMENTS)
    except (OSError, ValueError):
        return False


def _verify_fifa_fc27_original_roots(decoded_dir: Path) -> bool:
    """Preserve the game private APIs and verify Fastman92 storage-mode-specific routing."""
    altered = _find_fifa_smali_file(decoded_dir, "AlteredContext.smali")
    settings = _find_fifa_smali_file(decoded_dir, "SettingsLoader.smali")
    functions = _find_fifa_smali_file(decoded_dir, "Functions.smali")
    environment = _find_fifa_smali_file(decoded_dir, "Environment.smali")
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


    functions_text = functions.read_text(encoding="utf-8")
    functions_block, _, _ = _extract_fifa_smali_method(
        functions_text,
        ".method public static getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;",
    )
    function_instructions = _fifa_smali_instructions(functions_block)
    function_branch_present = _fifa_smali_branch_matches(
        function_instructions, _FIFA_FC27_PRIVATE_FUNCTION_BRANCH
    )
    if function_branch_present or _fifa_smali_private_branch_markers_present(
        function_instructions, _FIFA_FC27_PRIVATE_FUNCTION_BRANCH
    ):
        raise ValueError("FIFA must retain the original shared external AndUnpr root.")
    function_fallback = function_instructions
    if (
        "sget-object v0, Lcom/fastman92/main_activity_launcher/Functions;->getPathToSDcardFromAndroidDir_pattern:Ljava/util/regex/Pattern;"
        not in function_fallback
        or "sget-object v3, Lcom/fastman92/main_activity_launcher/Settings;->AndroidDirectory:Ljava/lang/String;"
        not in function_fallback
    ):
        raise ValueError("Fastman92's original non-private storage fallback changed.")

    environment_text = environment.read_text(encoding="utf-8")
    environment_block, _, _ = _extract_fifa_smali_method(
        environment_text,
        ".method public static getExternalStorageDirectory()Ljava/io/File;",
    )
    environment_instructions = _fifa_smali_instructions(environment_block)
    environment_branch_present = _fifa_smali_branch_matches(
        environment_instructions, _FIFA_FC27_ENVIRONMENT_PRIVATE_ROOT_BRANCH
    )
    if environment_branch_present or _fifa_smali_private_branch_markers_present(
        environment_instructions, _FIFA_FC27_ENVIRONMENT_PRIVATE_ROOT_BRANCH
    ):
        raise ValueError("FIFA must retain Android's original shared external-storage root.")
    environment_fallback = environment_instructions
    if _normalise_fifa_smali_branch_labels(
        environment_fallback
    ) != _normalise_fifa_smali_branch_labels([
        "sget-object v0, Lcom/fastman92/main_activity_launcher/Settings;->ExternalStorageDirectory:Ljava/lang/String;",
        "if-eqz v0, :cond_0",
        "new-instance v0, Ljava/io/File;",
        "sget-object v1, Lcom/fastman92/main_activity_launcher/Settings;->ExternalStorageDirectory:Ljava/lang/String;",
        "invoke-direct {v0, v1}, Ljava/io/File;-><init>(Ljava/lang/String;)V",
        "return-object v0",
        ":cond_0",
        "const/4 v0, 0x0",
        "return-object v0",
    ]):
        raise ValueError("Fastman92's original non-AndUnpr external-storage fallback changed.")


    fifa_path = _find_fifa_class_smali_file(decoded_dir, "com/ea/gp/fifaworld/fifa.smali")
    fifa_text = fifa_path.read_text(encoding="utf-8")
    for signature, expected_count in _FIFA_FC27_FIFA_ROOT_REPLACEMENTS:
        block, _, _ = _extract_fifa_smali_method(fifa_text, signature)
        instructions = _fifa_smali_instructions(block)
        if instructions.count(_FIFA_FC27_EXTERNAL_ROOT_CALL) != expected_count or _FIFA_FC27_EFFECTIVE_ROOT_CALL in instructions:
            raise ValueError("FIFA must retain its original shared AndUnpr lookup: " + signature)

    helpers_path = _find_fifa_class_smali_file(
        decoded_dir, "com/google/android/vending/expansion/downloader/Helpers.smali"
    )
    helpers_text = helpers_path.read_text(encoding="utf-8")
    for signature, expected_count in _FIFA_FC27_HELPER_ROOT_REPLACEMENTS:
        block, _, _ = _extract_fifa_smali_method(helpers_text, signature)
        instructions = _fifa_smali_instructions(block)
        if instructions.count(_FIFA_FC27_EXTERNAL_ROOT_CALL) != expected_count or _FIFA_FC27_EFFECTIVE_ROOT_CALL in instructions:
            raise ValueError("Expansion downloader must retain the original shared AndUnpr lookup: " + signature)

    for signature, expected_count in _FIFA_FC27_FUNCTION_EXTERNAL_ROOT_REPLACEMENTS:
        block, _, _ = _extract_fifa_smali_method(functions_text, signature)
        instructions = _fifa_smali_instructions(block)
        if instructions.count(_FIFA_FC27_ANDROID_EXTERNAL_ROOT_CALL) != expected_count or _FIFA_FC27_EXTERNAL_ROOT_CALL in instructions:
            raise ValueError("Fastman92 expansion lookup must retain Android's original external root: " + signature)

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


def _verify_fifa_fc27_private_root_redirects(decoded_dir: Path) -> bool:
    """Raise the precise failing Fastman92/FIFA root check instead of hiding it."""
    functions = _find_fifa_smali_file(decoded_dir, "Functions.smali")
    function_block, _, _ = _extract_fifa_smali_method(
        functions.read_text(encoding="utf-8"),
        ".method public static getPathToAndroidUnprotectedDir(Ljava/lang/String;Z)Ljava/lang/String;",
    )
    if not _fifa_smali_branch_matches(
        _fifa_smali_instructions(function_block),
        _FIFA_FC27_PRIVATE_FUNCTION_BRANCH,
    ):
        raise ValueError(
            "Functions.smali: getPathToAndroidUnprotectedDir is missing the expected "
            "AndUnpr private-storage branch at the start of the method."
        )

    fifa = _find_fifa_class_smali_file(decoded_dir, "com/ea/gp/fifaworld/fifa.smali")
    if not _ensure_fifa_primary_root_method(fifa, apply=False):
        raise ValueError(
            "fifa.smali: GetPrimaryExternalStorageDirectoryFile() helper is missing."
        )

    def verify_calls(path: Path, replacements: tuple[tuple[str, int], ...], label: str) -> None:
        text = path.read_text(encoding="utf-8")
        for signature, expected_count in replacements:
            block, _, _ = _extract_fifa_smali_method(text, signature)
            instructions = _fifa_smali_instructions(block)
            actual_count = instructions.count(_FIFA_FC27_EFFECTIVE_ROOT_CALL)
            original_count = instructions.count(_FIFA_FC27_EXTERNAL_ROOT_CALL)
            if actual_count != expected_count or original_count:
                raise ValueError(
                    f"{label}: {signature}: expected {expected_count} private-root calls "
                    f"and zero old external-root calls; found private={actual_count}, "
                    f"old_external={original_count}."
                )

    verify_calls(fifa, _FIFA_FC27_FIFA_ROOT_REPLACEMENTS, "fifa.smali")

    environment = _find_fifa_smali_file(decoded_dir, "Environment.smali")
    environment_block, _, _ = _extract_fifa_smali_method(
        environment.read_text(encoding="utf-8"),
        ".method public static getExternalStorageDirectory()Ljava/io/File;",
    )
    if not _fifa_smali_branch_matches(
        _fifa_smali_instructions(environment_block),
        _FIFA_FC27_ENVIRONMENT_PRIVATE_ROOT_BRANCH,
    ):
        raise ValueError(
            "Environment.smali: getExternalStorageDirectory still exposes the shared "
            "storage root when AndUnpr is selected."
        )

    helpers = _find_fifa_class_smali_file(
        decoded_dir, "com/google/android/vending/expansion/downloader/Helpers.smali"
    )
    verify_calls(helpers, _FIFA_FC27_HELPER_ROOT_REPLACEMENTS, "Helpers.smali")
    return True


def _verify_fifa_fc27_smali_patch(decoded_dir: Path) -> bool:
    """Verify each independent Smali requirement and preserve its failure reason."""
    settings_loader = _find_fifa_smali_file(decoded_dir, "SettingsLoader.smali")
    try:
        if not _rewrite_fifa_fc27_nomedia_guard(settings_loader, apply=False):
            raise ValueError("the AndUnpr guard was not found immediately after the original .nomedia gate.")
    except Exception as exc:
        raise ValueError(f".nomedia bypass check failed: {type(exc).__name__}: {exc}") from exc

    try:
        _verify_fifa_fc27_original_roots(decoded_dir)
    except Exception as exc:
        raise ValueError(f"original FIFA/Fastman92 storage-path preservation check failed: {type(exc).__name__}: {exc}") from exc

    return True


def _fifa_fc27_smali_is_patched(decoded_dir: Path) -> bool:
    try:
        return _verify_fifa_fc27_smali_patch(decoded_dir)
    except Exception:
        return False


def _patch_fifa_fc27_smali(decoded_dir: Path) -> None:
    settings_loader = _find_fifa_smali_file(decoded_dir, "SettingsLoader.smali")
    _verify_fifa_fc27_original_roots(decoded_dir)
    _rewrite_fifa_fc27_nomedia_guard(settings_loader, apply=True)
    _verify_fifa_fc27_smali_patch(decoded_dir)


def _patch_fifa_fc27_receiver_manifest(decoded_dir: Path) -> None:
    manifest_path = Path(decoded_dir) / "AndroidManifest.xml"
    if not manifest_path.is_file():
        raise FileNotFoundError("FIFA AndroidManifest.xml is missing after Apktool decode.")

    android_ns = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", android_ns)
    tree = ET.parse(manifest_path)
    manifest = tree.getroot()
    application = manifest.find("application")
    if application is None:
        raise ValueError("FIFA manifest has no application element.")

    android_name = "{" + android_ns + "}name"
    android_value = "{" + android_ns + "}value"
    required_permissions = (
        "android.permission.INTERNET",
        "android.permission.WAKE_LOCK",
        "android.permission.FOREGROUND_SERVICE",
        "android.permission.FOREGROUND_SERVICE_DATA_SYNC",
        # FIFA checks these declarations before enabling its launch UI.
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
    )
    present_permissions = {
        node.get(android_name, "") for node in manifest.findall("uses-permission")
    }
    for permission in required_permissions:
        if permission not in present_permissions:
            node = ET.Element("uses-permission")
            node.set(android_name, permission)
            manifest.insert(0, node)

    receiver_meta = next(
        (
            node for node in application.findall("meta-data")
            if node.get(android_name) == "com.kafianet.privategame.ROOT"
        ),
        None,
    )
    if receiver_meta is None:
        receiver_meta = ET.SubElement(application, "meta-data")
        receiver_meta.set(android_name, "com.kafianet.privategame.ROOT")
    receiver_meta.set(android_value, FIFA_FC27_RECEIVER_ROOT)

    activity_name = "com.kafianet.privategame.PrivateGameControlActivity"
    activity = next(
        (node for node in application.findall("activity") if node.get(android_name) == activity_name),
        None,
    )
    if activity is None:
        activity = ET.SubElement(application, "activity")
        activity.set(android_name, activity_name)
    activity.set("{" + android_ns + "}exported", "true")
    activity.set("{" + android_ns + "}permission", "android.permission.DUMP")
    activity.set("{" + android_ns + "}excludeFromRecents", "true")
    activity.set("{" + android_ns + "}noHistory", "true")
    activity.set("{" + android_ns + "}theme", "@android:style/Theme.Translucent.NoTitleBar")

    service_name = "com.kafianet.privategame.PrivateGameReceiverService"
    service = next(
        (node for node in application.findall("service") if node.get(android_name) == service_name),
        None,
    )
    if service is None:
        service = ET.SubElement(application, "service")
        service.set(android_name, service_name)
    service.set("{" + android_ns + "}exported", "false")
    service.set("{" + android_ns + "}stopWithTask", "false")
    service.set("{" + android_ns + "}foregroundServiceType", "dataSync")
    tree.write(manifest_path, encoding="utf-8", xml_declaration=True)


def _verify_fifa_fc27_receiver_manifest(decoded_dir: Path) -> bool:
    """Raise a field-specific error for a missing or incorrect receiver manifest entry."""
    manifest_path = Path(decoded_dir) / "AndroidManifest.xml"
    if not manifest_path.is_file():
        raise FileNotFoundError("AndroidManifest.xml is missing after Apktool decode.")
    try:
        root = ET.parse(manifest_path).getroot()
    except ET.ParseError as exc:
        raise ValueError(f"AndroidManifest.xml is not valid XML: {exc}") from exc

    app = root.find("application")
    if app is None:
        raise ValueError("AndroidManifest.xml has no application element.")

    android_ns = "{" + "http://schemas.android.com/apk/res/android" + "}"
    meta = next(
        (
            node for node in app.findall("meta-data")
            if node.get(android_ns + "name") == "com.kafianet.privategame.ROOT"
        ),
        None,
    )
    if meta is None:
        raise ValueError("Manifest meta-data com.kafianet.privategame.ROOT is missing.")
    actual_root = meta.get(android_ns + "value")
    if actual_root != FIFA_FC27_RECEIVER_ROOT:
        raise ValueError(
            "Manifest root meta-data value mismatch: "
            f"expected={FIFA_FC27_RECEIVER_ROOT!r}, actual={actual_root!r}."
        )

    activities = {
        node.get(android_ns + "name", "") for node in app.findall("activity")
    }
    services = {
        node.get(android_ns + "name", "") for node in app.findall("service")
    }
    permissions = {
        node.get(android_ns + "name", "") for node in root.findall("uses-permission")
    }
    missing_components = []
    if "com.kafianet.privategame.PrivateGameControlActivity" not in activities:
        missing_components.append("PrivateGameControlActivity")
    if "com.kafianet.privategame.PrivateGameReceiverService" not in services:
        missing_components.append("PrivateGameReceiverService")
    missing_permissions = sorted({
        "android.permission.INTERNET",
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
    } - permissions)
    if missing_components or missing_permissions:
        raise ValueError(
            "Manifest receiver declarations incomplete: "
            f"missing_components={missing_components}, missing_permissions={missing_permissions}."
        )
    return True


def _fifa_fc27_receiver_manifest_is_patched(decoded_dir: Path) -> bool:
    try:
        return _verify_fifa_fc27_receiver_manifest(decoded_dir)
    except Exception:
        return False


def _find_fifa_fc27_receiver_dex() -> tuple[Path, bytes]:
    module_root = Path(__file__).resolve().parent.parent
    executable_dir = Path(sys.executable).resolve().parent
    candidates = (
        module_root / "android_support" / "private_game_receiver" / "classes.dex",
        module_root / "build" / "android_support" / "private_game_receiver" / "classes.dex",
        executable_dir / "_internal" / "android_support" / "private_game_receiver" / "classes.dex",
        executable_dir / "android_support" / "private_game_receiver" / "classes.dex",
    )
    for candidate in candidates:
        if not candidate.is_file():
            continue
        payload = candidate.read_bytes()
        if (
            len(payload) >= 4096
            and payload.startswith(b"dex\n")
            and b"PrivateGameReceiverService" in payload
            and b"PrivateGameControlActivity" in payload
        ):
            return candidate, payload
        raise ValueError("ملف مستقبل نقل FIFA المدمج غير صالح: " + str(candidate))
    raise FileNotFoundError("ملف مستقبل النقل classes.dex غير موجود داخل حزمة CN PlayHub.")


def _next_fifa_receiver_dex_name(existing_names: set[str]) -> str:
    for index in range(3, 100):
        candidate = "classes" + str(index) + ".dex"
        if candidate not in existing_names:
            return candidate
    raise ValueError("لا توجد خانة DEX متاحة لإضافة مستقبل نقل FIFA.")


def _apk_has_fifa_receiver_dex(archive: zipfile.ZipFile, expected_dex: bytes) -> bool:
    """Accept only an APK containing exactly the currently shipped receiver DEX bytes."""
    matches = 0
    for name in archive.namelist():
        if not re.fullmatch(r"classes(?:[3-9]|[1-9][0-9]+)\.dex", name):
            continue
        payload = archive.read(name)
        if payload == expected_dex:
            matches += 1
        elif (
            b"PrivateGameReceiverService" in payload
            and b"PrivateGameControlActivity" in payload
        ):
            return False
    return matches == 1



def _apk_contains_fifa_receiver_dex(archive: zipfile.ZipFile) -> bool:
    """Recognize an already modified CN PlayHub APK even when it has been renamed."""
    for name in archive.namelist():
        if not re.fullmatch(r"classes(?:[3-9]|[1-9][0-9]+)\.dex", name):
            continue
        payload = archive.read(name)
        if (
            b"PrivateGameReceiverService" in payload
            and b"PrivateGameControlActivity" in payload
        ):
            return True
    return False


def _fifa_fc27_diagnostic(message: str) -> None:
    """Write FIFA verifier diagnostics through the app's existing redirected stdout log."""
    try:
        print("FIFA APK VERIFY | " + str(message), flush=True)
    except Exception:
        pass


def _verify_fifa_fc27_apk_root(
    apk_path: Path,
    tools: FifaFc27SdkTools,
    *,
    diagnostic: bool = False,
) -> bool:
    """Run the full APK verifier and preserve the exact failing stage and exception."""
    stage = "receiver DEX asset"
    def report(message: str) -> None:
        if diagnostic:
            _fifa_fc27_diagnostic(message)

    try:
        apk_path = Path(apk_path)
        report("START | unsigned APK | " + str(apk_path))
        _receiver_dex_path, expected_receiver_dex = _find_fifa_fc27_receiver_dex()
        report("PASS | bundled receiver DEX located")

        stage = "APK ZIP DEX layout and receiver DEX identity"
        with zipfile.ZipFile(apk_path, "r") as archive:
            names = set(archive.namelist())
            missing = sorted({"classes.dex", "classes2.dex"} - names)
            if missing:
                raise ValueError("APK is missing required original DEX files: " + ", ".join(missing))
            if not _apk_has_fifa_receiver_dex(archive, expected_receiver_dex):
                raise ValueError(
                    "Receiver DEX does not match the currently bundled classes.dex exactly, "
                    "or a stale/duplicate receiver DEX is present."
                )
        report("PASS | APK ZIP DEX layout and exact receiver DEX")

        with tempfile.TemporaryDirectory(prefix="cnplayhub_fc27_verify_") as temporary:
            root = Path(temporary)
            ascii_apk = root / "fifa_verify.apk"
            decoded_dir = root / "decoded"
            shutil.copy2(apk_path, ascii_apk)

            stage = "Apktool decode"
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
            report("PASS | Apktool decode")

            stage = "Smali .nomedia and storage-path checks"
            _verify_fifa_fc27_smali_patch(decoded_dir)
            report("PASS | .nomedia bypass and original shared AndUnpr paths")

            stage = "AndroidManifest receiver and shared-root checks"
            _verify_fifa_fc27_receiver_manifest(decoded_dir)
            report("PASS | manifest root, receiver activity/service, and permissions")

        report("PASS | final unsigned APK verification")
        return True
    except Exception as exc:
        report(
            "FAIL | stage=" + stage
            + " | exception=" + type(exc).__name__
            + " | reason=" + str(exc)
        )
        raise


def _is_dex_root_patched(
    apk_path: Path,
    tools: FifaFc27SdkTools,
) -> bool:
    """Boolean compatibility wrapper; strict verification keeps the actual cause."""
    try:
        return _verify_fifa_fc27_apk_root(apk_path, tools)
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





def _verify_fifa_fc27_apk_identity_and_signature(
    apk_path: Path,
    tools: FifaFc27SdkTools,
) -> str:
    """Run aapt/apksigner against an ASCII temporary path, supporting Arabic source folders."""
    with tempfile.TemporaryDirectory(prefix="cnplayhub_fc27_identity_") as temporary:
        ascii_apk = Path(temporary) / "FC_27_MOBILE.verify.apk"
        shutil.copy2(apk_path, ascii_apk)
        _verify_apk_identity(ascii_apk, tools)
        return _verify_apk_signature(ascii_apk, tools)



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


def _backup_stale_fifa_fc27_output(output_apk: Path) -> Path:
    """Preserve an obsolete/invalid generated companion before rebuilding it."""
    output_apk = Path(output_apk)
    if not output_apk.is_file():
        raise FileNotFoundError("Stale FIFA output APK is missing: " + str(output_apk))
    stale_digest = hashlib.sha256(output_apk.read_bytes()).hexdigest()
    stem = output_apk.stem + "_PREVIOUS_" + stale_digest[:12]
    candidate = output_apk.with_name(stem + output_apk.suffix)
    suffix = 2
    while candidate.exists():
        candidate = output_apk.with_name(stem + "_" + str(suffix) + output_apk.suffix)
        suffix += 1
    os.replace(output_apk, candidate)
    return candidate


def patch_fifa_fc27_apk(
    source_apk: str | Path,
    *,
    tools: FifaFc27SdkTools | None = None,
) -> Path:
    """Build a signed FIFA APK with the AndUnpr batch receiver embedded."""
    source = Path(source_apk).expanduser().resolve(strict=True)
    if not source.is_file():
        raise FileNotFoundError("ملف APK FIFA الأصلي غير موجود: " + str(source))
    tools = tools or _find_android_sdk_tools()
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    # Keep the original APK and its patched companion together. The original is read-only.
    output_apk = source.with_name(
        "FC_27_MOBILE_ANDUNPR_BATCH_" + source_digest[:12] + ".apk"
    )
    receiver_dex_path, receiver_dex_bytes = _find_fifa_fc27_receiver_dex()

    with zipfile.ZipFile(source, "r") as source_archive:
        source_has_receiver = _apk_contains_fifa_receiver_dex(source_archive)
    source_name_marks_patch = any(
        marker in source.stem.casefold()
        for marker in ("andunpr", "cnplayhub", "nomedia_only", "private_root")
    )
    if source_has_receiver or source_name_marks_patch:
        try:
            _verify_fifa_fc27_apk_root(source, tools, diagnostic=True)
            _verify_fifa_fc27_apk_identity_and_signature(source, tools)
            return source
        except Exception as exc:
            raise ValueError(
                "ملف FIFA المحدد يبدو نسخة معدّلة سابقًا؛ حافظنا عليه ولم نعد ترقيعه. "
                "فشل التحقق الحالي: " + str(exc)
            ) from exc

    if _is_dex_root_patched(source, tools):
        _verify_fifa_fc27_apk_identity_and_signature(source, tools)
        return source

    if output_apk.is_file():
        try:
            _verify_fifa_fc27_apk_root(output_apk, tools, diagnostic=True)
            _verify_fifa_fc27_apk_identity_and_signature(output_apk, tools)
            return output_apk
        except Exception as exc:
            stale_backup = _backup_stale_fifa_fc27_output(output_apk)
            _fifa_fc27_diagnostic(
                "STALE PATCHED APK PRESERVED | backup=" + str(stale_backup)
                + " | verification_error=" + type(exc).__name__ + ": " + str(exc)
            )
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
        _patch_fifa_fc27_receiver_manifest(decoded_dir)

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
                receiver_dex_name = _next_fifa_receiver_dex_name(set(names))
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
                    rebuilt.writestr(receiver_dex_name, receiver_dex_bytes)
        except zipfile.BadZipFile as exc:
            raise ValueError("APK FIFA المعاد بناؤه ليس أرشيف ZIP صالحًا.") from exc

        with zipfile.ZipFile(unsigned_apk, "r") as rebuilt:
            if rebuilt.testzip():
                raise ValueError("فشل فحص ZIP بعد تعديل .nomedia.")
        try:
            _verify_fifa_fc27_apk_root(unsigned_apk, tools, diagnostic=True)
        except Exception as exc:
            raise ValueError("فشل التحقق النهائي من APK FIFA: " + str(exc)) from exc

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

        final_ascii_apk = temporary_root / "FC_27_MOBILE.final.verify.apk"
        shutil.copy2(signed_apk, final_ascii_apk)
        _verify_apk_identity(final_ascii_apk, tools)
        if _verify_apk_signature(final_ascii_apk, tools) != source_signer:
            raise ValueError("شهادة نسخة FIFA المؤقتة لا تطابق شهادة المصدر.")
        if not _is_dex_root_patched(final_ascii_apk, tools):
            raise ValueError("فشل التحقق من نسخة FIFA المؤقتة قبل النشر.")

        if hashlib.sha256(source.read_bytes()).hexdigest() != source_digest:
            raise RuntimeError(
                "تغير ملف FC_27_MOBILE.apk الأصلي أثناء التعديل؛ "
                "أوقفنا النشر ولم نكتب فوق المصدر."
            )

        # Copy only after all Android tools pass against the ASCII temp path.
        # The Arabic sibling path is handled by Python file I/O only.
        sibling_temporary = output_apk.with_name(
            output_apk.name + "." + secrets.token_hex(8) + ".tmp"
        )
        try:
            shutil.copy2(final_ascii_apk, sibling_temporary)
            ascii_digest = hashlib.sha256(final_ascii_apk.read_bytes()).hexdigest()
            sibling_digest = hashlib.sha256(sibling_temporary.read_bytes()).hexdigest()
            if (
                sibling_digest != ascii_digest
                or sibling_temporary.stat().st_size != final_ascii_apk.stat().st_size
            ):
                raise RuntimeError("نسخة FIFA المنشورة بجانب المصدر لا تطابق ملف التحقق المؤقت.")
            with zipfile.ZipFile(sibling_temporary, "r") as copied_archive:
                bad_member = copied_archive.testzip()
                if bad_member:
                    raise ValueError("نسخة FIFA المنسوخة بجانب المصدر تالفة عند: " + bad_member)
            if hashlib.sha256(source.read_bytes()).hexdigest() != source_digest:
                raise RuntimeError("تغير APK المصدر قبل نشر النسخة المعدّلة؛ لم نلمس المصدر.")
            sibling_temporary.replace(output_apk)
        finally:
            try:
                sibling_temporary.unlink()
            except FileNotFoundError:
                pass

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



def _fifa_fc27_storage_permission_granted(adb: _SafeGtaIvAdb) -> bool:
    """Read the actual Android runtime permission state for FIFA's shared AndUnpr root."""
    checked = adb.run(
        [
            "shell", "pm", "check-permission",
            "android.permission.WRITE_EXTERNAL_STORAGE",
            FIFA_FC27_PACKAGE,
        ],
        timeout=20,
    )
    checked_text = _result_text(checked).strip()
    if checked.returncode == 0:
        if re.search(r"(?im)^\\s*granted\\s*$", checked_text):
            return True
        if re.search(r"(?im)^\\s*denied\\s*$", checked_text):
            return False

    # Keep a read-only fallback for Android builds whose package-manager shell
    # does not implement "pm check-permission" consistently.
    details = adb.run(
        ["shell", "dumpsys", "package", FIFA_FC27_PACKAGE],
        timeout=30,
    )
    match = re.search(
        r"(?im)^\\s*android\\.permission\\.WRITE_EXTERNAL_STORAGE:\\s*granted=(true|false)\\b",
        _result_text(details),
    )
    return bool(match and match.group(1).casefold() == "true")


def _force_stop_fifa_game(adb: _SafeGtaIvAdb) -> None:
    """Stop FIFA after its permission prompt or while unwinding a cancelled wait."""
    try:
        adb.run(["shell", "am", "force-stop", FIFA_FC27_PACKAGE], timeout=30)
    except Exception:
        pass


def _ensure_fifa_storage_permission(adb: _SafeGtaIvAdb, engine: Any) -> None:
    """Open FIFA only when needed, wait for WRITE_EXTERNAL_STORAGE, then close it."""
    if engine._cancel_event.is_set():
        _force_stop_fifa_game(adb)
        raise RuntimeError("تم إلغاء FIFA قبل طلب إذن التخزين.")

    already_granted = _fifa_fc27_storage_permission_granted(adb)
    if not already_granted:
        engine.statusChanged.emit(
            "تم تثبيت FIFA المعدّلة؛ جاري فتح اللعبة لعرض طلب إذن التخزين. "
            "وافق على الإذن في الهاتف وسيغلق التطبيق تلقائيًا بعد الموافقة."
        )
        launched = adb.run_long(
            [
                "shell", "monkey", "-p", FIFA_FC27_PACKAGE,
                "-c", "android.intent.category.LAUNCHER", "1",
            ],
            timeout=60,
        )
        launch_output = _result_text(launched)
        if (
            launched.returncode != 0
            or not re.search(r"(?im)^\\s*Events injected:\\s*1\\s*$", launch_output)
        ):
            _force_stop_fifa_game(adb)
            raise RuntimeError(
                "تعذر فتح FIFA لعرض إذن التخزين: "
                + (launch_output or "Android لم يؤكد تشغيل اللعبة.")
            )

        deadline = time.monotonic() + FIFA_FC27_PERMISSION_WAIT_SECONDS
        permission_granted = False
        while time.monotonic() < deadline:
            if engine._cancel_event.is_set():
                _force_stop_fifa_game(adb)
                raise RuntimeError("تم إلغاء تثبيت FIFA أثناء انتظار إذن التخزين.")
            if _fifa_fc27_storage_permission_granted(adb):
                permission_granted = True
                break
            time.sleep(FIFA_FC27_PERMISSION_POLL_SECONDS)

        if not permission_granted:
            _force_stop_fifa_game(adb)
            raise RuntimeError(
                "انتهت مهلة انتظار إذن التخزين دون منحه؛ "
                "لم يبدأ إرسال الأرشيفات. افتح FIFA وامنح إذن الملفات ثم أعد المحاولة."
            )

    if engine._cancel_event.is_set():
        _force_stop_fifa_game(adb)
        raise RuntimeError("تم إلغاء تثبيت FIFA قبل إغلاق اللعبة وبدء النقل.")

    engine.statusChanged.emit(
        "تم تأكيد إذن التخزين؛ جاري إغلاق FIFA تلقائيًا قبل تجهيز الملفات..."
    )
    stopped = adb.run(
        ["shell", "am", "force-stop", FIFA_FC27_PACKAGE],
        timeout=30,
    )
    _require_ok(stopped, "تعذر إغلاق FIFA تلقائيًا بعد منح إذن التخزين")
    if not _fifa_fc27_storage_permission_granted(adb):
        raise RuntimeError(
            "لم يعد إذن WRITE_EXTERNAL_STORAGE ظاهرًا بعد إغلاق FIFA؛ "
            "أوقفنا الإرسال قبل لمس مجلد AndUnpr."
        )
    engine.statusChanged.emit("أُغلقت FIFA تلقائيًا وتم تأكيد إذن التخزين.")


def _send_fifa_fc27_archives_to_shared_root(
    adb: _SafeGtaIvAdb,
    engine: Any,
    sources: FifaFc27Sources,
) -> None:
    """Reuse/create local stored archives, upload every archive, then start phone extraction."""
    engine.progressChanged.emit(3, "--", "--")
    archive_dir = Path(sources.source_root).resolve() / "archive"
    cache_status: dict[str, Any] = {}
    engine.statusChanged.emit("جاري فحص أرشيفات FIFA المحفوظة في مجلد اللعبة...")
    archives = _create_fifa_transfer_archives(
        sources,
        archive_dir,
        cache_status=cache_status,
    )
    if not archives:
        raise PrivateGameTransferError("لم يتم إنشاء أرشيفات FIFA.")
    total_archive_bytes = sum(item.stat().st_size for item in archives)
    if cache_status.get("reused"):
        engine.statusChanged.emit(
            "إعادة استخدام {0} أرشيف FIFA محفوظ؛ لن نعيد إنشاءها.".format(len(archives))
        )
    else:
        engine.statusChanged.emit(
            "اكتمل إنشاء {0} أرشيف FIFA وحفظها في مجلد اللعبة.".format(len(archives))
        )

    archive_id = secrets.token_hex(12)
    transfer = PrivateGameTransferSession(
        engine=engine,
        adb=adb,
        device=str(adb.device),
        package_id=FIFA_FC27_PACKAGE,
        private_root="",
        shared_root=FIFA_FC27_FINAL_ROOT,
    )
    try:
        engine.statusChanged.emit(
            "تم منح إذن التخزين وإغلاق FIFA؛ جاري التحقق من جاهزية "
            + FIFA_FC27_FINAL_ROOT + " قبل إرسال الأرشيفات..."
        )
        health = transfer.start()
        actual_root = str(health.get("root") or "").replace("\\", "/")
        if actual_root != FIFA_FC27_FINAL_ROOT:
            raise PrivateGameTransferError(
                "مستقبل FIFA ليس على جذر AndUnpr الأصلي: " + actual_root
            )
        engine.statusChanged.emit(
            "تم تأكيد صلاحية الكتابة وجاهزية " + FIFA_FC27_FINAL_ROOT
            + "؛ يبدأ الآن إرسال أرشيفات FIFA."
        )

        last_progress_at = 0.0
        last_percent = 3

        def report_progress(done_bytes, total_bytes, file_index, file_count, file_name):
            nonlocal last_progress_at, last_percent
            now = time.monotonic()
            if now - last_progress_at < 0.15 and file_index < file_count:
                return
            ratio = min(1.0, max(0.0, done_bytes / max(1, total_bytes)))
            percent = min(99, max(last_percent, 3 + int(ratio * 96)))
            last_percent = percent
            engine.progressChanged.emit(percent, "--", "--")
            engine.statusChanged.emit(
                "FIFA: إرسال الأرشيف {0}/{1} | {2:.2f} GB".format(
                    file_index, file_count, done_bytes / (1024 * 1024 * 1024)
                )
            )
            last_progress_at = now

        uploaded = transfer.upload_files(
            [
                (
                    archive_path,
                    "{0}/{1}/{2}".format(
                        FIFA_FC27_ARCHIVE_STAGING_DIRECTORY,
                        archive_id,
                        archive_path.name,
                    ),
                )
                for archive_path in archives
            ],
            progress_callback=report_progress,
            transfer_id="fc27-archives-" + archive_id,
            transfer_total_bytes=total_archive_bytes,
            transfer_file_count=len(archives),
        )
        uploaded_archives = int(uploaded.get("files") or 0)
        if uploaded_archives != len(archives):
            raise PrivateGameTransferError(
                "لم يؤكد مستقبل FIFA استلام جميع الأرشيفات: "
                + str(uploaded_archives) + "/" + str(len(archives))
            )

        engine.statusChanged.emit(
            "اكتمل إرسال جميع أرشيفات FIFA؛ يتم الآن تشغيل التطبيق المساعد على الهاتف..."
        )
        started = transfer.begin_archive_extraction(archive_id)
        if started.get("started") is not True:
            raise PrivateGameTransferError("لم يؤكد التطبيق المساعد بدء فك أرشيفات FIFA.")

        engine.progressChanged.emit(100, "--", "--")
        engine.statusChanged.emit(
            "بدأ التطبيق المساعد فك الأرشيفات واحدًا تلو الآخر وحذف كل أرشيف بعد اكتماله؛ "
            "يمكنك فصل USB الآن."
        )
    except PrivateGameInsufficientStorageError as exc:
        raise RuntimeError("مساحة الهاتف غير كافية لاستقبال أرشيفات FIFA: " + str(exc)) from exc
    finally:
        transfer.close()



def run_fifa_fc27_private_install(
    *,
    engine: Any,
    device: str,
    sources: FifaFc27Sources,
    sync_enabled: bool = False,
) -> None:
    """Install root-reading FIFA, send stored archives, then start phone-side extraction."""
    adb = _SafeGtaIvAdb(engine, str(device))
    success = False
    message = ""
    # FIFA archives replace their staging names; the on-phone unpacker
    # overwrites original AndUnpr files after every archive has arrived.
    # The device-wide Sync preference is not used for this dedicated installer.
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

        engine.statusChanged.emit("جاري تجهيز FIFA")
        tools = _find_android_sdk_tools()
        patched_apk = patch_fifa_fc27_apk(sources.apk_path, tools=tools)

        profile = _read_fifa_device_profile(adb, current_sources, patched_apk)
        engine.statusChanged.emit(
            "توافق FIFA: " + profile.model
            + f" / Android API {profile.android_api} / armeabi-v7a."
        )

        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تثبيت FIFA قبل تحديث APK.")

        _ensure_fifa_apk_installed(adb, engine, patched_apk, tools)
        _ensure_fifa_storage_permission(adb, engine)
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء FIFA بعد تحديث APK وقبل نقل الملفات.")

        _send_fifa_fc27_archives_to_shared_root(adb, engine, current_sources)
        if engine._cancel_event.is_set():
            raise RuntimeError("تم إلغاء تدفق FIFA إلى AndUnpr.")

        success = True
        message = (
            "اكتمل إرسال أرشيفات FIFA إلى جذر AndUnpr وبدأ التطبيق المساعد فكها على الهاتف؛ "
            "يمكنك فصل الهاتف الآن. الأرشيفات ستُحذف واحدًا واحدًا بعد اكتمال فك كل منها."
        )
        engine.progressChanged.emit(100, "--", "--")
        engine.statusChanged.emit(message)
    except Exception as exc:
        message = str(exc)
        engine.statusChanged.emit("توقف إرسال FIFA: " + message)
    finally:
        engine.finished.emit(success, message)