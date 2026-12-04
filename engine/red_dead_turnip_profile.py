"""Red Dead-only Android GPU profiling and pinned Turnip archive validation.

This module deliberately performs read-only device inspection.  It does not
install packages, change graphics settings, or modify the generic ADB engine.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
import re
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any


RED_DEAD_PACKAGE = "com.netflix.NGP.Kamo"

# Pinned, reproducible community build.  This is not an official Mesa release.
TURNIP_STANDARD_RELEASE = {
    "repository": "The412Banner/Banners-Turnip",
    "tag": "v27.0.0-20261204-r2",
    "asset": "Turnip-v27.0.0-20261204-r2.zip",
    "sha256": "1999d39d21f9ff09ebe398eb4ada8479a0ae38f73e9df2d68e54b8645d751359",
    "library": "libvulkan_freedreno.so",
    "vendor": "Mesa",
    "minimum_android_api": 28,
    "release_note": "Automated Mesa-main build; CI checked, not device tested.",
}

# Only map SoC identifiers whose Adreno model is corroborated by the
# referenced device-profile data.  Unknown SoCs remain unknown; no guessing.
SOC_TO_ADRENO = {
    "SM8150": 640,  # Snapdragon 855 family
    "SM8250": 650,  # Snapdragon 865 family
    "SM8350": 660,  # Snapdragon 888 family
    "SM8450": 730,  # Snapdragon 8 Gen 1
    "SM8475": 730,  # Snapdragon 8+ Gen 1
    "SM8550": 740,  # Snapdragon 8 Gen 2
    "SM8635": 735,
    "SM8650": 750,  # Snapdragon 8 Gen 3
    "SM8735": 825,  # Snapdragon 8s Gen 4 family
    "SM8750": 830,  # Snapdragon 8 Elite family
    "SM8845": 825,
}

_GPU_PATTERN = re.compile(r"(?i)\badreno(?:\s*\(tm\))?[\s_-]*(\d{3})\b")
_SOC_PATTERN = re.compile(r"(?i)\b(SM\d{4})\b")
_NON_ADRENO_MARKERS = (
    "mali",
    "powervr",
    "xclipse",
    "immortalis",
)


@dataclass(frozen=True)
class RedDeadDeviceProfile:
    serial: str
    model: str
    android_api: int | None
    primary_abi: str
    supported_abis: tuple[str, ...]
    soc_model: str
    gpu_model: int | None
    gpu_evidence: str
    game_installed: bool | None
    eligible: bool
    auto_select_driver: bool
    driver_variant: str | None
    support_level: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "model": self.model,
            "android_api": self.android_api,
            "primary_abi": self.primary_abi,
            "supported_abis": list(self.supported_abis),
            "soc_model": self.soc_model,
            "gpu_model": self.gpu_model,
            "gpu_evidence": self.gpu_evidence,
            "game_installed": self.game_installed,
            "eligible": self.eligible,
            "auto_select_driver": self.auto_select_driver,
            "driver_variant": self.driver_variant,
            "support_level": self.support_level,
            "reason": self.reason,
        }


def _clean(value: object) -> str:
    return str(value or "").strip()


def _read_adb_text(engine: Any, serial: str, args: list[str], timeout: int = 15) -> str:
    """Run a single read-only ADB probe using the app's existing ADB transport."""
    result = engine._run(["-s", str(serial), *args], timeout=timeout)
    stdout = _clean(getattr(result, "stdout", ""))
    stderr = _clean(getattr(result, "stderr", ""))
    if getattr(result, "returncode", 1) != 0 and not stdout:
        return stderr
    return stdout or stderr


def _parse_api(value: str) -> int | None:
    match = re.search(r"\d+", _clean(value))
    return int(match.group(0)) if match else None


def _parse_adreno(gpu_evidence: str, soc_model: str) -> int | None:
    evidence = _clean(gpu_evidence)
    lowered = evidence.casefold()
    if any(marker in lowered for marker in _NON_ADRENO_MARKERS):
        return None
    match = _GPU_PATTERN.search(evidence)
    if match:
        return int(match.group(1))
    soc_match = _SOC_PATTERN.search(_clean(soc_model))
    if not soc_match:
        return None
    return SOC_TO_ADRENO.get(soc_match.group(1).upper())


def classify_red_dead_device(
    *,
    serial: str,
    model: str = "",
    android_api: int | None,
    primary_abi: str = "",
    supported_abis: tuple[str, ...] | list[str] = (),
    soc_model: str = "",
    gpu_evidence: str = "",
    game_installed: bool | None = None,
) -> RedDeadDeviceProfile:
    """Classify support conservatively; experimental builds are never auto-selected."""
    serial = _clean(serial)
    model = _clean(model)
    primary_abi = _clean(primary_abi)
    abi_values = tuple(
        dict.fromkeys(
            item.strip()
            for item in (
                list(supported_abis)
                + ([primary_abi] if primary_abi else [])
            )
            if _clean(item)
        )
    )
    soc_match = _SOC_PATTERN.search(_clean(soc_model))
    normalized_soc = soc_match.group(1).upper() if soc_match else _clean(soc_model)
    gpu_model = _parse_adreno(gpu_evidence, normalized_soc)

    def profile(
        eligible: bool,
        auto: bool,
        variant: str | None,
        level: str,
        reason: str,
    ) -> RedDeadDeviceProfile:
        return RedDeadDeviceProfile(
            serial=serial,
            model=model,
            android_api=android_api,
            primary_abi=primary_abi,
            supported_abis=abi_values,
            soc_model=normalized_soc,
            gpu_model=gpu_model,
            gpu_evidence=_clean(gpu_evidence),
            game_installed=game_installed,
            eligible=eligible,
            auto_select_driver=auto,
            driver_variant=variant,
            support_level=level,
            reason=reason,
        )

    if android_api is None:
        return profile(False, False, None, "unknown", "تعذر قراءة إصدار Android؛ لن يتم اختيار تعريف تلقائيًا.")
    if android_api < 29:
        return profile(False, False, None, "unsupported_android", "Bootstrap الفعلي يستخدم instantiateClassLoader المتاح من Android 10/API 29؛ لن يتم تعديل APK على API أقدم.")
    if "arm64-v8a" not in abi_values:
        return profile(False, False, None, "unsupported_abi", "الجهاز لا يعلن دعم ABI arm64-v8a.")
    if gpu_model is None:
        return profile(False, False, None, "unsupported_or_unknown_gpu", "لم يتم تأكيد GPU من Adreno؛ لن نخمن تعريفًا.")
    if 600 <= gpu_model <= 699:
        return profile(
            True,
            True,
            "standard",
            "mesa_upstream_adreno_6xx",
            "مرشح لتعريف Turnip القياسي لعائلة Adreno 6xx؛ يلزم اختبار Red Dead على الجهاز.",
        )
    if gpu_model in (710, 720, 722):
        return profile(
            True,
            False,
            "710-720-Test",
            "community_experimental",
            "يوجد بناء مجتمعي تجريبي لهذا الطراز، لكنه غير مؤهل للاختيار التلقائي.",
        )
    if 700 <= gpu_model <= 799:
        return profile(
            True,
            True,
            "standard",
            "community_adreno_7xx",
            "مرشح لتعريف المجتمع القياسي لعائلة Adreno 7xx؛ هذا ليس تأكيد دعم upstream لكل طراز.",
        )
    if 800 <= gpu_model <= 899:
        return profile(
            True,
            False,
            "A8xx",
            "community_experimental",
            "تعريف A8xx تجريبي؛ لن يختاره التطبيق تلقائيًا قبل اختبار هذا الطراز.",
        )
    return profile(
        False,
        False,
        None,
        "unsupported_gpu_generation",
        f"Adreno {gpu_model} خارج عائلات Turnip المعتمدة في كتالوج هذا المسار.",
    )


# Rockstar's published Android support list (support article last updated 2025-12-04).
# This is only used to avoid unnecessary APK modification on listed chipsets;
# it is not a compatibility guarantee for every device using the chipset.
ROCKSTAR_SUPPORTED_QUALCOMM_SOCS = frozenset({
    "SM8350", "SM8450", "SM8475", "SM8550", "SM8650", "SM8750", "SM8850",
})


def has_verified_qualcomm_soc(soc_model: str) -> bool:
    """Return true only when Android exposed an explicit SMxxxx chipset id."""
    return _SOC_PATTERN.search(_clean(soc_model)) is not None


def is_rockstar_officially_supported_qualcomm_soc(soc_model: str) -> bool:
    match = _SOC_PATTERN.search(_clean(soc_model))
    return bool(match and match.group(1).upper() in ROCKSTAR_SUPPORTED_QUALCOMM_SOCS)


def probe_red_dead_device(engine: Any, serial: str) -> RedDeadDeviceProfile:
    """Collect Android/GPU properties without changing the connected phone."""
    def prop(name: str) -> str:
        return _read_adb_text(engine, serial, ["shell", "getprop", name])

    sdk = _parse_api(prop("ro.build.version.sdk"))
    primary_abi = prop("ro.product.cpu.abi")
    abi_list_raw = prop("ro.product.cpu.abilist")
    model = prop("ro.product.model")
    soc = prop("ro.soc.model") or prop("ro.board.platform")

    gpu_parts: list[str] = []
    for path in (
        "/sys/class/kgsl/kgsl-3d0/gpu_model",
        "/sys/devices/platform/kgsl-3d0.0/kgsl/kgsl-3d0/gpu_model",
    ):
        value = _read_adb_text(engine, serial, ["shell", "cat", path])
        if value and "no such file" not in value.casefold() and "permission denied" not in value.casefold():
            gpu_parts.append(value)
            break
    renderer = _read_adb_text(engine, serial, ["shell", "dumpsys", "SurfaceFlinger"], timeout=25)
    if renderer:
        for line in renderer.splitlines():
            if any(token in line.casefold() for token in ("adreno", "mali", "powervr", "xclipse", "immortalis")):
                gpu_parts.append(line.strip())
                break

    installed_text = _read_adb_text(
        engine, serial, ["shell", "pm", "path", RED_DEAD_PACKAGE]
    )
    game_installed = "package:" in installed_text

    abi_values = tuple(item.strip() for item in abi_list_raw.split(",") if item.strip())
    return classify_red_dead_device(
        serial=serial,
        model=model,
        android_api=sdk,
        primary_abi=primary_abi,
        supported_abis=abi_values,
        soc_model=soc,
        gpu_evidence=" | ".join(gpu_parts),
        game_installed=game_installed,
    )


@dataclass(frozen=True)
class TurnipArchiveValidation:
    path: str
    sha256: str
    library_name: str
    driver_version: str
    minimum_android_api: int
    release_tag: str


def validate_turnip_standard_archive(
    archive_path: str | Path,
    *,
    expected_sha256: str = TURNIP_STANDARD_RELEASE["sha256"],
) -> TurnipArchiveValidation:
    """Verify the pinned Android/AdrenoTools ZIP, its metadata, and its library."""
    path = Path(archive_path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Turnip archive is not a file: {path}")
    if path.name != TURNIP_STANDARD_RELEASE["asset"]:
        raise ValueError(
            "Wrong Turnip archive. Expected the pinned Android Standard/AdrenoTools ZIP "
            f"{TURNIP_STANDARD_RELEASE['asset']!r}, not a Wayland/Linux or other build."
        )

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    actual_sha256 = digest.hexdigest()
    if actual_sha256.casefold() != _clean(expected_sha256).casefold():
        raise ValueError(
            "Turnip SHA-256 mismatch: "
            f"expected {expected_sha256}, received {actual_sha256}"
        )

    try:
        with zipfile.ZipFile(path, "r") as archive:
            bad_member = archive.testzip()
            if bad_member:
                raise ValueError(f"Turnip ZIP CRC check failed at {bad_member!r}")
            names = archive.namelist()
            for raw_name in names:
                member = PurePosixPath(raw_name)
                if member.is_absolute() or any(part in ("", ".", "..") for part in member.parts):
                    raise ValueError(f"Unsafe path in Turnip ZIP: {raw_name!r}")
            expected_entries = sorted(["meta.json", TURNIP_STANDARD_RELEASE["library"]])
            if sorted(names) != expected_entries:
                raise ValueError(
                    "Turnip Android Standard ZIP must contain exactly "
                    + ", ".join(expected_entries)
                    + "; Wayland/Linux packages are not accepted."
                )
            library_name = TURNIP_STANDARD_RELEASE["library"]
            with archive.open(library_name, "r") as library:
                elf_header = library.read(20)
            if (
                len(elf_header) < 20
                or elf_header[:4] != b"\x7fELF"
                or elf_header[4] != 2
                or elf_header[5] != 1
                or int.from_bytes(elf_header[18:20], "little") != 0xB7
            ):
                raise ValueError("Turnip library is not a 64-bit little-endian AArch64 Android ELF.")
            metadata = json.loads(archive.read("meta.json").decode("utf-8"))
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid Turnip driver archive: {exc}") from exc

    if int(metadata.get("schemaVersion", 0)) != 1:
        raise ValueError("Turnip metadata schemaVersion is not 1.")
    if _clean(metadata.get("libraryName")) != TURNIP_STANDARD_RELEASE["library"]:
        raise ValueError("Turnip metadata libraryName does not match the expected Freedreno Vulkan driver.")
    if _clean(metadata.get("vendor")).casefold() != "mesa":
        raise ValueError("Turnip metadata does not identify Mesa as the driver vendor.")
    minimum_api = int(metadata.get("minApi", 0))
    if minimum_api <= 0:
        raise ValueError("Turnip metadata has no valid minApi.")
    driver_version = _clean(metadata.get("driverVersion"))
    if not driver_version:
        raise ValueError("Turnip metadata has no driverVersion.")

    return TurnipArchiveValidation(
        path=str(path),
        sha256=actual_sha256,
        library_name=library_name,
        driver_version=driver_version,
        minimum_android_api=minimum_api,
        release_tag=TURNIP_STANDARD_RELEASE["tag"],
    )

def download_turnip_standard_archive(
    destination: str | Path,
    *,
    timeout: int = 90,
) -> TurnipArchiveValidation:
    """Download only the pinned GitHub Android Standard asset and verify it before publish."""
    target = Path(destination).expanduser().resolve()
    if target.name != TURNIP_STANDARD_RELEASE["asset"]:
        raise ValueError(
            "Turnip destination must use the pinned Android Standard asset name: "
            + TURNIP_STANDARD_RELEASE["asset"]
        )
    if target.exists():
        # Never silently overwrite a cached driver or replace a failed download.
        return validate_turnip_standard_archive(target)

    target.parent.mkdir(parents=True, exist_ok=True)
    url = (
        "https://github.com/"
        + TURNIP_STANDARD_RELEASE["repository"]
        + "/releases/download/"
        + TURNIP_STANDARD_RELEASE["tag"]
        + "/"
        + TURNIP_STANDARD_RELEASE["asset"]
    )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "KafiaNet-Control-Pro-RedDead-Turnip"},
        method="GET",
    )

    with tempfile.TemporaryDirectory(prefix="kafianet_turnip_", dir=str(target.parent)) as temp_dir:
        temporary_archive = Path(temp_dir) / TURNIP_STANDARD_RELEASE["asset"]
        total = 0
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = int(getattr(response, "status", 200) or 200)
                if status < 200 or status >= 300:
                    raise RuntimeError(f"Turnip download returned HTTP {status}.")
                with temporary_archive.open("wb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > 100 * 1024 * 1024:
                            raise RuntimeError("Turnip archive exceeded the 100 MiB safety limit.")
                        output.write(chunk)
        except Exception:
            temporary_archive.unlink(missing_ok=True)
            raise

        verified = validate_turnip_standard_archive(temporary_archive)
        os.replace(temporary_archive, target)
        return TurnipArchiveValidation(
            path=str(target),
            sha256=verified.sha256,
            library_name=verified.library_name,
            driver_version=verified.driver_version,
            minimum_android_api=verified.minimum_android_api,
            release_tag=verified.release_tag,
        )

