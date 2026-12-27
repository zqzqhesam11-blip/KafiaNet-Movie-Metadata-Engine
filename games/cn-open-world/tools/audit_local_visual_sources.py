#!/usr/bin/env python3
"""Audit researched local photo/video sources without inventing building matches.

A source-level place coordinate is only an area anchor. A building link is emitted
only for an individual frame with a verified camera GPS pose, heading and FOV.
Source images are never downloaded or packaged by this tool.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

EARTH_RADIUS_M = 6_371_008.8


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    value = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(value))


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def angle_delta(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def local_to_geo(center: dict[str, Any], east_m: float, north_m: float) -> tuple[float, float]:
    latitude = float(center["latitude"])
    longitude = float(center["longitude"])
    target_lat = latitude + math.degrees(north_m / EARTH_RADIUS_M)
    target_lon = longitude + math.degrees(
        east_m / (EARTH_RADIUS_M * math.cos(math.radians(latitude)))
    )
    return target_lat, target_lon


def _valid_coordinate(latitude: Any, longitude: Any) -> bool:
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return False
    return math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180


def validate_registry(registry: dict[str, Any]) -> None:
    if registry.get("schema_version") != 1:
        raise ValueError("visual source registry schema_version must be 1")
    sources = registry.get("sources")
    if not isinstance(sources, list):
        raise ValueError("visual source registry must contain a sources array")
    seen: set[str] = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("each source record must be an object")
        source_id = str(source.get("id", "")).strip()
        if not source_id or source_id in seen:
            raise ValueError(f"source id is blank or duplicated: {source_id!r}")
        seen.add(source_id)
        source_url = str(source.get("source_url", "")).strip()
        if source.get("private_upload") is True:
            if source_url:
                raise ValueError(f"{source_id}: private upload must not expose a public source_url")
            if source.get("building_assignment_allowed") is not False:
                raise ValueError(f"{source_id}: private upload cannot authorize building assignment")
            if source.get("frames", []) or source.get("reference_assets", []):
                raise ValueError(f"{source_id}: private upload must remain context-only without public frame assets")
        elif not source_url.startswith(("https://", "http://")):
            raise ValueError(f"{source_id}: source_url must be an HTTP(S) URL")
        photo_count = source.get("photo_count", 0)
        if not isinstance(photo_count, int) or photo_count < 0:
            raise ValueError(f"{source_id}: photo_count must be a non-negative integer")
        location = source.get("location")
        if location is not None and not isinstance(location, dict):
            raise ValueError(f"{source_id}: location must be an object or null")
        if isinstance(location, dict) and (
            "latitude" in location or "longitude" in location
        ):
            if not _valid_coordinate(location.get("latitude"), location.get("longitude")):
                raise ValueError(f"{source_id}: invalid location anchor coordinates")


def audit(map_data: dict[str, Any], registry: dict[str, Any]) -> dict[str, Any]:
    validate_registry(registry)
    center = map_data.get("center")
    if not isinstance(center, dict) or not _valid_coordinate(
        center.get("latitude"), center.get("longitude")
    ):
        raise ValueError("map data must include a valid center latitude/longitude")
    center_lat = float(center["latitude"])
    center_lon = float(center["longitude"])
    radius_m = float(map_data.get("radius_m", 0.0))
    if not math.isfinite(radius_m) or radius_m <= 0:
        raise ValueError("map data must include a positive radius_m")

    buildings = map_data.get("buildings", [])
    if not isinstance(buildings, list):
        raise ValueError("map buildings must be an array")

    matches: dict[str, list[dict[str, Any]]] = {}
    verified_frame_count = 0
    visually_triangulated_frame_count = 0
    source_summaries: list[dict[str, Any]] = []
    sources_with_anchors = 0
    context_only_sources = 0
    total_photo_assets = 0
    catalogued_visual_assets = 0
    photo_assets_without_verified_camera_pose = 0
    warnings: list[str] = []

    for source in registry["sources"]:
        source_id = str(source["id"])
        location = source.get("location") or {}
        anchor_distance = None
        anchor_in_aoi = None
        if "latitude" in location and "longitude" in location:
            sources_with_anchors += 1
            anchor_distance = haversine(
                center_lat, center_lon,
                float(location["latitude"]), float(location["longitude"])
            )
            anchor_in_aoi = anchor_distance <= radius_m

        reference_assets = source.get("reference_assets", [])
        if not isinstance(reference_assets, list):
            raise ValueError(f"{source_id}: reference_assets must be an array")
        catalogued_visual_assets += len(reference_assets)
        photo_assets_without_verified_camera_pose += sum(
            1 for asset in reference_assets
            if isinstance(asset, dict)
            and asset.get("asset_type") == "photo"
            and not (
                asset.get("camera_pose_verified") is True
                and asset.get("heading_verified") is True
                and _valid_coordinate(asset.get("latitude"), asset.get("longitude"))
            )
        )
        frames = source.get("frames", [])
        if not isinstance(frames, list):
            raise ValueError(f"{source_id}: frames must be an array")
        total_photo_assets += int(source.get("photo_count", 0))
        source_match_count = 0
        eligible_frame_count = 0

        for frame in frames:
            if not isinstance(frame, dict):
                continue
            pose_method = str(frame.get("pose_method", "gps_or_manually_verified"))
            pose_evidence = frame.get("pose_evidence", {})
            visual_pose_valid = True
            if pose_method == "visual_landmark_triangulation":
                try:
                    anchor_count = int(pose_evidence.get("anchor_count", 0))
                    rms_error = float(pose_evidence.get("rms_angular_error_degrees", float("inf")))
                    max_error = float(pose_evidence.get("max_angular_error_degrees", float("inf")))
                    anchor_refs = pose_evidence.get("anchor_refs", [])
                    visual_pose_valid = (
                        pose_evidence.get("method") == "visual_landmark_triangulation"
                        and pose_evidence.get("fit_status") == "accepted"
                        and pose_evidence.get("gps_metadata_used") is False
                        and anchor_count >= 4
                        and isinstance(anchor_refs, list)
                        and len(set(str(value) for value in anchor_refs)) >= 4
                        and math.isfinite(rms_error) and rms_error <= 2.5
                        and math.isfinite(max_error) and max_error <= 5.0
                    )
                except (AttributeError, TypeError, ValueError):
                    visual_pose_valid = False
            pose_verified = (
                source.get("building_assignment_allowed") is True
                and frame.get("camera_pose_verified") is True
                and frame.get("heading_verified") is True
                and _valid_coordinate(frame.get("latitude"), frame.get("longitude"))
                and visual_pose_valid
            )
            if not pose_verified:
                continue
            try:
                heading = float(frame["heading_degrees"]) % 360.0
                hfov = float(frame["horizontal_fov_degrees"])
            except (KeyError, TypeError, ValueError):
                continue
            if not math.isfinite(heading) or not math.isfinite(hfov) or not 1.0 <= hfov <= 360.0:
                continue
            eligible_frame_count += 1
            verified_frame_count += 1
            if frame.get("pose_method") == "visual_landmark_triangulation":
                visually_triangulated_frame_count += 1
            max_distance = float(frame.get("max_distance_m", 55.0))
            frame_id = str(frame.get("id", "frame"))
            for building in buildings:
                building_id = str(building.get("id", ""))
                point = building.get("center") or {}
                try:
                    east = float(point["x"])
                    north = float(point["y"])
                except (KeyError, TypeError, ValueError):
                    continue
                target_lat, target_lon = local_to_geo(center, east, north)
                distance_m = haversine(
                    float(frame["latitude"]), float(frame["longitude"]),
                    target_lat, target_lon
                )
                if distance_m > max_distance:
                    continue
                target_bearing = initial_bearing(
                    float(frame["latitude"]), float(frame["longitude"]),
                    target_lat, target_lon
                )
                delta = angle_delta(heading, target_bearing)
                if delta > (hfov / 2.0 + 8.0):
                    continue
                matches.setdefault(building_id, []).append({
                    "source_id": source_id,
                    "frame_id": frame_id,
                    "distance_m": round(distance_m, 1),
                    "heading_delta_degrees": round(delta, 1),
                    "image_url": str(frame.get("image_url", "")),
                    "rights_status": str(source.get("rights_status", "unreviewed"))
                })
                source_match_count += 1

        if source_match_count:
            status = "verified_frame_candidates"
        elif eligible_frame_count:
            status = "verified_camera_frames_no_building_in_view"
        elif anchor_distance is not None:
            status = "place_or_project_anchor_only_not_camera_gps"
        else:
            status = "neighborhood_context_only_no_camera_gps"
            context_only_sources += 1

        source_summaries.append({
            "id": source_id,
            "title": source.get("title", ""),
            "publisher": source.get("publisher", []),
            "media_type": source.get("media_type", ""),
            "published_date": source.get("published_date", ""),
            "source_url": source.get("source_url", ""),
            "image_url": source.get("image_url", ""),
            "page_number": source.get("page_number"),
            "photo_count": int(source.get("photo_count", 0)),
            "catalogued_visual_assets": len(reference_assets),
            "reference_assets": [
                {
                    "id": str(asset.get("id", "")),
                    "asset_type": str(asset.get("asset_type", "unknown")),
                    "page_number": asset.get("page_number"),
                    "pdf_page_index_zero_based": asset.get("pdf_page_index_zero_based"),
                    "caption": str(asset.get("caption", "")),
                    "visual_observations": str(asset.get("visual_observations", "")),
                    "reference_url": str(asset.get("reference_url", source.get("source_url", ""))),
                    "camera_pose_verified": asset.get("camera_pose_verified") is True,
                    "heading_verified": asset.get("heading_verified") is True,
                    "location_status": str(asset.get("location_status", "not_recorded")),
                    "building_assignment_allowed": asset.get("building_assignment_allowed") is True,
                }
                for asset in reference_assets if isinstance(asset, dict)
            ],
            "coverage_type": source.get("coverage_type", ""),
            "anchor_role": location.get("role", "none"),
            "anchor_distance_from_map_center_m": (
                round(anchor_distance, 1) if anchor_distance is not None else None
            ),
            "anchor_inside_map_aoi": anchor_in_aoi,
            "verified_camera_frames": eligible_frame_count,
            "candidate_building_links": source_match_count,
            "status": status,
            "rights_status": source.get("rights_status", "unreviewed"),
            "modeling_use": source.get("modeling_use", "")
        })
        if int(source.get("photo_count", 0)) > 0 and not eligible_frame_count:
            warnings.append(
                f"{source_id}: has photographs but no verified per-frame camera GPS/heading; "
                "kept as area/street context and not assigned to an individual building."
            )

    for building_id in matches:
        matches[building_id].sort(
            key=lambda item: (item["distance_m"], item["heading_delta_degrees"])
        )

    return {
        "schema_version": 1,
        "project": registry.get("project", ""),
        "reference_only": True,
        "map_center": {"latitude": center_lat, "longitude": center_lon},
        "map_radius_m": radius_m,
        "summary": {
            "registered_sources": len(source_summaries),
            "photo_assets_referenced": total_photo_assets,
            "catalogued_visual_assets": catalogued_visual_assets,
            "photo_assets_without_verified_camera_pose": photo_assets_without_verified_camera_pose,
            "sources_with_place_or_project_anchors": sources_with_anchors,
            "context_only_sources": context_only_sources,
            "verified_camera_frames": verified_frame_count,
            "visually_triangulated_frames": visually_triangulated_frame_count,
            "buildings_with_visual_frame_candidates": len(matches),
            "building_frame_links": sum(len(items) for items in matches.values()),
            "buildings_in_map": len(buildings)
        },
        "sources": source_summaries,
        "building_matches": matches,
        "warnings": warnings,
        "rights_note": (
            "URLs are source references only. No source image or video is downloaded, "
            "redistributed, or embedded in the APK by this audit. Obtain and record "
            "photo-specific permission/attribution before texture baking or redistribution."
        )
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--map", required=True, type=Path)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    map_data = json.loads(args.map.read_text(encoding="utf-8"))
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    report = audit(map_data, registry)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
