#!/usr/bin/env python3
"""Convert the Al-Sunaynah ESMP survey schedule using a provisional UTM CRS.

The ESMP page shows Easting/Northing values but not the zone/datum. EPSG:32638
is a hypothesis checked against the report's WGS84 project coordinate, not a
confirmed survey CRS. Output points are survey controls, not camera poses.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
from typing import Any

EARTH = 6_371_008.8


def utm_to_latlon(easting: float, northing: float, zone: int = 38) -> tuple[float, float]:
    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    ep2 = e2 / (1.0 - e2)
    k0 = 0.9996
    x = easting - 500000.0
    y = northing
    lon0 = math.radians(zone * 6 - 183)
    m = y / k0
    mu = m / (a * (1.0 - e2 / 4.0 - 3.0 * e2**2 / 64.0 - 5.0 * e2**3 / 256.0))
    e1 = (1.0 - math.sqrt(1.0 - e2)) / (1.0 + math.sqrt(1.0 - e2))
    j1 = 3.0 * e1 / 2.0 - 27.0 * e1**3 / 32.0
    j2 = 21.0 * e1**2 / 16.0 - 55.0 * e1**4 / 32.0
    j3 = 151.0 * e1**3 / 96.0
    j4 = 1097.0 * e1**4 / 512.0
    fp = mu + j1 * math.sin(2*mu) + j2 * math.sin(4*mu) + j3 * math.sin(6*mu) + j4 * math.sin(8*mu)
    s, c, t = math.sin(fp), math.cos(fp), math.tan(fp)
    n1 = a / math.sqrt(1.0 - e2 * s**2)
    r1 = a * (1.0 - e2) / (1.0 - e2 * s**2)**1.5
    c1 = ep2 * c**2
    t1 = t**2
    d = x / (n1 * k0)
    lat = fp - (n1*t/r1) * (
        d**2/2.0
        - (5.0 + 3.0*t1 + 10.0*c1 - 4.0*c1**2 - 9.0*ep2)*d**4/24.0
        + (61.0 + 90.0*t1 + 298.0*c1 + 45.0*t1**2 - 252.0*ep2 - 3.0*c1**2)*d**6/720.0
    )
    lon = lon0 + (
        d - (1.0 + 2.0*t1 + c1)*d**3/6.0
        + (5.0 - 2.0*c1 + 28.0*t1 - 3.0*c1**2 + 8.0*ep2 + 24.0*t1**2)*d**5/120.0
    ) / c
    return math.degrees(lat), math.degrees(lon)


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2-lat1), math.radians(lon2-lon1)
    q = math.sin(dp/2.0)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2.0)**2
    return 2.0 * EARTH * math.asin(math.sqrt(q))


def convert_control_points(index: dict[str, Any], config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    observations = index.get("observations")
    if not isinstance(observations, list):
        raise ValueError("observations must be an array")
    aerial = next((o for o in observations if isinstance(o, dict) and o.get("id") == "unops-al-fateh-aerial-plan-p15"), None)
    if aerial is None:
        raise ValueError("Al-Fateh aerial-plan observation is missing")
    schedule = aerial.get("survey_control_points")
    if not isinstance(schedule, dict):
        raise ValueError("survey_control_points block is missing")
    crs = schedule.get("coordinate_reference", {})
    if crs.get("crs_hypothesis") != "EPSG:32638":
        raise ValueError("unsupported or missing CRS hypothesis")
    points = schedule.get("points")
    if not isinstance(points, list) or len(points) != 12:
        raise ValueError("expected exactly 12 published control rows")
    anchor = schedule["validation_anchor"]
    anchor_lat, anchor_lon = float(anchor["latitude"]), float(anchor["longitude"])
    center_lat, center_lon = float(config["center_latitude"]), float(config["center_longitude"])
    radius = float(config["radius_m"])
    if radius <= 0:
        raise ValueError("map radius must be positive")

    seen = set()
    features, rows = [], []
    for raw in points:
        row = int(raw["row_number"])
        if row in seen:
            raise ValueError(f"duplicate table row {row}")
        seen.add(row)
        east, north, elev = float(raw["easting_m"]), float(raw["northing_m"]), float(raw["elevation_m"])
        if not all(math.isfinite(v) for v in (east, north, elev)):
            raise ValueError(f"non-finite source coordinate in row {row}")
        lat, lon = utm_to_latlon(east, north, 38)
        d_center = haversine(center_lat, center_lon, lat, lon)
        d_anchor = haversine(anchor_lat, anchor_lon, lat, lon)
        point_id = str(raw["point_id_raw"])
        properties = {
            "row_number": row,
            "point_id_raw": point_id,
            "easting_m": east,
            "northing_m": north,
            "elevation_m": elev,
            "crs_hypothesis": "EPSG:32638",
            "crs_status": "inferred_pending_source_confirmation",
            "distance_from_map_center_m": round(d_center, 2),
            "distance_from_project_anchor_m": round(d_anchor, 2),
            "inside_map_radius": d_center <= radius,
            "camera_position": False,
            "building_match": False,
        }
        features.append({
            "type": "Feature",
            "id": f"esmp-control-row-{row:02d}",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": properties,
        })
        rows.append({
            "row_number": row,
            "point_id_raw": point_id,
            "latitude": lat,
            "longitude": lon,
            "distance_from_map_center_m": d_center,
            "distance_from_project_anchor_m": d_anchor,
            "inside_map_radius": d_center <= radius,
        })

    nearest = min(r["distance_from_project_anchor_m"] for r in rows)
    farthest = max(r["distance_from_map_center_m"] for r in rows)
    inside = sum(1 for r in rows if r["inside_map_radius"])
    summary = {
        "survey_control_points": len(rows),
        "inside_map_radius": inside,
        "outside_map_radius": len(rows)-inside,
        "map_radius_m": radius,
        "nearest_control_to_published_project_coordinate_m": round(nearest, 2),
        "farthest_control_from_map_center_m": round(farthest, 2),
        "crs_hypothesis": "EPSG:32638",
        "crs_status": "inferred_not_explicitly_labelled_in_source_table",
        "aerial_raster_registered_to_pixels": False,
        "building_facade_matches": 0,
    }
    geojson = {
        "type": "FeatureCollection",
        "name": "Al-Sunaynah ESMP survey-control candidates",
        "description": "Candidate WGS84 controls derived under provisional EPSG:32638; not camera positions and not a georeferenced aerial raster.",
        "features": features,
    }
    report = {
        "schema_version": 1,
        "summary": summary,
        "points": rows,
        "limitations": [
            "The schedule does not state the UTM zone or datum.",
            "EPSG:32638 is a provisional hypothesis supported only by consistency with the published project coordinate.",
            "Control-point pixel coordinates have not been measured on the aerial plan.",
            "The points are not camera locations or individual building facade matches.",
            "The vertical datum is not specified."
        ],
    }
    return geojson, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", required=True, type=Path)
    parser.add_argument("--map-config", required=True, type=Path)
    parser.add_argument("--geojson-output", required=True, type=Path)
    parser.add_argument("--report-output", required=True, type=Path)
    args = parser.parse_args()
    index = json.loads(args.observations.read_text(encoding="utf-8"))
    config = json.loads(args.map_config.read_text(encoding="utf-8"))
    geojson, report = convert_control_points(index, config)
    args.geojson_output.parent.mkdir(parents=True, exist_ok=True)
    args.report_output.parent.mkdir(parents=True, exist_ok=True)
    args.geojson_output.write_text(json.dumps(geojson, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.report_output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
