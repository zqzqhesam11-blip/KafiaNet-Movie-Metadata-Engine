"""Regression tests for ADB-forwarded writes through each game's own private receiver."""
from __future__ import annotations

import struct
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.private_game_transfer import (
    PRIVATE_GAME_TRANSFER_CHUNK_BYTES,
    PrivateGameTransferError,
    PrivateGameTransferSession,
)


class _FakeEngine:
    class _Cancel:
        @staticmethod
        def is_set() -> bool:
            return False

    _cancel_event = _Cancel()


class _FakeAdb:
    pass


class PrivateGameTransferSimulation(unittest.TestCase):
    def test_transfer_uses_four_megabyte_chunks_like_android_receiver(self):
        self.assertEqual(PRIVATE_GAME_TRANSFER_CHUNK_BYTES, 4 * 1024 * 1024)
        receiver = (
            ROOT / "android" / "private-game-receiver" / "src" / "main" / "java"
            / "com" / "kafianet" / "privategame" / "PrivateGameReceiverService.java"
        ).read_text(encoding="utf-8")
        self.assertIn("BATCH_BUFFER_BYTES = 4 * 1024 * 1024", receiver)

    def make_session(self, package: str, root: str, shared_root: str = "") -> PrivateGameTransferSession:
        return PrivateGameTransferSession(
            engine=_FakeEngine(),
            adb=_FakeAdb(),
            device="test-device",
            package_id=package,
            private_root=root,
            shared_root=shared_root,
        )

    def test_relative_paths_preserve_nested_game_tree(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        self.assertEqual(
            session._safe_relative_path("data/com.ea.gp.fifaworld1/files/a.bin"),
            "data/com.ea.gp.fifaworld1/files/a.bin",
        )
        self.assertEqual(
            session._safe_relative_path(r"obb\com.ea.gp.fifaworld\main.obb"),
            "obb/com.ea.gp.fifaworld/main.obb",
        )

    def test_relative_paths_reject_absolute_parent_and_drive_escape(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        for unsafe in (
            "",
            "/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr/evil.bin",
            "../outside.bin",
            "data/../../outside.bin",
            r"C:\Android\data\evil.bin",
            "data//empty-segment.bin",
        ):
            with self.subTest(path=unsafe):
                with self.assertRaises(PrivateGameTransferError):
                    session._safe_relative_path(unsafe)

    def test_health_accepts_exact_fifa_files_dir_root(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 43862
        session._http_json = lambda *args, **kwargs: (
            200,
            {
                "ok": True,
                "service": "CN PlayHub Private Game Receiver",
                "protocol": 1,
                "package": "com.ea.gp.fifaworld1",
                "root": "/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr",
                "storage_ready": True,
            },
        )
        result = session._health()
        self.assertEqual(
            result["root"],
            "/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr",
        )

    def test_health_accepts_only_the_exact_fifa_andunpr_root(self):
        session = self.make_session(
            "com.ea.gp.fifaworld1",
            "AndUnpr",
            shared_root="/storage/emulated/0/AndUnpr",
        )
        session.host_port = 43862
        session._http_json = lambda *args, **kwargs: (
            200,
            {
                "ok": True,
                "service": "CN PlayHub Private Game Receiver",
                "protocol": 1,
                "package": "com.ea.gp.fifaworld1",
                "root": "/storage/emulated/0/AndUnpr",
                "storage_ready": True,
            },
        )
        self.assertEqual(session._health()["root"], "/storage/emulated/0/AndUnpr")

    def test_shared_fifa_session_rejects_private_filesdir_root(self):
        session = self.make_session(
            "com.ea.gp.fifaworld1",
            "AndUnpr",
            shared_root="/storage/emulated/0/AndUnpr",
        )
        session.host_port = 43862
        session._http_json = lambda *args, **kwargs: (
            200,
            {
                "ok": True,
                "service": "CN PlayHub Private Game Receiver",
                "protocol": 1,
                "package": "com.ea.gp.fifaworld1",
                "root": "/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr",
                "storage_ready": True,
            },
        )
        with self.assertRaises(PrivateGameTransferError):
            session._health()

    def test_health_rejects_shared_android_data_receiver_root(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 43862
        session._http_json = lambda *args, **kwargs: (
            200,
            {
                "ok": True,
                "service": "CN PlayHub Private Game Receiver",
                "protocol": 1,
                "package": "com.ea.gp.fifaworld1",
                "root": "/storage/emulated/0/Android/data/com.ea.gp.fifaworld1/files/AndUnpr",
                "storage_ready": True,
            },
        )
        with self.assertRaises(PrivateGameTransferError):
            session._health()

    def test_batch_upload_uses_one_connection_for_multiple_files(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 45678

        class FakeResponse:
            status = 201

            @staticmethod
            def read(_limit):
                return b'{"ok":true,"files":2,"bytes":3,"replaced":1}'

        class FakeConnection:
            def __init__(self):
                self.headers = {}
                self.body = bytearray()
                self.request = None
                self.closed = False

            def putrequest(self, method, path):
                self.request = (method, path)

            def putheader(self, key, value):
                self.headers[key.lower()] = value

            def endheaders(self):
                pass

            def send(self, payload):
                self.body.extend(payload)

            @staticmethod
            def getresponse():
                return FakeResponse()

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "one.bin"
            second = root / "two.bin"
            first.write_bytes(b"A")
            second.write_bytes(b"BC")
            connection = FakeConnection()
            with patch(
                "engine.private_game_transfer.http.client.HTTPConnection",
                return_value=connection,
            ) as connection_factory:
                result = session._upload_batch(
                    [(first, "data/one.bin", 1), (second, "data/two.bin", 2)],
                    transfer_total_bytes=3,
                    transfer_file_count=2,
                )

            connection_factory.assert_called_once()
            self.assertEqual(connection.request, ("POST", "/batch"))
            self.assertTrue(connection.closed)
            self.assertEqual(int(connection.headers["content-length"]), len(connection.body))
            self.assertEqual(connection.headers["x-cnph-batch-file-count"], "2")
            self.assertEqual(connection.headers["x-cnph-batch-bytes"], "3")
            cursor = 0
            records = []
            for _ in range(2):
                path_length, size, _file_index = struct.unpack_from(">IQI", connection.body, cursor)
                cursor += 16
                path = bytes(connection.body[cursor:cursor + path_length]).decode("utf-8")
                cursor += path_length
                content = bytes(connection.body[cursor:cursor + size])
                cursor += size
                records.append((path, content))
            self.assertEqual(cursor, len(connection.body))
            self.assertEqual(records, [("data/one.bin", b"A"), ("data/two.bin", b"BC")])
            self.assertFalse(result["skipped"])

    def test_batch_reconnect_resumes_after_last_committed_file(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 45678

        class FakeResponse:
            status = 201

            def __init__(self, files, byte_count):
                self.files = files
                self.byte_count = byte_count

            def read(self, _limit):
                return (
                    '{"ok":true,"files":'
                    + str(self.files)
                    + ',"bytes":'
                    + str(self.byte_count)
                    + '}'
                ).encode("ascii")

        class FirstConnection:
            def __init__(self):
                self.send_count = 0
                self.closed = False

            def putrequest(self, method, path):
                self.request = (method, path)

            def putheader(self, _key, _value):
                pass

            def endheaders(self):
                pass

            def send(self, _payload):
                self.send_count += 1
                # File 1's header and bytes reached the receiver; the next
                # record is interrupted before its body starts.
                if self.send_count == 3:
                    raise BrokenPipeError("simulated USB disconnect")

            def close(self):
                self.closed = True

        class RetryConnection:
            def __init__(self):
                self.headers = {}
                self.body = bytearray()
                self.closed = False

            def putrequest(self, method, path):
                self.request = (method, path)

            def putheader(self, key, value):
                self.headers[key.lower()] = value

            def endheaders(self):
                pass

            def send(self, payload):
                self.body.extend(payload)

            @staticmethod
            def getresponse():
                return FakeResponse(2, 5)

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = []
            for name, payload in (("one.bin", b"A"), ("two.bin", b"BC"), ("three.bin", b"DEF")):
                source = root / name
                source.write_bytes(payload)
                sources.append(source)

            first = FirstConnection()
            retry = RetryConnection()
            with patch(
                "engine.private_game_transfer.http.client.HTTPConnection",
                side_effect=[first, retry],
            ) as connection_factory:
                session._recover_connection = lambda: None
                session._http_json = lambda *args, **kwargs: (
                    200,
                    {"ok": True, "last_completed_file_index": 1},
                )
                result = session._upload_batch(
                    [
                        (sources[0], "data/one.bin", 1),
                        (sources[1], "data/two.bin", 2),
                        (sources[2], "data/three.bin", 3),
                    ],
                    transfer_id="resume-test",
                    transfer_total_bytes=6,
                    transfer_file_count=3,
                )

        connection_factory.assert_called()
        self.assertEqual(retry.request, ("POST", "/batch"))
        self.assertEqual(retry.headers["x-cnph-transfer-file-index"], "2")
        self.assertEqual(retry.headers["x-cnph-batch-file-count"], "2")
        self.assertEqual(result["files"], 3)
        self.assertEqual(result["bytes"], 6)
        cursor = 0
        resumed_paths = []
        for _ in range(2):
            path_length, size, _file_index = struct.unpack_from(">IQI", retry.body, cursor)
            cursor += 16
            path = bytes(retry.body[cursor:cursor + path_length]).decode("utf-8")
            cursor += path_length + size
            resumed_paths.append(path)
        self.assertEqual(
            resumed_paths,
            ["data/two.bin", "data/three.bin"],
        )


    def test_streaming_upload_starts_immediately_and_uses_chunked_body_without_inventory(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 45678

        class FakeResponse:
            status = 201

            @staticmethod
            def read(_limit):
                return b'{"ok":true,"files":2,"bytes":3,"last_completed_file_index":2}'

        class FakeConnection:
            def __init__(self):
                self.headers = {}
                self.body = bytearray()
                self.request = None
                self.closed = False

            def putrequest(self, method, path):
                self.request = (method, path)

            def putheader(self, key, value):
                self.headers[key.lower()] = value

            def endheaders(self):
                self.headers_sent = True

            def send(self, payload):
                self.body.extend(payload)

            @staticmethod
            def getresponse():
                return FakeResponse()

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "one.bin").write_bytes(b"A")
            (root / "two.bin").write_bytes(b"BC")
            connection = FakeConnection()
            with patch(
                "engine.private_game_transfer.http.client.HTTPConnection",
                return_value=connection,
            ) as factory:
                result = session.upload_trees_streaming(
                    [(root, "data/com.ea.gp.fifaworld1")],
                    transfer_id="stream-test",
                )

        factory.assert_called_once()
        self.assertEqual(connection.request, ("POST", "/batch-stream"))
        self.assertEqual(connection.headers["transfer-encoding"], "chunked")
        self.assertNotIn("content-length", connection.headers)
        self.assertTrue(connection.closed)
        body = bytes(connection.body)
        decoded = bytearray()
        cursor = 0
        chunk_count = 0
        while True:
            end = body.index(b"\r\n", cursor)
            size = int(body[cursor:end], 16)
            cursor = end + 2
            if size == 0:
                break
            chunk_count += 1
            decoded.extend(body[cursor:cursor + size])
            cursor += size
            self.assertEqual(body[cursor:cursor + 2], b"\r\n")
            cursor += 2
        cursor = 0
        records = []
        for _ in range(2):
            path_length, size, _index = struct.unpack_from(">IQI", decoded, cursor)
            cursor += 16
            path = bytes(decoded[cursor:cursor + path_length]).decode("utf-8")
            cursor += path_length
            contents = bytes(decoded[cursor:cursor + size])
            cursor += size
            records.append((path, contents))
        self.assertEqual(records, [
            ("data/com.ea.gp.fifaworld1/one.bin", b"A"),
            ("data/com.ea.gp.fifaworld1/two.bin", b"BC"),
        ])
        self.assertEqual(chunk_count, 1, "small files share one wire chunk")
        self.assertEqual(result, (2, 3))

    def test_stream_receiver_overwrites_directly_and_caches_destination_directories(self):
        receiver = (
            ROOT / "android" / "private-game-receiver" / "src" / "main" / "java"
            / "com" / "kafianet" / "privategame" / "PrivateGameReceiverService.java"
        ).read_text(encoding="utf-8")
        handler = receiver.split("private void handleStreamingBatch(", 1)[1].split(
            "private static boolean replaceFile(", 1
        )[0]
        self.assertIn("new FileOutputStream(destination, false)", handler)
        self.assertNotIn("destination.exists()", handler)
        self.assertNotIn("destination.isFile()", handler)
        self.assertNotIn("replaceFile(", handler)
        self.assertIn("resolvedParents", handler)
        self.assertIn("ChunkedInputStream", receiver)
        self.assertIn('Log.e(TAG, "Streaming batch failed transfer="', handler)
        self.assertIn('"completedFiles=" + processedFiles', handler)
        self.assertIn('"lastCompletedIndex=" + lastCompletedIndex', handler)
        self.assertIn('Log.e(TAG, "Receiver request failed:', receiver)

    def test_single_file_upload_uses_batch_and_never_skips_same_name(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 45678
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "replacement.bin"
            source.write_bytes(b"new-data")
            observed = []

            def fake_batch(entries, **kwargs):
                observed.extend(entries)
                return {"ok": True, "files": 1, "bytes": 8, "replaced": 1}

            session._upload_batch = fake_batch
            result = session.upload_file(source, "data/replacement.bin")

        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][1], "data/replacement.bin")
        self.assertFalse(result["skipped"])
        self.assertEqual(result["bytes"], 8)
        self.assertEqual(result["replaced"], 1)

    def test_upload_trees_combines_multiple_game_roots_into_one_batch(self):
        session = self.make_session("com.ea.gp.fifaworld1", "AndUnpr")
        session.host_port = 45678
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data1 = root / "data1"
            data2 = root / "data2"
            obb = root / "obb"
            data1.mkdir()
            data2.mkdir()
            obb.mkdir()
            (data1 / "a.bin").write_bytes(b"DATA1")
            (data2 / "b.bin").write_bytes(b"DATA2")
            (obb / "main.obb").write_bytes(b"OBB!")
            captured = []

            def fake_batch(entries, **kwargs):
                captured.append((list(entries), kwargs))
                return {"ok": True, "files": len(entries), "bytes": 14}

            session._upload_batch = fake_batch
            transferred, file_count = session.upload_trees(
                [
                    (data1, "data/DATA1"),
                    (data2, "data/DATA2"),
                    (obb, "obb/FIFA"),
                ],
                total_bytes=14,
                total_file_count=3,
            )

        self.assertEqual((transferred, file_count), (3, 3))
        self.assertEqual(len(captured), 1)
        self.assertEqual(
            [entry[1] for entry in captured[0][0]],
            ["data/DATA1/a.bin", "data/DATA2/b.bin", "obb/FIFA/main.obb"],
        )
        self.assertEqual(captured[0][1]["transfer_file_count"], 3)

    def test_upload_tree_streams_source_relative_paths_without_local_rewrite(self):
        session = self.make_session("com.kafianet.libertyrecomp", "install")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "incoming"
            (root / "disc").mkdir(parents=True)
            (root / "disc" / "game.iso").write_bytes(b"iso")
            (root / "title-update.bin").write_bytes(b"tu8")
            observed: list[tuple[str, str]] = []
            session.host_port = 45678

            def fake_batch(entries, **kwargs):
                observed.extend((Path(source).name, relative) for source, relative, _size in entries)
                return {
                    "ok": True,
                    "files": len(entries),
                    "bytes": sum(size for _source, _relative, size in entries),
                    "replaced": 1,
                }

            session._upload_batch = fake_batch
            transferred, file_count = session.upload_tree(
                root,
                "install",
                label="GTA IV inputs",
                total_bytes=5,
                total_file_count=2,
            )
            self.assertEqual(transferred, 2)
            self.assertEqual(file_count, 2)
            self.assertEqual(
                observed,
                [
                    ("game.iso", "install/disc/game.iso"),
                    ("title-update.bin", "install/title-update.bin"),
                ],
            )
            self.assertEqual((root / "disc" / "game.iso").read_bytes(), b"iso")
            self.assertEqual((root / "title-update.bin").read_bytes(), b"tu8")

    def test_game_transfer_keeps_gta_private_and_fifa_shared_root_batch_modes(self):
        source = (ROOT / "engine" / "private_game_transfer.py").read_text(encoding="utf-8")
        self.assertIn("PRIVATE_GAME_RECEIVER_ACTIVITY", source)
        self.assertIn('["forward", "tcp:0"', source)
        self.assertIn('connection.putrequest("POST", "/batch")', source)
        self.assertIn('"X-CNPH-Batch-File-Count"', source)
        receiver = (
            ROOT / "android" / "private-game-receiver" / "src" / "main" / "java"
            / "com" / "kafianet" / "privategame" / "PrivateGameReceiverService.java"
        ).read_text(encoding="utf-8")
        self.assertIn('"/batch"', receiver)
        self.assertIn('"/batch/status"', receiver)
        self.assertIn("batchProgress.put(transferId, displayIndex)", receiver)
        self.assertIn('"shared:AndUnpr"', receiver)
        self.assertIn('"/storage/emulated/0/AndUnpr"', receiver)
        self.assertNotIn("getFD().sync()", receiver)
        self.assertNotIn("getOrDefault(", receiver)
        fifa_source = (ROOT / "engine" / "fifa_fc27_auto_install.py").read_text(encoding="utf-8")
        self.assertIn('FIFA_FC27_FINAL_ROOT = "/storage/emulated/0/AndUnpr"', fifa_source)
        self.assertIn("PrivateGameTransferSession(", fifa_source)
        self.assertIn("shared_root=FIFA_FC27_FINAL_ROOT", fifa_source)
        self.assertIn("transfer.upload_trees_streaming(", fifa_source)
        self.assertNotIn("tarfile", fifa_source)
        self.assertNotIn("toybox", fifa_source)
        self.assertNotIn("Android/data", source.split("def upload_file(", 1)[1].split("def upload_tree(", 1)[0])
        gta_source = (ROOT / "engine" / "gta_iv_auto_install.py").read_text(encoding="utf-8")
        self.assertIn("transfer.upload_files(", gta_source)
        self.assertNotIn("transfer.upload_file(", gta_source)
        self.assertNotIn('"/upload/check?"', gta_source)



if __name__ == "__main__":
    unittest.main(verbosity=2)
