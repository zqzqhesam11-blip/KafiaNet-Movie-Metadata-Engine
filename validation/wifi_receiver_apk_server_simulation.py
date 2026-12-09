"""Local HTTP behavior and lifecycle checks for the bundled Wi-Fi receiver APK server."""
from __future__ import annotations

import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

# Running this file directly sets sys.path[0] to validation/, not the repo root.
# Add the project root so the engine package can be imported consistently in CI.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.wifi_receiver_apk_server import (
    DOWNLOAD_FILENAME,
    DOWNLOAD_PATH,
    WifiReceiverApkDownloadServer,
)


def run():
    payload = b"CN PlayHub Wi-Fi receiver APK fixture\\x00\\x01\\x02"
    with tempfile.TemporaryDirectory(prefix="cnph-wifi-apk-server-") as directory:
        apk_path = Path(directory) / DOWNLOAD_FILENAME
        apk_path.write_bytes(payload)

        server = WifiReceiverApkDownloadServer(
            apk_path,
            host="127.0.0.1",
            port=0,
        )
        urls = server.start()
        assert server.is_running, "APK download server did not start"
        assert server.port > 0, "ephemeral test port was not assigned"

        base_url = f"http://127.0.0.1:{server.port}"
        try:
            with urllib.request.urlopen(base_url + "/", timeout=3) as response:
                page = response.read().decode("utf-8")
                assert response.status == 200
                assert DOWNLOAD_PATH in page
                assert DOWNLOAD_FILENAME in page

            with urllib.request.urlopen(base_url + DOWNLOAD_PATH, timeout=3) as response:
                received = response.read()
                assert response.status == 200
                assert received == payload, "APK endpoint returned different bytes"
                assert response.headers.get_content_type() == "application/vnd.android.package-archive"
                assert DOWNLOAD_FILENAME in response.headers.get("Content-Disposition", "")
                assert response.headers.get("Cache-Control") == "no-store"

            try:
                urllib.request.urlopen(base_url + "/another-file.apk", timeout=3)
            except urllib.error.HTTPError as error:
                assert error.code == 404
            else:
                raise AssertionError("server exposed an unapproved file route")
        finally:
            server.stop()

        assert not server.is_running, "APK download server did not stop"

        missing = WifiReceiverApkDownloadServer(
            Path(directory) / "missing.apk",
            host="127.0.0.1",
            port=0,
        )
        try:
            missing.start()
        except FileNotFoundError:
            pass
        else:
            missing.stop()
            raise AssertionError("server started even though the APK was missing")

    print("WIFI_RECEIVER_APK_DOWNLOAD_SERVER_SIMULATION: PASS")


if __name__ == "__main__":
    run()
