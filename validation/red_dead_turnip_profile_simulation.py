from __future__ import annotations

import hashlib
import json
from pathlib import Path
import io
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
import tempfile
import zipfile

from engine.red_dead_turnip_profile import (
    TURNIP_STANDARD_RELEASE,
    classify_red_dead_device,
    download_turnip_standard_archive,
    red_dead_install_mode,
    validate_turnip_standard_archive,
)


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def expect_value_error(callback, expected_fragment: str) -> None:
    try:
        callback()
    except ValueError as exc:
        expect(expected_fragment.casefold() in str(exc).casefold(), str(exc))
    else:
        raise AssertionError(f"Expected ValueError containing {expected_fragment!r}")


def make_archive(path: Path) -> str:
    metadata = {
        "schemaVersion": 1,
        "name": "Pinned Standard test archive",
        "description": "Synthetic archive for validation tests only.",
        "author": "test",
        "packageVersion": "1",
        "vendor": "Mesa",
        "driverVersion": "Vulkan 1.4.368",
        "minApi": 28,
        "libraryName": "libvulkan_freedreno.so",
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta.json", json.dumps(metadata))
        elf = b"\x7fELF" + bytes([2, 1]) + bytes(12) + (0xB7).to_bytes(2, "little") + b"test-driver-bytes"
        archive.writestr("libvulkan_freedreno.so", elf)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest


def run() -> None:
    # Note10+ / Snapdragon 855 profile: SoC fallback identifies Adreno 640.
    note10 = classify_red_dead_device(
        serial="R58N",
        model="SM-N975U",
        android_api=31,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a", "armeabi-v7a"),
        soc_model="Qualcomm Technologies, Inc SM8150",
        gpu_evidence="",
        game_installed=True,
    )
    expect(note10.model == "SM-N975U", f"Note10+ Snapdragon test model is inconsistent: {note10}")
    expect(note10.gpu_model == 640, f"wrong Note10+ GPU: {note10}")
    expect(note10.eligible and note10.auto_select_driver, f"Adreno 640 should be Standard candidate: {note10}")
    expect(note10.driver_variant == "banners_aio_adreno_6xx", f"Note10+ must use the AIO 6xx recipe: {note10}")

    # Explicit GPU evidence wins over SoC fallback.
    explicit = classify_red_dead_device(
        serial="x",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM8150",
        gpu_evidence="OpenGL renderer: Adreno (TM) 750",
    )
    expect(explicit.gpu_model == 750, f"explicit GPU renderer was ignored: {explicit}")
    expect(explicit.driver_variant == "banners_aio_adreno_7xx", f"wrong A7xx AIO variant: {explicit}")
    expect(explicit.support_level == "mesa_upstream_adreno_7xx", f"wrong 7xx support class: {explicit}")

    mali = classify_red_dead_device(
        serial="mali",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM8150",
        gpu_evidence="Mali-G78",
    )
    expect(not mali.eligible and mali.gpu_model is None, f"non-Adreno GPU was incorrectly accepted: {mali}")

    experimental = classify_red_dead_device(
        serial="test710",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        gpu_evidence="Adreno 710",
    )
    expect(experimental.eligible and experimental.auto_select_driver, f"A710 AIO recipe must be selected automatically: {experimental}")
    expect(experimental.driver_variant == "banners_aio_adreno_710_720_722_experimental", f"wrong A710 AIO variant: {experimental}")

    for model in (710, 720, 722):
        candidate = classify_red_dead_device(
            serial=f"test{model}",
            android_api=35,
            primary_abi="arm64-v8a",
            supported_abis=("arm64-v8a",),
            soc_model="SM7435",
            gpu_evidence=f"Adreno {model}",
        )
        expect(candidate.eligible and candidate.auto_select_driver,
               f"Adreno {model} must select its AIO family recipe: {candidate}")
        expect(candidate.driver_variant == "banners_aio_adreno_710_720_722_experimental",
               f"wrong AIO variant for Adreno {model}: {candidate}")

    adreno610 = classify_red_dead_device(
        serial="redmi-note-11",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="Qualcomm Technologies, Inc SM6225",
        gpu_evidence="",
    )
    expect(adreno610.gpu_model == 610, f"SM6225 must resolve to Adreno 610: {adreno610}")
    expect(adreno610.eligible and adreno610.auto_select_driver,
           f"Adreno 610 must select the AIO 6xx recipe: {adreno610}")
    expect(adreno610.driver_variant == "banners_aio_adreno_6xx",
           f"wrong Adreno 610 AIO variant: {adreno610}")

    note9 = classify_red_dead_device(
        serial="note9",
        model="SM-N960U",
        android_api=29,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="Qualcomm SDM845",
        gpu_evidence="",
    )
    expect(note9.gpu_model == 630, f"SDM845 must resolve to Adreno 630: {note9}")
    expect(red_dead_install_mode(note9) == "turnip",
           "Note9 Snapdragon 845 should use the AIO 6xx recipe when Android API 29+.")

    for model in (702, 704):
        profile_a6xx_numbered_7xx = classify_red_dead_device(
            serial=f"mesa-a6xx-{model}",
            android_api=33,
            primary_abi="arm64-v8a",
            supported_abis=("arm64-v8a",),
            soc_model="SM6225",
            gpu_evidence=f"Adreno {model}",
        )
        expect(profile_a6xx_numbered_7xx.eligible and profile_a6xx_numbered_7xx.auto_select_driver,
               f"Adreno {model} must use the Mesa A6XX architecture recipe: {profile_a6xx_numbered_7xx}")
        expect(profile_a6xx_numbered_7xx.driver_variant == "banners_aio_adreno_6xx",
               f"Adreno {model} was classified by its number instead of Mesa's A6XX architecture: {profile_a6xx_numbered_7xx}")

    adreno830 = classify_red_dead_device(
        serial="a8xx",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM8750",
        gpu_evidence="Adreno 830",
    )
    expect(adreno830.eligible and adreno830.auto_select_driver,
           f"Adreno 830 AIO experimental recipe must be selected: {adreno830}")
    expect(adreno830.driver_variant == "banners_aio_adreno_8xx_experimental",
           f"wrong A8xx AIO variant: {adreno830}")

    unsupported_a8xx = classify_red_dead_device(
        serial="unlisted-a8xx",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM6225",
        gpu_evidence="Adreno 850",
    )
    expect(not unsupported_a8xx.eligible and red_dead_install_mode(unsupported_a8xx) == "reject",
           f"An unlisted A8xx ID must be rejected instead of guessed: {unsupported_a8xx}")

    for model in (605, 608, 612):
        profile_6xx = classify_red_dead_device(
            serial=f"mesa-a6xx-{model}",
            android_api=33,
            primary_abi="arm64-v8a",
            supported_abis=("arm64-v8a",),
            soc_model="SM6225",
            gpu_evidence=f"Adreno {model}",
        )
        expect(profile_6xx.eligible and profile_6xx.auto_select_driver,
               f"Mesa-listed Adreno {model} must be selected for the matching AIO recipe: {profile_6xx}")
        expect(profile_6xx.driver_variant == "banners_aio_adreno_6xx",
               f"Mesa-listed Adreno {model} must use AIO 6xx settings: {profile_6xx}")
        expect(profile_6xx.support_level == "mesa_upstream_device_entry_unvalidated",
               f"Adreno {model} must keep the Mesa hardware-validation caveat: {profile_6xx}")

    adreno613_profile = classify_red_dead_device(
        serial="mesa-a6xx-613",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM4450",
        gpu_evidence="Adreno 613",
    )
    expect(adreno613_profile.eligible and adreno613_profile.auto_select_driver,
           f"Mesa Adreno 613 must be selected: {adreno613_profile}")
    expect(adreno613_profile.support_level == "mesa_upstream_adreno_6xx",
           f"Adreno 613 should not inherit the TODO hardware-validation caveat: {adreno613_profile}")

    adreno613_soc = classify_red_dead_device(
        serial="sm4450",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="Qualcomm Technologies, Inc SM4450",
        gpu_evidence="",
    )
    expect(adreno613_soc.gpu_model == 613,
           f"SM4450 must resolve to Adreno 613: {adreno613_soc}")

    note8 = classify_red_dead_device(
        serial="note8",
        model="SM-N950U",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="Qualcomm MSM8998",
        gpu_evidence="Adreno 540",
    )
    expect(not note8.eligible and red_dead_install_mode(note8) == "reject",
           f"Note8 Adreno 540 must be rejected: {note8}")

    expect(red_dead_install_mode(note10) == "turnip",
           "Note10+ Adreno 640 must be modified with the AIO 6xx recipe.")

    rockstar_qualcomm = classify_red_dead_device(
        serial="rockstar-qcom",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM8350",
        gpu_evidence="Adreno 660",
    )
    expect(red_dead_install_mode(rockstar_qualcomm) == "original",
           "Rockstar-supported Snapdragon chipset must install the original APK only.")

    rockstar_mediatek = classify_red_dead_device(
        serial="rockstar-mtk",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="MediaTek MT6983",
        gpu_evidence="Mali-G710",
    )
    expect(red_dead_install_mode(rockstar_mediatek) == "original",
           "Rockstar-supported Dimensity 9000 must install the original APK even though its GPU is Mali.")

    for chipset in ("MT6983+", "MT6988+"):
        official_plus = classify_red_dead_device(
            serial=f"rockstar-{chipset}",
            android_api=35,
            primary_abi="arm64-v8a",
            supported_abis=("arm64-v8a",),
            soc_model=f"MediaTek {chipset}",
            gpu_evidence="Mali-G710",
        )
        expect(official_plus.soc_model == chipset,
               f"MediaTek plus suffix must be preserved by SoC normalization: {official_plus}")
        expect(red_dead_install_mode(official_plus) == "original",
               f"Rockstar-supported {chipset} must install the original APK.")

    unsupported_api_official = classify_red_dead_device(
        serial="official-api28",
        android_api=28,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="SM8350",
        gpu_evidence="Adreno 660",
    )
    expect(red_dead_install_mode(unsupported_api_official) == "reject",
           "Rockstar chipset must not bypass the Android API floor.")

    unsupported_abi_official = classify_red_dead_device(
        serial="official-32bit",
        android_api=35,
        primary_abi="armeabi-v7a",
        supported_abis=("armeabi-v7a",),
        soc_model="SM8350",
        gpu_evidence="Adreno 660",
    )
    expect(red_dead_install_mode(unsupported_abi_official) == "reject",
           "Rockstar chipset must not bypass the ARM64 requirement.")

    unknown_mediatek = classify_red_dead_device(
        serial="unknown-mediatek",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="MediaTek MT6769",
        gpu_evidence="Mali-G52",
    )
    expect(red_dead_install_mode(unknown_mediatek) == "reject",
           "Unlisted MediaTek/Mali device must be rejected, not given the original APK.")

    unknown_soc = classify_red_dead_device(
        serial="unknown-soc",
        android_api=35,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="kona",
        gpu_evidence="Adreno 640",
    )
    expect(unknown_soc.eligible and red_dead_install_mode(unknown_soc) == "reject",
           "Unknown Qualcomm SoC must not bypass the official-support exclusion gate.")

    pre_android_10 = classify_red_dead_device(
        serial="old",
        android_api=27,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        gpu_evidence="Adreno 640",
    )
    expect(not pre_android_10.eligible, "Android 8.1 must be rejected; the bootstrap uses API 28 AppComponentFactory.")


    android_9 = classify_red_dead_device(
        serial="android9",
        android_api=28,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        gpu_evidence="Adreno 640",
    )
    expect(
        not android_9.eligible and android_9.support_level == "unsupported_android",
        f"Android 9/API 28 must be rejected because instantiateClassLoader requires API 29: {android_9}",
    )

    android_10 = classify_red_dead_device(
        serial="android10",
        android_api=29,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        gpu_evidence="Adreno 640",
    )
    expect(
        android_10.eligible and android_10.auto_select_driver,
        f"Android 10/API 29 must pass the bootstrap minimum API check: {android_10}",
    )

    x86 = classify_red_dead_device(
        serial="x86",
        android_api=35,
        primary_abi="x86_64",
        supported_abis=("x86_64",),
        gpu_evidence="Adreno 640",
    )
    expect(not x86.eligible, "x86_64 device must not be accepted for ARM64-only bootstrap.")

    with tempfile.TemporaryDirectory(prefix="red_dead_turnip_validation_") as temp:
        valid_path = Path(temp) / TURNIP_STANDARD_RELEASE["asset"]
        valid_hash = make_archive(valid_path)
        result = validate_turnip_standard_archive(valid_path, expected_sha256=valid_hash)
        expect(result.library_name == "libvulkan_freedreno.so", f"wrong library name: {result}")
        expect(result.release_tag == TURNIP_STANDARD_RELEASE["tag"], f"wrong release pin: {result}")
        expect(TURNIP_STANDARD_RELEASE["asset"].endswith("-Banners-AIO.zip"),
               "Windows bundle must pin the Android Banners-AIO archive, not a standard-only ZIP.")

        expect_value_error(
            lambda: validate_turnip_standard_archive(valid_path, expected_sha256="0" * 64),
            "SHA-256 mismatch",
        )

        wrong_name = Path(temp) / "Turnip-Wayland.zip"
        wrong_name.write_bytes(valid_path.read_bytes())
        expect_value_error(
            lambda: validate_turnip_standard_archive(wrong_name, expected_sha256=valid_hash),
            "Wrong Turnip archive",
        )

        bad_dir = Path(temp) / "bad-archive"
        bad_dir.mkdir()
        bad_path = bad_dir / TURNIP_STANDARD_RELEASE["asset"]
        bad_elf = b"\x7fELF" + bytes([2, 1]) + bytes(12) + (0xB7).to_bytes(2, "little") + b"test-driver-bytes"
        with zipfile.ZipFile(bad_path, "w") as archive:
            archive.writestr("meta.json", json.dumps({"schemaVersion": 1, "vendor": "Mesa", "libraryName": "other.so", "minApi": 28, "driverVersion": "x"}))
            archive.writestr("libvulkan_freedreno.so", bad_elf)
        bad_hash = hashlib.sha256(bad_path.read_bytes()).hexdigest()
        expect_value_error(
            lambda: validate_turnip_standard_archive(bad_path, expected_sha256=bad_hash),
            "libraryName",
        )


        # Exercise the pinned downloader without a network dependency.
        from engine import red_dead_turnip_profile as profile_module

        original_release = dict(profile_module.TURNIP_STANDARD_RELEASE)
        try:
            profile_module.TURNIP_STANDARD_RELEASE["sha256"] = valid_hash
            class FakeResponse(io.BytesIO):
                status = 200
                def __enter__(self):
                    return self
                def __exit__(self, *_args):
                    self.close()

            original_urlopen = profile_module.urllib.request.urlopen
            original_validate = profile_module.validate_turnip_standard_archive
            profile_module.urllib.request.urlopen = lambda _request, timeout=90: FakeResponse(valid_path.read_bytes())
            profile_module.validate_turnip_standard_archive = lambda archive_path: original_validate(archive_path, expected_sha256=valid_hash)
            try:
                downloaded = Path(temp) / "downloaded" / profile_module.TURNIP_STANDARD_RELEASE["asset"]
                download_result = download_turnip_standard_archive(downloaded)
                expect(downloaded.is_file(), "pinned downloader did not publish the verified archive")
                expect(download_result.sha256 == valid_hash, "downloader returned a wrong SHA-256")
            finally:
                profile_module.urllib.request.urlopen = original_urlopen
                profile_module.validate_turnip_standard_archive = original_validate
        finally:
            profile_module.TURNIP_STANDARD_RELEASE.clear()
            profile_module.TURNIP_STANDARD_RELEASE.update(original_release)

    print("Red Dead Turnip profile and archive validation simulation: PASS")


if __name__ == "__main__":
    run()
