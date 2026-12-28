#!/usr/bin/env python3
"""Regression tests for phone UI, deselection, game ordering and PUBG Saved cleanup."""
from pathlib import Path
from tempfile import TemporaryDirectory
import ast
import hashlib
import hmac
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_qml.py").read_text(encoding="utf-8")
ADB = (ROOT / "engine" / "adb_engine.py").read_text(encoding="utf-8")
FIFA_ENGINE = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
GTA_IV_ENGINE = (ROOT / "engine" / "gta_iv_auto_install.py").read_text(encoding="utf-8")
MAIN = (ROOT / "qml" / "main.qml").read_text(encoding="utf-8")
DASHBOARD = (ROOT / "qml" / "pages" / "Dashboard.qml").read_text(encoding="utf-8")
GAME_CARD = (ROOT / "qml" / "components" / "GameCard.qml").read_text(encoding="utf-8")
SETTINGS_QML = (ROOT / "qml" / "pages" / "AppSettings.qml").read_text(encoding="utf-8")
RECEIVER = (ROOT / "wifi-receiver-android" / "app" / "src" / "main" / "java" / "com" / "kafianet" / "wifireceiver" / "ReceiverService.java").read_text(encoding="utf-8")
RECEIVER_GRADLE = (ROOT / "wifi-receiver-android" / "app" / "build.gradle").read_text(encoding="utf-8")
GAME = (ROOT / "engine" / "game_config.py").read_text(encoding="utf-8")
AIDL = (ROOT / "android-helper/app/src/main/aidl/com/kafianet/shizukubridge/ITransferUserService.aidl").read_text(encoding="utf-8")
SERVICE = (ROOT / "android-helper/app/src/main/java/com/kafianet/shizukubridge/TransferUserService.java").read_text(encoding="utf-8")
ACTIVITY = (ROOT / "android-helper/app/src/main/java/com/kafianet/shizukubridge/MainActivity.java").read_text(encoding="utf-8")
GRADLE = (ROOT / "android-helper/app/build.gradle").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github/workflows/build-self-contained-installer.yml").read_text(encoding="utf-8")

tree = ast.parse(APP)
controller = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "AppController")
methods = {n.name: n for n in controller.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
for name in ("_device_identity_key", "setADBDeviceSelection", "renameADBDevice"):
    assert name in methods

harness_node = ast.ClassDef(
    name="SelectionHarness", bases=[], keywords=[],
    body=[methods["_device_identity_key"], methods["setADBDeviceSelection"]],
    decorator_list=[]
)
module = ast.fix_missing_locations(ast.Module(body=[harness_node], type_ignores=[]))
ns = {"Slot": lambda *args, **kwargs: (lambda fn: fn)}
exec(compile(module, "app_qml.py", "exec"), ns)
class DummySignal:
    def emit(self, *args): pass
h = ns["SelectionHarness"]()
h._device_info = {"SERIAL_A": {"serial": "SERIAL_A", "physical_id": "physical-a"}}
h.selected_devices = ["SERIAL_A"]
h.selected_device = "SERIAL_A"
h._active_operations = {"SERIAL_A": {"completed": False}}
h._busy_deselected_device_keys = set()
h.messageChanged = DummySignal()
h.setADBDeviceSelection([])
assert h.selected_devices == []
h.setADBDeviceSelection(["SERIAL_A"])
assert h.selected_devices == []
h._active_operations["SERIAL_A"]["completed"] = True
h.setADBDeviceSelection(["SERIAL_A"])
assert h.selected_devices == ["SERIAL_A"]

assert '"device_aliases": self._device_aliases' in APP
assert "def renameADBDevice(self, serial, new_name)" in APP
assert 'objectName: "renameDeviceButton"' in MAIN
assert 'objectName: "renameDeviceDialog"' in MAIN
assert 'objectName: "renameDeviceNameField"' in MAIN
assert "renameADBDevice(" in MAIN
assert "اسم الهاتف الأصلي لم يتغير" in APP
assert "scale: window.compactUiScale" not in MAIN
assert "transformOrigin: Item.BottomRight" not in MAIN
assert "transferPanel.width < 390" in MAIN
assert "transferPanelCollapsed" in MAIN
assert "property real transferPanelWidth: 250" in MAIN
assert "property real transferPanelHeight: 850" in MAIN
assert "function clampTransferPanelWidth(value)" in MAIN
assert "function clampTransferPanelHeight(value)" in MAIN
main_compact = " ".join(MAIN.split())
assert "width: window.clampTransferPanelWidth(window.transferPanelWidth)" in main_compact
assert "height: window.transferPanelCollapsed ? 56 : window.clampTransferPanelHeight(window.transferPanelHeight)" in main_compact
for resize_handle in (
    "transferPanelLeftResizeHandle",
    "transferPanelRightResizeHandle",
    "transferPanelTopResizeHandle",
    "transferPanelBottomResizeHandle",
):
    assert resize_handle in MAIN
assert "cursorShape: Qt.SizeHorCursor" in MAIN
assert "cursorShape: Qt.SizeVerCursor" in MAIN

shizuku_copy_source = ADB[ADB.index("def copy_via_shizuku_bridge("):]
assert shizuku_copy_source.index('"/destination/clear-small-saved"') < shizuku_copy_source.index(
    "self._build_direct_stream_manifest(source_root)"
)

assert "def _dashboard_folder_sort_timestamp(folder)" in GAME
assert "cards.sort(" in GAME
with TemporaryDirectory(prefix="kafianet-sort-") as tmp:
    root = Path(tmp) / "games"
    flash = Path(tmp) / "flash"
    root.mkdir()
    flash.mkdir()
    times = [("Fortnite", 100), ("PUBG Mobile", 400), ("Genshin Impact", 300), ("My Custom Game", 200)]
    for name, stamp in times:
        path = root / name
        path.mkdir()
        os.utime(path, (stamp, stamp))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from engine.game_config import discover_dashboard_games
    order = [x["name"] for x in discover_dashboard_games(root, flash_source_root=flash)]
    assert order[:4] == ["PUBG Mobile", "Genshin Impact", "My Custom Game", "Fortnite"], order

assert "def _is_pubg_saved_destination(destination)" in ADB
assert "def _cleanup_small_pubg_saved_destination(self, device, remote_path)" in ADB
assert "100 * 1024 * 1024" in ADB and "du" in ADB
assert "-mindepth 1 -maxdepth 1 -exec rm -rf -- {} +" in ADB
assert "saved_cleanup_checked=False" in ADB
push_thread_source = ADB.split("    def _push_thread(", 1)[1].split("\n    def ", 1)[0]
push_thread_compact = " ".join(push_thread_source.split())
cleanup_call = "self._cleanup_small_pubg_saved_destination( device, check_path )"
manifest_call = "self._build_direct_stream_manifest(source_path)"
assert cleanup_call in push_thread_compact
assert manifest_call in push_thread_compact
assert push_thread_compact.index(cleanup_call) < push_thread_compact.index(manifest_call)
assert "KAFIANET_ANDROID_DATA_PERMISSION_DENIED" in ADB

assert "clearSmallSavedDestination(String destination, long thresholdBytes) = 21;" in AIDL
assert "measureSavedContents(root, thresholdBytes, entries)" in SERVICE
assert "Os.lstat(" in SERVICE and "S_ISLNK" in SERVICE
assert '"/destination/clear-small-saved"' in ACTIVITY
assert '"/destination/clear-small-saved"' in ADB
assert "versionCode 24" in GRADLE and "versionName '1.9.0'" in GRADLE
assert "versionCode='24' versionName='1.9.0'" in WORKFLOW
assert "if installed_code >= 22:" in ADB

# Dedicated game installers always use the requested direct, non-Sync path.
fifa_queue = APP.split("def _install_fifa_fc27_from_pc_source", 1)[1].split("def _is_gta_iv_install", 1)[0]
assert "resolve_fifa_fc27_sources(source_root, fast_transfer=True)" in APP
assert '"sync_enabled": False' in fifa_queue
fifa_transfer = FIFA_ENGINE.split("def run_fifa_fc27_private_install(", 1)[1]
assert "fast_transfer=True" in fifa_transfer
assert "FIFA_FC27_FINAL_ROOT" in FIFA_ENGINE
fifa_archive_transfer = FIFA_ENGINE.split(
    "def _send_fifa_fc27_archives_to_shared_root(", 1
)[1].split(
    "def run_fifa_fc27_private_install(", 1
)[0]
assert "shared_root=FIFA_FC27_FINAL_ROOT" in fifa_archive_transfer
assert '["push", "--sync"' not in FIFA_ENGINE
assert "stage_root" not in fifa_transfer
assert "_remote_tree_summary(" not in fifa_transfer
gta_queue = APP.split("def _start_gta_iv_private_install", 1)[1].split("def _start_fifa_fc27_private_install", 1)[0]
assert '"sync_enabled": False' in gta_queue
gta_transfer = GTA_IV_ENGINE.split("def run_gta_iv_private_install(", 1)[1].split("def _find_named_button", 1)[0]
assert "del sync_enabled" in gta_transfer
assert "transfer.upload_files(" in gta_transfer
assert '"/upload/check?"' not in gta_transfer

# ADB push progress for large folder batches is read in buffered blocks, not
# one Python read call for every output character.
assert "stream.read1(64 * 1024)" in GTA_IV_ENGINE
assert "max_output_bytes = 256 * 1024" in GTA_IV_ENGINE
assert "bufsize=64 * 1024" in GTA_IV_ENGINE
assert "stream.read(1)" not in GTA_IV_ENGINE

# Game library search, direct-child artwork gallery, and delayed slow scrolling.
assert 'placeholderText: "ابحث عن لعبة..."' in DASHBOARD
assert "model: root.filteredGames()" in DASHBOARD
assert "autoScrollArmed" in DASHBOARD and "interval: 3000" in DASHBOARD
assert "onHoverChanged: root.setCardHovered(hovered)" in DASHBOARD
assert "getDashboardGameChildren(root.sourcePath)" in GAME_CARD
assert 'objectName: "dashboardChildGameGalleryDialog"' in GAME_CARD
assert "def getDashboardGameChildren(self, source_path)" in APP
child_gallery_source = APP.split("    def getDashboardGameChildren(self, source_path):", 1)[1].split("\n    @Slot", 1)[0]
assert "for child in children" in child_gallery_source
assert "child.iterdir()" in child_gallery_source
assert "rglob(" not in child_gallery_source
assert "image_extensions" in child_gallery_source
assert 'objectName: "dashboardAutoScrollSwitch"' in SETTINGS_QML
assert "dashboard_auto_scroll_enabled" in APP

# Device/history backup uses an action-only password check and does not encrypt
# the normal settings/history files or include login secrets in the backup.
assert "exportDeviceHistoryBackup" in APP and "importDeviceHistoryBackup" in APP
assert "_data_backup_password_valid" in APP
assert "cn-playhub-device-history" in APP
assert '"window_password_hash": self._window_password_hash' in APP
assert '"window_password_hash"' not in APP.split("def exportDeviceHistoryBackup", 1)[1].split("def importDeviceHistoryBackup", 1)[0]
assert 'objectName: "exportDeviceHistoryBackupButton"' in SETTINGS_QML
assert 'objectName: "importDeviceHistoryBackupButton"' in SETTINGS_QML

# APKS installation is generic and must never claim that every APKS bundle is
# Free Fire. The actual install-multiple operation remains unchanged.
apks_method = ADB.split("    def install_apks(", 1)[1].split("\n    def ", 1)[0]
assert "جاري تثبيت حزمة APKS..." in apks_method
assert "جاري تثبيت حزمة Free Fire..." not in apks_method
assert '"install-multiple"' in apks_method

# The phone-side Wi-Fi receiver asks Android to index a completed video only
# after the temporary upload has been renamed to its final destination.
assert "MediaScannerConnection.scanFile(" in RECEIVER
assert "scanReceivedVideo(destination);" in RECEIVER
upload_source = RECEIVER.split('if ("POST".equals(method) && "/upload".equals(path))', 1)[1].split('writeJson(output, 404', 1)[0]
new_upload_path = upload_source.split("if (!temporaryFile.renameTo(destination))", 1)[1]
assert new_upload_path.index("scanReceivedVideo(destination);") >= 0
assert upload_source.count("scanReceivedVideo(destination);") == 2
assert "versionCode 8" in RECEIVER_GRADLE
assert "versionName '0.7.1'" in RECEIVER_GRADLE
assert "versionCode='8' versionName='0.7.1'" in WORKFLOW

# Execute the direct-child discovery method in isolation to verify that it
# includes only first-level subfolders with an image located directly inside.
gallery_method = methods["getDashboardGameChildren"]
gallery_class = ast.ClassDef(
    name="GalleryHarness", bases=[], keywords=[],
    body=[gallery_method], decorator_list=[]
)
gallery_module = ast.fix_missing_locations(ast.Module(body=[gallery_class], type_ignores=[]))
class FakeUrl:
    def __init__(self, value):
        self.value = value

    def toString(self):
        return self.value


class FakeQUrl:
    @staticmethod
    def fromLocalFile(path):
        return FakeUrl(Path(path).as_uri())
gallery_ns = {
    "Slot": lambda *args, **kwargs: (lambda fn: fn),
    "Path": Path,
    "QUrl": FakeQUrl,
    "hashlib": hashlib,
}
exec(compile(gallery_module, "app_qml.py", "exec"), gallery_ns)
with TemporaryDirectory(prefix="cnph-child-game-gallery-") as tmp:
    source_root = Path(tmp) / "games"
    parent = source_root / "Grand Theft Auto"
    parent.mkdir(parents=True)
    first = parent / "GTA 1"
    first.mkdir()
    (first / "folder.jpg").write_bytes(b"image")
    no_image = parent / "GTA 2"
    no_image.mkdir()
    deep_only = parent / "GTA 6"
    (deep_only / "Artwork").mkdir(parents=True)
    (deep_only / "Artwork" / "cover.png").write_bytes(b"deep-only")
    last = parent / "GTA 5"
    last.mkdir()
    (last / "box.webp").write_bytes(b"image")
    harness = gallery_ns["GalleryHarness"]()
    harness.source_root = source_root
    children = harness.getDashboardGameChildren(str(parent))
    assert [item["name"] for item in children] == ["GTA 1", "GTA 5"], children
    assert all(Path(item["sourcePath"]).parent.resolve() == parent.resolve() for item in children)
    assert Path(children[0]["imageSource"].removeprefix("file://")).name == "folder.jpg"
    assert harness.getDashboardGameChildren(str(Path(tmp) / "outside")) == []

# Verify the action password against the exact configured passphrase without
# storing that passphrase in the application code or settings files.
backup_method = methods["_data_backup_password_valid"]
backup_class = ast.ClassDef(
    name="BackupHarness", bases=[], keywords=[],
    body=[backup_method], decorator_list=[]
)
backup_module = ast.fix_missing_locations(ast.Module(body=[backup_class], type_ignores=[]))
class BackupPasswordOwner:
    _DATA_BACKUP_PASSWORD_SHA256 = "0153f8d2eea90d2e3f154782996f6367d08cc0d41e9f339e98f4fff50d922c1d"
backup_ns = {
    "Slot": lambda *args, **kwargs: (lambda fn: fn),
    "hashlib": hashlib,
    "hmac": hmac,
    "AppController": BackupPasswordOwner,
}
exec(compile(backup_module, "app_qml.py", "exec"), backup_ns)
assert backup_ns["BackupHarness"]._data_backup_password_valid("مثفسلخ")
assert not backup_ns["BackupHarness"]._data_backup_password_valid("wrong-password")

print("DEVICE_UI_AND_SAVED_CLEANUP_SIMULATION: PASS")
