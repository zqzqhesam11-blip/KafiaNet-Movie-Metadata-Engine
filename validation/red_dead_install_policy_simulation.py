"""Regression tests for the Red Dead install gate and no-original-fallback rule."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import red_dead_shizuku_install as installer
from engine import red_dead_turnip_patcher as patcher
from engine.red_dead_turnip_profile import (
    RED_DEAD_PACKAGE,
    TURNIP_STANDARD_RELEASE,
    classify_red_dead_device,
)


class Signal:
    def __init__(self):
        self.values = []
        self.event = Event()

    def emit(self, *args):
        self.values.append(args)
        self.event.set()


class FakeEngine:
    def __init__(self):
        self._cancel_event = Event()
        self.statusChanged = Signal()
        self.finished = Signal()
        self.calls = []
        self.cleaned = []

    def _run(self, *args, **kwargs):
        self.calls.append(("run", args, kwargs))
        raise AssertionError("Unsupported device reached ADB staging.")

    def _run_install_command(self, *args, **kwargs):
        self.calls.append(("push", args, kwargs))
        raise AssertionError("Unsupported device reached ADB push.")

    def cleanup_shizuku_bridge(self, device):
        self.cleaned.append(device)



def test_red_dead_adb_runner_uses_explicit_noninherited_handles():
    class RunnerEngine:
        adb = "adb.exe"
        _process_lock = Lock()
        _cancel_event = Event()
        _current_process = None

    runner = installer._RedDeadAdbFacade(RunnerEngine())
    completed = subprocess.CompletedProcess(
        ["adb.exe", "devices"], 0, "List of devices attached\\n", ""
    )
    with patch.object(installer.subprocess, "run", return_value=completed) as run:
        result = runner._run(["devices"], timeout=5)
    if result.returncode != 0:
        raise AssertionError("Red Dead ADB facade did not return the process result.")
    kwargs = run.call_args.kwargs
    if kwargs.get("stdin") is not subprocess.DEVNULL:
        raise AssertionError("Red Dead ADB stdin must not inherit a GUI standard handle.")
    if kwargs.get("stdout") is not subprocess.PIPE or kwargs.get("stderr") is not subprocess.PIPE:
        raise AssertionError("Red Dead ADB stdout/stderr must be explicit pipes.")
    if kwargs.get("close_fds") is not True:
        raise AssertionError("Red Dead ADB must close unrelated inherited handles.")
    if "startupinfo" in kwargs:
        raise AssertionError("Red Dead ADB must not reuse GUI STARTUPINFO handles.")
    if kwargs.get("creationflags") != int(getattr(subprocess, "CREATE_NO_WINDOW", 0)):
        raise AssertionError("Red Dead ADB must use CREATE_NO_WINDOW without STARTUPINFO.")


def test_red_dead_adb_runner_explains_winerror_6():
    class RunnerEngine:
        adb = "adb.exe"

    runner = installer._RedDeadAdbFacade(RunnerEngine())
    with patch.object(
        installer.subprocess,
        "run",
        side_effect=OSError(6, "The handle is invalid"),
    ):
        try:
            runner._run(
                ["-s", "NOTE9", "shell", "getprop", "ro.product.model"],
                timeout=5,
            )
        except RuntimeError as exc:
            message = str(exc)
            if "Red Dead ADB command could not start safely" not in message or "The handle is invalid" not in message:
                raise AssertionError(f"WinError 6 was not annotated: {message}") from exc
        else:
            raise AssertionError("WinError 6 was swallowed by the Red Dead ADB facade.")


def test_unsupported_device_is_rejected_before_apk_pull():
    unsupported = classify_red_dead_device(
        serial="note8",
        model="SM-N950U",
        android_api=33,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="Qualcomm MSM8998",
        gpu_evidence="Adreno 540",
    )
    engine = FakeEngine()
    with patch.object(installer, "probe_red_dead_device", return_value=unsupported), \
         patch.object(installer, "pull_installed_red_dead_apks",
                      side_effect=AssertionError("Unsupported device must be rejected before APK pull.")):
        installer.run_red_dead_shizuku_install(
            engine=engine,
            device="NOTE8-SERIAL",
            apk_path="@installed",
            install_type="red_dead",
            package_name=RED_DEAD_PACKAGE,
            install_id="a" * 24,
            port=1234,
            token="test-token",
        )

    if len(engine.finished.values) != 1:
        raise AssertionError(f"Expected one completion signal, got {engine.finished.values!r}")
    success, message = engine.finished.values[0]
    if success:
        raise AssertionError("An unsupported phone was reported as successfully installed.")
    if "فحص التوافق الآمن" not in message:
        raise AssertionError(f"Unsupported-device refusal was not reported: {message}")
    if engine.calls:
        raise AssertionError(f"Unsupported device performed ADB staging/push: {engine.calls!r}")
    if engine.cleaned != ["NOTE8-SERIAL"]:
        raise AssertionError(f"Shizuku cleanup was not preserved: {engine.cleaned!r}")


def test_incompatible_device_is_rejected_before_shizuku_helper_apk_install():
    unsupported_platform = classify_red_dead_device(
        serial="MT6983-API28",
        model="Dimensity 9000+",
        android_api=28,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="MediaTek MT6983+",
        gpu_evidence="Mali-G710",
    )
    engine = FakeEngine()
    with patch.object(installer, "probe_red_dead_device", return_value=unsupported_platform):
        installer.prepare_red_dead_shizuku_bridge(
            engine=engine,
            device="MT6983-SERIAL",
            shizuku_apk="unused-shizuku.apk",
            helper_apk="unused-helper.apk",
            session_token="test-session",
            package_name=RED_DEAD_PACKAGE,
            destination="/data/local/tmp/red-dead-test",
        )

    if not engine.finished.event.wait(5):
        raise AssertionError("Shizuku preparation did not report the incompatible-device rejection.")
    if len(engine.finished.values) != 1:
        raise AssertionError(f"Expected one Shizuku preparation result, got {engine.finished.values!r}")
    success, message = engine.finished.values[0]
    if success:
        raise AssertionError("An incompatible phone was allowed to prepare the Shizuku helper.")
    if "فحص التوافق الآمن" not in message:
        raise AssertionError(f"Preflight did not explain the compatibility rejection: {message}")
    if engine.calls:
        raise AssertionError(
            f"Incompatible phone received ADB operations before rejection: {engine.calls!r}"
        )


def test_official_chipset_with_unsupported_platform_is_rejected_before_apk_pull():
    # A Rockstar-listed chipset must not bypass Android API/ARM64 requirements.
    unsupported_platform = classify_red_dead_device(
        serial="MT6983-API28",
        model="Dimensity 9000",
        android_api=28,
        primary_abi="arm64-v8a",
        supported_abis=("arm64-v8a",),
        soc_model="MediaTek MT6983+",
        gpu_evidence="Mali-G710",
    )
    engine = FakeEngine()
    with patch.object(installer, "probe_red_dead_device", return_value=unsupported_platform), \
         patch.object(installer, "pull_installed_red_dead_apks",
                      side_effect=AssertionError("Unsupported Android platform must be rejected before APK pull.")):
        installer.run_red_dead_shizuku_install(
            engine=engine,
            device="MT6983-SERIAL",
            apk_path="@installed",
            install_type="red_dead",
            package_name=RED_DEAD_PACKAGE,
            install_id="b" * 24,
            port=1234,
            token="test-token",
        )

    if len(engine.finished.values) != 1:
        raise AssertionError(f"Expected one completion signal, got {engine.finished.values!r}")
    success, message = engine.finished.values[0]
    if success:
        raise AssertionError("An official chipset below the Android API floor was reported as installed.")
    if "فحص التوافق الآمن" not in message:
        raise AssertionError(f"Platform rejection did not explain the compatibility gate: {message}")
    if engine.calls:
        raise AssertionError(f"Unsupported platform performed ADB staging/push: {engine.calls!r}")
    if engine.cleaned != ["MT6983-SERIAL"]:
        raise AssertionError(f"Shizuku cleanup was not preserved: {engine.cleaned!r}")


def test_turnip_patch_failure_never_returns_original_apk():
    with TemporaryDirectory(prefix="red_dead_no_vulkan_test_") as raw:
        root = Path(raw)
        source = root / "input.apk"
        source.write_bytes(b"synthetic")
        workspace = root / "workspace"
        fake_paths = {"turnip": root / TURNIP_STANDARD_RELEASE["asset"]}
        fake_validation = SimpleNamespace(
            release_tag=TURNIP_STANDARD_RELEASE["tag"],
            sha256=TURNIP_STANDARD_RELEASE["sha256"],
        )
        fake_apk = SimpleNamespace(archive_name="base.apk", local_path=source, is_base=True)
        supported = classify_red_dead_device(
            serial="note10",
            model="SM-N975U",
            android_api=31,
            primary_abi="arm64-v8a",
            supported_abis=("arm64-v8a",),
            soc_model="SM8150",
            gpu_evidence="Adreno 640",
        )

        with patch.object(patcher, "_tools", return_value=fake_paths), \
             patch.object(patcher, "_require_tools", return_value=None), \
             patch.object(patcher, "validate_turnip_standard_archive", return_value=fake_validation), \
             patch.object(patcher, "_extract_install_set", return_value=([fake_apk], [])), \
             patch.object(patcher, "_validate_apk", return_value=None), \
             patch.object(patcher, "_package_name", return_value=RED_DEAD_PACKAGE), \
             patch.object(patcher, "_hash_file", return_value="b" * 64), \
             patch.object(patcher, "_has_vulkan_linkage", return_value=(False, ())), \
             patch.object(patcher, "_run",
                          side_effect=AssertionError("No APK build command should run without Vulkan evidence.")):
            try:
                patcher.prepare_red_dead_turnip_install_set(source, workspace, supported)
            except RuntimeError as exc:
                if "no verified Vulkan linkage" not in str(exc):
                    raise AssertionError(f"Unexpected patch rejection reason: {exc}") from exc
            else:
                raise AssertionError("Turnip patcher returned an original APK install set without Vulkan evidence.")




def test_bootstrap_asset_matches_driver_archive():
    root = Path(__file__).resolve().parents[1]
    java_path = (
        root
        / "android-helper"
        / "reddead-bootstrap"
        / "src"
        / "main"
        / "java"
        / "com"
        / "kafianet"
        / "reddead"
        / "bootstrap"
        / "RedDeadTurnipAppComponentFactory.java"
    )
    source = java_path.read_text(encoding="utf-8")
    expected = f'assets/kafianet_red_dead/{TURNIP_STANDARD_RELEASE["asset"]}'
    if f'"{expected}"' not in source:
        raise AssertionError(
            "Android bootstrap asset path does not match the pinned Banners-AIO archive."
        )
    if "Turnip-v27.0.0-20261204-r2.zip" in source:
        raise AssertionError("Android bootstrap still references the obsolete Turnip archive.")


def run():
    test_red_dead_adb_runner_uses_explicit_noninherited_handles()
    test_red_dead_adb_runner_explains_winerror_6()
    test_bootstrap_asset_matches_driver_archive()
    test_unsupported_device_is_rejected_before_apk_pull()
    test_incompatible_device_is_rejected_before_shizuku_helper_apk_install()
    test_official_chipset_with_unsupported_platform_is_rejected_before_apk_pull()
    test_turnip_patch_failure_never_returns_original_apk()
    print("RED_DEAD_INSTALL_POLICY_SIMULATION: PASS")
    print("Unsupported GPU rejected before installed-APK pull/staging: PASS")
    print("Incompatible device rejected before Shizuku helper APK installation: PASS")
    print("Vulkan patch failure cannot fall back to original APK: PASS")


if __name__ == "__main__":
    run()
