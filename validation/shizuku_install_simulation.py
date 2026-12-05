"""Regression checks proving Shizuku package installation is Red Dead-only."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.red_dead_shizuku_install import _red_dead_install_apk_filename


def require(condition, message):
    if not condition:
        raise AssertionError(message)


app = (ROOT / "app_qml.py").read_text(encoding="utf-8")
engine = (ROOT / "engine" / "adb_engine.py").read_text(encoding="utf-8")
installer = (ROOT / "engine" / "red_dead_shizuku_install.py").read_text(encoding="utf-8")
aidl = (ROOT / "android-helper/app/src/main/aidl/com/kafianet/shizukubridge/ITransferUserService.aidl").read_text(encoding="utf-8")
service = (ROOT / "android-helper/app/src/main/java/com/kafianet/shizukubridge/TransferUserService.java").read_text(encoding="utf-8")
activity = (ROOT / "android-helper/app/src/main/java/com/kafianet/shizukubridge/MainActivity.java").read_text(encoding="utf-8")
native_bridge = (ROOT / "android-helper/reddead-bootstrap/src/main/cpp/red_dead_bridge.cpp").read_text(encoding="utf-8")
gradle = (ROOT / "android-helper/app/build.gradle").read_text(encoding="utf-8")
workflow = (ROOT / ".github/workflows/build-self-contained-installer.yml").read_text(encoding="utf-8")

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
require("public String installPackages(String installId, String[] apkPaths, boolean replace)" in service,
        "The generic helper install RPC implementation is missing.")
require("public String installRedDeadPackages(" in service,
        "The Red Dead-only helper install implementation is missing.")
require('"/red-dead/install".equals(path)' in activity,
        "The Android helper route is not scoped to Red Dead.")
helper_version_code = re.search(r"\bversionCode\s+(\d+)", gradle)
helper_version_name = re.search(r"\bversionName\s+'([^']+)'", gradle)
require(helper_version_code is not None and helper_version_name is not None,
        "The Android helper version is missing from Gradle configuration.")
require(
    f"versionCode='{helper_version_code.group(1)}' versionName='{helper_version_name.group(1)}'" in workflow,
    "The Windows build identity gate does not match the Android helper Gradle version."
)
require(".version(14)" in activity,
        "The Shizuku UserService interface version was not advanced.")
require(r"value[prefix.size()] == '\\0'" in native_bridge,
        "The native app-path boundary check must compare the actual NUL character.")

# Red Dead split APKs are staged under their real PackageInstaller entry names.
require(_red_dead_install_apk_filename(Path("apk_001_base.apk"), 0, 2) == "base.apk",
        "The Red Dead session did not normalize its base APK filename.")
require(_red_dead_install_apk_filename(Path("apk_002_split_config.arm64_v8a.apk"), 1, 2)
        == "split_config.arm64_v8a.apk",
        "The APKS extraction prefix leaked into the split session filename.")
require(_red_dead_install_apk_filename(Path("split_01_split_config.en.apk"), 1, 2)
        == "split_config.en.apk",
        "The installed-package pull prefix leaked into the split session filename.")
require(_red_dead_install_apk_filename(Path("any_source_name.apk"), 0, 1) == "base.apk",
        "A single Red Dead APK must be written as base.apk.")

red_dead_session_installer = service.split(
    "private static PmCommandResult redDeadInstallCommand(", 1
)[1].split(
    "Red Dead-only install entry point", 1
)[0]
require('"install-create"' in red_dead_session_installer
        and '"install-write"' in red_dead_session_installer
        and '"install-commit"' in red_dead_session_installer,
        "Red Dead does not use the complete PackageInstaller session lifecycle.")
require('"install-abandon"' in red_dead_session_installer,
        "A failed Red Dead install session is not abandoned.")

red_dead_install_body = service.split("public String installRedDeadPackages(", 1)[1].split(
    "private File checkedDestination(", 1
)[0]
require('"install-multiple"' not in red_dead_install_body,
        "Red Dead still calls the unsupported install-multiple command.")
require('apkPaths.length == 1 ? "install" : "install-multiple"' in service,
        "The generic helper installation path was modified by the Red Dead-only fix.")
print("RED_DEAD_ONLY_SHIZUKU_INSTALL_SIMULATION: PASS")
