import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.game_config import DASHBOARD_GAME_ORDER, discover_dashboard_games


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

    print("DASHBOARD ARTWORK DISCOVERY SIMULATION: OK")


if __name__ == "__main__":
    main()
