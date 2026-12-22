import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.game_config import (
    DASHBOARD_GAME_ORDER,
    discover_dashboard_games,
    resolve_dashboard_game_child,
)


def _make_file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"image fixture")
    return path


def main():
    with TemporaryDirectory(prefix="kafianet-dashboard-artwork-") as temporary:
        base = Path(temporary)
        source_root = base / "server-games"
        flash_root = base / "flash-games"
        source_root.mkdir()
        flash_root.mkdir()

        fortnite_image = _make_file(source_root / "Fortnite" / "cover.jpg")
        # Versioned games may keep their cover inside a version subfolder.
        efootball_image = _make_file(
            source_root / "eFootball" / "2026" / "folder.png"
        )
        flash_image = _make_file(
            flash_root / "PUBG FLASH" / "poster.webp"
        )

        # A static bundled image must not be used when the game folder has no
        # supported image. Video files are not considered artwork.
        genshin_folder = source_root / "Genshin Impact"
        genshin_folder.mkdir()
        (genshin_folder / "trailer.mp4").write_bytes(b"not an image")

        # Dynamic/custom cards keep using artwork from their own folders.
        custom_image = _make_file(source_root / "My Custom Game" / "banner.bmp")

        cards = discover_dashboard_games(
            source_root,
            flash_source_root=flash_root,
        )
        by_name = {item["name"]: item for item in cards}

        assert by_name["Fortnite"]["imageSource"] == fortnite_image.resolve().as_uri()
        assert by_name["eFootball"]["imageSource"] == efootball_image.resolve().as_uri()
        assert by_name["PUBG Mobile Flash"]["imageSource"] == flash_image.resolve().as_uri()
        assert by_name["Genshin Impact"]["imageSource"] == ""
        assert by_name["My Custom Game"]["imageSource"] == custom_image.resolve().as_uri()
        assert "GTA IV" not in by_name
        assert "FIFA 16 MOD FC 27 V2.2" not in by_name
        assert len(cards) == len(DASHBOARD_GAME_ORDER) + 1  # Core cards plus one discovered custom folder.
        assert sum(bool(item.get("isCustom")) for item in cards) == 1

        # Fixed cards stay in the dashboard even when their folders are absent,
        # but they no longer point at bundled static artwork.
        assert by_name["PUBG Mobile"]["imageSource"] == ""
        assert all(
            not str(item.get("imageSource") or "").startswith("../../assets/games/")
            for item in cards
        )

    with TemporaryDirectory(prefix="kafianet-dashboard-optional-") as temporary:
        base = Path(temporary)
        source_root = base / "server-games"
        optional_root = source_root / "FC Mobile" / "2027"
        optional_root.mkdir(parents=True)
        (optional_root / "FC_27_MOBILE.apk").write_bytes(b"apk-placeholder")
        (optional_root / "com.ea.gp.fifaworld1" / "data").mkdir(parents=True)
        (optional_root / "com.ea.gp.fifaworld1" / "files").mkdir(parents=True)
        (optional_root / "com.ea.gp.fifaworld" / "data" / "sceneassets").mkdir(parents=True)
        (optional_root / "obb" / "com.ea.gp.fifaworld").mkdir(parents=True)
        optional_config = {
            "FIFA 16 MOD FC 27 V2.2": {
                "source": str(optional_root),
                "dashboardWhenSourceExists": True,
                "dashboardSourceKind": "fifa_fc27",
            }
        }
        with patch("engine.game_config.get_games", return_value=optional_config):
            cards = discover_dashboard_games(source_root)
        by_name = {item["name"]: item for item in cards}
        optional = by_name["FIFA 16 MOD FC 27 V2.2"]
        assert optional["optionalConfigured"] is True
        assert optional["isCustom"] is False
        assert "FC Mobile" not in by_name  # The configured parent is not duplicated as a custom card.

    with TemporaryDirectory(prefix="kafianet-dashboard-optional-incomplete-") as temporary:
        source_root = Path(temporary) / "games"
        optional_root = source_root / "FC Mobile" / "2027"
        optional_root.mkdir(parents=True)
        (optional_root / "FC_27_MOBILE.apk").write_bytes(b"apk-placeholder")
        with patch("engine.game_config.get_games", return_value={
            "FIFA 16 MOD FC 27 V2.2": {
                "source": str(optional_root),
                "dashboardWhenSourceExists": True,
                "dashboardSourceKind": "fifa_fc27",
            }
        }):
            cards = discover_dashboard_games(source_root)
        assert all(item["name"] != "FIFA 16 MOD FC 27 V2.2" for item in cards)

    with TemporaryDirectory(prefix="kafianet-dashboard-child-actions-") as temporary:
        root = Path(temporary) / "games"
        child = root / "Custom Collection" / "Selected Game"
        child.mkdir(parents=True)
        assert resolve_dashboard_game_child(root, child) == child.resolve()

        outside = Path(temporary) / "outside"
        outside.mkdir()
        try:
            resolve_dashboard_game_child(root, outside)
        except ValueError:
            pass
        else:
            raise AssertionError("A selected custom game outside the source root was accepted.")

        try:
            resolve_dashboard_game_child(root, root)
        except ValueError:
            pass
        else:
            raise AssertionError("The library root itself was accepted as a selected child.")

    card_source = (ROOT / "qml" / "components" / "GameCard.qml").read_text(encoding="utf-8")
    action_start = card_source.index("spacing: 7 * root.cardScale", card_source.index("Column {\\n                    width: parent.width"))
    action_block = card_source[card_source.rfind("Column {", 0, action_start):card_source.index(
        "id: uninstallConfirmDialog", action_start
    )]
    assert "visible: !root.selectedChildGame" not in action_block
    controller_source = (ROOT / "app_qml.py").read_text(encoding="utf-8")
    for method_name in ("installGame", "launchGame", "closeGame", "uninstallGame"):
        method_start = controller_source.index("def " + method_name + "(")
        method_header = controller_source[max(0, method_start - 100):method_start]
        assert "@Slot(str, str)" in method_header, (
            method_name + " must expose a path-aware QML overload."
        )
        assert "root.activeSourcePath()" in card_source
    assert "resolve_dashboard_game_child(self.source_root, source_path)" in controller_source

    print("DASHBOARD ARTWORK AND CUSTOM GAME ACTIONS SIMULATION: OK")


if __name__ == "__main__":
    main()
