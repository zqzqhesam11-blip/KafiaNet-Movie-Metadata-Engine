"""Regression tests for the isolated Red Dead Turnip APK patcher."""
from __future__ import annotations

import sys
import subprocess
import tempfile
from pathlib import Path
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import red_dead_turnip_patcher as patcher
from engine.red_dead_turnip_patcher import (
    _ApkInput,
    _extract_install_set,
    _has_vulkan_linkage,
    _next_dex_name,
    _patch_manifest,
    _safe_archive_name,
    FACTORY_CLASS,
    ORIGINAL_FACTORY_META,
)
from engine.red_dead_turnip_profile import (
    has_verified_qualcomm_soc,
    is_rockstar_officially_supported_qualcomm_soc,
)


ANDROID_NS = "http://schemas.android.com/apk/res/android"


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _test_signing_verification_min_sdk(root: Path) -> None:
    """Both apksigner operations must use the connected device's API floor."""
    apk = root / "signing_verification_test.apk"
    apk.write_bytes(b"unsigned-apk")
    paths = {
        "java": root / "java.exe",
        "apksigner": root / "apksigner.jar",
        "zipalign": root / "zipalign.exe",
    }
    commands: list[list[str]] = []
    original_run = patcher._run
    original_signing_material = patcher._signing_material

    def fake_run(command, *, timeout=1800, cwd=None):
        args = [str(item) for item in command]
        commands.append(args)
        tool_name = Path(args[0]).name.casefold()
        if tool_name.startswith("zipalign"):
            if "-f" in args:
                Path(args[-1]).write_bytes(Path(args[-2]).read_bytes())
            return ""
        if "sign" in args:
            signed_output = Path(args[args.index("--out") + 1])
            signed_output.write_bytes(b"signed-apk")
            return ""
        if "verify" in args:
            return "Signer #1 certificate SHA-256 digest: " + ("ab" * 32)
        raise AssertionError("Unexpected signing test command: " + " ".join(args))

    try:
        patcher._run = fake_run
        patcher._signing_material = lambda: (root / "test.pk8", root / "test.pem")
        digest = patcher._sign_and_verify(apk, paths, android_api=31)
        sign_command = next(command for command in commands if "sign" in command)
        verify_command = next(command for command in commands if "verify" in command)

        for label, command in (("sign", sign_command), ("verify", verify_command)):
            expect("--min-sdk-version" in command,
                   f"apksigner {label} omitted the explicit Android API floor.")
            option_index = command.index("--min-sdk-version")
            expect(command[option_index + 1] == "31",
                   f"apksigner {label} did not use the connected device API 31.")

        expect(digest == "ab" * 32,
               "Signing test did not return the verified certificate digest.")
        expect(apk.read_bytes() == b"signed-apk",
               "Verified signed APK was not moved into the final staged APK path.")
    finally:
        patcher._run = original_run
        patcher._signing_material = original_signing_material



def _test_pc_tool_runner_uses_explicit_handles_across_repeated_calls() -> None:
    """The GUI must not leak broken standard handles into consecutive PC tools."""
    completed = subprocess.CompletedProcess(
        ["aapt.exe", "version"], 0, "Android Asset Packaging Tool", ""
    )
    calls: list[dict[str, object]] = []

    def fake_run(command, **kwargs):
        calls.append(dict(kwargs))
        return completed

    with patch.object(patcher.subprocess, "run", side_effect=fake_run):
        for _ in range(3):
            output = patcher._run(["aapt.exe", "version"], timeout=10)
            expect(output == "Android Asset Packaging Tool",
                   "Repeated PC tool invocation returned unexpected output.")

    expect(len(calls) == 3, "PC tool runner did not execute all consecutive invocations.")
    for index, kwargs in enumerate(calls, start=1):
        expect(kwargs.get("stdin") is subprocess.DEVNULL,
               f"PC tool invocation {index} inherited standard input.")
        expect(kwargs.get("stdout") is subprocess.PIPE,
               f"PC tool invocation {index} did not use an explicit stdout pipe.")
        expect(kwargs.get("stderr") is subprocess.PIPE,
               f"PC tool invocation {index} did not use an explicit stderr pipe.")
        expect(kwargs.get("close_fds") is True,
               f"PC tool invocation {index} did not close unrelated inherited handles.")
        expect(kwargs.get("shell") is False,
               f"PC tool invocation {index} unexpectedly used a shell.")
        expect("startupinfo" not in kwargs,
               f"PC tool invocation {index} inherited GUI STARTUPINFO handles.")
        expect(
            kwargs.get("creationflags")
            == int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
            f"PC tool invocation {index} did not use the isolated no-window process mode.",
        )


def _test_pc_tool_runner_reports_invalid_handles() -> None:
    with patch.object(
        patcher.subprocess,
        "run",
        side_effect=OSError(6, "The handle is invalid"),
    ):
        try:
            patcher._run(["aapt.exe", "dump", "badging", "base.apk"], timeout=10)
        except RuntimeError as exc:
            message = str(exc)
            expect(
                "Red Dead PC tool could not start safely" in message,
                "WinError 6 from a PC patching tool was not identified clearly.",
            )
            expect(
                "The handle is invalid" in message,
                "WinError 6 details were lost from the PC tool error.",
            )
        else:
            raise AssertionError("Invalid PC standard handle was silently accepted.")

def make_apk(path: Path, *, native: bytes = b"") -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("AndroidManifest.xml", b"synthetic-manifest")
        if native:
            archive.writestr("lib/arm64-v8a/libgame.so", native)


def main() -> None:
    _test_pc_tool_runner_uses_explicit_handles_across_repeated_calls()
    _test_pc_tool_runner_reports_invalid_handles()

    expect(_safe_archive_name("base.apk") is not None, "Normal APK path was rejected.")
    expect(_safe_archive_name("splits/arm64.apk") is not None, "Nested safe path was rejected.")
    for unsafe in ("../escape.apk", "/absolute.apk", "C:/escape.apk", "a/../../escape.apk"):
        expect(_safe_archive_name(unsafe) is None, f"Unsafe archive path was accepted: {unsafe}")

    with tempfile.TemporaryDirectory(prefix="red-dead-patcher-test-") as raw:
        root = Path(raw)
        manifest = root / "AndroidManifest.xml"
        manifest.write_text(
            '<?xml version="1.0" encoding="utf-8"?>'
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
            'package="com.netflix.NGP.Kamo">'
            '<application android:appComponentFactory="com.netflix.game.GameFactory" '
            'android:extractNativeLibs="false"/>'
            '</manifest>',
            encoding="utf-8",
        )
        original_factory = _patch_manifest(manifest)
        expect(
            original_factory == "com.netflix.game.GameFactory",
            "The original app factory was not preserved.",
        )
        text = manifest.read_text(encoding="utf-8")
        expect(FACTORY_CLASS in text, "Bootstrap AppComponentFactory was not injected.")
        expect(ORIGINAL_FACTORY_META in text, "Original factory metadata was not preserved.")
        expect('android:extractNativeLibs="true"' in text,
               "Native library extraction was not enabled.")

        dex_apk = root / "dex.apk"
        with zipfile.ZipFile(dex_apk, "w") as archive:
            for name in ("classes.dex", "classes2.dex", "classes10.dex"):
                archive.writestr(name, b"dex\n")
        expect(_next_dex_name(dex_apk) == "classes11.dex",
               "Bootstrap DEX index did not follow the highest source dex.")

        base = root / "base.apk"
        split = root / "split_config.arm64_v8a.apk"
        make_apk(base, native=b"\x7fELF" + b"\x00" * 32 + b"libvulkan.so\x00vkGetInstanceProcAddr")
        make_apk(split, native=b"\x7fELF" + b"\x00" * 32)
        has_vulkan, evidence = _has_vulkan_linkage([
            _ApkInput("base.apk", base, True),
            _ApkInput("split_config.arm64_v8a.apk", split, False),
        ])
        expect(has_vulkan, "Vulkan markers in a native library were not detected.")
        expect(any("vkGetInstanceProcAddr" in item for item in evidence),
               "Vulkan linkage evidence was not retained.")

        stock_apk = root / "stock.apk"
        make_apk(stock_apk, native=b"\x7fELF" + b"\x00" * 64 + b"glBindTexture")
        has_vulkan, evidence = _has_vulkan_linkage([
            _ApkInput("stock.apk", stock_apk, True)
        ])
        expect(not has_vulkan and not evidence,
               "A GLES-only synthetic APK was incorrectly classified as Vulkan.")

        base_nested = root / "base_nested.apk"
        split_nested = root / "split_nested.apk"
        make_apk(base_nested, native=b"base")
        make_apk(split_nested, native=b"split")
        xapk = root / "game.xapk"
        with zipfile.ZipFile(xapk, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(base_nested, "base.apk")
            archive.write(split_nested, "config.arm64_v8a.apk")
            archive.writestr("Android/obb/com.netflix.NGP.Kamo/main.1.com.netflix.NGP.Kamo.obb", b"obb")
        extracted, obbs = _extract_install_set(xapk, root / "xapk_workspace")
        expect(len(extracted) == 2, "XAPK base/split APK extraction count was wrong.")
        expect(extracted[0].is_base, "XAPK base.apk was not placed first.")
        expect(len(obbs) == 1 and Path(obbs[0][1]).is_file(),
               "XAPK OBB file was not extracted.")

        _test_signing_verification_min_sdk(root)

    expect(has_verified_qualcomm_soc("Qualcomm SM8150"),
           "Explicit Qualcomm SM8150 chipset id was not recognized.")
    expect(not has_verified_qualcomm_soc("kona"),
           "An unverified board codename was incorrectly treated as a Qualcomm SoC id.")
    expect(is_rockstar_officially_supported_qualcomm_soc("Qualcomm SM8350"),
           "Rockstar-supported Snapdragon 888 family was not detected.")
    expect(not is_rockstar_officially_supported_qualcomm_soc("SM8150"),
           "Snapdragon 855 was incorrectly included in Rockstar's supported list.")

    print("RED DEAD TURNIP PATCHER SIMULATION: PASS")
    print("Manifest factory preservation: PASS")
    print("Archive path traversal rejection: PASS")
    print("Vulkan/GLES static linkage classification: PASS")
    print("APK/APKS/XAPK base/split/OBB handling: PASS")
    print("Signing/verification Android API alignment: PASS")
    print("Rockstar SoC support gate: PASS")


if __name__ == "__main__":
    main()
