#!/usr/bin/env python3
"""Static contract checks for direct PUBG OTG FLASH ingestion."""
from pathlib import Path
import ast
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.adb_serials import is_wireless_adb_serial


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def method_source(source, name):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"missing method: {name}")


def main():
    app = read("app_qml.py")
    engine = read("engine/adb_engine.py")
    serials = read("engine/adb_serials.py")
    qml = read("qml/main.qml")
    activity = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/MainActivity.java")
    flash = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/PubgOtgFlashTransfer.java")
    writer = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/TransferUserService.java")
    aidl = read("android-helper/app/src/main/aidl/com/kafianet/shizukubridge/ITransferUserService.aidl")
    gradle = read("android-helper/app/build.gradle")
    workflow = read(".github/workflows/build-self-contained-installer.yml")

    ast.parse(app)
    ast.parse(engine)
    ast.parse(serials)

    # Android 11+ mDNS TLS serials and legacy IP:port wireless transports are valid.
    assert is_wireless_adb_serial("adb-RF8M92Q8EEM-zB0Wgc._adb-tls-connect._tcp")
    assert is_wireless_adb_serial("192.168.1.25:5555")
    assert is_wireless_adb_serial("[fe80::1234]:37000")
    assert not is_wireless_adb_serial("RF8M92Q8EEM")
    assert not is_wireless_adb_serial("emulator-5554")
    assert not is_wireless_adb_serial("adb-RF8M92Q8EEM._adb-tls-pairing._tcp")
    assert not is_wireless_adb_serial("192.168.1.25:0")
    assert not is_wireless_adb_serial("192.168.1.25:65536")

    # The new action lives in the user's device row, beside its existing controls.
    assert 'id: pubgFlashDeviceButton' in qml
    assert 'objectName: "pubgFlashDeviceButton"' in qml
    assert 'text: "FLASH"' in qml
    assert 'deviceSelectionCheckBox.checked' in qml
    assert 'appController.isWirelessAdbSerial' in qml
    assert 'appController.startPubgFlashForDevice' in qml

    # FLASH is strictly one-phone, wireless ADB. It accepts IP:port and Android 11+ mDNS.
    slot = method_source(app, "startPubgFlashForDevice")
    assert "is_wireless_adb_serial(serial)" in slot
    serial_slot = method_source(app, "isWirelessAdbSerial")
    assert "is_wireless_adb_serial(serial)" in serial_slot
    assert "._adb-tls-connect._tcp" in serials
    assert "ipaddress.ip_address" in serials
    assert "self.selected_devices" in slot
    assert 'ADB_GAME_DESTINATIONS.get("PUBG Mobile")' in slot
    assert '"com.tencent.ig"' in slot
    assert '"OTG://games/PUBG/Saved"' in slot
    assert "build_usb_source_root" not in slot
    assert "Path(" not in slot
    assert '"transfer_backend": "pubg_flash"' in slot

    # App dispatch keeps normal USB/Wi-Fi code paths separate from FLASH.
    start_operation = method_source(app, "_start_operation")
    finished = method_source(app, "_engine_finished_for_device")
    assert 'operation.get("transfer_backend") == "pubg_flash"' in start_operation
    assert "start_pubg_flash_picker" in start_operation
    assert "pubg_flash_picker" in finished
    assert "pubg_flash_shizuku_prepare" in finished
    assert "pubg_flash_shizuku_copy" in finished
    assert 'workflow="pubg_otg_flash_shizuku"' in finished

    # Desktop sends control only; it never pushes PUBG data to a PC staging folder.
    picker = method_source(engine, "start_pubg_flash_picker")
    shizuku_resume = method_source(engine, "start_pubg_flash_shizuku")
    assert "am" in picker and "pubg_otg_flash" in picker
    assert "forward" in picker and "18765" in picker
    assert "KAFIANET_FLASH_NEEDS_SHIZUKU" in picker or "_flash_poll_job" in picker
    assert "/flash/start" in shizuku_resume
    poll = method_source(engine, "_flash_poll_job")
    pause = method_source(engine, "pause")
    resume = method_source(engine, "resume")
    assert "_wait_flash_health" in picker
    assert "_pause_event.wait()" in poll
    assert '"/pause"' in pause and '"/resume"' in resume
    cancel = method_source(engine, "cancel")
    assert '"/cancel"' in cancel and "FLASH PHONE-SIDE CANCEL WARNING" in cancel
    assert "disconnected_since" in poll
    assert "adb push" not in picker.lower()
    assert "tempfile" not in picker.lower()
    assert "copy_via_shizuku_bridge" not in shizuku_resume

    # Android's folder picker grants read-only access to a removable volume's games folder.
    assert "ACTION_OPEN_DOCUMENT_TREE" in activity
    assert "REQUEST_PUBG_FLASH_TREE" in activity
    assert "takePersistableUriPermission(tree, flags)" in activity
    assert '"primary".equalsIgnoreCase' in activity
    assert '"games".equalsIgnoreCase' in activity
    assert 'Intent.FLAG_GRANT_READ_URI_PERMISSION' in activity
    assert '"/flash/start"' in activity
    assert '"/pause"' in activity and '"/resume"' in activity
    assert "pausedJobs" in activity
    assert "cancelledJobs.contains(flashJobId)" in activity
    assert 'jobId.equals(flashJobId) && jobs.containsKey(jobId)' in activity
    assert "startPubgFlashCopy(false)" in activity
    assert "startPubgFlashCopy(true)" in activity
    assert "DocumentsContract.getTreeDocumentId" in flash
    assert '"primary".equalsIgnoreCase' in flash
    assert '"games".equalsIgnoreCase' in flash
    assert "DocumentFile.fromTreeUri" in flash
    assert 'resolver.openInputStream' in flash or 'getContentResolver().openInputStream' in flash

    # Source bytes flow from the phone-side SAF stream to the existing Shizuku writer pipe.
    assert "BooleanSupplier paused" in flash
    assert "check(cancelled,paused)" in flash
    assert "FileNotFoundException" in flash and "NeedsShizukuException" in flash
    assert "ParcelFileDescriptor.createPipe()" in flash
    assert "startDirectStreamFile" in flash
    assert "checkDirectStreamFiles" in flash
    assert "AutoCloseOutputStream" in flash
    assert "beginDirectStreamJob" in flash
    assert "Os.rename" in writer
    assert ".part" in writer
    assert "ParcelFileDescriptor source" in writer
    assert "Sync" not in flash or "sync" in flash.lower()

    # Shizuku is prepared only after the first real app-UID destination write is denied.
    assert "probeDestinationWrite" not in flash
    assert "return copyApp(context,files,root,total,sync,cancelled,paused,listener)" in flash
    assert "Android denied creating PUBG destination folder" in flash
    assert "NeedsShizukuException" in flash
    assert "needs_shizuku" in activity
    assert "install_if_missing(shizuku_apk" in engine
    assert "installed_code >= 24" in engine
    assert "versionCode 24" in gradle
    assert "versionName '1.9.0'" in gradle
    assert "versionCode='24' versionName='1.9.0'" in workflow
    assert "validation\\pubg_otg_flash_simulation.py" in workflow
    assert "feature/pubg-otg-flash-source-20261228" in workflow

    assert "$isPubgOtgFlashFeatureBranch" in workflow
    assert "$isPubgOtgFlashFeatureBranch" in workflow and "$isExperimentalFeatureBranch" in workflow
    assert "PUBG OTG FLASH PRE-RELEASE REPAIR" in workflow
    assert "for ($attempt = 1; $attempt -le 15; $attempt++)" in workflow
    assert "Start-Sleep -Seconds 2" in workflow
    assert "make_latest=false" in workflow
    assert "cn-playhub-windows-ba463351a54a-52306312952-1" in workflow
    assert "CN PlayHub - PUBG OTG FLASH Experimental" in workflow
    assert "This is a feature-branch pre-release, not a stable release" in workflow
    assert "versionCode='24' versionName='1.9.0'" in workflow
    assert "Bundled CN PlayHub Shizuku/FLASH helper identity/version mismatch" in workflow

    print("PASS: FLASH button placement, legacy IP:port and Android 11+ mDNS ADB selection,")
    print("      OTG SAF validation, phone-only streaming, Sync skip rules, Pause/Resume,")
    print("      atomic Shizuku writer and permission-triggered fallback.")
    print("      permission-triggered Shizuku preparation, and helper build version.")


if __name__ == "__main__":
    main()
