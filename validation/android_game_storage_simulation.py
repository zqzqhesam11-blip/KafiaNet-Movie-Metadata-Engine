"""Pure tests for official and KafiaNet-private Android game storage layouts."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.android_game_storage import (
    detect_android_storage_mode,
    parse_installed_package_identity,
    resolve_android_game_storage_layout,
)


class AndroidGameStorageSimulation(unittest.TestCase):
    def test_official_game_uses_standard_android_data_and_obb(self):
        package = "com.rockstargames.gtasa"
        layout = resolve_android_game_storage_layout(package, "official")
        self.assertEqual(
            layout.data_root,
            "/sdcard/Android/data/com.rockstargames.gtasa",
        )
        self.assertEqual(
            layout.obb_root,
            "/sdcard/Android/obb/com.rockstargames.gtasa",
        )
        self.assertEqual(
            detect_android_storage_mode(package, "2.10"),
            "official",
        )
        self.assertFalse(layout.installer_managed)

    def test_fifa_receives_data_and_obb_directly_into_protected_files_dir(self):
        layout = resolve_android_game_storage_layout(
            "com.ea.gp.fifaworld1",
            "fifa_fc27_private",
        )
        self.assertEqual(
            layout.app_private_root,
            "/data/user/0/com.ea.gp.fifaworld1/files",
        )
        self.assertEqual(
            layout.final_root,
            "/data/user/0/com.ea.gp.fifaworld1/files/AndUnpr",
        )
        self.assertEqual(layout.stage_root, "")
        self.assertEqual(layout.stage_parent, "")
        self.assertEqual(layout.data_root, layout.final_root + "/data")
        self.assertEqual(layout.obb_root, layout.final_root + "/obb")

    def test_gta_iv_inputs_are_received_in_app_private_install_directory(self):
        layout = resolve_android_game_storage_layout(
            "com.kafianet.libertyrecomp",
            "gta_iv_private",
        )
        self.assertEqual(
            layout.app_private_root,
            "/data/user/0/com.kafianet.libertyrecomp/files",
        )
        self.assertEqual(
            layout.stage_root,
            "/data/user/0/com.kafianet.libertyrecomp/files/install",
        )
        self.assertEqual(layout.stage_parent, layout.stage_root)
        self.assertEqual(
            layout.final_root,
            "/data/user/0/com.kafianet.libertyrecomp/files/LibertyRecomp/game",
        )
        self.assertTrue(layout.installer_managed)

    def test_detect_storage_mode_only_recognizes_known_private_versions(self):
        self.assertEqual(
            detect_android_storage_mode(
                "com.kafianet.libertyrecomp",
                "0.5.9.3-KafiaNet.1",
            ),
            "gta_iv_private",
        )
        self.assertEqual(
            detect_android_storage_mode(
                "com.kafianet.libertyrecomp",
                "0.5.9.3-KafiaNet.2",
            ),
            "gta_iv_private",
        )
        self.assertEqual(
            detect_android_storage_mode(
                "com.ea.gp.fifaworld1",
                "3.2.113645",
                fifa_root_patched=True,
            ),
            "fifa_fc27_private",
        )
        self.assertEqual(
            detect_android_storage_mode(
                "com.ea.gp.fifaworld1",
                "3.2.113645",
                fifa_root_patched=False,
            ),
            "official",
        )

    def test_gta_iv_private_package_with_unexpected_version_is_not_guessed_as_official(self):
        self.assertEqual(
            detect_android_storage_mode(
                "com.kafianet.libertyrecomp",
                "0.5.9.2",
            ),
            "unsupported_private",
        )
        with self.assertRaises(ValueError):
            resolve_android_game_storage_layout(
                "com.kafianet.libertyrecomp",
                "unsupported_private",
            )

    def test_installed_package_parser_needs_package_path_and_data_dir(self):
        parsed = parse_installed_package_identity(
            "package:/data/app/example/base.apk\n",
            "versionName=2.10\ndataDir=/data/user/0/com.rockstargames.gtasa\n",
        )
        self.assertEqual(parsed["installed"], "true")
        self.assertEqual(parsed["version_name"], "2.10")
        self.assertEqual(
            parsed["data_dir"],
            "/data/user/0/com.rockstargames.gtasa",
        )
        missing = parse_installed_package_identity(
            "Error: package not found\n",
            "versionName=2.10\n",
        )
        self.assertEqual(missing["installed"], "false")

    def test_invalid_package_id_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_android_game_storage_layout("../invalid")


if __name__ == "__main__":
    unittest.main(verbosity=2)
