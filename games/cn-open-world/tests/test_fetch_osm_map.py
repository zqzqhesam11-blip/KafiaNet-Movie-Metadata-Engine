import json
import math
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from fetch_osm_map import convert_osm_payload, project, clip_segment_to_circle, estimate_levels, attach_major_pois, choose_spawn, _point_in_polygon, _building_clearance


class OSMMapBuilderTests(unittest.TestCase):
    def test_center_projects_to_origin(self):
        self.assertAlmostEqual(project(15.35866, 44.17268)[0], 0.0, places=6)
        self.assertAlmostEqual(project(15.35866, 44.17268)[1], 0.0, places=6)

    def test_segment_is_clipped_to_250m_circle(self):
        clipped = clip_segment_to_circle((-400.0, 0.0), (400.0, 0.0), 250.0)
        self.assertIsNotNone(clipped)
        self.assertAlmostEqual(clipped[0][0], -250.0, places=4)
        self.assertAlmostEqual(clipped[1][0], 250.0, places=4)

    def test_missing_height_is_marked_unverified_not_guessed(self):
        levels, source = estimate_levels({}, 180.0, 31)
        self.assertEqual(levels, 1)
        self.assertEqual(source, "unverified_single_storey_placeholder")


    def test_major_poi_is_attached_to_nearest_real_building(self):
        buildings = [{
            "id": 7,
            "center": {"x": 2.0, "y": 3.0},
            "levels": 1,
            "height": 3.0,
            "height_source": "unverified_single_storey_placeholder",
            "verification_status": "unverified_placeholder",
            "poi": {}
        }]
        pois = [{"id": 8, "name": "السنينة مول", "kind": "mall", "x": 5.0, "y": 4.0}]
        attach_major_pois(buildings, pois)
        self.assertEqual(buildings[0]["poi"]["name"], "السنينة مول")
        self.assertEqual(buildings[0]["levels"], 1)
        self.assertEqual(buildings[0]["height_source"], "unverified_single_storey_placeholder")
        self.assertEqual(buildings[0]["verification_status"], "unverified_placeholder")

    def test_spawn_avoids_building_footprints_near_the_map_center(self):
        roads = [
            {
                "id": 1, "highway": "residential", "width": 6.0,
                "segments": [[{"x": -20.0, "y": 0.0}, {"x": 20.0, "y": 0.0}]],
            },
            {
                "id": 2, "highway": "residential", "width": 6.0,
                "segments": [[{"x": -20.0, "y": 14.0}, {"x": 20.0, "y": 14.0}]],
            },
        ]
        buildings = [{
            "id": 99,
            "polygon": [
                {"x": -4.0, "y": -4.0},
                {"x": 4.0, "y": -4.0},
                {"x": 4.0, "y": 4.0},
                {"x": -4.0, "y": 4.0},
            ],
        }]

        spawn = choose_spawn(roads, buildings)
        player = (spawn["player"]["x"], spawn["player"]["y"])
        car = (spawn["car"]["x"], spawn["car"]["y"])
        polygon = [(p["x"], p["y"]) for p in buildings[0]["polygon"]]

        self.assertFalse(_point_in_polygon(player, polygon))
        self.assertFalse(_point_in_polygon(car, polygon))
        self.assertGreaterEqual(_building_clearance(player, [polygon]), 3.0)
        self.assertGreaterEqual(_building_clearance(car, [polygon]), 1.8)
        self.assertEqual(spawn["source"], "nearest drivable OSM road; side-parked car; building-safe spawn")
        heading = spawn["heading_rad"]
        tangent = (-math.sin(heading), math.cos(heading))
        dx, dy = car[0] - player[0], car[1] - player[1]
        longitudinal = dx * tangent[0] + dy * tangent[1]
        lateral = abs(dx * -tangent[1] + dy * tangent[0])
        self.assertLessEqual(abs(longitudinal), 2.1)
        self.assertGreaterEqual(lateral, 4.9)
        self.assertLessEqual(math.hypot(dx, dy), 8.1)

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
