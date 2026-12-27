#!/usr/bin/env python3
"""Validate itemized local visual observations without inventing building matches.

The index stores descriptions and source references only. A context photo is never
assigned to an OSM building; building-specific matching remains the responsibility
of the pose-verified frame audit.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any


ALLOWED_MEDIA_KINDS = {
    "pdf_aerial_site_plan",
    "pdf_embedded_photo",
    "external_photo",
    "user_upload_archive",
}


def validate(index: dict[str, Any], registry: dict[str, Any]) -> dict[str, Any]:
    if index.get("schema_version") != 1:
        raise ValueError("visual observation index schema_version must be 1")
    if registry.get("schema_version") != 1:
        raise ValueError("visual source registry schema_version must be 1")

    sources = registry.get("sources")
    if not isinstance(sources, list):
        raise ValueError("visual source registry must contain a sources array")
    source_ids = {
        str(source.get("id", "")).strip()
        for source in sources
        if isinstance(source, dict)
    }
    if not source_ids:
        raise ValueError("visual source registry contains no source IDs")

    observations = index.get("observations")
    if not isinstance(observations, list):
        raise ValueError("visual observation index must contain an observations array")

    seen: set[str] = set()
    observations_by_source: Counter[str] = Counter()
    media_counts: Counter[str] = Counter()

    for observation in observations:
        if not isinstance(observation, dict):
            raise ValueError("each visual observation must be an object")
        observation_id = str(observation.get("id", "")).strip()
        if not observation_id or observation_id in seen:
            raise ValueError(f"observation ID is blank or duplicated: {observation_id!r}")
        seen.add(observation_id)

        source_id = str(observation.get("source_id", "")).strip()
        if source_id not in source_ids:
            raise ValueError(f"{observation_id}: unknown source_id {source_id!r}")

        media = observation.get("media_reference")
        if not isinstance(media, dict) or media.get("kind") not in ALLOWED_MEDIA_KINDS:
            raise ValueError(f"{observation_id}: invalid media_reference kind")
        if media["kind"] == "external_photo" and not str(media.get("image_url", "")).startswith("https://"):
            raise ValueError(f"{observation_id}: external photo requires an HTTPS image_url")
        if media["kind"] == "user_upload_archive":
            if not str(media.get("archive_filename", "")).lower().endswith(".rar"):
                raise ValueError(f"{observation_id}: private upload archive requires a .rar filename")
            image_count = media.get("image_count")
            if not isinstance(image_count, int) or image_count < 1:
                raise ValueError(f"{observation_id}: private upload archive requires a positive image_count")
        if media["kind"] not in {"external_photo", "user_upload_archive"}:
            page = media.get("pdf_page_index_zero_based")
            if not isinstance(page, int) or page < 0:
                raise ValueError(f"{observation_id}: PDF reference requires a zero-based page index")

        visible = observation.get("visible_evidence")
        limits = observation.get("not_proven")
        if not isinstance(visible, list) or not visible or not all(isinstance(item, str) and item.strip() for item in visible):
            raise ValueError(f"{observation_id}: visible_evidence must be a non-empty string array")
        if not isinstance(limits, list) or not limits or not all(isinstance(item, str) and item.strip() for item in limits):
            raise ValueError(f"{observation_id}: not_proven must be a non-empty string array")

        # This index is deliberately context-only. Future verified frame-to-building
        # associations belong in registry.frames and must pass the pose-aware audit.
        if observation.get("camera_pose_verified") is not False:
            raise ValueError(f"{observation_id}: contextual observation cannot claim a verified camera pose")
        if observation.get("building_assignment_allowed") is not False:
            raise ValueError(f"{observation_id}: contextual observation cannot authorize building assignment")
        building_refs = observation.get("building_refs", [])
        if building_refs != []:
            raise ValueError(f"{observation_id}: context-only observations must not contain building_refs")

        observations_by_source[source_id] += 1
        media_counts[str(media["kind"])] += 1

    pending = index.get("pending_video_reviews", [])
    if not isinstance(pending, list):
        raise ValueError("pending_video_reviews must be an array")
    pending_ids: set[str] = set()
    for review in pending:
        if not isinstance(review, dict):
            raise ValueError("each pending video review must be an object")
        review_id = str(review.get("id", "")).strip()
        if not review_id or review_id in pending_ids or review_id in seen:
            raise ValueError(f"pending video review ID is blank or duplicated: {review_id!r}")
        pending_ids.add(review_id)
        source_id = str(review.get("source_id", "")).strip()
        if source_id not in source_ids:
            raise ValueError(f"{review_id}: unknown source_id {source_id!r}")
        if not str(review.get("source_url", "")).startswith("https://"):
            raise ValueError(f"{review_id}: source_url must be HTTPS")
        if review.get("status") != "not_extracted":
            raise ValueError(f"{review_id}: unexpected pending review status")
        if not str(review.get("reason", "")).strip():
            raise ValueError(f"{review_id}: reason is required")

    photo_count = media_counts["pdf_embedded_photo"] + media_counts["external_photo"]
    user_uploaded_photo_count = sum(
        int(item["media_reference"].get("image_count", 0))
        for item in observations
        if item.get("media_reference", {}).get("kind") == "user_upload_archive"
    )
    return {
        "schema_version": 1,
        "project": index.get("project", ""),
        "reference_only": True,
        "summary": {
            "documented_observations": len(observations),
            "photo_observations": photo_count,
            "user_uploaded_photos": user_uploaded_photo_count,
            "aerial_site_plans": media_counts["pdf_aerial_site_plan"],
            "registered_sources_used": len(observations_by_source),
            "pending_video_reviews": len(pending),
            "building_specific_observations": 0,
        },
        "observations_by_source": dict(sorted(observations_by_source.items())),
        "media_kind_counts": dict(sorted(media_counts.items())),
        "observations": observations,
        "pending_video_reviews": pending,
        "policy_note": (
            "No observation in this report is assigned to an individual building. "
            "A future building link requires a separately verified frame camera pose, "
            "heading, field of view and visible OSM footprint, plus rights review."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", required=True, type=Path)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    index = json.loads(args.observations.read_text(encoding="utf-8"))
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    report = validate(index, registry)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
