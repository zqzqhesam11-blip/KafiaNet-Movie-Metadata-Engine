"""CI regression tests for Wi-Fi receiver streaming uploads, folder reuse and no overwrite."""
from __future__ import annotations

import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import socket
import uuid
import sys

# Running this file directly sets sys.path[0] to validation/, not the repo root.
# Add the project root before importing the application package.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.wifi_receiver_transfer import (
    WifiReceiverInsufficientStorageError,
    upload_receiver_file,
)
from engine.wifi_receiver_discovery import CONTROL_SERVICE_TYPE, SERVICE_TYPE, WifiReceiverDiscovery

RECEIVER_SOURCE = ROOT / "wifi-receiver-android" / "app" / "src" / "main" / "java" / "com" / "kafianet" / "wifireceiver" / "ReceiverService.java"
MANIFEST_SOURCE = ROOT / "wifi-receiver-android" / "app" / "src" / "main" / "AndroidManifest.xml"


class ReceiverHandler(BaseHTTPRequestHandler):
    storage_root = None
    created_directories = []
    storage_ready = True
    transfer_headers = []
    upload_attempts = 0
    drop_next_upload = False
    storage_full = False
    skipped_markers = []
    finished_markers = []

    def log_message(self, format, *args):
        return

    def _json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _resolve_directory(self, query):
        folder = (query.get("folder") or [""])[0]
        subfolder = (query.get("subfolder") or [""])[0]
        name = (query.get("name") or [""])[0]
        if not folder or folder in (".", "..") or "/" in folder or "\\" in folder:
            self.send_error(400)
            return None, None, None, None
        parts = [folder] + [p for p in subfolder.replace("\\", "/").split("/") if p]
        if any(p in (".", "..") or "/" in p or "\\" in p for p in parts):
            self.send_error(400)
            return None, None, None, None
        directory = self.storage_root.joinpath(*parts)
        missing = []
        cursor = directory
        while not cursor.exists():
            missing.append(cursor)
            if cursor.parent == cursor:
                break
            cursor = cursor.parent
        for item in reversed(missing):
            item.mkdir(exist_ok=True)
            self.created_directories.append(str(item))
        if not directory.is_dir():
            self.send_error(409)
            return None, None, None, None
        return folder, subfolder, directory, directory / name

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/upload/check":
            folder, subfolder, directory, candidate = self._resolve_directory(
                parse_qs(parsed.query)
            )
            if directory is None:
                return
            self._json(200, {
                "ok": True,
                "exists": candidate.exists(),
                "name": candidate.name,
                "path": str(candidate),
                "free_bytes": 0 if self.storage_full else 1024 * 1024 * 1024,
            })
            return
        if parsed.path != "/health":
            self.send_error(404)
            return
        payload = {
            "ok": True,
            "service": "CN PlayHub WiFi Receiver",
            "protocol": 1,
            "device": "CI Test Phone",
            "manufacturer": "CN PlayHub",
            "android_sdk": 31,
            "port": self.server.server_port,
            "mdns": "_cnphrx._tcp.",
            "version": "0.7.0",
            "destination": "/storage/emulated/0/كافية نت",
            "storage_ready": bool(self.storage_ready),
            "auth_required": False,
        }
        self._json(200, payload)

    def do_POST(self):
        parsed = urlsplit(self.path)
        if parsed.path != "/upload":
            self.send_error(404)
            return
        query = parse_qs(parsed.query)
        folder = (query.get("folder") or [""])[0]
        subfolder = (query.get("subfolder") or [""])[0]
        name = (query.get("name") or [""])[0]
        if not folder or folder in (".", "..") or "/" in folder or "\\" in folder:
            self.send_error(400)
            return
        parts = [folder] + [p for p in subfolder.replace("\\", "/").split("/") if p]
        if any(p in (".", "..") or "/" in p or "\\" in p for p in parts):
            self.send_error(400)
            return

        folder, subfolder, directory, candidate = self._resolve_directory(query)
        if directory is None:
            return
        if candidate.exists():
            file_index = int(self.headers.get("X-CNPH-Transfer-File-Index") or 1)
            file_count = int(self.headers.get("X-CNPH-Transfer-File-Count") or 1)
            ReceiverHandler.skipped_markers.append((file_index, file_count))
            if file_index >= file_count:
                ReceiverHandler.finished_markers.append(True)
            self._json(200, {
                "ok": True, "skipped": True, "name": candidate.name,
                "bytes": 0, "path": str(candidate), "folder": folder,
                "relative_subfolder": subfolder,
            })
            return
        if self.storage_full:
            self._json(507, {
                "ok": False, "code": "INSUFFICIENT_STORAGE",
                "error": "Not enough free space",
            })
            return

        ReceiverHandler.upload_attempts += 1
        self.transfer_headers.append({
            key: self.headers.get(key)
            for key in (
                "X-CNPH-Transfer-Id",
                "X-CNPH-Transfer-Total-Bytes",
                "X-CNPH-Transfer-Completed-Bytes",
                "X-CNPH-Transfer-File-Index",
                "X-CNPH-Transfer-File-Count",
            )
        })
        length = int(self.headers.get("Content-Length") or 0)
        temporary = directory / ("." + candidate.name + "." + uuid.uuid4().hex + ".part")
        remaining = length
        if ReceiverHandler.drop_next_upload:
            ReceiverHandler.drop_next_upload = False
            with temporary.open("wb") as output:
                partial = min(length, 8192)
                chunk = self.rfile.read(partial)
                output.write(chunk)
                output.flush()
            temporary.unlink(missing_ok=True)
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.close_connection = True
            return
        with temporary.open("wb") as output:
            while remaining:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)
        if remaining:
            temporary.unlink(missing_ok=True)
            self.send_error(400)
            return
        temporary.replace(candidate)

        payload = {
            "ok": True,
            "skipped": False,
            "name": candidate.name,
            "bytes": length,
            "path": str(candidate),
            "folder": folder,
            "relative_subfolder": subfolder,
        }
        self._json(201, payload)


def main():
    with tempfile.TemporaryDirectory(prefix="cnph_wifi_receiver_") as temporary:
        temp_root = Path(temporary)
        storage = temp_root / "shared" / "كافية نت"
        storage.mkdir(parents=True)
        existing = storage / "المدينة البعيدة الموسم الثالث"
        existing.mkdir()
        existing_stat = existing.stat()

        ReceiverHandler.storage_root = storage
        ReceiverHandler.created_directories = []
        ReceiverHandler.transfer_headers = []
        ReceiverHandler.upload_attempts = 0
        ReceiverHandler.drop_next_upload = False
        ReceiverHandler.storage_full = False
        ReceiverHandler.skipped_markers = []
        ReceiverHandler.finished_markers = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), ReceiverHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        progress = []
        try:
            assert SERVICE_TYPE == "_cnphrx._tcp.local."
            health = WifiReceiverDiscovery._health_payload("127.0.0.1", server.server_port)
            assert health["service"] == "CN PlayHub WiFi Receiver"
            assert health["storage_ready"] is True
            assert health["destination"] == "/storage/emulated/0/كافية نت"

            ReceiverHandler.storage_ready = False
            try:
                WifiReceiverDiscovery._health_payload("127.0.0.1", server.server_port)
            except ValueError:
                pass
            else:
                raise AssertionError("A receiver without shared-storage access was accepted")
            finally:
                ReceiverHandler.storage_ready = True

            first_source = temp_root / "first-source"
            first_source.mkdir()
            first_file = first_source / "3.mp4"
            first_file.write_bytes(b"episode-one-payload")
            result = upload_receiver_file(
                "127.0.0.1",
                server.server_port,
                first_file,
                "المدينة البعيدة الموسم الثالث",
                progress_callback=lambda sent, total: progress.append((sent, total)),
            )
            assert result["ok"] is True
            assert result["skipped"] is False
            assert result["folder"] == "المدينة البعيدة الموسم الثالث"
            assert Path(result["path"]).parent == existing
            assert Path(result["path"]).read_bytes() == first_file.read_bytes()
            assert existing.stat().st_ino == existing_stat.st_ino
            assert str(existing) not in ReceiverHandler.created_directories
            assert progress and progress[-1] == (first_file.stat().st_size, first_file.stat().st_size)

            # The Windows client passes one aggregate transfer ID and total
            # byte count across the series of per-file HTTP requests.
            aggregate_first = temp_root / "aggregate-1.bin"
            aggregate_second = temp_root / "aggregate-2.bin"
            aggregate_first.write_bytes(b"A" * 131071)
            aggregate_second.write_bytes(b"B" * 196613)
            aggregate_total = aggregate_first.stat().st_size + aggregate_second.stat().st_size
            transfer_id = "desktop-job-20261209"
            upload_receiver_file(
                "127.0.0.1", server.server_port, aggregate_first,
                "مجموعة التقدم", transfer_id=transfer_id,
                transfer_total_bytes=aggregate_total,
                transfer_completed_bytes=0, transfer_file_index=1,
                transfer_file_count=2,
            )
            upload_receiver_file(
                "127.0.0.1", server.server_port, aggregate_second,
                "مجموعة التقدم", transfer_id=transfer_id,
                transfer_total_bytes=aggregate_total,
                transfer_completed_bytes=aggregate_first.stat().st_size,
                transfer_file_index=2, transfer_file_count=2,
            )
            first_headers, last_headers = ReceiverHandler.transfer_headers[-2:]
            assert first_headers == {
                "X-CNPH-Transfer-Id": transfer_id,
                "X-CNPH-Transfer-Total-Bytes": str(aggregate_total),
                "X-CNPH-Transfer-Completed-Bytes": "0",
                "X-CNPH-Transfer-File-Index": "1",
                "X-CNPH-Transfer-File-Count": "2",
            }, first_headers
            assert last_headers["X-CNPH-Transfer-Completed-Bytes"] == str(
                aggregate_first.stat().st_size
            )
            assert last_headers["X-CNPH-Transfer-File-Index"] == "2"
            assert last_headers["X-CNPH-Transfer-File-Count"] == "2"

            # Same-name file is never replaced by a second upload.
            second_source = temp_root / "second-source"
            second_source.mkdir()
            second_file = second_source / "3.mp4"
            second_file.write_bytes(b"episode-two-payload")
            uploads_before_skip = ReceiverHandler.upload_attempts
            second = upload_receiver_file(
                "127.0.0.1",
                server.server_port,
                second_file,
                "المدينة البعيدة الموسم الثالث",
            )
            assert second["ok"] is True
            assert second["skipped"] is True
            assert second["name"] == "3.mp4"
            assert second["bytes"] == 0
            assert ReceiverHandler.upload_attempts == uploads_before_skip
            assert ReceiverHandler.skipped_markers[-1] == (1, 1)
            assert ReceiverHandler.finished_markers[-1] is True
            assert Path(result["path"]).read_bytes() == b"episode-one-payload"

            interrupted_source = temp_root / "resume-current.bin"
            interrupted_payload = b"current-file-after-reconnect-" * 2048
            interrupted_source.write_bytes(interrupted_payload)
            ReceiverHandler.drop_next_upload = True
            reconnect_calls = []
            resumed = upload_receiver_file(
                "127.0.0.1",
                server.server_port,
                interrupted_source,
                "Resume Check",
                reconnect_callback=lambda error: (
                    reconnect_calls.append(str(error)) or ("127.0.0.1", server.server_port)
                ),
            )
            assert reconnect_calls, "connection loss did not trigger a retry"
            assert resumed["ok"] is True and resumed["skipped"] is False
            assert Path(resumed["path"]).read_bytes() == interrupted_payload
            assert not list((storage / "Resume Check").glob("*.part"))

            ReceiverHandler.storage_full = True
            uploads_before_full = ReceiverHandler.upload_attempts
            try:
                upload_receiver_file(
                    "127.0.0.1",
                    server.server_port,
                    interrupted_source,
                    "Storage Check",
                )
            except WifiReceiverInsufficientStorageError:
                pass
            else:
                raise AssertionError("507 insufficient storage was not classified")
            finally:
                ReceiverHandler.storage_full = False
            assert ReceiverHandler.upload_attempts == uploads_before_full, (
                "low-storage preflight must stop before streaming file bytes"
            )

            # An existing nested folder is reused rather than recreated.
            nested_dir = existing / "الترجمات"
            nested_dir.mkdir(exist_ok=True)
            before_inode = nested_dir.stat().st_ino
            nested_source = temp_root / "3.srt"
            nested_source.write_text("subtitle", encoding="utf-8")
            nested = upload_receiver_file(
                "127.0.0.1",
                server.server_port,
                nested_source,
                "المدينة البعيدة الموسم الثالث",
                "الترجمات",
            )
            assert Path(nested["path"]).parent == nested_dir
            assert nested_dir.stat().st_ino == before_inode
            assert str(nested_dir) not in ReceiverHandler.created_directories

            # A missing nested folder is created once, then reused on later files.
            new_source = temp_root / "trailer.mp4"
            new_source.write_bytes(b"trailer")
            created_result = upload_receiver_file(
                "127.0.0.1",
                server.server_port,
                new_source,
                "المدينة البعيدة الموسم الثالث",
                "مقاطع",
            )
            new_dir = existing / "مقاطع"
            assert Path(created_result["path"]).parent == new_dir
            assert ReceiverHandler.created_directories.count(str(new_dir)) == 1
            upload_receiver_file(
                "127.0.0.1",
                server.server_port,
                new_source,
                "المدينة البعيدة الموسم الثالث",
                "مقاطع",
            )
            assert ReceiverHandler.created_directories.count(str(new_dir)) == 1
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    receiver_source = RECEIVER_SOURCE.read_text(encoding="utf-8")
    manifest_source = MANIFEST_SOURCE.read_text(encoding="utf-8")
    activity_source = (
        ROOT / "wifi-receiver-android" / "app" / "src" / "main" / "java"
        / "com" / "kafianet" / "wifireceiver" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    assert 'new File(Environment.getExternalStorageDirectory(), "كافية نت")' in receiver_source
    assert "if (!destination.exists() && !destination.mkdirs())" in receiver_source
    assert "uniqueDestination(directory, safeName)" not in receiver_source
    assert '"/upload/check"' in receiver_source
    assert 'result.put("free_bytes", directory.getUsableSpace())' in receiver_source
    assert 'skipped.put("skipped", true)' in receiver_source
    assert 'publishTransferProgress(transferId, 0L, true)' in receiver_source
    assert 'finishTransfer(transferId, true, "")' in receiver_source
    assert "drainExactly(input, contentLength)" in receiver_source
    assert 'json.put("code", "INSUFFICIENT_STORAGE")' in receiver_source
    assert 'json.put("version", "0.7.0")' in receiver_source
    assert 'put("destination", "/storage/emulated/0/كافية نت")' in receiver_source
    assert "android.permission.MANAGE_EXTERNAL_STORAGE" in manifest_source
    assert "android.permission.WAKE_LOCK" in manifest_source
    assert 'android:stopWithTask="false"' in manifest_source
    assert CONTROL_SERVICE_TYPE == "_cnphwake._udp.local."
    assert "CONTROL_PORT = 43860" in receiver_source
    assert 'ACTION_TRANSFER_PROGRESS' in receiver_source
    assert "SCREEN_DIM_WAKE_LOCK" in receiver_source
    assert "DESKTOP_LEASE_MS" in receiver_source
    assert 'stopWhenIdle = false;' in receiver_source
    assert "ACTION_CONTROL_START" in activity_source
    assert "stopReceiverService" not in activity_source
    assert "تقدم نقل الملفات" in activity_source

    # Idle control discovery has no persistent foreground notification. The
    # service is promoted only for an actual upload, then removes its
    # foreground notification and all saved progress when the final upload ends.
    on_start_command = receiver_source.split("public int onStartCommand", 1)[1].split(
        "private synchronized void startReceiver", 1
    )[0]
    assert "startForeground(" not in on_start_command
    assert "return START_NOT_STICKY;" in on_start_command
    assert "startForegroundForTransfer();" in receiver_source
    assert "stopForeground(STOP_FOREGROUND_REMOVE)" in receiver_source
    assert "removeTransferNotification();" in receiver_source
    assert "resetStaleTransferState();" in receiver_source
    assert "clearPersistedTransferState();" in receiver_source
    assert "private void onHttpClientFinished()" in receiver_source
    assert "private void finishPendingTransfersAfterDesktopStop()" in receiver_source
    assert "activeHttpClients" in receiver_source
    assert "START_STICKY" not in receiver_source
    desktop_idle = receiver_source.split(
        "private synchronized void finishDesktopSessionIdle", 1
    )[1].split("private synchronized void shutdownService", 1)[0]
    assert "stopReceiver();" in desktop_idle
    assert "stopControlListener();" not in desktop_idle
    assert "stopSelf();" not in desktop_idle
    assert "ACTION_SERVICE_STOP.equals(action)" in receiver_source

    # Starting the idle control listener from a visible Activity must not
    # create a foreground notification before a file is being copied.
    assert "startService(intent);" in activity_source
    assert "startForegroundService(intent)" not in activity_source
    assert "يبدأ الاستقبال تلقائيًا بمجرد فتح واجهة التطبيق" not in activity_source

    # The control channel sends a bounded wake/stop command without requiring
    # the phone's TCP upload port to be open in advance.
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        control.bind(("127.0.0.1", 0))
        control.settimeout(1.0)
        control_port = control.getsockname()[1]
        assert WifiReceiverDiscovery._send_control_datagram(
            {"ip": "127.0.0.1", "port": control_port}, "START"
        )
        command, _ = control.recvfrom(128)
        assert command == b"CNPH/1 START"

    for forbidden in ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION", "RECEIVE_BOOT_COMPLETED", "BOOT_COMPLETED"):
        assert forbidden not in manifest_source

    print("WIFI RECEIVER STREAM / SKIP-EXISTING / RECONNECT / STORAGE SIMULATION: PASS")


if __name__ == "__main__":
    main()
