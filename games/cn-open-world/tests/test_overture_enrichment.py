import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from enrich_overture import enrich


def geo_point(east,north):
    lat=15.35866+north/111195.0
    lon=44.17268+east/(111195.0*__import__("math").cos(__import__("math").radians(15.35866)))
    return [lon,lat]


def feature(fid,coords,props):
    return {"type":"Feature","id":fid,"geometry":{"type":"Polygon","coordinates":[coords]},"properties":props}


class OvertureEnrichmentTests(unittest.TestCase):
    def test_height_facade_and_complete_parts_are_joined(self):
        outer=[geo_point(-5,-5),geo_point(5,-5),geo_point(5,5),geo_point(-5,5),geo_point(-5,-5)]
        left=[geo_point(-5,-5),geo_point(0,-5),geo_point(0,5),geo_point(-5,5),geo_point(-5,-5)]
        right=[geo_point(0,-5),geo_point(5,-5),geo_point(5,5),geo_point(0,5),geo_point(0,-5)]
        data={"roads":[],"buildings":[{
            "id":10,"polygon":[{"x":-5,"y":-5},{"x":5,"y":-5},{"x":5,"y":5},{"x":-5,"y":5}],
            "height":3,"levels":1,"height_source":"unverified_single_storey_placeholder",
            "verification_status":"unverified_placeholder","center":{"x":0,"y":0}
        }]}
        building=feature("ov-building",outer,{
            "height":9.6,"num_floors":3,"facade_color":"#b7a68c",
            "facade_material":"stone","roof_shape":"flat",
            "sources":[{"dataset":"metaLidarExtractions"}]
        })
        parts=[
            feature("part-left",left,{"building_id":"ov-building","height":4.8,"num_floors":2}),
            feature("part-right",right,{"building_id":"ov-building","height":9.6,"num_floors":3})
        ]
        report=enrich(data,[building],parts,[])
        result=data["buildings"][0]
        self.assertAlmostEqual(result["height"],9.6,places=1)
        self.assertEqual(result["levels"],3)
        self.assertEqual(result["verification_status"],"overture_remote_sensing_attribute")
        self.assertEqual(result["overture_facade_material"],"stone")
        self.assertEqual(result["overture_roof_shape"],"flat")
        self.assertTrue(result["parts_complete"])
        self.assertEqual(len(result["parts"]),2)
        self.assertEqual(report["parts_complete"],1)

    def test_unmatched_height_stays_explicitly_unverified(self):
        data={"roads":[],"buildings":[{
            "id":44,"polygon":[{"x":0,"y":0},{"x":8,"y":0},{"x":8,"y":8},{"x":0,"y":8}],
            "height":3,"levels":1,"height_source":"unverified_single_storey_placeholder",
            "verification_status":"unverified_placeholder","center":{"x":4,"y":4}
        }]}
        enrich(data,[],[],[])
        result=data["buildings"][0]
        self.assertEqual(result["height_source"],"unverified_single_storey_placeholder")
        self.assertEqual(result["verification_status"],"unverified_placeholder")
        self.assertEqual(result["levels"],1)
        self.assertEqual(result["height"],3.0)


if __name__=="__main__":
    unittest.main()
