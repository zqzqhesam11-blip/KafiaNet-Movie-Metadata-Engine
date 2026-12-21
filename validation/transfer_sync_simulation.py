"""Regression tests for explicit per-phone ADB Sync mode."""
from __future__ import annotations

import inspect
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.adb_engine import ADBEngine


class TransferSyncSimulation(unittest.TestCase):
    def test_fast_mode_uses_plain_adb_push_and_replaces_existing_files(self):
        command = ADBEngine._push_command(
            "C:/Android/platform-tools/adb.exe",
            "RF8M92Q8EEM",
            ["D:/games/FIFA/data"],
            "/storage/emulated/0/AndUnpr/data",
            sync_enabled=False,
        )
        self.assertEqual(
            command,
            [
                "C:/Android/platform-tools/adb.exe",
                "-s",
                "RF8M92Q8EEM",
                "push",
                "D:/games/FIFA/data",
                "/storage/emulated/0/AndUnpr/data",
            ],
        )
        self.assertNotIn("--sync", command)

    def test_sync_is_opt_in_on_all_phone_transfer_backends(self):
        from engine.efootball_saf_engine import EFootballSAFEngine

        self.assertFalse(inspect.signature(ADBEngine.push).parameters["sync_enabled"].default)
        self.assertFalse(
            inspect.signature(EFootballSAFEngine.push).parameters["sync_enabled"].default
        )

    def test_sync_mode_adds_adb_sync_flag_only_when_selected(self):
        command = ADBEngine._push_command(
            "C:/Android/platform-tools/adb.exe",
            "RF8M92Q8EEM",
            ["D:/games/FIFA/data"],
            "/storage/emulated/0/AndUnpr/data",
            sync_enabled=True,
        )
        self.assertEqual(command[3:5], ["push", "--sync"])

    def test_adb_reconnect_retry_preserves_the_selected_sync_mode(self):
        worker_source = inspect.getsource(ADBEngine._push_thread)
        self.assertIn(
            "                    True,\n                    sync_enabled,\n",
            worker_source,
        )

    def test_efootball_saf_implements_sync_preflight(self):
        engine_source = (
            ROOT / "engine" / "efootball_saf_engine.py"
        ).read_text(encoding="utf-8")
        helper_source = (
            ROOT
            / "android-helper"
            / "app" / "src" / "main" / "java" / "com"
            / "kafianet" / "shizukubridge" / "EFootballActivity.java"
        ).read_text(encoding="utf-8")
        self.assertIn('"/exists"', engine_source)
        self.assertIn('"syncEnabled": bool(sync_enabled)', engine_source)
        self.assertIn('if ("POST".equals(method) && "/exists".equals(path))', helper_source)
        self.assertIn("existingModified >= sourceModifiedMs", helper_source)

    def test_bundled_shizuku_bridge_build_targets_supported_manifest_sdk(self):
        build_file = (
            ROOT / "android-helper" / "app" / "build.gradle"
        ).read_text(encoding="utf-8")
        self.assertIn("compileSdk 35", build_file)
        self.assertIn("targetSdk 29", build_file)
        self.assertIn("sourceCompatibility JavaVersion.VERSION_11", build_file)
        self.assertIn("applicationId 'com.kafianet.shizukubridge'", build_file)
        self.assertIn("versionCode 23", build_file)
        self.assertIn("versionName '1.8.1'", build_file)

    def test_private_receiver_exposes_size_and_modification_time_for_sync(self):
        receiver_source = (
            ROOT
            / "android"
            / "private-game-receiver"
            / "src" / "main" / "java" / "com"
            / "kafianet" / "privategame" / "PrivateGameReceiverService.java"
        ).read_text(encoding="utf-8")
        self.assertIn('payload.put("last_modified_ms"', receiver_source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
