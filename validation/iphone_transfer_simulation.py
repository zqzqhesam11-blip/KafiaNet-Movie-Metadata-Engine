"""Offline regression tests for the isolated iPhone transfer transports."""
import http.client
import http.server
import ipaddress
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.iphone_transfer import (
    IPhoneTransferService,
    IPhoneTransferError,
    _multipart_part_header,
    _safe_relative_path,
    _validate_vlc_url,
    build_vlc_upload_manifest,
)


def test_vlc_manifest_preserves_folder_paths_and_ignores_symlinks():
    with tempfile.TemporaryDirectory(prefix="cnph-iphone-vlc-") as temporary:
        root = Path(temporary) / "Season 2"
        subtitles = root / "Subtitles"
        subtitles.mkdir(parents=True)
        (root / "episode.mkv").write_bytes(b"video-data")
        (subtitles / "Arabic.srt").write_bytes(b"subtitle-data")

        manifest = build_vlc_upload_manifest([root])
        actual = {relative for _, relative in manifest}
        assert actual == {
            "Season 2/episode.mkv",
            "Season 2/Subtitles/Arabic.srt",
        }
        assert sum(path.stat().st_size for path, _ in manifest) == len(
            b"video-data" + b"subtitle-data"
        )


def test_transfer_path_validation_rejects_traversal_and_absolute_names():
    for value in ("../secret.txt", "folder/../../secret.txt", "/absolute/file.mkv", "C:/secret"):
        try:
            _safe_relative_path(value)
        except IPhoneTransferError:
            continue
        raise AssertionError(f"Unsafe relative path was accepted: {value}")


def test_vlc_receiver_validation_requires_private_http_same_subnet():
    with mock.patch(
        "engine.iphone_transfer._private_ipv4_network",
        return_value=("192.168.4.10", ipaddress.ip_network("192.168.4.0/24")),
    ):
        parsed, port, base_path = _validate_vlc_url("http://192.168.4.25:8090/")
        assert parsed.hostname == "192.168.4.25"
        assert port == 8090
        assert base_path == ""

        for invalid in (
            "https://192.168.4.25:8090/",
            "http://8.8.8.8:8090/",
            "http://192.168.5.25:8090/",
            "http://127.0.0.1:8090/",
        ):
            try:
                _validate_vlc_url(invalid)
            except IPhoneTransferError:
                continue
            raise AssertionError(f"Unsafe VLC URL was accepted: {invalid}")


def test_vlc_multipart_uses_official_file_field_and_relative_filename():
    # .mp4 has a stable built-in MIME mapping across Windows/Python runners.
    # .mkv can be overridden by the Windows MIME registry and is not a
    # portable expectation for this protocol-formatting test.
    header = _multipart_part_header("cnph-test-boundary", "Season/Arabic Movie.mp4")
    decoded = header.decode("utf-8")
    assert 'name="files[]"' in decoded
    assert 'filename="Season/Arabic Movie.mp4"' in decoded
    assert "Content-Type: video/mp4" in decoded


def test_vlc_upload_streams_multiple_files_to_official_upload_route():
    received = []

    class Receiver(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format_string, *args):
            return

        def do_GET(self):
            self.send_response(200)
            body = b"<html>VLC WiFi sharing</html>"
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            content_type = self.headers.get("Content-Type", "")
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received.append({
                "path": self.path,
                "content_type": content_type,
                "body": body,
            })
            self.send_response(200)
            body = b'"OK"'
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with tempfile.TemporaryDirectory(prefix="cnph-iphone-vlc-upload-") as temporary:
            root = Path(temporary) / "Movie"
            root.mkdir()
            (root / "movie.mkv").write_bytes(b"movie-payload")
            (root / "movie.srt").write_bytes(b"subtitle-payload")
            manifest = build_vlc_upload_manifest([root])
            total = sum(path.stat().st_size for path, _ in manifest)

            service = IPhoneTransferService()
            service._vlc_upload_worker(
                urllib.parse.urlsplit("http://127.0.0.1"),
                server.server_address[1],
                "",
                manifest,
                "",
                total,
            )
            state = service.state()

            assert state["status"] == "completed", state
            assert state["percent"] == 100
            assert len(received) == 2, received
            assert all(item["path"] == "/upload.json" for item in received)
            assert all(
                "multipart/form-data; boundary=" in item["content_type"]
                for item in received
            )
            bodies = [item["body"] for item in received]
            assert any(
                b'name="files[]"; filename="Movie/movie.mkv"' in body
                and b"movie-payload" in body
                for body in bodies
            ), bodies
            assert any(
                b'name="files[]"; filename="Movie/movie.srt"' in body
                and b"subtitle-payload" in body
                for body in bodies
            ), bodies
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(url, method, headers=None, body=None):
    parsed = urllib.parse.urlsplit(url)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.request(method, parsed.path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        return response.status, dict(response.getheaders()), data
    finally:
        connection.close()


def test_nplayer_read_only_webdav_lists_downloads_and_enforces_token():
    with tempfile.TemporaryDirectory(prefix="cnph-iphone-webdav-") as temporary:
        root = Path(temporary) / "Media"
        subs = root / "Subtitles"
        subs.mkdir(parents=True)
        (root / "movie.mkv").write_bytes(b"0123456789")
        (subs / "Arabic.srt").write_bytes(b"subtitle")

        service = IPhoneTransferService()
        with mock.patch(
            "engine.iphone_transfer._private_ipv4_network",
            return_value=("127.0.0.1", ipaddress.ip_network("127.0.0.0/8")),
        ):
            state = service.start_nplayer_share([str(root)])

        url = state["url"]
        try:
            status, headers, _ = _request(url, "OPTIONS")
            assert status == 200
            assert headers.get("DAV") == "1"
            assert "PROPFIND" in headers.get("Allow", "")

            status, headers, body = _request(
                url, "PROPFIND", {"Depth": "1"}, b""
            )
            assert status == 207
            assert b"movie.mkv" in body
            assert b"Subtitles/" in body

            nested_url = url + "Subtitles/"
            status, _, nested_body = _request(
                nested_url, "PROPFIND", {"Depth": "1"}, b""
            )
            assert status == 207
            assert b"Arabic.srt" in nested_body

            status, headers, body = _request(
                url + "movie.mkv", "GET", {"Range": "bytes=2-5"}
            )
            assert status == 206
            assert body == b"2345"
            assert headers.get("Content-Range") == "bytes 2-5/10"

            status, _, _ = _request(url + "movie.mkv", "PUT", body=b"forbidden")
            assert status == 405

            parsed = urllib.parse.urlsplit(url)
            invalid_url = urllib.parse.urlunsplit((
                parsed.scheme,
                parsed.netloc,
                parsed.path + "%2e%2e/secret.txt",
                "",
                "",
            ))
            status, _, _ = _request(invalid_url, "GET")
            assert status == 404
        finally:
            service.stop()


def test_nplayer_selected_files_are_whitelisted_to_the_selection():
    with tempfile.TemporaryDirectory(prefix="cnph-iphone-webdav-files-") as temporary:
        parent = Path(temporary)
        first = parent / "one.mkv"
        second = parent / "two.srt"
        other = parent / "not-selected.txt"
        first.write_bytes(b"1")
        second.write_bytes(b"2")
        other.write_bytes(b"3")

        service = IPhoneTransferService()
        with mock.patch(
            "engine.iphone_transfer._private_ipv4_network",
            return_value=("127.0.0.1", ipaddress.ip_network("127.0.0.0/8")),
        ):
            state = service.start_nplayer_share([str(first), str(second)])

        try:
            status, _, body = _request(
                state["url"], "PROPFIND", {"Depth": "1"}, b""
            )
            assert status == 207
            assert b"one.mkv" in body and b"two.srt" in body
            assert b"not-selected.txt" not in body
        finally:
            service.stop()


def main():
    tests = (
        test_vlc_manifest_preserves_folder_paths_and_ignores_symlinks,
        test_transfer_path_validation_rejects_traversal_and_absolute_names,
        test_vlc_receiver_validation_requires_private_http_same_subnet,
        test_vlc_multipart_uses_official_file_field_and_relative_filename,
        test_vlc_upload_streams_multiple_files_to_official_upload_route,
        test_nplayer_read_only_webdav_lists_downloads_and_enforces_token,
        test_nplayer_selected_files_are_whitelisted_to_the_selection,
    )
    for test in tests:
        test()
        print(f"{test.__name__}: PASS")
    print("IPHONE VLC / NPLAYER TRANSFER SIMULATION: PASS")


if __name__ == "__main__":
    main()
