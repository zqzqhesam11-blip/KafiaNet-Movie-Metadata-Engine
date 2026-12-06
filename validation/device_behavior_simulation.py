#!/usr/bin/env python3
"""Regression tests for phone UI, deselection, game ordering and PUBG Saved cleanup."""
from pathlib import Path
from tempfile import TemporaryDirectory
import ast
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_qml.py").read_text(encoding="utf-8")
ADB = (ROOT / "engine" / "adb_engine.py").read_text(encoding="utf-8")
MAIN = (ROOT / "qml" / "main.qml").read_text(encoding="utf-8")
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
assert "versionCode 22" in GRADLE and "versionName '1.8.0'" in GRADLE
assert "versionCode='22' versionName='1.8.0'" in WORKFLOW
assert "if installed_code >= 22:" in ADB
print("DEVICE_UI_AND_SAVED_CLEANUP_SIMULATION: PASS")
