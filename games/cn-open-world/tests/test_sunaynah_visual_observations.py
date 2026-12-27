import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from audit_sunaynah_visual_observations import validate


class SunaynahVisualObservationTests(unittest.TestCase):
    def setUp(self):
        self.registry = {
            "schema_version": 1,
            "sources": [
                {"id": "report-photos", "source_url": "https://example.org/report.pdf"},
                {"id": "route-video", "source_url": "https://www.youtube.com/watch?v=example"},
            ],
        }
        self.index = {
            "schema_version": 1,
            "project": "test",
            "observations": [
                {
                    "id": "photo-01",
                    "source_id": "report-photos",
                    "media_reference": {
                        "kind": "pdf_embedded_photo",
                        "pdf_page_index_zero_based": 4,
                        "printed_page_number": 5,
                        "item_index": 1,
                    },
                    "camera_pose_verified": False,
                    "building_assignment_allowed": False,
                    "building_refs": [],
                    "visible_evidence": ["Street-facing facade is visible."],
                    "not_proven": ["No individual OSM building is identified."],
                }
            ],
            "pending_video_reviews": [
                {
                    "id": "video-01",
                    "source_id": "route-video",
                    "source_url": "https://www.youtube.com/watch?v=example",
                    "status": "not_extracted",
                    "reason": "Frame positions have not been reviewed.",
                }
            ],
        }

    def test_context_photo_is_reported_without_building_assignment(self):
        report = validate(self.index, self.registry)
        self.assertEqual(report["summary"]["documented_observations"], 1)
        self.assertEqual(report["summary"]["photo_observations"], 1)
        self.assertEqual(report["summary"]["building_specific_observations"], 0)
        self.assertEqual(report["summary"]["pending_video_reviews"], 1)
        self.assertEqual(report["observations"][0]["building_refs"], [])

    def test_private_upload_archive_is_counted_but_never_assigned_to_a_building(self):
        self.registry["sources"].append({"id": "private-upload"})
        self.index["observations"].append({
            "id": "private-photo-pack",
            "source_id": "private-upload",
            "media_reference": {"kind": "user_upload_archive", "archive_filename": "555.rar", "image_count": 7},
            "camera_pose_verified": False,
            "building_assignment_allowed": False,
            "building_refs": [],
            "visible_evidence": ["A pale tower and arched street facade are visible."],
            "not_proven": ["No camera pose or individual building match is verified."],
        })
        report = validate(self.index, self.registry)
        self.assertEqual(report["summary"]["building_specific_observations"], 0)
        self.assertEqual(report["summary"]["user_uploaded_photos"], 7)

    def test_unknown_source_is_rejected(self):
        self.index["observations"][0]["source_id"] = "not-in-registry"
        with self.assertRaisesRegex(ValueError, "unknown source_id"):
            validate(self.index, self.registry)

    def test_context_photo_cannot_claim_a_building_match(self):
        self.index["observations"][0]["building_refs"] = ["way/12345"]
        with self.assertRaisesRegex(ValueError, "must not contain building_refs"):
            validate(self.index, self.registry)

    def test_context_photo_cannot_claim_verified_camera_pose(self):
        self.index["observations"][0]["camera_pose_verified"] = True
        with self.assertRaisesRegex(ValueError, "cannot claim a verified camera pose"):
            validate(self.index, self.registry)


if __name__ == "__main__":
    unittest.main()
