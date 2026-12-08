"""PC-only Red Dead APK patch preparation for the Turnip bootstrap.

The source APK/archive is never modified. Unsupported or GLES-only builds are
rejected before installation. This module is intentionally separate from the
generic Android installer.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from engine.red_dead_turnip_profile import (
    RED_DEAD_PACKAGE,
    TURNIP_ANDROID_RELEASE,
    is_rockstar_officially_supported_soc,
    red_dead_install_mode,
    validate_turnip_standard_archive,
)

ANDROID_NS = "http://schemas.android.com/apk/res/android"
FACTORY_CLASS = "com.kafianet.reddead.bootstrap.RedDeadTurnipAppComponentFactory"
ORIGINAL_FACTORY_META = "com.kafianet.reddead.ORIGINAL_APP_COMPONENT_FACTORY"
TURNIP_ASSET = "assets/kafianet_red_dead/" + TURNIP_ANDROID_RELEASE["asset"]
NOTICE_ASSET = "assets/kafianet_red_dead/THIRD_PARTY_NOTICES.txt"
MAX_APK_COUNT = 32
MAX_TOTAL_APK_BYTES = 12 * 1024 * 1024 * 1024
MAX_OWNED_ARCHIVE_ENTRY_BYTES = 16 * 1024 * 1024 * 1024
VULKAN_MARKERS = (
    b"libvulkan.so",
    b"vkGetInstanceProcAddr",
    b"vkCreateInstance",
    b"vkEnumerateInstanceExtensionProperties",
)
REQUIRED_NATIVE_LIBRARIES = {
    "libkafianet_red_dead_bridge.so",
    "libbytehook.so",
    "libshadowhook.so",
    "libhook_impl.so",
    "libmain_hook.so",
}


@dataclass(frozen=True)
class RedDeadInstallSet:
    package_name: str
    apk_paths: tuple[str, ...]
    obb_files: tuple[tuple[str, str], ...]
    patched: bool
    reason: str
    source_sha256: str
    certificate_sha256: str | None


@dataclass(frozen=True)
class _ApkInput:
    archive_name: str
    local_path: Path
    is_base: bool


def _support_root(support_dir: str | Path | None = None) -> Path:
    if support_dir is not None:
        return Path(support_dir).expanduser().resolve()
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return (Path(sys._MEIPASS) / "android_support" / "red_dead_turnip").resolve()
    return (Path(__file__).resolve().parents[1] / "build" / "android_support" / "red_dead_turnip").resolve()


def _tools(root: Path) -> dict[str, Path]:
    tools = root / "tools"
    jre = tools / "jre"
    build_tools = tools / "android-build-tools"
    return {
        "java": jre / "bin" / ("java.exe" if os.name == "nt" else "java"),
        "apktool": tools / "apktool_3.0.3.jar",
        "zipalign": build_tools / ("zipalign.exe" if os.name == "nt" else "zipalign"),
        "apksigner": build_tools / "lib" / "apksigner.jar",
        "aapt": build_tools / ("aapt.exe" if os.name == "nt" else "aapt"),
        "dex": root / "bootstrap" / "classes.dex",
        "native": root / "bootstrap" / "lib" / "arm64-v8a",
        "turnip": root / TURNIP_ANDROID_RELEASE["asset"],
        "notices": root / "THIRD_PARTY_NOTICES.txt",
    }


def _run(command: list[str], *, timeout: int = 1800, cwd: Path | None = None) -> str:
    safe_command = [str(item) for item in command]
    try:
        result = subprocess.run(
            safe_command,
            cwd=str(cwd) if cwd else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
            close_fds=True,
            shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out running {Path(command[0]).name}.") from exc
    except OSError as exc:
        raise RuntimeError(
            "Red Dead PC tool could not start safely "
            f"({type(exc).__name__}: {exc}); command={safe_command!r}"
        ) from exc
    output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {Path(command[0]).name}\n"
            + output[-12000:]
        )
    return output.strip()


def _require_tools(paths: dict[str, Path]) -> None:
    missing = [f"{name}: {path}" for name, path in paths.items()
               if name in {"java", "apktool", "zipalign", "apksigner", "aapt", "dex", "turnip", "notices"}
               and not path.is_file()]
    if not paths["native"].is_dir():
        missing.append(f"native libraries: {paths['native']}")
    if missing:
        raise FileNotFoundError("Red Dead Turnip patch tools are incomplete:\n" + "\n".join(missing))
    existing = {p.name for p in paths["native"].glob("*.so")}
    absent = sorted(REQUIRED_NATIVE_LIBRARIES - existing)
    if absent:
        raise FileNotFoundError("Red Dead native bootstrap is incomplete; missing: " + ", ".join(absent))


def _safe_archive_name(raw: str) -> PurePosixPath | None:
    normalized = str(raw or "").replace("\\", "/")
    member = PurePosixPath(normalized)
    if member.is_absolute() or not member.parts or re.match(r"^[A-Za-z]:", normalized):
        return None
    if any(part in ("", ".", "..") for part in member.parts):
        return None
    return member


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_apk(path: Path) -> None:
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError(f"APK is missing or empty: {path}")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = set(archive.namelist())
            if "AndroidManifest.xml" not in names:
                raise ValueError(f"{path.name} does not contain AndroidManifest.xml.")
            bad = archive.testzip()
            if bad:
                raise ValueError(f"{path.name} failed ZIP CRC verification at {bad}.")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid APK ZIP: {path.name}") from exc


def _extract_install_set(source: Path, workspace: Path) -> tuple[list[_ApkInput], list[tuple[str, str]]]:
    source = source.expanduser().resolve(strict=True)
    if source.is_dir():
        manifest_path = source / "source_manifest.json"
        if not manifest_path.is_file():
            raise ValueError("Red Dead source folder has no verified source_manifest.json.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("package_name") != RED_DEAD_PACKAGE:
            raise ValueError("The pulled source folder is not the Red Dead package.")
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            raise ValueError("Red Dead source manifest has no APK file list.")
        base_entries = [item for item in entries if bool(item.get("is_base"))]
        if len(base_entries) != 1:
            raise ValueError("Red Dead source manifest must identify exactly one base.apk.")
        staged_dir = workspace / "source_apks"
        staged_dir.mkdir(parents=True, exist_ok=True)
        result: list[_ApkInput] = []
        ordered = base_entries + [item for item in entries if item not in base_entries]
        for index, item in enumerate(ordered):
            raw_name = str(item.get("local_file") or "")
            member = _safe_archive_name(raw_name)
            if member is None or len(member.parts) != 1:
                raise ValueError(f"Unsafe local APK filename in source manifest: {raw_name!r}")
            original = (source / member.name).resolve(strict=True)
            if original.parent != source or not original.is_file():
                raise ValueError(f"Red Dead source APK is missing or outside workspace: {raw_name}")
            expected_hash = str(item.get("sha256") or "").lower()
            actual_hash = _hash_file(original)
            if len(expected_hash) != 64 or actual_hash != expected_hash:
                raise ValueError(f"Red Dead source APK SHA-256 mismatch: {raw_name}")
            local = staged_dir / ("base.apk" if index == 0 else f"split_{index:02d}_{member.name}")
            shutil.copy2(original, local)
            _validate_apk(local)
            result.append(_ApkInput(local.name, local, index == 0))
        return result, []

    if not source.is_file():
        raise ValueError("Red Dead source must be an APK, APKS, XAPK, or verified installed-package folder.")
    suffix = source.suffix.casefold()
    apk_inputs: list[_ApkInput] = []
    obbs: list[tuple[str, str]] = []
    total_apk_bytes = 0

    if suffix == ".apk":
        local = workspace / "source_001.apk"
        shutil.copy2(source, local)
        _validate_apk(local)
        return [_ApkInput(source.name, local, True)], []

    if suffix not in (".apks", ".xapk"):
        raise ValueError("Red Dead Turnip path accepts APK, APKS, or XAPK only.")

    seen_obb: set[str] = set()
    try:
        with zipfile.ZipFile(source, "r") as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                member = _safe_archive_name(info.filename)
                if member is None:
                    raise ValueError(f"Unsafe archive member path: {info.filename!r}")
                if member.suffix.casefold() not in (".apk", ".obb"):
                    continue
                if member.suffix.casefold() == ".obb" and suffix != ".xapk":
                    continue
                if member.suffix.casefold() == ".obb":
                    if int(info.file_size) > MAX_OWNED_ARCHIVE_ENTRY_BYTES:
                        raise ValueError(f"OBB exceeds the 16 GiB per-file limit: {member.name}")
                    obb_name = member.name
                    if obb_name.casefold() in seen_obb:
                        raise ValueError(f"Duplicate OBB filename: {obb_name}")
                    seen_obb.add(obb_name.casefold())
                    local = workspace / "obb" / obb_name
                    local.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as reader, local.open("wb") as writer:
                        shutil.copyfileobj(reader, writer, 1024 * 1024)
                    obbs.append((obb_name, str(local)))
                    continue

                if len(apk_inputs) >= MAX_APK_COUNT:
                    raise ValueError(f"APK archive contains more than {MAX_APK_COUNT} APK files.")
                total_apk_bytes += int(info.file_size)
                if total_apk_bytes > MAX_TOTAL_APK_BYTES:
                    raise ValueError("Red Dead APK splits exceed the 12 GiB safety limit.")
                local = workspace / "source_apks" / f"source_{len(apk_inputs) + 1:03d}_{member.name}"
                local.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, "r") as reader, local.open("wb") as writer:
                    shutil.copyfileobj(reader, writer, 1024 * 1024)
                _validate_apk(local)
                apk_inputs.append(_ApkInput(member.as_posix(), local, False))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Invalid {suffix[1:].upper()} archive: {source.name}") from exc

    bases = [item for item in apk_inputs
             if PurePosixPath(item.archive_name).name.casefold() in ("base.apk", "base-master.apk")]
    if len(bases) != 1:
        if len(apk_inputs) == 1:
            bases = [apk_inputs[0]]
        else:
            raise ValueError("Could not identify exactly one base.apk in the Red Dead package.")
    base = bases[0]
    ordered = [_ApkInput("base.apk", base.local_path, True)]
    ordered.extend(
        _ApkInput(f"split_{index:02d}_{PurePosixPath(item.archive_name).name}",
                  item.local_path, False)
        for index, item in enumerate((x for x in apk_inputs if x is not base), start=1)
    )
    return ordered, obbs


def _package_name(apk: Path, paths: dict[str, Path]) -> str:
    output = _run([str(paths["aapt"]), "dump", "badging", str(apk)], timeout=120)
    match = re.search(r"(?m)^package:\s+name='([^']+)'", output)
    if not match:
        raise ValueError(f"Could not read application package id from {apk.name}.")
    return match.group(1)


def _has_vulkan_linkage(apk_paths: list[_ApkInput]) -> tuple[bool, tuple[str, ...]]:
    evidence: list[str] = []
    overlap = max(len(item) for item in VULKAN_MARKERS) - 1
    for apk in apk_paths:
        try:
            with zipfile.ZipFile(apk.local_path, "r") as archive:
                for info in archive.infolist():
                    if info.is_dir() or not info.filename.lower().endswith(".so"):
                        continue
                    if info.file_size <= 0 or info.file_size > 256 * 1024 * 1024:
                        continue
                    tail = b""
                    with archive.open(info, "r") as stream:
                        while True:
                            chunk = stream.read(1024 * 1024)
                            if not chunk:
                                break
                            block = tail + chunk
                            for marker in VULKAN_MARKERS:
                                if marker in block:
                                    evidence.append(f"{apk.local_path.name}:{info.filename}:{marker.decode('ascii')}")
                            tail = block[-overlap:] if overlap else b""
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Could not inspect native libraries in {apk.local_path.name}.") from exc
    unique = tuple(dict.fromkeys(evidence))
    return bool(unique), unique


def _patch_manifest(manifest_path: Path) -> str | None:
    ET.register_namespace("android", ANDROID_NS)
    tree = ET.parse(manifest_path)
    root = tree.getroot()
    application = root.find("application")
    if application is None:
        raise ValueError("Decoded Red Dead manifest has no application element.")

    factory_key = f"{{{ANDROID_NS}}}appComponentFactory"
    name_key = f"{{{ANDROID_NS}}}name"
    value_key = f"{{{ANDROID_NS}}}value"
    extract_key = f"{{{ANDROID_NS}}}extractNativeLibs"
    original = (application.get(factory_key) or "").strip()
    if original == FACTORY_CLASS:
        metadata = application.findall("meta-data")
        saved = next((node.get(value_key, "") for node in metadata
                      if node.get(name_key) == ORIGINAL_FACTORY_META), "")
        original = saved.strip()
    if original == FACTORY_CLASS:
        raise ValueError("The source APK appears to contain an unsupported previous Red Dead bootstrap patch.")

    application.set(factory_key, FACTORY_CLASS)
    application.set(extract_key, "true")

    for node in list(application.findall("meta-data")):
        if node.get(name_key) == ORIGINAL_FACTORY_META:
            application.remove(node)
    if original:
        ET.SubElement(application, "meta-data", {
            name_key: ORIGINAL_FACTORY_META,
            value_key: original,
        })

    tree.write(manifest_path, encoding="utf-8", xml_declaration=True)
    return original or None


def _next_dex_name(apk_path: Path) -> str:
    pattern = re.compile(r"^classes(?:(\d+))?\.dex$")
    maximum = 0
    with zipfile.ZipFile(apk_path, "r") as archive:
        for name in archive.namelist():
            match = pattern.match(name)
            if match:
                maximum = max(maximum, int(match.group(1) or 1))
    return "classes" + (str(maximum + 1) if maximum else "2") + ".dex"


def _inject_bootstrap(base_apk: Path, paths: dict[str, Path]) -> None:
    dex_members = sorted(
        list(paths["dex"].parent.glob("classes*.dex")),
        key=lambda p: (1 if p.name == "classes.dex" else int(re.search(r"classes(\d+)\.dex", p.name).group(1))),
    )
    if not dex_members:
        dex_members = [paths["dex"]]
    native_files = sorted(paths["native"].glob("*.so"))
    existing = set()
    with zipfile.ZipFile(base_apk, "r") as archive:
        existing = set(archive.namelist())

    pending: list[tuple[Path, str]] = []
    dex_name = _next_dex_name(base_apk)
    for index, dex in enumerate(dex_members):
        name = dex_name if index == 0 else (
            "classes" + str(int(re.search(r"classes(\d+)\.dex", dex_name).group(1)) + index) + ".dex"
        )
        if name in existing:
            raise ValueError(f"Bootstrap DEX collision in base APK: {name}")
        pending.append((dex, name))
    for library in native_files:
        arcname = f"lib/arm64-v8a/{library.name}"
        if arcname in existing:
            raise ValueError(f"Native library collision in base APK: {arcname}")
        pending.append((library, arcname))
    if TURNIP_ASSET in existing:
        raise ValueError(f"Turnip asset already exists in base APK: {TURNIP_ASSET}")
    if NOTICE_ASSET in existing:
        raise ValueError(f"Third-party notice already exists in base APK: {NOTICE_ASSET}")

    with zipfile.ZipFile(base_apk, "a", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for local, arcname in pending:
            archive.write(local, arcname, compress_type=zipfile.ZIP_STORED)
        archive.write(paths["turnip"], TURNIP_ASSET, compress_type=zipfile.ZIP_STORED)
        archive.write(paths["notices"], NOTICE_ASSET, compress_type=zipfile.ZIP_STORED)


def _signing_material() -> tuple[Path, Path]:
    root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    key_dir = root / "KafiaNet" / "RedDead" / "signing"
    key_dir.mkdir(parents=True, exist_ok=True)
    key_path = key_dir / "red_dead_turnip.pk8"
    cert_path = key_dir / "red_dead_turnip_cert.pem"
    if key_path.is_file() and cert_path.is_file():
        return key_path, cert_path

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
        import datetime
    except Exception as exc:
        raise RuntimeError("The bundled cryptography package is required to create the local Red Dead signing key.") from exc

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KafiaNet Red Dead Turnip")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(private_key, hashes.SHA256())
    )
    private_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    certificate_bytes = certificate.public_bytes(serialization.Encoding.PEM)
    temp_key = key_path.with_suffix(".tmp")
    temp_cert = cert_path.with_suffix(".tmp")
    temp_key.write_bytes(private_bytes)
    temp_cert.write_bytes(certificate_bytes)
    os.replace(temp_key, key_path)
    os.replace(temp_cert, cert_path)
    return key_path, cert_path


def _sign_and_verify(apk_path: Path, paths: dict[str, Path], android_api: int) -> str:
    # Keep signing and verification on the same Android compatibility range.
    # Without this, apksigner verify falls back to the APK manifest's older
    # minSdkVersion and rejects the SHA-256 v1 signer for API 9-17, even though
    # this Turnip install path only accepts Android API 29 or newer.
    min_sdk_version = str(max(29, int(android_api)))
    aligned = apk_path.with_name(apk_path.stem + ".aligned.apk")
    _run([str(paths["zipalign"]), "-f", "-p", "4", str(apk_path), str(aligned)], timeout=600)
    _run([str(paths["zipalign"]), "-c", "-v", "4", str(aligned)], timeout=300)

    key_path, cert_path = _signing_material()
    signed = apk_path.with_name(apk_path.stem + ".signed.apk")
    _run([
        str(paths["java"]), "-jar", str(paths["apksigner"]), "sign",
        "--key", str(key_path), "--cert", str(cert_path),
        "--min-sdk-version", min_sdk_version,
        "--v1-signing-enabled", "true",
        "--v2-signing-enabled", "true",
        "--v3-signing-enabled", "true",
        "--out", str(signed), str(aligned),
    ], timeout=900)
    verify = _run([
        str(paths["java"]), "-jar", str(paths["apksigner"]),
        "verify", "--min-sdk-version", min_sdk_version,
        "--verbose", "--print-certs", str(signed),
    ], timeout=300)
    digest_match = re.search(
        r"(?im)Signer #1 certificate SHA-256 digest:\s*([0-9a-f:]{64,95})",
        verify,
    )
    if not digest_match:
        raise RuntimeError(f"apksigner did not report a certificate SHA-256 digest for {apk_path.name}.\n{verify[-4000:]}")
    digest = digest_match.group(1).replace(":", "").lower()
    if len(digest) != 64:
        raise RuntimeError("apksigner returned an invalid certificate SHA-256 digest.")
    os.replace(signed, apk_path)
    aligned.unlink(missing_ok=True)
    return digest


def prepare_red_dead_turnip_install_set(
    source_path: str | Path,
    workspace_dir: str | Path,
    device_profile: Any,
    *,
    support_dir: str | Path | None = None,
) -> RedDeadInstallSet:
    """Create a complete PC-side install set; never edit the supplied source file."""
    source = Path(source_path).expanduser().resolve(strict=True)
    workspace = Path(workspace_dir).expanduser().resolve()
    if workspace.exists() and any(workspace.iterdir()):
        raise ValueError(f"Refusing to overwrite a non-empty Red Dead patch workspace: {workspace}")
    workspace.mkdir(parents=True, exist_ok=True)

    paths = _tools(_support_root(support_dir))
    _require_tools(paths)
    turnip_validation = validate_turnip_standard_archive(paths["turnip"])

    profile_value = (
        device_profile.to_dict() if hasattr(device_profile, "to_dict") else dict(device_profile)
        if isinstance(device_profile, dict) else vars(device_profile)
    )
    api = int(profile_value.get("android_api") or 0)
    soc = str(profile_value.get("soc_model") or "")
    gpu_model = profile_value.get("gpu_model")
    driver_variant = str(profile_value.get("driver_variant") or "")
    support_level = str(profile_value.get("support_level") or "")
    eligible = bool(profile_value.get("eligible"))
    auto_select = bool(profile_value.get("auto_select_driver"))
    if api < 29:
        raise RuntimeError("Turnip bootstrap requires Android 10/API 29 or newer.")
    if not eligible or not auto_select or red_dead_install_mode(device_profile) != "turnip":
        raise RuntimeError("The connected phone is not eligible for a verified Red Dead Turnip install.")
    if is_rockstar_officially_supported_soc(soc):
        raise RuntimeError("The device is on Rockstar's official Android support list; keep the original APK unchanged.")

    apk_inputs, obbs = _extract_install_set(source, workspace)
    if not apk_inputs:
        raise RuntimeError("The Red Dead package contains no APK files.")
    base = next((item for item in apk_inputs if item.is_base), None)
    if base is None:
        raise RuntimeError("Red Dead base.apk is missing.")

    for item in apk_inputs:
        _validate_apk(item.local_path)
        if _package_name(item.local_path, paths) != RED_DEAD_PACKAGE:
            raise ValueError(f"APK package id mismatch: {item.local_path.name}; expected {RED_DEAD_PACKAGE}.")
    if source.is_file():
        source_hash = _hash_file(source)
    else:
        digest = hashlib.sha256()
        manifest_bytes = (source / "source_manifest.json").read_bytes()
        digest.update(manifest_bytes)
        for item in apk_inputs:
            digest.update(item.local_path.name.encode("utf-8"))
            digest.update(_hash_file(item.local_path).encode("ascii"))
        source_hash = digest.hexdigest()

    has_vulkan, evidence = _has_vulkan_linkage(apk_inputs)
    if not has_vulkan:
        raise RuntimeError(
            "Red Dead APK has no verified Vulkan linkage in its native libraries. "
            "Turnip cannot be applied safely; refusing to install an unmodified fallback."
        )

    original_base = base.local_path
    decoded = workspace / "decoded_base"
    rebuilt = workspace / "base_turnip_unsigned.apk"
    _run([
        str(paths["java"]), "-jar", str(paths["apktool"]),
        "d", "-f", "-s", str(original_base), "-o", str(decoded),
    ], timeout=1800)
    manifest = decoded / "AndroidManifest.xml"
    original_factory = _patch_manifest(manifest)
    (workspace / "manifest_patch.json").write_text(
        json.dumps({
            "package": RED_DEAD_PACKAGE,
            "factory": FACTORY_CLASS,
            "original_factory": original_factory,
            "android_api": api,
            "soc_model": soc,
            "gpu_model": gpu_model,
            "driver_variant": driver_variant,
            "support_level": support_level,
            "vulkan_evidence": list(evidence),
            "turnip_release": turnip_validation.release_tag,
            "turnip_sha256": turnip_validation.sha256,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _run([
        str(paths["java"]), "-jar", str(paths["apktool"]),
        "b", str(decoded), "-o", str(rebuilt),
    ], timeout=2400)
    if not rebuilt.is_file() or rebuilt.stat().st_size <= 0:
        raise RuntimeError("Apktool did not produce a rebuilt Red Dead base APK.")
    _inject_bootstrap(rebuilt, paths)
    _validate_apk(rebuilt)

    # Replace only the staged workspace copy of base.apk; the selected original stays untouched.
    patched_base = workspace / "base.apk"
    shutil.copy2(rebuilt, patched_base)
    if _package_name(patched_base, paths) != RED_DEAD_PACKAGE:
        raise RuntimeError("The rebuilt base APK package id changed unexpectedly.")

    apk_paths: list[str] = []
    expected_certificate: str | None = None
    for item in apk_inputs:
        local = patched_base if item.is_base else item.local_path
        certificate_digest = _sign_and_verify(local, paths, api)
        if expected_certificate is None:
            expected_certificate = certificate_digest
        elif certificate_digest != expected_certificate:
            raise RuntimeError(
                "Red Dead base/split APKs were not signed with the same certificate."
            )
        if _package_name(local, paths) != RED_DEAD_PACKAGE:
            raise RuntimeError(f"Package id verification failed after signing: {local.name}")
        _validate_apk(local)
        apk_paths.append(str(local))

    if not apk_paths or Path(apk_paths[0]).name != "base.apk":
        raise RuntimeError("Final Red Dead install set is missing its first base.apk.")
    return RedDeadInstallSet(
        package_name=RED_DEAD_PACKAGE,
        apk_paths=tuple(apk_paths),
        obb_files=tuple(obbs),
        patched=True,
        reason=(
            "Patched on the PC: manifest factory, Bootstrap DEX, native Vulkan bridge, "
            "private Turnip driver asset, and same-certificate base/split signing verified."
        ),
        source_sha256=source_hash,
        certificate_sha256=expected_certificate,
    )
