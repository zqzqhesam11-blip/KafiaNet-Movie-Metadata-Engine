import json
import math
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fetch_osm_map import convert_osm_payload, project, clip_segment_to_circle, estimate_levels


class OSMMapBuilderTests(unittest.TestCase):
    def test_center_projects_to_origin(self):
        self.assertAlmostEqual(project(15.35866, 44.17268)[0], 0.0, places=6)
        self.assertAlmostEqual(project(15.35866, 44.17268)[1], 0.0, places=6)

    def test_segment_is_clipped_to_250m_circle(self):
        clipped = clip_segment_to_circle((-400.0, 0.0), (400.0, 0.0), 250.0)
        self.assertIsNotNone(clipped)
        self.assertAlmostEqual(clipped[0][0], -250.0, places=4)
        self.assertAlmostEqual(clipped[1][0], 250.0, places=4)

    def test_missing_height_uses_footprint_estimate(self):
        levels, source = estimate_levels({}, 180.0, 31)
        self.assertGreaterEqual(levels, 3)
        self.assertEqual(source, "estimated_from_footprint")

    def test_real_roads_and_building_footprints_are_converted(self):
        def geo(east, north):
            lat = 15.35866 + math.degrees(north / 6371008.8)
            lon = 44.17268 + math.degrees(east / (6371008.8 * math.cos(math.radians(15.35866))))
            return {"lat": lat, "lon": lon}

        payload = {
            "osm3s": {"timestamp_osm_base": "2026-12-25T00:00:00Z"},
            "elements": [
                {
                    "type": "way", "id": 10, "tags": {"highway": "residential", "name": "test road"},
                    "geometry": [geo(-300, 0), geo(-30, 0), geo(80, 0), geo(300, 0)]
                },
                {
                    "type": "way", "id": 20,
                    "tags": {"building": "yes", "building:levels": "3", "name": "test building"},
                    "geometry": [geo(20, 20), geo(32, 20), geo(32, 34), geo(20, 34), geo(20, 20)]
                },
                {
                    "type": "node", "id": 30, **geo(40, 40),
                    "tags": {"amenity": "cafe", "name": "test cafe"}
                }
            ]
        }
        result = convert_osm_payload(payload)
        self.assertEqual(result["counts"]["roads"], 1)
        self.assertEqual(result["counts"]["buildings"], 1)
        self.assertEqual(result["counts"]["pois"], 1)
        self.assertAlmostEqual(result["roads"][0]["segments"][0][0]["x"], -250.0, places=2)
        self.assertAlmostEqual(result["buildings"][0]["height"], 9.45, places=2)
        self.assertEqual(result["pois"][0]["name"], "test cafe")
        self.assertEqual(result["buildings"][0]["levels"], 3)
        self.assertEqual(result["buildings"][0]["height_source"], "osm_building_levels")


if __name__ == "__main__":
    unittest.main()
