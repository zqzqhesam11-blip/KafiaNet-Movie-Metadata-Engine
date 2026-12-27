import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_runtime_map_geometry import audit_map, point_segment_distance


class RuntimeMapGeometryAuditTests(unittest.TestCase):
    def sample_map(self):
        roads = []
        for index in range(10):
            roads.append({
                "id": index + 1,
                "segments": [[{"x": -30.0, "y": index * 2.0}, {"x": 30.0, "y": index * 2.0}]],
            })
        buildings = []
        for index in range(24):
            x = 20.0 + (index % 6) * 8.0
            y = -20.0 + (index // 6) * 8.0
            buildings.append({
                "id": index + 1,
                "center": {"x": x, "y": y},
                "polygon": [
                    {"x": x - 2, "y": y - 2},
                    {"x": x + 2, "y": y - 2},
                    {"x": x + 2, "y": y + 2},
                    {"x": x - 2, "y": y + 2},
                ],
            })
        return {
            "map": "test",
            "radius_m": 300.0,
            "units": "local metres; x=east, y=north; Godot world z=-y",
            "spawn": {"player": {"x": 0.0, "y": 0.0}},
            "roads": roads,
            "buildings": buildings,
        }

    def test_runtime_spawn_has_roads_and_buildings_within_250m(self):
        report = audit_map(self.sample_map())
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["buildings"], 24)
        self.assertEqual(report["coordinate_conversion"], "world=(east, elevation, -north)")

    def test_complete_building_footprint_may_extend_past_query_circle(self):
        data = self.sample_map()
        data["buildings"].append({
            "id": 900,
            "center": {"x": 309.5, "y": 0.0},
            "polygon": [
                {"x": 298.0, "y": -2.0},
                {"x": 322.7, "y": -2.0},
                {"x": 322.7, "y": 2.0},
                {"x": 298.0, "y": 2.0},
            ],
        })
        report = audit_map(data)
        self.assertEqual(report["buildings"], 25)
        self.assertAlmostEqual(report["max_building_center_radius_m"], 309.5, places=2)
        self.assertAlmostEqual(report["max_building_coordinate_radius_m"], 322.7, places=1)

    def test_building_centers_far_beyond_query_circle_are_rejected(self):
        data = self.sample_map()
        data["buildings"].append({
            "id": 901,
            "center": {"x": 350.0, "y": 0.0},
            "polygon": [
                {"x": 349.0, "y": -1.0},
                {"x": 351.0, "y": -1.0},
                {"x": 351.0, "y": 1.0},
                {"x": 349.0, "y": 1.0},
            ],
        })
        with self.assertRaises(ValueError):
            audit_map(data)

    def test_shifted_features_fail_when_spawn_is_outside_the_mapped_area(self):
        data = self.sample_map()
        data["spawn"]["player"] = {"x": 270.0, "y": 270.0}
        with self.assertRaises(ValueError):
            audit_map(data)

    def test_point_to_segment_distance_is_metric(self):
        self.assertAlmostEqual(
            point_segment_distance((0.0, 5.0), (-3.0, 0.0), (3.0, 0.0)),
            5.0,
            places=6,
        )


if __name__ == "__main__":
    unittest.main()
