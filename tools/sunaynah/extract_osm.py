#!/usr/bin/env python3
"""Extract mapped Al-Sunaynah buildings and roads without inventing dimensions."""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

USER_AGENT = "KafiaNet-CNOpenWorld/0.1 (Al-Sunaynah map; OpenStreetMap attribution preserved)"
HEIGHT_RE = re.compile(r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*(m|meter|meters|metre|metres|ft|feet)?\s*$", re.I)


def parse_height(value: str | None) -> float | None:
    if not value:
        return None
    match = HEIGHT_RE.match(value)
    if not match:
        return None
    amount = float(match.group(1).replace(",", "."))
    unit = (match.group(2) or "m").lower()
    if unit in {"ft", "feet"}:
        amount *= 0.3048
    return round(amount, 3) if amount > 0 else None


def parse_levels(value: str | None) -> float | None:
    if not value:
        return None
    try:
        levels = float(value.replace(",", "."))
        return levels if levels > 0 else None
    except (AttributeError, ValueError):
        return None


def tile_bounds(south: float, west: float, north: float, east: float, step: float) -> Iterable[tuple[float, float, float, float]]:
    if step <= 0:
        raise ValueError("tile size must be greater than zero")
    lat = south
    while lat < north:
        tile_north = min(north, lat + step)
        lon = west
        while lon < east:
            tile_east = min(east, lon + step)
            yield lat, lon, tile_north, tile_east
            lon = tile_east
        lat = tile_north


def overpass_query(south: float, west: float, north: float, east: float) -> str:
    bbox = f"({south:.7f},{west:.7f},{north:.7f},{east:.7f})"
    return f"""[out:json][timeout:90];
(
  way["building"]{bbox};
  way["building:part"]{bbox};
  relation["building"]{bbox};
  way["highway"]{bbox};
);
out body geom;"""


def fetch_tile(query: str, endpoints: list[str], timeout: int) -> dict[str, Any]:
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_error: Exception | None = None
    # Public Overpass instances occasionally return 429/502/504 under load.
    # Retry all configured instances with bounded exponential backoff instead
    # of silently accepting an incomplete tile.
    for attempt in range(3):
        for endpoint in endpoints:
            request = urllib.request.Request(
                endpoint,
                data=body,
                headers={
                    "User-Agent": USER_AGENT,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    payload = response.read()
                result = json.loads(payload.decode("utf-8"))
                if not isinstance(result.get("elements"), list):
                    raise ValueError("Overpass response has no elements array")
                return result
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
                last_error = exc
        if attempt < 2:
            time.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"All configured Overpass retries failed after 3 rounds: {last_error}")


def way_coordinates(element: dict[str, Any]) -> list[list[float]]:
    return [
        [float(point["lon"]), float(point["lat"])]
        for point in element.get("geometry", [])
        if "lon" in point and "lat" in point
    ]


def closed_ring(coords: list[list[float]]) -> bool:
    return len(coords) >= 4 and coords[0] == coords[-1]


def properties(element: dict[str, Any]) -> dict[str, Any]:
    tags = element.get("tags") or {}
    height_m = parse_height(tags.get("height"))
    levels = parse_levels(tags.get("building:levels"))
    status = "height_tagged" if height_m is not None else (
        "levels_tagged" if levels is not None else "map_footprint_only"
    )
    osm_type = str(element.get("type", "way"))
    osm_id = int(element.get("id", 0))
    return {
        "osm_type": osm_type,
        "osm_id": osm_id,
        "osm_ref": f"{osm_type}/{osm_id}",
        "osm_url": f"https://www.openstreetmap.org/{osm_type}/{osm_id}",
        "tags": tags,
        "building": tags.get("building") or tags.get("building:part"),
        "building_levels": levels,
        "height_m": height_m,
        "height_source": "OSM height tag" if height_m is not None else None,
        "roof_shape": tags.get("roof:shape"),
        "roof_material": tags.get("roof:material"),
        "roof_colour": tags.get("roof:colour"),
        "building_material": tags.get("building:material"),
        "building_colour": tags.get("building:colour") or tags.get("colour"),
        "evidence_status": status,
    }


def building_feature(element: dict[str, Any]) -> dict[str, Any] | None:
    if element.get("type") == "way":
        coords = way_coordinates(element)
        if not closed_ring(coords):
            return None
        geometry = {"type": "Polygon", "coordinates": [coords]}
    elif element.get("type") == "relation":
        members = element.get("members") or []
        outer = [
            [
                [float(point["lon"]), float(point["lat"])]
                for point in member.get("geometry", [])
                if "lon" in point and "lat" in point
            ]
            for member in members
            if member.get("role") == "outer" and member.get("geometry")
        ]
        has_inner = any(member.get("role") == "inner" for member in members)
        if len(outer) != 1 or has_inner or not closed_ring(outer[0]):
            return None
        geometry = {"type": "Polygon", "coordinates": [outer[0]]}
    else:
        return None
    return {"type": "Feature", "geometry": geometry, "properties": properties(element)}


def road_feature(element: dict[str, Any]) -> dict[str, Any] | None:
    coords = way_coordinates(element)
    if len(coords) < 2:
        return None
    props = properties(element)
    tags = element.get("tags") or {}
    props.update({
        "highway": tags.get("highway"),
        "road_name": tags.get("name"),
        "road_width_tag": tags.get("width"),
        "surface": tags.get("surface"),
        "lanes": tags.get("lanes"),
    })
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords}, "properties": props}


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--tile-degrees", type=float, default=None)
    parser.add_argument("--request-delay", type=float, default=1.0)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--strict", action="store_true", help="exit non-zero if any Overpass tile fails")
    args = parser.parse_args()

    config = json.loads(args.config.read_text(encoding="utf-8"))
    bounds = config["reconstruction_zone"]["bbox_wgs84"]
    south, west = float(bounds["south"]), float(bounds["west"])
    north, east = float(bounds["north"]), float(bounds["east"])
    if not (south < north and west < east):
        raise SystemExit("Invalid bbox in area config")

    tile_size = float(args.tile_degrees or config.get("osm", {}).get("tile_degrees", 0.003))
    endpoints = list(config["osm"]["overpass_endpoints"])
    args.output_dir.mkdir(parents=True, exist_ok=True)

    elements: dict[tuple[str, int], dict[str, Any]] = {}
    tile_errors: list[str] = []
    tile_count = 0
    for tile in tile_bounds(south, west, north, east, tile_size):
        tile_count += 1
        try:
            result = fetch_tile(overpass_query(*tile), endpoints, args.timeout)
            for element in result["elements"]:
                key = (str(element.get("type")), int(element.get("id", 0)))
                elements[key] = element
        except Exception as exc:
            tile_errors.append(f"tile {tile}: {type(exc).__name__}: {exc}")
        if args.request_delay > 0:
            time.sleep(args.request_delay)

    if not elements:
        raise SystemExit("No OSM elements retrieved; inspect network access and the Overpass services.")

    ordered_elements = sorted(elements.values(), key=lambda item: (str(item.get("type", "")), int(item.get("id", 0))))
    write_json(args.output_dir / "source.osm.json", {
        "generator": "KafiaNet Al-Sunaynah OSM extraction",
        "attribution": config["osm"]["attribution"],
        "license": config["osm"]["license"],
        "bbox_wgs84": [south, west, north, east],
        "elements": ordered_elements,
    })

    buildings: list[dict[str, Any]] = []
    roads: list[dict[str, Any]] = []
    complex_relations_skipped = 0
    for element in ordered_elements:
        tags = element.get("tags") or {}
        if "building" in tags or "building:part" in tags:
            feature = building_feature(element)
            if feature is not None:
                buildings.append(feature)
            elif element.get("type") == "relation":
                complex_relations_skipped += 1
        if element.get("type") == "way" and "highway" in tags:
            feature = road_feature(element)
            if feature is not None:
                roads.append(feature)

    def feature_collection(name: str, features: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "type": "FeatureCollection",
            "name": name,
            "attribution": config["osm"]["attribution"],
            "license": config["osm"]["license"],
            "features": features,
        }

    write_json(args.output_dir / "buildings.geojson", feature_collection("Al-Sunaynah building footprints", buildings))
    write_json(args.output_dir / "roads.geojson", feature_collection("Al-Sunaynah road centre-lines", roads))

    inventory_fields = [
        "osm_ref", "osm_url", "building", "building_levels", "height_m",
        "height_source", "roof_shape", "building_material", "building_colour",
        "evidence_status",
    ]
    with (args.output_dir / "building_inventory.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=inventory_fields)
        writer.writeheader()
        for feature in buildings:
            props = feature["properties"]
            writer.writerow({field: props.get(field) for field in inventory_fields})

    height_count = sum(1 for feature in buildings if feature["properties"].get("height_m") is not None)
    levels_count = sum(1 for feature in buildings if feature["properties"].get("building_levels") is not None)
    report = {
        "zone_id": config["reconstruction_zone"]["id"],
        "bbox_wgs84": [south, west, north, east],
        "tiles_requested": tile_count,
        "osm_elements_retrieved": len(ordered_elements),
        "building_footprints_exported": len(buildings),
        "road_centre_lines_exported": len(roads),
        "buildings_with_explicit_height_tag": height_count,
        "buildings_with_levels_tag": levels_count,
        "buildings_without_height_or_levels": len(buildings) - sum(
            1 for feature in buildings
            if feature["properties"].get("height_m") is not None
            or feature["properties"].get("building_levels") is not None
        ),
        "complex_building_relations_skipped": complex_relations_skipped,
        "failed_tiles": tile_errors,
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "accuracy_policy": "No missing heights, floor counts, roof forms, widths or facade details are inferred.",
        "osm_attribution": config["osm"]["attribution"],
        "osm_license": config["osm"]["license"],
        "outputs": ["source.osm.json", "buildings.geojson", "roads.geojson", "building_inventory.csv", "quality_report.json"],
    }
    write_json(args.output_dir / "quality_report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if args.strict and tile_errors else 0


if __name__ == "__main__":
    sys.exit(main())

