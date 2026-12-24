"""Pure regression tests for the KafiaNet GTA IV desktop install pipeline."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
import zipfile
import sys
from pathlib import Path
from unittest.mock import patch

# When invoked as `python validation\\gta_iv_auto_install_simulation.py`,
# Python puts only the validation directory on sys.path. Add the repository
# root explicitly so the engine namespace package resolves on Windows CI.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.gta_iv_auto_install import (
    GTA_IV_DEVICE_FREE_MULTIPLIER,
    GTA_IV_GAME_ROOT,
    GTA_IV_INPUT_ISO,
    GTA_IV_INPUT_TU8,
    GTA_IV_MIN_ISO_BYTES,
    GTA_IV_PRIVATE_INSTALL_ROOT,
    GTA_IV_VERSION_CODE,
    GTA_IV_VERSION_NAME,
    GTA_IV_REQUIRED_FREE_MARGIN,
    classify_gta_iv_device,
    is_gta_iv_install_name,
    _screen_contains_any_text,
    parse_df_available_bytes,
    parse_uiautomator_xml,
    parse_rightmost_scrollable_bounds,
    resolve_gta_iv_sources,
    verify_kafianet_gta_iv_apk,
)


class GtaIvAutoInstallSimulation(unittest.TestCase):
    def test_gta_iv_2008_edition_name_routes_to_private_installer(self):
        for name in (
            "GTA IV",
            "GTA 4",
            "Grand Theft Auto IV",
            "Grand Theft Auto IV (2008)",
            "GTA IV (2008)",
        ):
            with self.subTest(name=name):
                self.assertTrue(is_gta_iv_install_name(name))

        for name in (
            "Grand Theft Auto",
            "Grand Theft Auto III (2008)",
            "Grand Theft Auto V",
            "Grand Theft Auto IV Remastered",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_gta_iv_install_name(name))

    def test_receiver_inputs_and_game_output_are_inside_target_private_files_dir(self):
        expected_private = "/data/user/0/com.kafianet.libertyrecomp/files"
        self.assertEqual(
            GTA_IV_PRIVATE_INSTALL_ROOT,
            expected_private + "/install",
        )
        self.assertEqual(
            GTA_IV_GAME_ROOT,
            expected_private + "/LibertyRecomp/game",
        )
        self.assertEqual(GTA_IV_VERSION_CODE, 20)
        self.assertEqual(GTA_IV_VERSION_NAME, "0.5.9.3-KafiaNet.2")
        self.assertEqual(GTA_IV_INPUT_ISO, "CNPlayHub_GTAIV.iso")
        self.assertEqual(GTA_IV_INPUT_TU8, "CNPlayHub_GTAIV_TU8.bin")
        self.assertNotIn("/sdcard/Android/data/", GTA_IV_PRIVATE_INSTALL_ROOT)
        self.assertNotIn("/sdcard/Android/data/", GTA_IV_GAME_ROOT)

    def test_df_parser_ignores_digits_inside_dynamic_block_device_path(self):
        output = (
            "Filesystem 1K-blocks Used Available Use% Mounted on\n"
            "/dev/block/dm-20 100000 40000 60000 40% /data\n"
        )
        self.assertEqual(parse_df_available_bytes(output), 60000 * 1024)

    def test_df_parser_handles_wrapped_mount_column(self):
        output = (
            "Filesystem 1K-blocks Used Available Use% Mounted on\n"
            "/dev/block/dm-7 200000 50000 150000 25% /data\n"
        )
        self.assertEqual(parse_df_available_bytes(output), 150000 * 1024)

    def test_note10_plus_gpu_suffix_is_recognized(self):
        profile = classify_gta_iv_device(
            serial="RF8M92Q8EEM",
            model="SM-N975U",
            android_api=31,
            abi_list=("arm64-v8a", "armeabi-v7a", "armeabi"),
            soc_model="SM8150",
            gpu_model="Adreno640v2",
            data_free_bytes=42 * 1024**3,
            iso_size=7_835_492_352,
        )
        self.assertEqual(profile.adreno_model, 640)
        self.assertEqual(profile.soc_model, "SM8150")
        self.assertIn("arm64-v8a", profile.abi_list)

    def test_device_is_rejected_below_android_10(self):
        with self.assertRaisesRegex(ValueError, "Android 10"):
            classify_gta_iv_device(
                serial="old-phone",
                model="old",
                android_api=28,
                abi_list=("arm64-v8a",),
                soc_model="SM8150",
                gpu_model="Adreno 640",
                data_free_bytes=64 * 1024**3,
                iso_size=7 * 1024**3,
            )

    def test_device_is_rejected_without_arm64(self):
        with self.assertRaisesRegex(ValueError, "ARM64"):
            classify_gta_iv_device(
                serial="arm32",
                model="arm32",
                android_api=31,
                abi_list=("armeabi-v7a",),
                soc_model="SM8150",
                gpu_model="Adreno 640",
                data_free_bytes=64 * 1024**3,
                iso_size=7 * 1024**3,
            )

    def test_device_is_rejected_when_gpu_is_unknown(self):
        with self.assertRaisesRegex(ValueError, "Adreno"):
            classify_gta_iv_device(
                serial="unknown-gpu",
                model="unknown",
                android_api=31,
                abi_list=("arm64-v8a",),
                soc_model="UNKNOWN_SOC",
                gpu_model="Mali-G78",
                data_free_bytes=64 * 1024**3,
                iso_size=7 * 1024**3,
            )

    def test_device_is_rejected_when_free_space_is_below_safety_margin(self):
        iso_size = 7 * 1024**3
        minimum = GTA_IV_DEVICE_FREE_MULTIPLIER * iso_size + GTA_IV_REQUIRED_FREE_MARGIN
        with self.assertRaisesRegex(ValueError, "مساحة الهاتف غير كافية"):
            classify_gta_iv_device(
                serial="low-space",
                model="low-space",
                android_api=31,
                abi_list=("arm64-v8a",),
                soc_model="SM8150",
                gpu_model="Adreno 640",
                data_free_bytes=minimum - 1,
                iso_size=iso_size,
            )

    def test_source_discovery_selects_one_iso_and_one_explicit_tu8(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iso = root / "Grand Theft Auto IV (USA).iso"
            iso.write_bytes(b"ISO-DISC")
            update_dir = root / "Grand Theft Auto IV Patch 8 Title Update" / "Media ID"
            update_dir.mkdir(parents=True)
            update = update_dir / "TU_1A581VI_000000K000000.0000000000205"
            update.write_bytes(b"T" * (64 * 1024))

            with patch("engine.gta_iv_auto_install.GTA_IV_MIN_ISO_BYTES", len(b"ISO-DISC")):
                sources = resolve_gta_iv_sources(root)

            self.assertTrue(Path(sources.iso_path).samefile(iso))
            self.assertTrue(Path(sources.update_path).samefile(update))
            self.assertEqual(sources.iso_size, len(b"ISO-DISC"))
            self.assertEqual(sources.update_size, 64 * 1024)
            self.assertEqual(iso.read_bytes(), b"ISO-DISC")

    def test_source_discovery_rejects_ambiguous_iso_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "one.iso").write_bytes(b"one")
            (root / "two.iso").write_bytes(b"two")
            tu_dir = root / "Title Update 8"
            tu_dir.mkdir()
            (tu_dir / "TU_00000000000000000000000000000000").write_bytes(b"T" * (64 * 1024))
            with patch("engine.gta_iv_auto_install.GTA_IV_MIN_ISO_BYTES", 1):
                with self.assertRaisesRegex(ValueError, "ISO واحد"):
                    resolve_gta_iv_sources(root)

    def test_install_screen_marker_matching_handles_empty_and_populated_screens(self):
        markers = ("Install the game", "Choose your own ISO", "Title Update 8")
        self.assertFalse(_screen_contains_any_text([], markers))
        self.assertFalse(_screen_contains_any_text(["Loading"], markers))
        self.assertTrue(_screen_contains_any_text(["Install the game"], markers))
        self.assertTrue(_screen_contains_any_text(["Title Update 8"], markers))

    def test_install_panel_scroll_parser_selects_rightmost_scroll_view(self):
        xml = (
            '<hierarchy><node bounds="[0,0][2759,1440]">'
            '<node class="android.widget.ScrollView" scrollable="true" '
            'bounds="[70,70][1583,1370]"/>'
            '<node class="android.widget.ScrollView" scrollable="true" '
            'bounds="[1653,70][2759,1370]"/>'
            '</node></hierarchy>'
        )
        self.assertEqual(
            parse_rightmost_scrollable_bounds(xml),
            (1653, 70, 2759, 1370),
        )

    def test_install_panel_scroll_parser_returns_none_without_scroll_view(self):
        xml = (
            '<hierarchy><node><node class="android.widget.LinearLayout" '
            'scrollable="false" bounds="[0,0][2759,1440]"/></node></hierarchy>'
        )
        self.assertIsNone(parse_rightmost_scrollable_bounds(xml))

    def test_ui_parser_finds_install_button_center(self):
        xml = (
            '<hierarchy><node text=""><node text="Install" '
            'class="android.widget.Button" enabled="true" '
            'bounds="[100,200][300,280]"/></node></hierarchy>'
        )
        texts, button, installed = parse_uiautomator_xml(xml)
        self.assertIn("Install", texts)
        self.assertEqual(button, (200, 240))
        self.assertFalse(installed)

    def test_ui_parser_recognizes_installed_state(self):
        xml = (
            '<hierarchy><node text="Game installed. Press Play." '
            'class="android.widget.TextView" enabled="true"/></hierarchy>'
        )
        _, button, installed = parse_uiautomator_xml(xml)
        self.assertIsNone(button)
        self.assertTrue(installed)

    def test_bundled_kafianet_apk_archive_and_sidecar_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            apk = Path(temporary) / "KafiaNetGTAIV.apk"
            with zipfile.ZipFile(apk, "w", compression=zipfile.ZIP_STORED) as archive:
                archive.writestr("AndroidManifest.xml", b"manifest")
                archive.writestr("lib/arm64-v8a/libmain.so", b"x" * (5 * 1024 * 1024))
                archive.writestr("lib/arm64-v8a/libliberty_install.so", b"installer")
            digest = hashlib.sha256(apk.read_bytes()).hexdigest()
            (apk.parent / (apk.name + ".sha256")).write_text(
                digest + "  " + apk.name + "\n", encoding="ascii"
            )
            size, actual = verify_kafianet_gta_iv_apk(apk)
            self.assertEqual(size, apk.stat().st_size)
            self.assertEqual(actual, digest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
