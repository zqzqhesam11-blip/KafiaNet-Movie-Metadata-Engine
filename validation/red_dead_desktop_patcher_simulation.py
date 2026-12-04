"""Regression checks for the isolated Red Dead PC Mesa Turnip patch route."""
from __future__ import annotations

import hashlib
from pathlib import Path

from engine.red_dead_desktop_patcher import (
    MIN_ANDROID_API,
    MESA_SOURCE_URL,
    RED_DEAD_PACKAGE,
    SUPPORTED_GPU_MODELS,
    TURNIP_DRIVER_ARCHIVE,
    parse_adreno_model,
)

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_STABLE_ADB_ENGINE_SHA1 = "6dfd5e3246bd060468d21ba44266bc941467088c"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    require(RED_DEAD_PACKAGE == "com.netflix.NGP.Kamo", "Red Dead package scope changed")
    require(SUPPORTED_GPU_MODELS == {640}, "Initial GPU allowlist must remain Adreno 640 only")
    require(MIN_ANDROID_API == 31, "Mesa Android minimum API policy changed")
    require(MESA_SOURCE_URL == "https://gitlab.freedesktop.org/mesa/mesa.git",
            "Turnip must be built from the official Mesa repository")
    require(TURNIP_DRIVER_ARCHIVE == "turnip-adreno640-mesa.zip",
            "Official Mesa driver archive name changed")
    require(parse_adreno_model("Adreno (TM) 640", "") == 640, "Adreno 640 probe failed")
    require(parse_adreno_model("", "Qualcomm SM8150") == 640, "SM8150 fallback failed")
    require(parse_adreno_model("", "msmnile") == 640, "Snapdragon 855 platform fallback failed")
    require(parse_adreno_model("Adreno 740", "SM8550") == 740, "Adreno 740 detection failed")
    require(parse_adreno_model("unknown", "unknown") is None, "Unknown GPU must not be guessed")

    engine_path = ROOT / "engine" / "adb_engine.py"
    digest = hashlib.sha1(engine_path.read_bytes()).hexdigest()
    require(
        digest == EXPECTED_STABLE_ADB_ENGINE_SHA1,
        "Generic ADBEngine changed; Red Dead patch must remain isolated",
    )

    installer = (ROOT / "engine" / "red_dead_shizuku_install.py").read_text(encoding="utf-8")
    require("prepare_red_dead_desktop_artifacts(" in installer,
            "Red Dead installer does not call the desktop patcher")
    require("red-dead/stage-driver" in installer,
            "Turnip is not staged before installation")
    require("red-dead/install" in installer,
            "Red Dead Shizuku installer route is missing")
    require("INSTALL_FAILED_UPDATE_INCOMPATIBLE" in installer,
            "Signature mismatch must abort without automatic uninstall")

    desktop = (ROOT / "engine" / "red_dead_desktop_patcher.py").read_text(encoding="utf-8")
    require("The412Banner" not in desktop, "Community prebuilt Turnip must not be downloaded")
    require("turnip-adreno640-mesa.json" in desktop,
            "Official Mesa build manifest validation is missing")
    require("hashlib.sha256" in desktop,
            "Mesa Turnip artifact SHA-256 validation is missing")

    app_source = (ROOT / "app_qml.py").read_text(encoding="utf-8")
    require("_is_red_dead_install" in app_source, "Red Dead-only card routing is missing")
    require("engine.install_batch(serial" in app_source,
            "Generic batch installer route disappeared")
    require("engine.install_apks(serial" in app_source,
            "Generic APKS installer route disappeared")

    helper_build = (ROOT / "android-helper" / "app" / "build.gradle").read_text(encoding="utf-8")
    require("versionCode 20" in helper_build and "versionName '1.7.4'" in helper_build,
            "Shizuku helper must be v1.7.4 / RPC 20")

    aidl = (ROOT / "android-helper" / "app" / "src" / "main" / "aidl"
            / "com" / "kafianet" / "shizukubridge" / "ITransferUserService.aidl").read_text(encoding="utf-8")
    require("stageDriverBundle" in aidl and "= 20;" in aidl,
            "Turnip staging AIDL RPC missing")

    service = (ROOT / "android-helper" / "app" / "src" / "main" / "java"
               / "com" / "kafianet" / "shizukubridge" / "TransferUserService.java").read_text(encoding="utf-8")
    require("stageDriverBundle(" in service,
            "Turnip staging service implementation missing")
    require("pm uninstall" not in service,
            "Helper must never uninstall Red Dead automatically")

    patcher = ROOT / "tools" / "red_dead_patcher"
    cli = patcher / "src" / "main" / "kotlin" / "com" / "kafianet" / "reddead" / "cli" / "Main.kt"
    signer = patcher / "src" / "main" / "kotlin" / "com" / "kafianet" / "reddead" / "cli" / "ApkSignerUtil.kt"
    require((patcher / "build.gradle.kts").is_file(),
            "Desktop JVM patcher Gradle project missing")
    require(cli.is_file() and signer.is_file(),
            "Desktop APK patch CLI/signer missing")
    require((ROOT / ".gitmodules").is_file(),
            "Pinned Ka0SGFX submodule declaration missing")
    require("ab87e9567254bd1f35d28bada8ba30b50e655bd4"
            in (ROOT / "third_party" / "KAOSGFX_SOURCE.md").read_text(encoding="utf-8"),
            "Ka0SGFX source pin mismatch")

    workflow = (ROOT / ".github" / "workflows" / "build-self-contained-installer.yml").read_text(encoding="utf-8")
    require("submodules: false" in workflow,
            "The Ka0SGFX checkout must use the explicit nested-module setup")
    require("git submodule update --init --force" in workflow,
            "Pinned Ka0SGFX sources are not initialized")
    require("build-turnip-driver:" in workflow,
            "Dedicated official Mesa Turnip build job missing")
    require("needs: build-turnip-driver" in workflow,
            "Windows packaging must depend on the Mesa build artifact")
    require(MESA_SOURCE_URL in workflow,
            "CI does not clone official Mesa source")
    require("turnip-adreno640-mesa.json" in workflow,
            "CI does not produce the Mesa build manifest")
    require("MESA-LICENSE-INDEX.txt" in workflow,
            "CI must retain an index of the official Mesa license tree")
    require("find mesa/licenses -type f" in workflow,
            "CI must include all license texts from upstream Mesa")
    require("red_dead_patcher jar" in workflow,
            "CI desktop APK patcher build step missing")

    print("RED_DEAD_DESKTOP_PATCHER_SCOPE: PASS")
    print("GENERIC_ADB_ENGINE_BASELINE_SHA1: PASS")
    print("MESA_OFFICIAL_SOURCE_AND_MANIFEST: PASS")
    print("TURNIP_ADRENO640_API31_POLICY: PASS")
    print("SHIZUKU_TURNIP_STAGE_RPC: PASS")
    print("NO_AUTOMATIC_GAME_UNINSTALL: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
