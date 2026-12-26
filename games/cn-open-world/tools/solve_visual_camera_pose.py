#!/usr/bin/env python3
"""Estimate a street-photo camera pose from visible mapped landmarks (no GPS).

The solver performs a deterministic 2D camera resection in the local east/north
OSM grid. Each anchor is a manually identified OSM point and its horizontal
pixel coordinate in the source image. A pose is accepted only when at least
four spatially distributed anchors produce a low angular reprojection error.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
from pathlib import Path
from typing import Any

EARTH_RADIUS_M = 6_371_008.8


def wrap_degrees(value: float) -> float:
    return (value + 180.0) % 360.0 - 180.0


def pixel_to_angle(pixel_x: float, image_width: int, hfov_degrees: float) -> float:
    """Convert a horizontal image coordinate to a camera-relative ray angle."""
    normalized = (2.0 * pixel_x / image_width) - 1.0
    half_fov_tangent = math.tan(math.radians(hfov_degrees) / 2.0)
    return math.degrees(math.atan(normalized * half_fov_tangent))


def _building_point(building: dict[str, Any]) -> tuple[float, float]:
    center = building.get("center")
    if isinstance(center, dict) and "x" in center and "y" in center:
        return float(center["x"]), float(center["y"])
    polygon = building.get("polygon", [])
    if isinstance(polygon, list) and len(polygon) >= 3:
        points = [(float(p["x"]), float(p["y"])) for p in polygon]
        area2 = cx = cy = 0.0
        for a, b in zip(points, points[1:] + points[:1]):
            cross = a[0] * b[1] - b[0] * a[1]
            area2 += cross
            cx += (a[0] + b[0]) * cross
            cy += (a[1] + b[1]) * cross
        if abs(area2) > 1e-8:
            return cx / (3.0 * area2), cy / (3.0 * area2)
        return (
            sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points),
        )
    raise ValueError(f"building {building.get('id')!r} has no usable center or polygon")


def resolve_anchors(
    observation: dict[str, Any], map_data: dict[str, Any]
) -> list[dict[str, Any]]:
    camera = observation.get("camera")
    if not isinstance(camera, dict):
        raise ValueError("observation.camera must be an object")
    try:
        width = int(camera["image_width"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("camera.image_width must be a positive integer") from exc
    if width < 16:
        raise ValueError("camera.image_width must be at least 16 pixels")

    by_id = {str(item.get("id", "")): item for item in map_data.get("buildings", [])}
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    anchors = observation.get("anchors")
    if not isinstance(anchors, list):
        raise ValueError("observation.anchors must be an array")

    for item in anchors:
        if not isinstance(item, dict):
            raise ValueError("each anchor must be an object")
        anchor_id = str(item.get("id", "")).strip()
        if not anchor_id or anchor_id in seen:
            raise ValueError(f"anchor ID is blank or duplicated: {anchor_id!r}")
        seen.add(anchor_id)
        pixel_x = float(item.get("pixel_x", -1.0))
        if not 0.0 <= pixel_x <= width:
            raise ValueError(f"{anchor_id}: pixel_x must be between 0 and image_width")

        point = item.get("map_point")
        building_id = str(item.get("building_id", "")).strip()
        if isinstance(point, dict) and "x" in point and "y" in point:
            east, north = float(point["x"]), float(point["y"])
            anchor_ref = str(item.get("osm_ref", building_id or anchor_id))
            point_method = "explicit_local_map_point"
        elif building_id and building_id in by_id:
            east, north = _building_point(by_id[building_id])
            anchor_ref = str(item.get("osm_ref", f"building/{building_id}"))
            point_method = "mapped_building_center"
        else:
            raise ValueError(
                f"{anchor_id}: provide map_point (local east/north metres) "
                "or a building_id present in map_data.buildings"
            )
        weight = float(item.get("weight", 1.0))
        if not math.isfinite(weight) or not 0.05 <= weight <= 20.0:
            raise ValueError(f"{anchor_id}: weight must be between 0.05 and 20")
        resolved.append({
            "id": anchor_id,
            "osm_ref": anchor_ref,
            "pixel_x": pixel_x,
            "east_m": east,
            "north_m": north,
            "weight": weight,
            "point_method": point_method,
        })

    if len(resolved) < 3:
        raise ValueError("at least three independent visible landmarks are required")
    unique_points = {
        (round(item["east_m"], 3), round(item["north_m"], 3)) for item in resolved
    }
    if len(unique_points) < 3:
        raise ValueError("anchors must identify at least three different map points")
    return resolved


def _evaluate(
    east: float,
    north: float,
    anchors: list[dict[str, Any]],
    width: int,
    hfov: float,
) -> tuple[float, float, list[float]]:
    heading_targets: list[tuple[float, float]] = []
    for anchor in anchors:
        dx = anchor["east_m"] - east
        dy = anchor["north_m"] - north
        if math.hypot(dx, dy) < 1.0:
            return float("inf"), 0.0, []
        bearing = math.degrees(math.atan2(dx, dy)) % 360.0
        alpha = pixel_to_angle(anchor["pixel_x"], width, hfov)
        heading_targets.append((bearing - alpha, anchor["weight"]))

    sin_sum = sum(math.sin(math.radians(value)) * weight for value, weight in heading_targets)
    cos_sum = sum(math.cos(math.radians(value)) * weight for value, weight in heading_targets)
    if abs(sin_sum) + abs(cos_sum) < 1e-12:
        return float("inf"), 0.0, []
    heading = math.degrees(math.atan2(sin_sum, cos_sum)) % 360.0
    errors: list[float] = []
    weighted_square_sum = 0.0
    weight_sum = 0.0
    for anchor in anchors:
        dx = anchor["east_m"] - east
        dy = anchor["north_m"] - north
        bearing = math.degrees(math.atan2(dx, dy)) % 360.0
        alpha = pixel_to_angle(anchor["pixel_x"], width, hfov)
        error = wrap_degrees(bearing - heading - alpha)
        errors.append(error)
        weighted_square_sum += anchor["weight"] * error * error
        weight_sum += anchor["weight"]
    return weighted_square_sum / max(weight_sum, 1e-9), heading, errors


def _scan(
    anchors: list[dict[str, Any]],
    width: int,
    hfov: float,
    radius: float,
    center_east: float,
    center_north: float,
    half_extent: float,
    step: float,
    global_scan: bool,
) -> tuple[float, float, float, float, list[float]]:
    if global_scan:
        min_east = min_north = -radius
        max_east = max_north = radius
    else:
        min_east = center_east - half_extent
        max_east = center_east + half_extent
        min_north = center_north - half_extent
        max_north = center_north + half_extent

    best: tuple[float, float, float, float, list[float]] | None = None
    count_e = int(math.ceil((max_east - min_east) / step))
    count_n = int(math.ceil((max_north - min_north) / step))
    for ix in range(count_e + 1):
        east = min_east + ix * step
        for iy in range(count_n + 1):
            north = min_north + iy * step
            if math.hypot(east, north) > radius:
                continue
            cost, heading, errors = _evaluate(east, north, anchors, width, hfov)
            if best is None or cost < best[0]:
                best = (cost, east, north, heading, errors)
    if best is None:
        raise ValueError("no camera candidates inside the configured search radius")
    return best


def _anchor_spread_area(anchors: list[dict[str, Any]]) -> float:
    best = 0.0
    points = [(a["east_m"], a["north_m"]) for a in anchors]
    for a, b, c in itertools.combinations(points, 3):
        area2 = abs(
            (b[0] - a[0]) * (c[1] - a[1])
            - (b[1] - a[1]) * (c[0] - a[0])
        )
        best = max(best, area2 * 0.5)
    return best


def solve(map_data: dict[str, Any], observation: dict[str, Any]) -> dict[str, Any]:
    """Return a GPS-independent pose estimate and its auditable residuals."""
    camera = observation.get("camera", {})
    width = int(camera.get("image_width", 0))
    height = int(camera.get("image_height", 0))
    hfov = float(camera.get("horizontal_fov_degrees", 0.0))
    if height < 16:
        raise ValueError("camera.image_height must be at least 16 pixels")
    if not math.isfinite(hfov) or not 5.0 <= hfov <= 150.0:
        raise ValueError("horizontal_fov_degrees must be between 5 and 150")
    center = map_data.get("center")
    if not isinstance(center, dict):
        raise ValueError("map_data.center must contain latitude and longitude")
    center_lat = float(center["latitude"])
    center_lon = float(center["longitude"])
    if not -90.0 <= center_lat <= 90.0 or not -180.0 <= center_lon <= 180.0:
        raise ValueError("map center coordinates are invalid")

    anchors = resolve_anchors(observation, map_data)
    radius = float(camera.get("search_radius_m", float(map_data.get("radius_m", 300.0)) + 25.0))
    if not math.isfinite(radius) or not 20.0 <= radius <= 1500.0:
        raise ValueError("search_radius_m must be between 20 and 1500 metres")
    spread_area = _anchor_spread_area(anchors)
    if spread_area < 12.0:
        raise ValueError("landmarks are nearly collinear; add anchors across the street view")
    pixel_angles = [pixel_to_angle(a["pixel_x"], width, hfov) for a in anchors]
    angular_span = max(pixel_angles) - min(pixel_angles)

    step = max(radius / 30.0, 4.0)
    best = _scan(anchors, width, hfov, radius, 0.0, 0.0, radius, step, True)
    for _ in range(5):
        step /= 4.0
        best = _scan(
            anchors, width, hfov, radius,
            best[1], best[2], step * 2.1, step, False
        )

    _, east, north, heading, errors = best
    weights = [a["weight"] for a in anchors]
    rms = math.sqrt(
        sum(weight * error * error for weight, error in zip(weights, errors))
        / sum(weights)
    )
    max_error = max(abs(error) for error in errors)
    accepted = (
        len(anchors) >= 4 and angular_span >= 18.0 and spread_area >= 30.0
        and rms <= 2.5 and max_error <= 5.0
    )
    provisional = (
        len(anchors) >= 3 and angular_span >= 10.0 and spread_area >= 12.0
        and rms <= 5.0 and max_error <= 10.0
    )
    fit_status = "accepted" if accepted else ("provisional" if provisional else "rejected")

    latitude = center_lat + math.degrees(north / EARTH_RADIUS_M)
    longitude = center_lon + math.degrees(
        east / (EARTH_RADIUS_M * math.cos(math.radians(center_lat)))
    )
    anchor_results = [
        {
            "id": anchor["id"],
            "osm_ref": anchor["osm_ref"],
            "point_method": anchor["point_method"],
            "pixel_x": anchor["pixel_x"],
            "angular_error_degrees": round(error, 4),
        }
        for anchor, error in zip(anchors, errors)
    ]
    evidence = {
        "method": "visual_landmark_triangulation",
        "fit_status": fit_status,
        "anchor_count": len(anchors),
        "anchor_refs": [a["osm_ref"] for a in anchors],
        "anchor_spread_area_m2": round(spread_area, 2),
        "anchor_pixel_angular_span_degrees": round(angular_span, 3),
        "rms_angular_error_degrees": round(rms, 4),
        "max_angular_error_degrees": round(max_error, 4),
        "camera_position_search_radius_m": radius,
        "gps_metadata_used": False,
        "anchors": anchor_results,
    }
    return {
        "schema_version": 1,
        "frame_id": str(camera.get("frame_id", "unlabelled-frame")),
        "pose_method": "visual_landmark_triangulation",
        "camera_pose_verified": accepted,
        "heading_verified": accepted,
        "fit_status": fit_status,
        "camera_pose": {
            "latitude": round(latitude, 8),
            "longitude": round(longitude, 8),
            "east_m": round(east, 3),
            "north_m": round(north, 3),
            "heading_degrees": round(heading, 3),
            "horizontal_fov_degrees": hfov,
        },
        "pose_evidence": evidence,
        "policy_note": (
            "This pose is solved from manually identified map landmarks and image "
            "pixels. It is not EXIF GPS. Use it for building-view matching only "
            "when fit_status is accepted; otherwise add better-spread anchors."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", required=True, type=Path)
    parser.add_argument("--observation", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    map_data = json.loads(args.map.read_text(encoding="utf-8"))
    observation = json.loads(args.observation.read_text(encoding="utf-8"))
    result = solve(map_data, observation)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "frame_id": result["frame_id"],
        "fit_status": result["fit_status"],
        "camera_pose_verified": result["camera_pose_verified"],
        "camera_pose": result["camera_pose"],
        "pose_evidence": result["pose_evidence"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
