import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from convert_sunaynah_survey_controls import convert_control_points, haversine, utm_to_latlon


class SurveyControlTests(unittest.TestCase):
    def test_cp6_is_near_published_project_anchor(self):
        lat, lon = utm_to_latlon(411113.1, 1698059.0, zone=38)
        self.assertLess(haversine(lat, lon, 15.35773056, 44.171975), 20.0)
        self.assertAlmostEqual(lat, 15.35769124, places=6)
        self.assertAlmostEqual(lon, 44.17183475, places=6)

    def test_all_twelve_controls_fit_600m_diameter(self):
        points = [
            ("CP1",411231.2,1698100.0,2278.633),("CP2",411208.7,1698091.0,2279.757),
            ("CP3",411195.8,1698087.0,2279.931),("CP4",411175.9,1698080.0,2280.182),
            ("CP7",411113.2,1698060.0,2282.149),("CP7",411187.2,1698087.0,2280.523),
            ("CP5A",411173.5,1698067.0,2280.498),("CP6",411113.1,1698059.0,2282.147),
            ("CP7",411058.1,1698038.0,2282.634),("CP8",411027.5,1698028.0,2283.285),
            ("CBM9",410986.1,1698005.0,2284.252),("CBM10",410971.4,1698009.0,2284.460),
        ]
        index={"observations":[{"id":"unops-al-fateh-aerial-plan-p15","survey_control_points":{
            "coordinate_reference":{"crs_hypothesis":"EPSG:32638"},
            "validation_anchor":{"latitude":15.35773056,"longitude":44.171975},
            "points":[{"row_number":i+1,"point_id_raw":p[0],"easting_m":p[1],"northing_m":p[2],"elevation_m":p[3]} for i,p in enumerate(points)]
        }}]}
        config={"center_latitude":15.35866,"center_longitude":44.17268,"radius_m":300}
        geojson, report=convert_control_points(index,config)
        summary=report["summary"]
        self.assertEqual(summary["survey_control_points"],12)
        self.assertEqual(summary["inside_map_radius"],12)
        self.assertEqual(summary["outside_map_radius"],0)
        self.assertLess(summary["nearest_control_to_published_project_coordinate_m"],20)
        self.assertEqual(len(geojson["features"]),12)
        self.assertEqual([f["properties"]["point_id_raw"] for f in geojson["features"]].count("CP7"),3)
        self.assertTrue(all(f["properties"]["camera_position"] is False for f in geojson["features"]))


if __name__ == "__main__":
    unittest.main()
