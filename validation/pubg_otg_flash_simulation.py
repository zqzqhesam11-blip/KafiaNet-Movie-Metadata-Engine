#!/usr/bin/env python3
"""Regression checks for PUBG FLASH source selection and the phone progress monitor."""
# Keep this validation path as the explicit app-only CI trigger.
from pathlib import Path
import ast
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
    qml = read("qml/main.qml")
    activity = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/MainActivity.java")
    keep_alive = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/BridgeKeepAliveService.java")
    flash = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/PubgOtgFlashTransfer.java")
    gradle = read("android-helper/app/build.gradle")
    installer = read(".github/workflows/build-self-contained-installer.yml")
    app_only_workflow = read(".github/workflows/build-pubg-flash-app-only-update.yml")
    create_update = read("scripts/create_cn_playhub_update.ps1")
    apply_update = read("scripts/apply_cn_playhub_update.ps1")
    efootball_engine = read("engine/efootball_saf_engine.py")
    efootball_activity = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/EFootballActivity.java")

    ast.parse(app)
    ast.parse(engine)
    ast.parse(efootball_engine)
    assert is_wireless_adb_serial("adb-RF8M92Q8EEM-zB0Wgc._adb-tls-connect._tcp")
    assert is_wireless_adb_serial("192.168.1.25:5555")
    assert not is_wireless_adb_serial("RF8M92Q8EEM")
    assert not is_wireless_adb_serial("emulator-5554")

    # FLASH is a persistent UI selection, not an immediate copy command.
    assert "checkable: true" in qml
    assert "appController.pubgFlashSourceSerial" in qml
    assert "appController.setPubgFlashSourceForDevice" in qml
    selector = method_source(app, "setPubgFlashSourceForDevice")
    assert "_start_operation" not in selector
    assert "is_wireless_adb_serial(serial)" in selector
    assert "_start_operation" not in method_source(app, "startPubgFlashForDevice")
    copy_dispatch = method_source(app, "copyGame")
    assert "_begin_pubg_flash_transfer(flash_serial)" in copy_dispatch
    actual_flash = method_source(app, "_begin_pubg_flash_transfer")
    assert '"transfer_backend": "pubg_flash"' in actual_flash
    assert "self._start_operation(operation)" in actual_flash

    # All normal phone copy operations install/open the companion monitor.
    start_operation = method_source(app, "_start_operation")
    assert "monitor_engine.start_transfer_monitor" in start_operation
    assert "monitor_engine.update_transfer_monitor" in method_source(app, "_operation_progress")
    assert "monitor_engine.update_transfer_monitor" in method_source(app, "_operation_status_changed")
    assert "monitor_engine.finish_transfer_monitor" in method_source(app, "_finished_for_device")
    assert "monitor_engine.set_transfer_monitor_token(session_token)" in method_source(app, "_begin_shizuku_fallback")
    monitor = method_source(engine, "start_transfer_monitor")
    assert "desktop_transfer_monitor" in monitor
    assert '"/monitor/update"' in monitor
    assert "version_code < 26" in monitor
    flash_picker = method_source(engine, "start_pubg_flash_picker")
    assert "installed_code < 26" in flash_picker

    # FLASH polling and the second-stage Shizuku launch must both be executable.
    flash_request = method_source(engine, "_flash_request_json")
    assert "HTTPConnection" in flash_request
    assert '"X-Kafia-Token"' in flash_request
    shizuku_prepare = method_source(engine, "prepare_shizuku_bridge")
    assert 'workflow=""' in shizuku_prepare
    assert 'launch_args.extend(["--es", "workflow", str(workflow).strip()])' in shizuku_prepare
    assert "installed_code >= 26" in shizuku_prepare
    fallback = method_source(app, "_engine_finished_for_device")
    assert 'workflow="pubg_otg_flash_shizuku"' in fallback

    # Reading the OTG source can never be mistaken for denied destination writing.
    assert "DestinationWriteDeniedException" in flash
    assert "SourceReadException" in flash
    run_body = flash[flash.index("static JSONObject run("):flash.index("private static DocumentFile validateGamesTree")]
    assert "catch (DestinationWriteDeniedException denied)" in run_body
    assert "catch (Throwable denied)" not in run_body
    assert "sourceReadFailure(e.path,sourceFailure)" in flash
    assert "فُصلت فلاشة OTG أو تعذرت قراءة ملف المصدر" in flash
    assert "Os.rename" in flash and ".part" in flash

    # A selected FLASH source is visibly green and remains a selection only.
    flash_button_start = qml.index("id: pubgFlashDeviceButton")
    flash_button_end = qml.index("\n                    Button {", flash_button_start)
    flash_button = qml[flash_button_start:flash_button_end]
    assert 'pubgFlashDeviceButton.checked ? "#22C55E"' in flash_button
    assert '"#15803D"' in flash_button

    # The helper notification and wake locks must end with the last transfer.
    assert "BridgeKeepAliveService.startSession(this)" not in activity
    finish_transfer = keep_alive[
        keep_alive.index("private synchronized void finishTransfer"):
        keep_alive.index("private synchronized void requestStopWhenIdle")
    ]
    assert "if (activeTransfers.isEmpty())" in finish_transfer
    assert "stopServiceNow();" in finish_transfer
    assert "return START_NOT_STICKY;" in keep_alive

    # The helper activity has a visible progress screen for direct ADB and FLASH modes.
    assert "ProgressBar progressBar" in activity
    assert '"/monitor/update"' in activity
    assert "monitorWorkflow" in activity
    assert "updateProgressView" in activity
    assert "versionCode 27" in gradle
    assert "versionName '1.9.3'" in gradle
    assert installer.count("versionCode='27' versionName='1.9.3'") == 2

    # eFootball must use one phone activity: storage selection first, progress after SAF /start.
    start_operation = method_source(app, "_start_operation")
    assert 'not in ("pubg_flash", "efootball_saf")' in start_operation
    assert "بانتظار اختيار مساحة eFootball" in start_operation
    assert 'def _launch_efootball_after_transfer' in app
    finish_operation = method_source(app, "_finished_for_device")
    assert "QTimer.singleShot" in finish_operation
    assert 'operation.get("transfer_backend") == "efootball_saf"' in finish_operation

    efootball_run = method_source(efootball_engine, "_run_transfer")
    efootball_stream = method_source(efootball_engine, "_stream_file")
    reconnect = method_source(efootball_engine, "_wait_for_device_reconnect")
    resume = method_source(efootball_engine, "_resume_bridge")
    remove_helper = method_source(efootball_engine, "_remove_helper_after_transfer")
    assert efootball_run.index("_wait_for_writable_tree") < efootball_run.index('"/start"')
    assert "TransferConnectionLost" in efootball_run
    assert "self._resume_bridge" in efootball_run
    assert "phone_state.get(\"completedBytes\")" in efootball_run
    assert '"/progress"' in efootball_stream
    assert "PROGRESS_POLL_BYTES = 8 * CHUNK_SIZE" in efootball_engine
    assert "last_progress_poll_bytes" in efootball_stream
    assert "self._wait_for_device_reconnect" in resume
    assert "get-state" in reconnect
    assert '"uninstall"' in remove_helper
    assert 'pm", "path"' in remove_helper
    assert "_remove_helper_after_transfer(device)" in efootball_run

    efootball_start = efootball_activity.index('if ("POST".equals(method) && "/start".equals(path))')
    efootball_progress = efootball_activity.index('if ("GET".equals(method) && "/progress".equals(path))')
    efootball_picker = efootball_activity.index("private void chooseTree()")
    efootball_receive = efootball_activity.index("private JSONObject receiveFile(")
    assert efootball_picker < efootball_progress < efootball_start < efootball_receive
    assert "showTransferUi();" in efootball_activity
    assert "restoreTransferState();" in efootball_activity
    assert "connectionPaused = !activeJob.isEmpty();" in efootball_activity
    assert "persistTransferState();" in efootball_activity
    assert "RetryableTransferConnectionException" in efootball_activity
    assert "connectionPaused = true;" in efootball_activity
    assert "currentFileBytes = received;" in efootball_activity
    assert "FLAG_KEEP_SCREEN_ON" in efootball_activity
    assert "restoreTransferState();" in efootball_activity
    assert "probePassed = true;" in efootball_activity
    assert 'showStatus("النسخ جارٍ عبر SAF:' not in efootball_activity
    assert 'showStatus("Sync:' not in efootball_activity

    assert "PowerManager.SCREEN_BRIGHT_WAKE_LOCK" in keep_alive
    assert "manager.cancel(NOTIFICATION_ID)" in keep_alive
    assert "stopForeground(true)" in keep_alive

    # The differential update must reconstruct the exact FLASH version already installed.
    assert "cn-playhub-pubg-flash-app-update-6756c857fc7f-52406918533" in app_only_workflow
    assert "-CompatibleBaseExeHashes @('cfa60db3f38e84616e45bd3afba187ed5b690d7411d68ae4e590ce9c2879f728')" in app_only_workflow
    assert "compatible_base_exe_sha256" in create_update
    assert "compatible_base_exe_sha256" in apply_update
    assert "$acceptedBaseExeHashes.Contains($currentExeHash)" in apply_update
    assert "if ($baseExeHash -notmatch '^[a-f0-9]{64}
    assert "$expectedInstalledExeHash = 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$expectedInstalledRuntimeHash = 'd54a2e056d774df34e073774f76d9804d0e2f11e2bf40a2eda28265430316eba'" in app_only_workflow
    assert "$expectedInstalledHelperHash = '8d32987de4f490005a656dc8bfbd7cd7f763b89bef3baf4930982b1caea11246'" in app_only_workflow
    assert "$manifest.base_exe_sha256 -ne 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$installedPriorDownloadRoot = Join-Path $workRoot 'download-installed-prior'" in app_only_workflow
    assert "versionCode='27'.*versionName='1.9.3'" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow

    print("PASS: FLASH selection does not start transfer; PUBG Copy starts it.")
    print("PASS: selected FLASH turns green.")
    print("PASS: FLASH HTTP polling and workflow-tagged Shizuku handoff are connected.")
    print("PASS: the idle foreground notification and wake locks are released.")
    print("PASS: OTG source/disconnect errors do not trigger Shizuku fallback.")
    print("PASS: direct ADB and Shizuku transfers can display progress on the phone.")
    print("PASS: app-only and full-installer sources expect helper v1.9.3.")
    print("PASS: app-only update reconstructs the exact installed c1eba9 FLASH base.")
    print("PASS: eFootball opens storage selection before phone progress starts.")
    print("PASS: eFootball progress counts bytes acknowledged by the phone, not buffered PC writes.")
    print("PASS: eFootball waits for ADB reconnect and resumes the interrupted file.")
    print("PASS: eFootball keeps the display bright, removes the helper, then launches the game.")


if __name__ == "__main__":
    main()
 -or $targetExeHash -notmatch '^[a-f0-9]{64}
    assert "$expectedInstalledExeHash = 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$expectedInstalledRuntimeHash = 'd54a2e056d774df34e073774f76d9804d0e2f11e2bf40a2eda28265430316eba'" in app_only_workflow
    assert "$expectedInstalledHelperHash = '8d32987de4f490005a656dc8bfbd7cd7f763b89bef3baf4930982b1caea11246'" in app_only_workflow
    assert "$manifest.base_exe_sha256 -ne 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$installedPriorDownloadRoot = Join-Path $workRoot 'download-installed-prior'" in app_only_workflow
    assert "versionCode='27'.*versionName='1.9.3'" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow

    print("PASS: FLASH selection does not start transfer; PUBG Copy starts it.")
    print("PASS: selected FLASH turns green.")
    print("PASS: FLASH HTTP polling and workflow-tagged Shizuku handoff are connected.")
    print("PASS: the idle foreground notification and wake locks are released.")
    print("PASS: OTG source/disconnect errors do not trigger Shizuku fallback.")
    print("PASS: direct ADB and Shizuku transfers can display progress on the phone.")
    print("PASS: app-only and full-installer sources expect helper v1.9.3.")
    print("PASS: app-only update reconstructs the exact installed c1eba9 FLASH base.")
    print("PASS: eFootball opens storage selection before phone progress starts.")
    print("PASS: eFootball progress counts bytes acknowledged by the phone, not buffered PC writes.")
    print("PASS: eFootball waits for ADB reconnect and resumes the interrupted file.")
    print("PASS: eFootball keeps the display bright, removes the helper, then launches the game.")


if __name__ == "__main__":
    main()
)" in apply_update
    assert "$compatibleHash -notmatch '^[a-f0-9]{64}
    assert "$expectedInstalledExeHash = 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$expectedInstalledRuntimeHash = 'd54a2e056d774df34e073774f76d9804d0e2f11e2bf40a2eda28265430316eba'" in app_only_workflow
    assert "$expectedInstalledHelperHash = '8d32987de4f490005a656dc8bfbd7cd7f763b89bef3baf4930982b1caea11246'" in app_only_workflow
    assert "$manifest.base_exe_sha256 -ne 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$installedPriorDownloadRoot = Join-Path $workRoot 'download-installed-prior'" in app_only_workflow
    assert "versionCode='27'.*versionName='1.9.3'" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow

    print("PASS: FLASH selection does not start transfer; PUBG Copy starts it.")
    print("PASS: selected FLASH turns green.")
    print("PASS: FLASH HTTP polling and workflow-tagged Shizuku handoff are connected.")
    print("PASS: the idle foreground notification and wake locks are released.")
    print("PASS: OTG source/disconnect errors do not trigger Shizuku fallback.")
    print("PASS: direct ADB and Shizuku transfers can display progress on the phone.")
    print("PASS: app-only and full-installer sources expect helper v1.9.3.")
    print("PASS: app-only update reconstructs the exact installed c1eba9 FLASH base.")
    print("PASS: eFootball opens storage selection before phone progress starts.")
    print("PASS: eFootball progress counts bytes acknowledged by the phone, not buffered PC writes.")
    print("PASS: eFootball waits for ADB reconnect and resumes the interrupted file.")
    print("PASS: eFootball keeps the display bright, removes the helper, then launches the game.")


if __name__ == "__main__":
    main()
" in create_update
    assert "if (state.returncode != 0 or state_text != \"device\")" in remove_helper
    assert "if check.returncode == 0 and \"package:\" not in check_text:" in remove_helper
    assert "$expectedInstalledExeHash = 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$expectedInstalledRuntimeHash = 'd54a2e056d774df34e073774f76d9804d0e2f11e2bf40a2eda28265430316eba'" in app_only_workflow
    assert "$expectedInstalledHelperHash = '8d32987de4f490005a656dc8bfbd7cd7f763b89bef3baf4930982b1caea11246'" in app_only_workflow
    assert "$manifest.base_exe_sha256 -ne 'c1eba921ec1026ff154d0416283a98ee86786eb91af8ab9fb820dd67a346795a'" in app_only_workflow
    assert "$installedPriorDownloadRoot = Join-Path $workRoot 'download-installed-prior'" in app_only_workflow
    assert "versionCode='27'.*versionName='1.9.3'" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow
    assert "gh release download $installedPriorUpdateTag --repo $env:GITHUB_REPOSITORY --pattern 'CN_PLAYHUB_Update.zip' --pattern 'CN_PLAYHUB_Update_SHA256.txt' --dir $installedPriorDownloadRoot" in app_only_workflow

    print("PASS: FLASH selection does not start transfer; PUBG Copy starts it.")
    print("PASS: selected FLASH turns green.")
    print("PASS: FLASH HTTP polling and workflow-tagged Shizuku handoff are connected.")
    print("PASS: the idle foreground notification and wake locks are released.")
    print("PASS: OTG source/disconnect errors do not trigger Shizuku fallback.")
    print("PASS: direct ADB and Shizuku transfers can display progress on the phone.")
    print("PASS: app-only and full-installer sources expect helper v1.9.3.")
    print("PASS: app-only update reconstructs the exact installed c1eba9 FLASH base.")
    print("PASS: eFootball opens storage selection before phone progress starts.")
    print("PASS: eFootball progress counts bytes acknowledged by the phone, not buffered PC writes.")
    print("PASS: eFootball waits for ADB reconnect and resumes the interrupted file.")
    print("PASS: eFootball keeps the display bright, removes the helper, then launches the game.")


if __name__ == "__main__":
    main()
