import unittest
from pois import reach, simplify


class Reach(unittest.TestCase):
    def test_bikeshare_only(self):
        for tags in ({"brand": "YouBike 2.0"}, {"operator": "微笑單車股份有限公司"}, {"brand": "Moovo", "bicycle_rental": "dropoff_point"},
                     {"network": "K-Bike"}, {"bicycle_rental": "docking_station"}, {"rental": "city_bike"}):
            self.assertEqual(reach({"amenity": "bicycle_rental", **tags}), 10, tags)
        for tags in ({}, {"name": "Giant單車租借站"}, {"bicycle_rental": "shop"}, {"network": "Pbike", "rental": "city_bike"}):
            self.assertIsNone(reach({"amenity": "bicycle_rental", **tags}), tags)

    def test_energy(self):
        def kind(**tags):
            return simplify("node", 1, tags, [], (25, 121))["tags"].get("amenity")
        self.assertEqual(kind(amenity="fuel", name="台灣中油"), "fuel")
        self.assertEqual(kind(amenity="charging_station", brand="Tesla Supercharger"), "charging_station")
        self.assertEqual(kind(amenity="charging_station"), "charging_station")
        for tags in ({"brand": "Gogoro 電池交換站"}, {"operator": "光陽機車", "network": "Ionex"}, {"name": "BES電池交換站"}):
            self.assertEqual(kind(amenity="charging_station", **tags), "battery_swap", tags)
        for tags in ({"amenity": "fuel", "name": "和平島漁船加油站"}, {"amenity": "fuel", "access": "private"},
                     {"amenity": "charging_station", "name": "手機充電站"}, {"amenity": "charging_station", "motorcar": "no"},
                     {"amenity": "charging_station", "operator": "電動機車充電站"}):
            self.assertIsNone(reach(tags), tags)
        # 排除能源設施時，同一個點的商店仍要保留
        self.assertEqual(reach({"amenity": "fuel", "access": "private", "shop": "convenience"}), 12)
