#!/usr/bin/env python3
"""Fetch a small OSM extract around Al-Nasser University and convert it for Godot.

The output keeps the original OSM way/node IDs and attribution. Coordinates are
projected to a local metre grid: x=east, y=north. Godot maps y to world -z.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

CENTER_LAT = 15.35866
CENTER_LON = 44.17268
RADIUS_M = 250.0
EARTH_RADIUS_M = 6_371_008.8
COS_LAT = math.cos(math.radians(CENTER_LAT))
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)

ROAD_WIDTHS = {
    "motorway": 13.0, "trunk": 11.0, "primary": 9.0,
    "secondary": 8.0, "tertiary": 7.0, "unclassified": 6.0,
    "residential": 6.0, "living_street": 5.0, "service": 4.0,
    "road": 6.0, "pedestrian": 3.0, "cycleway": 2.0,
    "footway": 1.7, "path": 1.5, "steps": 1.3,
}


def project(lat: float, lon: float) -> tuple[float, float]:
    """Return local east/north metres relative to the university node."""
    east = math.radians(lon - CENTER_LON) * EARTH_RADIUS_M * COS_LAT
    north = math.radians(lat - CENTER_LAT) * EARTH_RADIUS_M
    return east, north


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def clip_segment_to_circle(
    a: tuple[float, float], b: tuple[float, float], radius: float
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Clip one line segment to a circle centered at local origin."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    aa = dx * dx + dy * dy
    if aa < 1e-12:
        return (a, b) if math.hypot(*a) <= radius else None
    bb = 2.0 * (a[0] * dx + a[1] * dy)
    cc = a[0] * a[0] + a[1] * a[1] - radius * radius
    disc = bb * bb - 4.0 * aa * cc
    if disc < 0.0:
        return (a, b) if cc <= 0.0 else None
    root = math.sqrt(max(0.0, disc))
    t0 = max(0.0, (-bb - root) / (2.0 * aa))
    t1 = min(1.0, (-bb + root) / (2.0 * aa))
    if t0 > t1:
        return None
    p0 = (a[0] + dx * t0, a[1] + dy * t0)
    p1 = (a[0] + dx * t1, a[1] + dy * t1)
    return p0, p1


def clip_polyline(
    points: list[tuple[float, float]], radius: float
) -> list[list[tuple[float, float]]]:
    fragments: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    for a, b in zip(points, points[1:]):
        clipped = clip_segment_to_circle(a, b, radius)
        if clipped is None:
            if len(current) >= 2:
                fragments.append(current)
            current = []
            continue
        start, end = clipped
        if current and distance(current[-1], start) <= 0.05:
            if distance(current[-1], end) > 0.01:
                current.append(end)
        else:
            if len(current) >= 2:
                fragments.append(current)
            current = [start, end]
    if len(current) >= 2:
        fragments.append(current)
    return fragments


def polygon_centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    area2 = 0.0
    cx = cy = 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        cross = a[0] * b[1] - b[0] * a[1]
        area2 += cross
        cx += (a[0] + b[0]) * cross
        cy += (a[1] + b[1]) * cross
    if abs(area2) < 1e-8:
        return (
            sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points),
        )
    return cx / (3.0 * area2), cy / (3.0 * area2)


def parse_number(value: Any) -> float | None:
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", str(value).replace(",", "."))
    return float(match.group(0)) if match else None


def road_width(tags: dict[str, Any]) -> float:
    explicit = parse_number(tags.get("width"))
    if explicit and 1.0 <= explicit <= 30.0:
        return explicit
    lanes = parse_number(tags.get("lanes"))
    base = ROAD_WIDTHS.get(str(tags.get("highway", "residential")), 5.0)
    if lanes and 1 <= lanes <= 6:
        base = max(base, min(15.0, lanes * 3.1))
    return base


def polygon_area(points: list[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    return abs(sum(
        points[i][0] * points[(i + 1) % len(points)][1]
        - points[(i + 1) % len(points)][0] * points[i][1]
        for i in range(len(points))
    )) * 0.5


def estimate_levels(tags: dict[str, Any], area_m2: float, way_id: int) -> tuple[int, str]:
    explicit_levels = parse_number(tags.get("building:levels"))
    if explicit_levels and 1 <= explicit_levels <= 25:
        return int(round(explicit_levels)), "osm_building_levels"
    explicit_height = parse_number(tags.get("height"))
    if explicit_height and 3 <= explicit_height <= 90:
        return max(1, int(round(explicit_height / 3.15))), "osm_height"

    # Sana'a fallback when the map has no surveyed height metadata:
    # compact houses are lower; larger mixed-use footprints have more floors.
    if area_m2 < 38:
        levels = 1 + (way_id % 2)
    elif area_m2 < 75:
        levels = 2 + (way_id % 2)
    elif area_m2 < 125:
        levels = 2 + (way_id % 3)
    elif area_m2 < 210:
        levels = 3 + (way_id % 2)
    elif area_m2 < 340:
        levels = 4 + (way_id % 2)
    else:
        levels = 5 + (way_id % 3)
    return int(min(levels, 8)), "estimated_from_footprint"


def building_height(tags: dict[str, Any], levels: int) -> float:
    height = parse_number(tags.get("height"))
    if height and 2.5 <= height <= 90:
        return height
    explicit_levels = parse_number(tags.get("building:levels"))
    if explicit_levels and 1 <= explicit_levels <= 25:
        return max(3.2, explicit_levels * 3.15)
    return max(3.2, levels * 3.15)


def _as_geo_point(item: dict[str, Any]) -> tuple[float, float] | None:
    if "lat" in item and "lon" in item:
        return project(float(item["lat"]), float(item["lon"]))
    return None




def _point_in_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    """Return whether a local metre-grid point is inside a building footprint."""
    x, y = point
    inside = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        ax, ay = a
        bx, by = b
        if (ay > y) != (by > y):
            crossing_x = (bx - ax) * (y - ay) / (by - ay) + ax
            if x < crossing_x:
                inside = not inside
    return inside


def _point_segment_distance(point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 < 1e-10:
        return distance(point, a)
    t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2))
    closest = (a[0] + dx * t, a[1] + dy * t)
    return distance(point, closest)


def _building_clearance(point: tuple[float, float], polygons: list[list[tuple[float, float]]]) -> float:
    """Minimum horizontal distance to any OSM building; negative means inside."""
    x, y = point
    nearest = math.inf
    for polygon in polygons:
        if len(polygon) < 3:
            continue
        min_x = min(p[0] for p in polygon)
        max_x = max(p[0] for p in polygon)
        min_y = min(p[1] for p in polygon)
        max_y = max(p[1] for p in polygon)
        gap_x = max(min_x - x, 0.0, x - max_x)
        gap_y = max(min_y - y, 0.0, y - max_y)
        if math.hypot(gap_x, gap_y) >= nearest:
            continue
        if min_x <= x <= max_x and min_y <= y <= max_y and _point_in_polygon(point, polygon):
            return -1.0
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            nearest = min(nearest, _point_segment_distance(point, a, b))
    return nearest


def choose_spawn(roads: list[dict[str, Any]], buildings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Choose a safe roadside player point and park the starter car beside, not in front of, the camera."""
    building_polygons = [
        [(float(point["x"]), float(point["y"])) for point in building.get("polygon", [])]
        for building in (buildings or [])
        if len(building.get("polygon", [])) >= 3
    ]
    best: tuple[float, float, float, float, float, float, float, float, float] | None = None
    non_drivable = {"footway", "path", "steps", "cycleway", "pedestrian"}
    for road in roads:
        if str(road.get("highway", "")) in non_drivable:
            continue
        width = max(1.2, min(float(road.get("width", 5.5)), 18.0))
        for fragment in road.get("segments", []):
            for a, b in zip(fragment, fragment[1:]):
                ax, ay = float(a["x"]), float(a["y"])
                bx, by = float(b["x"]), float(b["y"])
                dx, dy = bx - ax, by - ay
                length2 = dx * dx + dy * dy
                if length2 < 0.25:
                    continue
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))
                px, py = ax + dx * t, ay + dy * t
                road_distance = math.hypot(px, py)
                if road_distance < 4.0 or road_distance > 55.0:
                    continue

                length = math.sqrt(length2)
                tx, ty = dx / length, dy / length
                nx, ny = -ty, tx
                player_offset = width * 0.5 + 2.2

                for side in (1.0, -1.0):
                    player_point = (
                        px + nx * player_offset * side,
                        py + ny * player_offset * side,
                    )
                    if math.hypot(*player_point) > RADIUS_M - 4.0:
                        continue
                    player_clearance = _building_clearance(player_point, building_polygons)
                    if player_clearance < 3.0:
                        continue

                    # Park the starter car laterally beside the player. A car placed
                    # along the road axis can sit directly between the third-person
                    # camera and the character, hiding the character on first launch.
                    car_choice: tuple[float, float, float, float, float] | None = None
                    for car_side in (1.0, -1.0):
                        for lateral_offset in (5.0, 6.0, 7.0, 8.0):
                            for along_offset in (0.0, -2.0, 2.0):
                                car_point = (
                                    player_point[0] + nx * car_side * lateral_offset + tx * along_offset,
                                    player_point[1] + ny * car_side * lateral_offset + ty * along_offset,
                                )
                                if math.hypot(*car_point) > RADIUS_M - 5.0:
                                    continue
                                separation = distance(player_point, car_point)
                                if not 4.5 <= separation <= 10.0:
                                    continue
                                car_clearance = _building_clearance(car_point, building_polygons)
                                if car_clearance < 1.8:
                                    continue
                                # Prefer a clear side parking spot, close enough to enter,
                                # and with almost no component along the camera forward axis.
                                car_score = (
                                    abs(along_offset) * 0.35
                                    + abs(lateral_offset - 6.0) * 0.18
                                    + max(0.0, 4.0 - car_clearance) * 0.20
                                )
                                if car_choice is None or car_score < car_choice[0]:
                                    car_choice = (
                                        car_score, car_point[0], car_point[1],
                                        car_clearance, along_offset,
                                    )
                    if car_choice is None:
                        continue

                    _, car_x, car_y, car_clearance, car_along = car_choice
                    score = (
                        road_distance
                        + max(0.0, 10.0 - player_clearance) * 0.12
                        + max(0.0, 5.0 - car_clearance) * 0.10
                        + abs(car_along) * 0.05
                    )
                    if best is None or score < best[0]:
                        heading = math.atan2(-tx, ty)
                        best = (
                            score, player_point[0], player_point[1],
                            car_x, car_y, heading, player_clearance,
                            car_clearance, car_along,
                        )

    if best is not None:
        _, player_x, player_y, car_x, car_y, heading, player_clearance, car_clearance, car_along = best
        return {
            "player": {"x": round(player_x, 3), "y": round(player_y, 3)},
            "car": {"x": round(car_x, 3), "y": round(car_y, 3)},
            "heading_rad": round(heading, 6),
            "player_clearance_m": round(player_clearance, 2),
            "car_clearance_m": round(car_clearance, 2),
            "car_longitudinal_offset_m": round(car_along, 2),
            "source": "nearest drivable OSM road; side-parked car; building-safe spawn",
        }

    # Last resort: search open ground rather than placing the player inside a building.
    for radius in range(8, 51, 3):
        for step in range(72):
            angle = math.tau * step / 72.0
            player_point = (radius * math.cos(angle), radius * math.sin(angle))
            if _building_clearance(player_point, building_polygons) < 3.0:
                continue
            for heading in (0.0, math.pi * 0.5, math.pi, math.pi * 1.5):
                car_point = (
                    player_point[0] + math.cos(heading) * 6.0,
                    player_point[1] + math.sin(heading) * 6.0,
                )
                if _building_clearance(car_point, building_polygons) >= 1.8:
                    return {
                        "player": {"x": round(player_point[0], 3), "y": round(player_point[1], 3)},
                        "car": {"x": round(car_point[0], 3), "y": round(car_point[1], 3)},
                        "heading_rad": round(heading, 6),
                        "player_clearance_m": round(_building_clearance(player_point, building_polygons), 2),
                        "car_clearance_m": round(_building_clearance(car_point, building_polygons), 2),
                        "car_longitudinal_offset_m": 0.0,
                        "source": "safe open-ground fallback; no clear drivable-road spawn",
                    }
    return {
        "player": {"x": 20.0, "y": 30.0},
        "car": {"x": 26.0, "y": 30.0},
        "heading_rad": 0.0,
        "source": "last-resort fallback; open-ground search exhausted",
    }


def attach_major_pois(buildings: list[dict[str, Any]], pois: list[dict[str, Any]]) -> None:
    """Attach important named places to nearby OSM footprints for landmark facades."""
    priorities = {
        "university": 10, "mall": 10, "hospital": 9, "hotel": 8,
        "school": 7, "clinic": 7, "place_of_worship": 6, "events_venue": 6,
        "bakery": 5, "restaurant": 5, "fast_food": 5, "pharmacy": 5,
        "bureau_de_change": 5, "mobile_phone": 5, "internet_cafe": 5,
        "fuel": 5, "dentist": 5, "photo": 4, "convenience": 4,
    }
    used: set[int] = set()
    for poi in sorted(pois, key=lambda item: -priorities.get(str(item.get("kind", "")), 0)):
        kind = str(poi.get("kind", ""))
        if kind not in priorities:
            continue
        px, py = float(poi["x"]), float(poi["y"])
        candidates = sorted(
            (
                math.hypot(px - float(building["center"]["x"]), py - float(building["center"]["y"])),
                index,
                building,
            )
            for index, building in enumerate(buildings)
            if index not in used
        )
        if not candidates or candidates[0][0] > 25.0:
            continue
        _, index, building = candidates[0]
        used.add(index)
        building["poi"] = {
            "name": str(poi.get("name", "")),
            "kind": kind,
            "osm_id": int(poi.get("id", 0)),
        }
        if not building.get("name"):
            building["name"] = str(poi.get("name", ""))
        if building.get("height_source") == "estimated_from_footprint" and kind in {"university", "mall", "hospital", "hotel"}:
            minimum_levels = 5 if kind in {"university", "mall", "hospital"} else 4
            building["levels"] = max(int(building["levels"]), minimum_levels)
            building["height"] = round(float(building["levels"]) * 3.15, 2)

def convert_osm_payload(payload: dict[str, Any]) -> dict[str, Any]:
    elements = payload.get("elements", [])
    roads: list[dict[str, Any]] = []
    buildings: list[dict[str, Any]] = []
    pois: list[dict[str, Any]] = []

    for element in elements:
        if element.get("type") == "node":
            tags = element.get("tags", {})
            if not (tags.get("name") or tags.get("shop") or tags.get("amenity")
                    or tags.get("tourism") or tags.get("leisure")):
                continue
            point = _as_geo_point(element)
            if point is None or math.hypot(*point) > RADIUS_M:
                continue
            pois.append({
                "id": int(element.get("id", 0)),
                "name": str(tags.get("name", tags.get("shop", tags.get("amenity", "POI")))),
                "kind": str(tags.get("shop", tags.get("amenity", tags.get("tourism", tags.get("leisure", "place"))))),
                "x": round(point[0], 3),
                "y": round(point[1], 3),
                "tags": tags,
            })
            continue

        if element.get("type") != "way":
            continue
        tags = element.get("tags", {})
        geometry = element.get("geometry", [])
        points: list[tuple[float, float]] = []
        for item in geometry:
            point = _as_geo_point(item)
            if point is not None:
                points.append(point)
        if len(points) < 2:
            continue

        if tags.get("highway"):
            fragments = clip_polyline(points, RADIUS_M)
            if not fragments:
                continue
            roads.append({
                "id": int(element.get("id", 0)),
                "name": str(tags.get("name", "")),
                "highway": str(tags.get("highway", "road")),
                "width": round(road_width(tags), 2),
                "oneway": str(tags.get("oneway", "no")),
                "surface": str(tags.get("surface", "unknown")),
                "segments": [
                    [{"x": round(x, 3), "y": round(y, 3)} for x, y in fragment]
                    for fragment in fragments
                ],
                "tags": tags,
            })

        if tags.get("building") and len(points) >= 3:
            polygon = list(points)
            if distance(polygon[0], polygon[-1]) > 0.2:
                polygon.append(polygon[0])
            open_polygon = polygon[:-1]
            if len(open_polygon) < 3:
                continue
            cx, cy = polygon_centroid(open_polygon)
            if math.hypot(cx, cy) > RADIUS_M and not any(
                math.hypot(x, y) <= RADIUS_M for x, y in open_polygon
            ):
                continue
            if len(open_polygon) > 160:
                # Thin very dense rings while preserving the outer footprint.
                step = max(1, len(open_polygon) // 120)
                open_polygon = open_polygon[::step]
            area_m2 = polygon_area(open_polygon)
            way_id = int(element.get("id", 0))
            levels, height_source = estimate_levels(tags, area_m2, way_id)
            buildings.append({
                "id": way_id,
                "name": str(tags.get("name", "")),
                "building": str(tags.get("building", "yes")),
                "shop": str(tags.get("shop", "")),
                "amenity": str(tags.get("amenity", "")),
                "area_m2": round(area_m2, 2),
                "height": round(building_height(tags, levels), 2),
                "levels": levels,
                "height_source": height_source,
                "poi": {},
                "center": {"x": round(cx, 3), "y": round(cy, 3)},
                "polygon": [{"x": round(x, 3), "y": round(y, 3)} for x, y in open_polygon],
                "tags": tags,
            })

    attach_major_pois(buildings, pois)
    roads.sort(key=lambda item: (item["highway"], item["id"]))
    buildings.sort(key=lambda item: item["id"])
    pois.sort(key=lambda item: (item["kind"], item["id"]))
    return {
        "schema_version": 1,
        "map": "Al-Sunainah / Al-Nasser University, Sana'a, Yemen",
        "center": {"latitude": CENTER_LAT, "longitude": CENTER_LON, "osm_node": 6690293157},
        "radius_m": RADIUS_M,
        "units": "local metres; x=east, y=north; Godot world z=-y",
        "source": "OpenStreetMap",
        "license": "Open Database License (ODbL) 1.0",
        "attribution": "© OpenStreetMap contributors",
        "osm_base": payload.get("osm3s", {}).get("timestamp_osm_base", ""),
        "counts": {"roads": len(roads), "buildings": len(buildings), "pois": len(pois)},
        "roads": roads,
        "buildings": buildings,
        "spawn": choose_spawn(roads, buildings),
        "pois": pois,
    }


def build_query() -> str:
    lat = f"{CENTER_LAT:.5f}"
    lon = f"{CENTER_LON:.5f}"
    return (
        "[out:json][timeout:90];("
        f'way(around:{RADIUS_M:.0f},{lat},{lon})["highway"];'
        f'way(around:{RADIUS_M:.0f},{lat},{lon})["building"];'
        f'node(around:{RADIUS_M:.0f},{lat},{lon})["amenity"];'
        f'node(around:{RADIUS_M:.0f},{lat},{lon})["shop"];'
        f'node(around:{RADIUS_M:.0f},{lat},{lon})["tourism"];'
        f'node(around:{RADIUS_M:.0f},{lat},{lon})["leisure"];'
        ");out body geom;"
    )


def fetch_payload() -> dict[str, Any]:
    body = urllib.parse.urlencode({"data": build_query()}).encode("utf-8")
    last_error: Exception | None = None
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(3):
            request = urllib.request.Request(
                endpoint,
                data=body,
                headers={
                    "User-Agent": "CN-Open-World/0.2 (OSM local game map export)",
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=110) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload.get("elements"), list):
                    raise ValueError("Overpass response did not contain an elements array")
                return payload
            except (OSError, ValueError, json.JSONDecodeError, urllib.error.URLError) as exc:
                last_error = exc
                time.sleep(min(4 * (attempt + 1), 12))
    raise RuntimeError(f"All Overpass endpoints failed: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--input", type=Path, help="Convert a saved Overpass JSON response instead of fetching.")
    parser.add_argument("--require-real-data", action="store_true")
    args = parser.parse_args()

    if args.input:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        payload = fetch_payload()
    result = convert_osm_payload(payload)
    counts = result["counts"]
    if args.require_real_data and (counts["roads"] < 1 or counts["buildings"] < 1):
        raise RuntimeError(
            f"OSM extract incomplete: roads={counts['roads']}, buildings={counts['buildings']}"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"OSM map written: {args.output} | roads={counts['roads']} "
        f"buildings={counts['buildings']} pois={counts['pois']} "
        f"osm_base={result['osm_base'] or 'not supplied'}"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"map build failed: {exc}", file=sys.stderr)
        raise
