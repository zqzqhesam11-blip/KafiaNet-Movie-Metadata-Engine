#!/usr/bin/env python3
"""Fail the Android build if the OSM extract is not usable around the player spawn."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def point_segment_distance(point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_squared = dx * dx + dy * dy
    if length_squared < 1e-10:
        return math.hypot(point[0] - a[0], point[1] - a[1])
    t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length_squared))
    return math.hypot(point[0] - (a[0] + dx * t), point[1] - (a[1] + dy * t))


def polygon_center(points: list[dict[str, Any]]) -> tuple[float, float]:
    return (
        sum(float(point["x"]) for point in points) / len(points),
        sum(float(point["y"]) for point in points) / len(points),
    )


def audit_map(data: dict[str, Any], radius_m: float = 250.0) -> dict[str, Any]:
    roads = data.get("roads", [])
    buildings = data.get("buildings", [])
    spawn = data.get("spawn", {}).get("player", {})
    if not roads or not buildings or not spawn:
        raise ValueError("map data must include non-empty roads, buildings and player spawn")
    units = str(data.get("units", ""))
    if "x=east" not in units or "y=north" not in units or "Godot world z=-y" not in units:
        raise ValueError(f"unsupported map axes/units: {units!r}")
    map_radius = float(data.get("radius_m", 0.0))
    if map_radius < radius_m:
        raise ValueError(f"map radius {map_radius:.1f}m is smaller than required {radius_m:.1f}m")
    player = (float(spawn["x"]), float(spawn["y"]))
    if not all(math.isfinite(value) for value in player):
        raise ValueError("player spawn contains non-finite coordinates")
    if math.hypot(*player) > map_radius:
        raise ValueError("player spawn lies outside the map radius")

    nearest_road = math.inf
    road_segments_near = 0
    valid_road_segments = 0
    max_road_radius = 0.0
    for road in roads:
        for fragment in road.get("segments", []):
            for left, right in zip(fragment, fragment[1:]):
                a = (float(left["x"]), float(left["y"]))
                b = (float(right["x"]), float(right["y"]))
                if not all(math.isfinite(value) for value in (*a, *b)):
                    raise ValueError(f"road {road.get('id')} contains non-finite coordinates")
                max_road_radius = max(max_road_radius, math.hypot(*a), math.hypot(*b))
                distance = point_segment_distance(player, a, b)
                nearest_road = min(nearest_road, distance)
                valid_road_segments += 1
                if distance <= radius_m:
                    road_segments_near += 1
    if valid_road_segments == 0:
        raise ValueError("no valid road line segments were found")
    if max_road_radius > map_radius + 5.0:
        raise ValueError(f"road coordinates exceed map radius: {max_road_radius:.2f}m")

    nearest_building_center = math.inf
    buildings_near = 0
    valid_buildings = 0
    max_building_radius = 0.0
    max_building_center_radius = 0.0
    for building in buildings:
        polygon = building.get("polygon", [])
        if len(polygon) < 3:
            continue
        for point in polygon:
            x, y = float(point["x"]), float(point["y"])
            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError(f"building {building.get('id')} contains non-finite coordinates")
            max_building_radius = max(max_building_radius, math.hypot(x, y))
        center = building.get("center") or dict(zip(("x", "y"), polygon_center(polygon)))
        center_x, center_y = float(center["x"]), float(center["y"])
        if not math.isfinite(center_x) or not math.isfinite(center_y):
            raise ValueError(f"building {building.get('id')} contains a non-finite center")
        max_building_center_radius = max(
            max_building_center_radius, math.hypot(center_x, center_y)
        )
        distance = math.hypot(center_x - player[0], center_y - player[1])
        nearest_building_center = min(nearest_building_center, distance)
        valid_buildings += 1
        if distance <= radius_m:
            buildings_near += 1
    # Overpass selects ways intersecting its radius but returns their complete
    # polygons; building outlines are not clipped to the query circle. Permit
    # a small, explicit edge margin while still rejecting stray map geometry.
    if max_building_center_radius > map_radius + 15.0:
        raise ValueError(
            f"building centers exceed the Overpass edge margin: {max_building_center_radius:.2f}m"
        )
    if max_building_radius > map_radius + 35.0:
        raise ValueError(
            f"building polygon vertices exceed the Overpass edge margin: {max_building_radius:.2f}m"
        )
    if valid_buildings == 0:
        raise ValueError("no valid building polygons were found")
    if road_segments_near < 10 or nearest_road > 20.0:
        raise ValueError(
            f"roads are not usable around spawn: segments_250m={road_segments_near}, nearest={nearest_road:.2f}m"
        )
    if buildings_near < 20 or nearest_building_center > 35.0:
        raise ValueError(
            f"buildings are not usable around spawn: buildings_250m={buildings_near}, nearest_center={nearest_building_center:.2f}m"
        )

    return {
        "status": "pass",
        "map": data.get("map", ""),
        "center": data.get("center", {}),
        "map_radius_m": map_radius,
        "validation_radius_from_player_m": radius_m,
        "player_spawn": {"x": player[0], "y": player[1]},
        "roads": len(roads),
        "valid_road_segments": valid_road_segments,
        "road_segments_within_radius": road_segments_near,
        "nearest_road_m": round(nearest_road, 3),
        "buildings": len(buildings),
        "valid_building_polygons": valid_buildings,
        "building_centers_within_radius": buildings_near,
        "nearest_building_center_m": round(nearest_building_center, 3),
        "max_road_coordinate_radius_m": round(max_road_radius, 3),
        "max_building_coordinate_radius_m": round(max_building_radius, 3),
        "max_building_center_radius_m": round(max_building_center_radius, 3),
        "coordinate_conversion": "world=(east, elevation, -north)",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--map", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--radius-m", type=float, default=250.0)
    args = parser.parse_args()
    data = json.loads(args.map.read_text(encoding="utf-8"))
    report = audit_map(data, args.radius_m)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        "MAP_DATA_AUDIT_OK | "
        f"roads={report['roads']} road_segments_250m={report['road_segments_within_radius']} "
        f"nearest_road_m={report['nearest_road_m']:.2f} "
        f"buildings={report['buildings']} buildings_250m={report['building_centers_within_radius']} "
        f"nearest_building_center_m={report['nearest_building_center_m']:.2f} "
        f"spawn={report['player_spawn']}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit(f"map geometry audit failed: {exc}")
