import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
SCRIPT = TOOLS / "enrich_overture.py"


def geo_point(east, north):
    lat = 15.35866 + north / 111195.08
    lon = 44.17268 + east / (111195.08 * math.cos(math.radians(15.35866)))
    return [lon, lat]


def feature(fid, coords, props):
    return {
        "type": "Feature",
        "id": fid,
        "geometry": {"type": "Polygon", "coordinates": [coords]},
        "properties": props,
    }


class OvertureEnrichmentTests(unittest.TestCase):
    def _run_enrichment(self, data, buildings, parts):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            map_path = root / "map_features.json"
            buildings_path = root / "overture_building.geojson"
            parts_path = root / "overture_building_part.geojson"
            segments_path = root / "overture_segment.geojson"
            report_path = root / "report.json"
            map_path.write_text(json.dumps(data), encoding="utf-8")
            buildings_path.write_text(json.dumps({"type": "FeatureCollection", "features": buildings}), encoding="utf-8")
            parts_path.write_text(json.dumps({"type": "FeatureCollection", "features": parts}), encoding="utf-8")
            segments_path.write_text(json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8")
            subprocess.run([
                sys.executable, str(SCRIPT),
                "--map", str(map_path),
                "--buildings", str(buildings_path),
                "--parts", str(parts_path),
                "--segments", str(segments_path),
                "--report", str(report_path),
            ], check=True, capture_output=True, text=True)
            return json.loads(map_path.read_text(encoding="utf-8")), json.loads(report_path.read_text(encoding="utf-8"))

    def test_height_facade_and_complete_parts_are_joined(self):
        outer = [geo_point(-5,-5), geo_point(5,-5), geo_point(5,5), geo_point(-5,5), geo_point(-5,-5)]
        left = [geo_point(-5,-5), geo_point(0,-5), geo_point(0,5), geo_point(-5,5), geo_point(-5,-5)]
        right = [geo_point(0,-5), geo_point(5,-5), geo_point(5,5), geo_point(0,5), geo_point(0,-5)]
        data = {"roads": [], "buildings": [{
            "id": 10,
            "polygon": [{"x":-5,"y":-5},{"x":5,"y":-5},{"x":5,"y":5},{"x":-5,"y":5}],
            "height": 3, "levels": 1,
            "height_source": "unverified_single_storey_placeholder",
            "verification_status": "unverified_placeholder",
            "center": {"x":0,"y":0}
        }]}
        building = feature("ov-building", outer, {
            "height":9.6, "num_floors":3, "facade_color":"#b7a68c",
            "facade_material":"stone", "roof_shape":"flat",
            "sources":[{"dataset":"metaLidarExtractions"}]
        })
        parts = [
            feature("part-left", left, {"building_id":"ov-building","height":4.8,"num_floors":2}),
            feature("part-right", right, {"building_id":"ov-building","height":9.6,"num_floors":3})
        ]
        result, report = self._run_enrichment(data, [building], parts)
        item = result["buildings"][0]
        self.assertAlmostEqual(item["height"], 9.6, places=1)
        self.assertEqual(item["levels"], 3)
        self.assertEqual(item["verification_status"], "overture_remote_sensing_attribute")
        self.assertEqual(item["overture_facade_material"], "stone")
        self.assertEqual(item["overture_roof_shape"], "flat")
        self.assertTrue(item["parts_complete"])
        self.assertEqual(len(item["parts"]), 2)
        self.assertEqual(report["parts_complete"], 1)

    def test_unmatched_height_stays_explicitly_unverified(self):
        data = {"roads": [], "buildings": [{
            "id": 44,
            "polygon": [{"x":0,"y":0},{"x":8,"y":0},{"x":8,"y":8},{"x":0,"y":8}],
            "height": 3, "levels": 1,
            "height_source": "unverified_single_storey_placeholder",
            "verification_status": "unverified_placeholder",
            "center": {"x":4,"y":4}
        }]}
        result, report = self._run_enrichment(data, [], [])
        item = result["buildings"][0]
        self.assertEqual(item["height_source"], "unverified_single_storey_placeholder")
        self.assertEqual(item["verification_status"], "unverified_placeholder")
        self.assertEqual(item["levels"], 1)
        self.assertEqual(item["height"], 3.0)
        self.assertEqual(report["unmatched_buildings"], 1)


if __name__ == "__main__":
    unittest.main()
