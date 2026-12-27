import math
import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from audit_local_visual_sources import audit


CENTER = {"latitude": 15.35866, "longitude": 44.17268}


class LocalVisualSourceAuditTests(unittest.TestCase):
    def setUp(self):
        self.map_data = {
            "center": CENTER,
            "radius_m": 250,
            "buildings": [
                {"id": 101, "center": {"x": 0.0, "y": 20.0}},
                {"id": 202, "center": {"x": 20.0, "y": 0.0}},
            ],
        }

    def test_private_user_upload_can_be_catalogued_without_fabricating_a_public_url(self):
        registry = {
            "schema_version": 1,
            "project": "test",
            "sources": [
                {
                    "id": "private-upload",
                    "title": "Private photo archive",
                    "private_upload": True,
                    "photo_count": 7,
                    "building_assignment_allowed": False,
                    "rights_status": "private source; do not redistribute",
                    "modeling_use": "area context only",
                    "frames": [],
                }
            ],
        }
        report = audit(self.map_data, registry)
        self.assertEqual(report["summary"]["registered_sources"], 1)
        self.assertEqual(report["summary"]["building_frame_links"], 0)
        self.assertEqual(report["sources"][0]["source_url"], "")
        self.assertEqual(report["sources"][0]["status"], "neighborhood_context_only_no_camera_gps")

    def test_project_and_place_anchors_are_not_camera_positions(self):
        registry = {
            "schema_version": 1,
            "project": "test",
            "sources": [
                {
                    "id": "project-anchor",
                    "title": "Project point",
                    "source_url": "https://example.org/report.pdf",
                    "photo_count": 2,
                    "location": {
                        "latitude": CENTER["latitude"],
                        "longitude": CENTER["longitude"],
                        "role": "published_subproject_anchor_not_camera_position",
                    },
                    "building_assignment_allowed": False,
                    "frames": [],
                },
                {
                    "id": "context-only",
                    "title": "Neighborhood photo essay",
                    "source_url": "https://example.org/photos",
                    "photo_count": 8,
                    "location": {"role": "named_neighborhood_no_capture_gps"},
                    "building_assignment_allowed": False,
                    "frames": [],
                },
            ],
        }
        report = audit(self.map_data, registry)
        self.assertEqual(report["summary"]["registered_sources"], 2)
        self.assertEqual(report["summary"]["buildings_with_visual_frame_candidates"], 0)
        self.assertEqual(report["summary"]["building_frame_links"], 0)
        self.assertEqual(report["sources"][0]["status"], "place_or_project_anchor_only_not_camera_gps")
        self.assertEqual(report["sources"][1]["status"], "neighborhood_context_only_no_camera_gps")

    def test_verified_frame_matches_only_the_building_in_its_view(self):
        registry = {
            "schema_version": 1,
            "project": "test",
            "sources": [
                {
                    "id": "verified-camera-frame",
                    "title": "GPS frame",
                    "source_url": "https://example.org/video",
                    "photo_count": 1,
                    "building_assignment_allowed": True,
                    "rights_status": "permission still required before distribution",
                    "frames": [
                        {
                            "id": "frame-001",
                            "latitude": CENTER["latitude"],
                            "longitude": CENTER["longitude"],
                            "heading_degrees": 0.0,
                            "horizontal_fov_degrees": 70.0,
                            "camera_pose_verified": True,
                            "heading_verified": True,
                            "image_url": "https://example.org/frame-001.jpg",
                            "max_distance_m": 55.0,
                        }
                    ],
                }
            ],
        }
        report = audit(self.map_data, registry)
        self.assertEqual(set(report["building_matches"]), {"101"})
        self.assertEqual(report["building_matches"]["101"][0]["frame_id"], "frame-001")
        self.assertNotIn("202", report["building_matches"])
        self.assertEqual(report["summary"]["verified_camera_frames"], 1)


    def test_world_bank_project_photos_are_catalogued_but_not_assigned_to_buildings(self):
        registry = {
            "schema_version": 1,
            "project": "Al-Sunaynah",
            "sources": [
                {
                    "id": "worldbank-01-4-13411",
                    "title": "Two captioned project photos",
                    "source_url": "https://example.org/esmp.pdf#page=24",
                    "photo_count": 2,
                    "building_assignment_allowed": False,
                    "location": {
                        "latitude": CENTER["latitude"],
                        "longitude": CENTER["longitude"],
                        "role": "published_subproject_coordinate_not_camera_position",
                    },
                    "reference_assets": [
                        {
                            "id": "photo-01",
                            "asset_type": "photo",
                            "page_number": 24,
                            "camera_pose_verified": False,
                            "heading_verified": False,
                            "location_status": "project_corridor_caption_only_no_camera_gps",
                            "building_assignment_allowed": False,
                        },
                        {
                            "id": "photo-02",
                            "asset_type": "photo",
                            "page_number": 24,
                            "camera_pose_verified": False,
                            "heading_verified": False,
                            "location_status": "project_corridor_caption_only_no_camera_gps",
                            "building_assignment_allowed": False,
                        },
                        {
                            "id": "aerial-plan",
                            "asset_type": "aerial_plan",
                            "page_number": 15,
                            "camera_pose_applicable": False,
                            "location_status": "project_plan_with_survey_controls_not_camera_imagery",
                            "building_assignment_allowed": False,
                        },
                    ],
                    "frames": [],
                }
            ],
        }
        report = audit(self.map_data, registry)
        summary = report["summary"]
        self.assertEqual(summary["catalogued_visual_assets"], 3)
        self.assertEqual(summary["photo_assets_without_verified_camera_pose"], 2)
        self.assertEqual(summary["verified_camera_frames"], 0)
        self.assertEqual(summary["buildings_with_visual_frame_candidates"], 0)
        self.assertEqual(summary["building_frame_links"], 0)
        assets = report["sources"][0]["reference_assets"]
        self.assertEqual([asset["id"] for asset in assets], ["photo-01", "photo-02", "aerial-plan"])
        self.assertEqual(report["building_matches"], {})

    def test_frame_without_verified_heading_is_not_linked(self):
        registry = {
            "schema_version": 1,
            "project": "test",
            "sources": [
                {
                    "id": "unverified-heading",
                    "title": "GPS only",
                    "source_url": "https://example.org/video",
                    "photo_count": 1,
                    "building_assignment_allowed": True,
                    "frames": [
                        {
                            "id": "frame-002",
                            "latitude": CENTER["latitude"],
                            "longitude": CENTER["longitude"],
                            "heading_degrees": 0.0,
                            "horizontal_fov_degrees": 70.0,
                            "camera_pose_verified": True,
                            "heading_verified": False,
                        }
                    ],
                }
            ],
        }
        report = audit(self.map_data, registry)
        self.assertEqual(report["summary"]["building_frame_links"], 0)
        self.assertEqual(report["summary"]["verified_camera_frames"], 0)



    def test_visual_landmark_pose_is_eligible_without_exif_gps(self):
        registry = {
            "schema_version": 1,
            "project": "test",
            "sources": [
                {
                    "id": "private-user-photo-set",
                    "title": "Private local street photographs",
                    "source_url": "https://example.org/private-reference",
                    "photo_count": 1,
                    "building_assignment_allowed": True,
                    "rights_status": "private source; do not redistribute",
                    "frames": [
                        {
                            "id": "frame-resected-01",
                            "latitude": CENTER["latitude"],
                            "longitude": CENTER["longitude"],
                            "heading_degrees": 0.0,
                            "horizontal_fov_degrees": 80.0,
                            "camera_pose_verified": True,
                            "heading_verified": True,
                            "pose_method": "visual_landmark_triangulation",
                            "pose_evidence": {
                                "method": "visual_landmark_triangulation",
                                "fit_status": "accepted",
                                "gps_metadata_used": False,
                                "anchor_count": 4,
                                "anchor_refs": [
                                    "way/one", "way/two", "way/three", "way/four"
                                ],
                                "rms_angular_error_degrees": 1.1,
                                "max_angular_error_degrees": 2.4
                            },
                            "max_distance_m": 55.0
                        }
                    ]
                }
            ]
        }
        report = audit(self.map_data, registry)
        self.assertEqual(report["summary"]["verified_camera_frames"], 1)
        self.assertEqual(report["summary"]["visually_triangulated_frames"], 1)
        self.assertGreater(report["summary"]["building_frame_links"], 0)

    def test_rejects_visual_pose_with_poor_reprojection_error(self):
        registry = {
            "schema_version": 1,
            "project": "test",
            "sources": [
                {
                    "id": "bad-visual-fit",
                    "title": "Rejected visual fit",
                    "source_url": "https://example.org/private-reference",
                    "photo_count": 1,
                    "building_assignment_allowed": True,
                    "frames": [
                        {
                            "id": "frame-bad-fit",
                            "latitude": CENTER["latitude"],
                            "longitude": CENTER["longitude"],
                            "heading_degrees": 0.0,
                            "horizontal_fov_degrees": 80.0,
                            "camera_pose_verified": True,
                            "heading_verified": True,
                            "pose_method": "visual_landmark_triangulation",
                            "pose_evidence": {
                                "method": "visual_landmark_triangulation",
                                "fit_status": "accepted",
                                "gps_metadata_used": False,
                                "anchor_count": 4,
                                "anchor_refs": [
                                    "way/one", "way/two", "way/three", "way/four"
                                ],
                                "rms_angular_error_degrees": 8.0,
                                "max_angular_error_degrees": 11.0
                            }
                        }
                    ]
                }
            ]
        }
        report = audit(self.map_data, registry)
        self.assertEqual(report["summary"]["verified_camera_frames"], 0)
        self.assertEqual(report["summary"]["building_frame_links"], 0)


if __name__ == "__main__":
    unittest.main()
