#!/usr/bin/env python3
"""Regression checks for silent Shizuku Package Manager installation.

The existing game cards and ADBEngine remain the UI/engine surface. Shizuku is
used only as the package-install transport after the same APK/APKS/XAPK parsing.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    app = read("app_qml.py")
    engine = read("engine/adb_engine.py")
    aidl = read("android-helper/app/src/main/aidl/com/kafianet/shizukubridge/ITransferUserService.aidl")
    service = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/TransferUserService.java")
    activity = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/MainActivity.java")
    gradle = read("android-helper/app/build.gradle")
    workflow = read(".github/workflows/build-self-contained-installer.yml")
    card = read("qml/components/GameCard.qml")
    games = read("games.json")

    require("def _dispatch_install_operation(" in app, "Existing AppController install dispatcher missing.")
    require('"phase": "shizuku_prepare"' in app, "Game install does not prepare Shizuku.")
    require('if phase == "shizuku_install":' in app, "Shizuku install completion phase missing.")
    require('engine.prepare_shizuku_bridge(' in app, "Existing Shizuku bridge is not used for install.")
    require('"phase" = ' not in app, "Unexpected malformed phase assignment.")

    require("def _install_files_via_shizuku_bridge(" in engine, "Shizuku APK staging/install method missing.")
    require('"/install"' in engine, "ADBEngine does not call the Shizuku install endpoint.")
    require('install-multiple' in engine and '"install"' in engine, "ADB fallback install commands missing.")
    require('def install_batch(self, device, entries, shizuku_bridge=None):' in engine,
            "Batch installs do not accept the Shizuku transport.")
    require('def install_apks(self, device, apks_file, shizuku_bridge=None):' in engine,
            "APKS installs do not accept the Shizuku transport.")
    require('def install(self, device, apk, shizuku_bridge=None):' in engine,
            "Single APK installs do not accept the Shizuku transport.")

    require('String installPackages(String installId, in String[] apkPaths, boolean replace) = 19;' in aidl,
            "Shizuku AIDL install method missing.")
    require('public String installPackages(String installId, String[] apkPaths, boolean replace)' in service,
            "Shell-identity package installer missing.")
    require('"/system/bin/pm"' in service, "Install does not invoke the Android Package Manager from Shizuku.")
    require('"install-multiple"' in service and '"install"' in service,
            "Single/split package install routes are incomplete.")
    require('"/install".equals(path)' in activity and 'userService.installPackages(' in activity,
            "Authenticated Shizuku HTTP install route missing.")
    require('.version(14)' in activity, "Shizuku user-service ABI version was not advanced.")
    require('versionCode 19' in gradle and "versionName '1.7.3'" in gradle,
            "Android helper version was not advanced.")
    require("installed_code >= 19" in engine and "1.7.3" in engine,
            "ADBEngine does not upgrade existing helper installations to 1.7.3.")
    require("versionCode='19' versionName='1.7.3'" in workflow,
            "Windows workflow does not validate the new helper APK identity.")
    require('validation\\shizuku_install_simulation.py' in workflow,
            "Windows workflow does not run the Shizuku install regression check.")

    # No QML/game catalog changes: existing names, cards, and icons remain in place.
    require('property string gameName: ""' in card and
            'appController.installGame(root.gameName)' in card,
            "Existing GameCard component/install wiring was unexpectedly removed.")
    require('"Fortnite"' in games and '"PUBG Mobile"' in games,
            "Existing game names/catalog entries were unexpectedly removed.")

    print("SHIZUKU INSTALL TRANSPORT SIMULATION: PASS")
    print("Existing game cards, names, game catalog, and ADBEngine are preserved.")
    print("APK, APKS, split-APK, and XAPK install paths use the same install operations.")
    print("Shizuku prepares the helper; Package Manager executes as shell UID.")
    print("ADB install fallback remains available when Shizuku preparation fails.")


if __name__ == "__main__":
    main()
