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
