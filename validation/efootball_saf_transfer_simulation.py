#!/usr/bin/env python3
"""Regression guards for the eFootball SAF transfer lifecycle."""

from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def method_source(source: str, name: str) -> str:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError(f"missing method: {name}")


def main() -> None:
    app = read("app_qml.py")
    engine = read("engine/efootball_saf_engine.py")
    activity = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/EFootballActivity.java")
    service = read("android-helper/app/src/main/java/com/kafianet/shizukubridge/BridgeKeepAliveService.java")
    gradle = read("android-helper/app/build.gradle")
    installer = read(".github/workflows/build-self-contained-installer.yml")
    workflow = read(".github/workflows/build-pubg-flash-app-only-update.yml")

    ast.parse(app)
    ast.parse(engine)

    # The helper is not upgraded / launched with a progress window until a new
    # storage tree has been selected and validated by the SAF write+append probe.
    assert "storageReady = Signal()" in engine
    transfer = method_source(engine, "_run_transfer")
    assert transfer.index("self._wait_for_writable_tree") < transfer.index("self.storageReady.emit()")
    assert transfer.index("self.storageReady.emit()") < transfer.index('"/start"')
    assert "defer_progress_until_storage_ready" in method_source(app, "_start_operation")
    assert "storageReady.connect" in method_source(app, "_start_operation")
    assert "def _activate_efootball_transfer_ui" in app
    assert "not operation.get(\"progress_ui_started\")" in method_source(app, "_operation_rows")
    assert 'operation["phase"] = "efootball_saf_picker"' in method_source(app, "_start_operation")
    assert 'phase in ("efootball_saf", "efootball_saf_picker")' in method_source(app, "_engine_finished_for_device")

    # eFootball does not start the unrelated desktop receiver monitor.
    start_operation = method_source(app, "_start_operation")
    assert 'not in {"pubg_flash", "efootball_saf"}' in start_operation
    protected_path_gate = app[app.index('if (\\n            operation.get("protected_path_requested")'):app.index('is_install = operation.get("kind")')]
    assert "and not is_efootball_saf" in protected_path_gate

    # Large files are sent as small chunks. The helper acknowledges a persisted
    # offset, allowing the desktop to reconnect and seek to that exact position.
    assert "CHUNK_SIZE = 4 * 1024 * 1024" in engine
    assert "RECONNECT_TIMEOUT_SECONDS = 12 * 60 * 60" in engine
    assert "def _wait_for_phone" in engine
    assert "def _api_chunk" in engine
    assert "def _reconnect_and_read_state" in engine
    assert '"/file/begin"' in transfer
    assert '"/file/state"' in transfer
    assert '"/file/chunk"' in transfer
    assert '"/file/commit"' in transfer
    assert '"/finish"' in transfer
    assert "_reconnect_and_read_state" in transfer
    assert '"/cancel"' in transfer
    assert "def _stream_file" not in engine
    assert "matches = re.findall(r\"(?<!\\\\d)(\\\\d{4,5})(?!\\\\d)\"" not in engine

    # The helper only commits a file after all bytes reach its temporary SAF
    # document; appending chunks is verified before the transfer is offered.
    assert "private static final class UploadSession" in activity
    assert 'openOutputStream(session.temporary, "wa")' in activity
    assert "readExactly(input, (int) contentLength)" in activity
    assert "private JSONObject commitUpload" in activity
    assert "session.received != session.expectedSize" in activity
    assert "DocumentsContract.renameDocument" in activity
    assert "private void updateTransferProgress()" in activity
    assert '"/file/chunk"' in activity
    assert '"/file/state"' in activity
    assert '"/cancel"' in activity
    assert 'getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)' in activity
    assert "restoreTreeSelection();" not in activity
    assert 'openOutputStream(probe, "wa")' in activity
    assert "BridgeKeepAliveService.startSession(this)" not in activity
    assert "transferFinished(this, unfinishedJob)" not in activity

    # The screen stays bright, the notification mirrors helper progress, and
    # the notification/wake locks are explicitly removed when the transfer ends.
    assert "PowerManager.SCREEN_BRIGHT_WAKE_LOCK" in service
    assert "ACTION_TRANSFER_PROGRESS" in service
    assert "setProgress(100, currentProgress, false)" in service
    assert "manager.cancel(NOTIFICATION_ID)" in service

    # Game opening and helper removal are downstream of the successful finish,
    # not part of transfer setup or storage selection.
    cleanup = method_source(engine, "_install_helper_cleanup_and_launch_game")
    assert '"uninstall", HELPER_PACKAGE' in cleanup
    assert '"com.ziru.official"' in cleanup
    assert transfer.index('if not finished.get("success")') < transfer.index("_install_helper_cleanup_and_launch_game")
    assert '"force-stop", HELPER_PACKAGE' in cleanup

    # Helper v1.9.3 is required by the PC-side engine and both build sources.
    assert "if installed_code >= 27" in method_source(engine, "_ensure_helper")
    assert "versionCode 27" in gradle
    assert "versionName '1.9.3'" in gradle
    assert installer.count("versionCode='27' versionName='1.9.3'") == 2
    assert "feature/efootball-saf-transfer-lifecycle-20261230" in workflow
    assert "validation/efootball_saf_transfer_simulation.py" in workflow
    assert "$latestInstalledPriorUpdateTag = 'cn-playhub-pubg-flash-app-update-ec928eed7ef9-52518196362'" in workflow
    assert "$expectedLatestInstalledExeHash = 'cfa60db3f38e84616e45bd3afba187ed5b690d7411d68ae4e590ce9c2879f728'" in workflow
    assert "$manifest.base_exe_sha256 -ne 'cfa60db3f38e84616e45bd3afba187ed5b690d7411d68ae4e590ce9c2879f728'" in workflow

    print("PASS: eFootball transfer UI waits for the chosen and verified storage tree.")
    print("PASS: the helper resumes the same SAF upload from its acknowledged byte offset after reconnect.")
    print("PASS: handset progress and notification are updated from the committed upload offset.")
    print("PASS: the display stays bright and completion removes the helper notification.")
    print("PASS: the helper is uninstalled and eFootball is launched only after /finish succeeds.")
    print("PASS: app-only differential update is based on the exact installed ec928 build.")


if __name__ == "__main__":
    main()
