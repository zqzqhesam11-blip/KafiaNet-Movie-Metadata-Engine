#!/usr/bin/env python3
"""Source-level regression checks for CN PlayHub game/card history and UI rules."""

from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "app_qml.py"
MAIN_QML_PATH = ROOT / "qml" / "main.qml"
HISTORY_QML_PATH = ROOT / "qml" / "pages" / "TransferHistory.qml"

app_source = APP_PATH.read_text(encoding="utf-8")
main_qml = MAIN_QML_PATH.read_text(encoding="utf-8")
history_qml = HISTORY_QML_PATH.read_text(encoding="utf-8")
app_tree = ast.parse(app_source)

def app_method(name):
    for node in ast.walk(app_tree):
        if isinstance(node, ast.ClassDef) and node.name == "AppController":
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == name:
                    return child
    raise AssertionError(f"AppController.{name} not found")

# Exercise the actual pure filter method using a minimal configured-game catalogue.
predicate_node = app_method("_is_game_or_card_history_entry")
isolated_module = ast.Module(body=[predicate_node], type_ignores=[])
known_games = {
    "PUBG Mobile", "PUBG Mobile Flash", "eFootball", "Free Fire",
    "Call of Duty Mobile", "Fortnite", "Genshin Impact", "Grand Theft Auto",
}
namespace = {"get_game": lambda name: {"name": name} if name in known_games else None}
exec(compile(isolated_module, str(APP_PATH), "exec"), namespace)
accepts = namespace["_is_game_or_card_history_entry"]

assert accepts({"kind": "نسخ", "game": "PUBG Mobile", "target_type": "android"})
assert accepts({"kind": "نسخ", "target_type": "usb_storage", "card_name": "USB Flash (E:)"})
assert accepts({
    "kind": "نسخ", "target_type": "usb_storage",
    "card_name": "USB Flash (E:)", "game": "PUBG Mobile",
})
assert not accepts({"kind": "نسخ", "game": "CN_PLAYHUB_Setup_11.exe"})
assert not accepts({"kind": "نسخ", "game": "Bird in Hand 2025"})
assert not accepts({"kind": "تثبيت", "game": "PUBG Mobile"})
assert not accepts({"kind": "نسخ", "game": "PUBG Mobile", "history_excluded": True})
assert not accepts({"kind": "نسخ", "target_type": "usb_storage", "game": "PUBG Mobile"})
assert not accepts({
    "kind": "نسخ", "target_type": "usb_storage",
    "card_name": "USB Flash (E:)", "game": "Bird in Hand 2025",
})
assert not accepts({
    "kind": "نسخ", "target_type": "usb_storage", "game": "PUBG Mobile",
})

discovered_method = ast.get_source_segment(app_source, app_method("copyDiscoveredFolder"))
record_method = ast.get_source_segment(app_source, app_method("_record_transfer_history"))
assert '"history_excluded": True' in discovered_method
assert 'operation.get("history_excluded", False)' in record_method

# "All" stays available, last seven days is rolling, Today remains the startup default,
# and the existing minute pulse continues to advance the local date automatically.
assert 'property string periodMode: "today"' in history_qml
assert 'model: ["كل الفترات", "اليوم", "أمس", "آخر 7 أيام", "آخر شهرين", "مخصص"]' in history_qml
assert 'root.periodMode === "last7days"' in history_qml
assert 'startDate.setDate(startDate.getDate() - 6)' in history_qml
assert 'root.periodMode = ["all", "today", "yesterday", "last7days", "last2months"][index]' in history_qml
assert 'periodSelector.currentIndex = 5' in history_qml
assert 'onTriggered: root.dateRefreshPulse += 1' in history_qml
assert 'if (!entry || Boolean(entry.history_excluded)' in history_qml
assert 'entry.card_name || entry.device_name || entry.device' in history_qml

# Device selector controls stay inside the popup and long names are clipped/elided.
assert 'id: adbDevicePopup' in main_qml
assert 'objectName: "wirelessPairingButton"' in main_qml
assert 'objectName: "legacyAdbWifiButton"' in main_qml
assert 'maximumLineCount: 1' in main_qml
assert 'elide: Text.ElideRight' in main_qml
assert 'wrapMode: Text.NoWrap' in main_qml
assert 'text: String(window.adbDevices.length)' not in main_qml
assert 'objectName: "continueDeviceButton"' in main_qml
assert "appController.setDeviceContinueEnabled( modelData.serial, checked)" in " ".join(main_qml.split())
assert '"continueEnabled": serial in self._continue_devices' in app_source
assert '"physical_id": str(' in record_method
assert 'entry.physical_id || entry.serial' in history_qml
assert 'status = "تكملة" if operation.get("continue_requested", False) else "اكتمل"' in record_method
assert "previously_completed" not in record_method

# Enter submits the startup password, and the primary login control is identifiable/styled.
assert 'height: Math.min(286, window.height - 32)' in main_qml
assert 'anchors.margins: 20' in main_qml
assert 'objectName: "startupPasswordField"' in main_qml
assert 'onAccepted: startupPasswordDialog.submitStartupPassword()' in main_qml
assert 'objectName: "startupPasswordLoginButton"' in main_qml
assert 'id: startupPasswordLoginButton' in main_qml
assert 'startupPasswordDialog.submitStartupPassword()' in main_qml
assert 'gradient: Gradient {' in main_qml

print("TRANSFER_HISTORY_SCOPE_SIMULATION: PASS")
print("Game/card allowlist, arbitrary-copy exclusion, all/7-day filters, daily rollover, device layout, Enter login validated.")
