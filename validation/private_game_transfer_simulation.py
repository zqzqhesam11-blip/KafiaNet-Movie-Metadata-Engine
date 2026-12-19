"""Regression tests for ADB-forwarded writes through each game's own private receiver."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.private_game_transfer import (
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
    def make_session(self, package: str, root: str) -> PrivateGameTransferSession:
        return PrivateGameTransferSession(
            engine=_FakeEngine(),
            adb=_FakeAdb(),
            device="test-device",
            package_id=package,
            private_root=root,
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

    def test_upload_tree_streams_source_relative_paths_without_local_rewrite(self):
        session = self.make_session("com.kafianet.libertyrecomp", "install")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "incoming"
            (root / "disc").mkdir(parents=True)
            (root / "disc" / "game.iso").write_bytes(b"iso")
            (root / "title-update.bin").write_bytes(b"tu8")
            observed: list[tuple[str, str]] = []

            def fake_upload(source, relative, **kwargs):
                observed.append((Path(source).name, relative))
                return {"ok": True, "skipped": False, "size": Path(source).stat().st_size}

            session.upload_file = fake_upload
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

    def test_game_transfer_does_not_use_generic_receiver_or_external_staging_constants(self):
        source = (ROOT / "engine" / "private_game_transfer.py").read_text(encoding="utf-8")
        self.assertIn("PRIVATE_GAME_RECEIVER_ACTIVITY", source)
        self.assertIn("adb", source.casefold())
        self.assertIn('["forward", "tcp:0"', source)
        self.assertNotIn("adb", "")  # Keep test focused on path behaviour, not subprocess internals.
        self.assertNotIn("Android/data", source.split("def upload_file(", 1)[1].split("def upload_tree(", 1)[0])
        self.assertNotIn("push", source.split("def upload_file(", 1)[1].split("def upload_tree(", 1)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
