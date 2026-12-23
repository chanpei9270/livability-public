import csv, json, os, sqlite3, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock

try:
    import osmium
    import import_taiwan as imp
except ImportError:
    osmium = None
import server

sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # 與 server.py、import_taiwan.py 啟動時相同

LAT, LON = 25.0305, 121.5605


@unittest.skipUnless(osmium, "需要 osmium")
class Import(unittest.TestCase):
    """用幾十個點的小地圖跑完整的匯入流程。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        gov = self.root / "gov"
        gov.mkdir()
        patch = mock.patch.multiple(imp, GOV=gov, PBF=self.root / "map.osm.pbf", DB=self.root / "test.sqlite")
        patch.start(); self.addCleanup(patch.stop)
        self.write_map(); self.write_gov(gov)

    def write_map(self):
        w = osmium.SimpleWriter(str(imp.PBF))
        node = lambda i, dlat, dlon, **tags: w.add_node(osmium.osm.mutable.Node(
            id=i, version=1, location=(LON + dlon, LAT + dlat), tags={k.replace("__", ":"): v for k, v in tags.items()}))
        for i in range(1, 31):          # 足夠的節點，讓這一格算在資料範圍內
            node(i, i * 1e-5, 0)
        node(31, .001, 0, shop="convenience", name="便利店")
        node(32, .001, .001, amenity="bicycle_rental", brand="YouBike 2.0")
        node(33, .001, .002, amenity="bicycle_rental", name="租車行")
        node(35, .001, .003, amenity="charging_station", brand="Gogoro 電池交換站")
        node(34, .002, 0, addr__full="臺北市信義區測試里1鄰測試路10號")
        for i, (a, b) in enumerate([(0, 0), (.001, 0), (.001, .001), (0, .001)]):
            node(40 + i, .003 + a, b)
        w.add_way(osmium.osm.mutable.Way(id=1, version=1, nodes=[40, 41, 42, 43, 40], tags={"leisure": "park", "name": "公園"}))
        w.close()

    def write_gov(self, folder):
        nhi = dict(醫事機構代碼="1", 醫事機構種類="西醫診所", 地址="臺北市信義區測試路１０號", 終止合約或歇業日期="29991231")
        moe = dict(學年度="115", 代碼="1", 地址="[110]臺北市信義區測試路10號")
        for name, row in {"clinic": {**nhi, "醫事機構名稱": "測試診所"}, "pharmacy": {**nhi, "醫事機構代碼": "2", "醫事機構名稱": "測試藥局", "醫事機構種類": "藥師自營"},
                          "elementary": {**moe, "學校名稱": "市立甲乙國小"}, "junior": {**moe, "學校名稱": "市立丙丁國中"},
                          "senior": {**moe, "學校名稱": "市立戊己高中"}, "kindergarten": {**moe, "學校名稱": "私立庚辛幼兒園"}}.items():
            with open(folder / f"{name}.csv", "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, row); w.writeheader(); w.writerow(row)

        with open(folder / "swap_taipei.csv", "w", encoding="cp950") as f:
            f.write("廠商,名稱,地址\n光捷,測試車業,台北市信義區測試路10號\n")

    def test_import_then_query(self):
        imp.build()
        with mock.patch.object(server, "LOCAL_DB", imp.DB):
            places = server.local_pois(LAT, LON)
            self.assertIsNone(server.local_pois(35.0, 139.0))
        self.assertEqual({p["tags"].get("name", "自行車") for p in places},
                         {"便利店", "自行車", "公園", "測試診所", "測試藥局", "市立甲乙國小", "市立丙丁國中", "市立戊己高中", "私立庚辛幼兒園",
                          "Gogoro 電池交換站", "Ionex 測試車業"})
        self.assertEqual(sum(p["tags"].get("amenity") == "battery_swap" for p in places), 2)

    def test_tdx_bike_stations(self):
        bikes = [{"id": "tdx-bike/A", "name": "新站", "amenity": "bicycle_rental", "address": "", "lat": LAT + .004, "lon": LON + .003,
                  "tags": {"rental": "city_bike", "bicycle_rental": "docking_station"}},
                 {"id": "tdx-bike/B", "name": "重複", "amenity": "bicycle_rental", "address": "", "lat": LAT + .001, "lon": LON + .001,
                  "tags": {"rental": "city_bike", "brand": "YouBike 2.0"}}]      # 地圖上已有的 YouBike
        (imp.GOV / "tdx.json").write_text(json.dumps({"Bike/Taipei": bikes}), "utf-8")
        imp.build()
        with mock.patch.object(server, "LOCAL_DB", imp.DB):
            got = [p for p in server.local_pois(LAT, LON) if p["tags"].get("amenity") == "bicycle_rental"]
        self.assertEqual(sorted(p["tags"].get("name", "") for p in got), ["", "新站"])

    def test_replace_while_being_read(self):
        imp.build()
        before = imp.DB.stat().st_mtime_ns
        reader = sqlite3.connect(imp.DB, check_same_thread=False)
        reader.execute("SELECT * FROM poi").fetchone()
        timer = threading.Timer(3, reader.close)
        timer.start()
        imp.build()
        timer.join()
        self.assertNotEqual(imp.DB.stat().st_mtime_ns, before)

    def test_only_one_import_at_a_time(self):
        path = self.root / "lock"
        code = f"import sys; sys.path.insert(0, {str(imp.HERE)!r}); import import_taiwan as i; f = open({str(path)!r}, 'w'); i.lock(f)"
        with open(path, "w") as f:
            imp.lock(f)
            self.assertNotEqual(subprocess.run([sys.executable, "-c", code], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, "-c", code], capture_output=True).returncode, 0)
