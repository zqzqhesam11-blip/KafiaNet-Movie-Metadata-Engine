"""Regression checks proving Shizuku package installation is Red Dead-only."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


app = (ROOT / "app_qml.py").read_text(encoding="utf-8")
engine = (ROOT / "engine" / "adb_engine.py").read_text(encoding="utf-8")
installer = (ROOT / "engine" / "red_dead_shizuku_install.py").read_text(encoding="utf-8")
aidl = (ROOT / "android-helper/app/src/main/aidl/com/kafianet/shizukubridge/ITransferUserService.aidl").read_text(encoding="utf-8")
service = (ROOT / "android-helper/app/src/main/java/com/kafianet/shizukubridge/TransferUserService.java").read_text(encoding="utf-8")
activity = (ROOT / "android-helper/app/src/main/java/com/kafianet/shizukubridge/MainActivity.java").read_text(encoding="utf-8")
gradle = (ROOT / "android-helper/app/build.gradle").read_text(encoding="utf-8")

# The old generic ADBEngine installation entry points must retain their exact signatures.
for signature in (
    "def install_batch(self, device, entries):",
    "def install_apks(self, device, apks_file):",
    "def install(self, device, apk):",
):
    require(signature in engine, f"Generic ADB install API changed: {signature}")
require(not re.search(r"def (?:install_batch|install_apks|install)\([^)]*shizuku_bridge", engine),
        "Generic ADBEngine install methods must not receive Shizuku bridge parameters.")
require("if installed_code >= 18:" in engine and "installed_code >= 19" not in engine,
        "Generic ADBEngine helper-version policy must remain at the original baseline.")

# Only Red Dead game operations are routed to the dedicated installer.
require("def _is_red_dead_install(operation):" in app,
        "Red Dead routing predicate is missing.")
require("if is_install and self._is_red_dead_install(operation):" in app,
        "Red Dead operations are not isolated from ordinary installs.")
require("elif is_install:" in app and "engine.install_batch(serial, operation.get(\"batch_entries\") or [])" in app,
        "Other games must keep the original batch ADB install route.")
require("engine.install_apks(serial, operation[\"apk\"])" in app and
        "engine.install(serial, operation[\"apk\"])" in app,
        "Other games must keep the original APKS and APK ADB install routes.")
require("red-dead/install" in installer,
        "The dedicated Red Dead Shizuku endpoint is missing.")
require("def prepare_red_dead_shizuku_bridge(" in installer,
        "The Red Dead-only helper upgrade path is missing.")
require("installPackages(String installId, in String[] apkPaths, boolean replace) = 19;" in aidl,
        "The existing generic helper install RPC must keep its transaction id.")
require("installRedDeadPackages(String installId, in String[] apkPaths, boolean replace, String packageName) = 20;" in aidl,
        "The Red Dead-only install RPC must use its dedicated transaction id.")
require("public String installRedDeadPackages(" in service,
        "The Red Dead-only helper install implementation is missing.");
        "The helper AIDL install RPC is missing.")
require("public String installPackages(String installId, String[] apkPaths, boolean replace)" in service,
        "The helper install RPC implementation is missing.")
require('"/red-dead/install".equals(path)' in activity,
        "The Android helper route is not scoped to Red Dead.")
require("versionCode 20" in gradle and "versionName '1.7.4'" in gradle,
        "The Android helper version does not match its install RPC.")
require(".version(14)" in activity,
        "The Shizuku UserService interface version was not advanced.")

print("RED_DEAD_ONLY_SHIZUKU_INSTALL_SIMULATION: PASS")
