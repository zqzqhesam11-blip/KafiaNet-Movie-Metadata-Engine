import math
import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from solve_visual_camera_pose import solve


def projected_pixel(camera, landmark, width, hfov):
    dx = landmark[0] - camera[0]
    dy = landmark[1] - camera[1]
    bearing = math.degrees(math.atan2(dx, dy)) % 360.0
    relative = (bearing - camera[2] + 180.0) % 360.0 - 180.0
    normalized = math.tan(math.radians(relative)) / math.tan(math.radians(hfov) / 2.0)
    return (normalized + 1.0) * width / 2.0


class VisualCameraPoseTests(unittest.TestCase):
    def make_case(self, anchor_count=5):
        camera = (23.0, -17.0, 34.0)
        width, height, hfov = 3840, 2160, 100.0
        relative_angles = [-38.0, -20.0, -2.0, 17.0, 39.0][:anchor_count]
        anchors = []
        for index, relative in enumerate(relative_angles):
            bearing = math.radians(camera[2] + relative)
            distance = 105.0 + index * 17.0
            point = (
                camera[0] + math.sin(bearing) * distance,
                camera[1] + math.cos(bearing) * distance,
            )
            anchors.append({
                "id": f"landmark-{index + 1}",
                "osm_ref": f"way/{1000 + index}",
                "map_point": {"x": point[0], "y": point[1]},
                "pixel_x": projected_pixel(camera, point, width, hfov),
            })
        return camera, {
            "center": {"latitude": 15.35866, "longitude": 44.17268},
            "radius_m": 300.0,
            "buildings": [],
        }, {
            "camera": {
                "frame_id": "synthetic-street-frame",
                "image_width": width,
                "image_height": height,
                "horizontal_fov_degrees": hfov,
                "search_radius_m": 300.0,
            },
            "anchors": anchors,
        }

    def test_recovers_camera_pose_without_gps_from_four_or_more_landmarks(self):
        expected, map_data, observation = self.make_case()
        result = solve(map_data, observation)
        pose = result["camera_pose"]
        self.assertEqual(result["fit_status"], "accepted")
        self.assertTrue(result["camera_pose_verified"])
        self.assertFalse(result["pose_evidence"]["gps_metadata_used"])
        self.assertAlmostEqual(pose["east_m"], expected[0], delta=0.75)
        self.assertAlmostEqual(pose["north_m"], expected[1], delta=0.75)
        self.assertAlmostEqual(pose["heading_degrees"], expected[2], delta=0.75)
        self.assertLessEqual(result["pose_evidence"]["rms_angular_error_degrees"], 2.5)

    def test_three_anchors_are_provisional_not_verified(self):
        _, map_data, observation = self.make_case(anchor_count=3)
        result = solve(map_data, observation)
        self.assertEqual(result["fit_status"], "provisional")
        self.assertFalse(result["camera_pose_verified"])

    def test_rejects_nearly_collinear_map_landmarks(self):
        _, map_data, observation = self.make_case()
        observation["anchors"] = [
            {
                "id": f"line-{i}",
                "map_point": {"x": float(i * 15), "y": 80.0},
                "pixel_x": 900.0 + i * 250.0,
            }
            for i in range(4)
        ]
        with self.assertRaisesRegex(ValueError, "nearly collinear"):
            solve(map_data, observation)

    def test_rejects_invalid_horizontal_field_of_view(self):
        _, map_data, observation = self.make_case()
        observation["camera"]["horizontal_fov_degrees"] = 180.0
        with self.assertRaisesRegex(ValueError, "horizontal_fov"):
            solve(map_data, observation)


if __name__ == "__main__":
    unittest.main()
