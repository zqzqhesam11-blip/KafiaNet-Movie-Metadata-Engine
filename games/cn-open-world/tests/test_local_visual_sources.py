import math
import unittest

from audit_local_visual_sources import audit


CENTER = {"latitude": 15.35866, "longitude": 44.17268}


def local_to_geo(east_m, north_m):
    earth = 6_371_008.8
    lat = CENTER["latitude"] + math.degrees(north_m / earth)
    lon = CENTER["longitude"] + math.degrees(
        east_m / (earth * math.cos(math.radians(CENTER["latitude"])))
    )
    return lat, lon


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
        camera_lat, camera_lon = CENTER["latitude"], CENTER["longitude"]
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
                            "latitude": camera_lat,
                            "longitude": camera_lon,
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


if __name__ == "__main__":
    unittest.main()
