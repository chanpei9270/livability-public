import io, json, tempfile, unittest, zipfile
from contextlib import redirect_stdout
from pathlib import Path
import gov


class Address(unittest.TestCase):
    def test_same_place_different_spelling(self):
        want = (("臺中市", "北屯區", "山西路三段"), 437, 0)
        for text in ("臺中市北屯區山西路三段４３７號１樓、夾層", "406台中市北屯區山西路3段437號", "[406]臺中市北屯區平和里5鄰山西路三段437號"):
            self.assertIn(want, gov.parse(text), text)

    def test_numbers(self):
        self.assertEqual(gov.parse("彰化縣彰化市三民路４０２–１號")[0][1:], (402, 1))
        self.assertEqual(gov.parse("臺北市中正區中山路5號之3")[0][1:], (5, 3))
        self.assertEqual(gov.parse("臺南市六甲區中山路１０１．１０３號")[0][1:], (101, 0))
        self.assertEqual(gov.parse("臺北市前鎮區五十巷3號")[0][0], ("臺北市", "前鎮區", "50巷"))

    def test_geocode_levels(self):
        points = [("臺北市中正區甲路10號", 25.0, 121.0), ("臺北市中正區甲路14號", 25.1, 121.1)]
        places = [{"amenity": "clinic", "address": f"臺北市中正區{a}"} for a in ("甲路10號", "甲路10之2號", "甲路16號", "甲路90號", "乙路10號")]
        gov.geocode(places, points)
        self.assertEqual([p.get("lat") for p in places], [25.0, 25.0, 25.1, None, None])

    def test_wrong_coordinates(self):
        points = [("臺北市中正區甲路10號", 25.0, 121.0)]
        far, near = ({"amenity": "battery_swap", "address": "臺北市中正區甲路10號", "lat": lat, "lon": 121.0} for lat in (25.3, 25.001))
        gov.geocode([far, near], points)
        self.assertEqual([far["lat"], near["lat"]], [25.0, 25.001])


class Dedupe(unittest.TestCase):
    def merged(self, amenity, a, b, metres):
        spot = lambda name, m: {"amenity": amenity, "name": name, "lat": 25 + m / 110574, "lon": 121.0}
        return not gov.merge([spot(a, 0)], [spot(b, metres)])

    def test_schools(self):
        self.assertTrue(self.merged("school", "市立信義國小", "臺北市信義區信義國民小學", 100))
        self.assertTrue(self.merged("school", "市立前鎮高中", "高雄市立前鎮高級中學", 120))
        self.assertFalse(self.merged("school", "市立信義國小", "信義國中", 200))
        self.assertFalse(self.merged("school", "市立陳平國小", "大德國小", 500))

    def test_kindergartens(self):
        self.assertTrue(self.merged("kindergarten", "新北市私立興名陽幼兒園", "興名陽幼稚園", 50))
        self.assertFalse(self.merged("kindergarten", "臺北市私立甲乙幼兒園", "臺北市私立丙丁幼兒園", 50))
        self.assertTrue(self.merged("kindergarten", "高雄市私立曉明幼兒園", "舊名托兒所", 20))
        school = {"amenity": "school", "name": "信義國小", "lat": 25.0, "lon": 121.0}
        self.assertTrue(gov.merge([{**school, "amenity": "kindergarten", "name": "信義國小附設幼兒園"}], [school]))

    def test_pharmacies(self):
        self.assertTrue(self.merged("pharmacy", "大樹林口藥局", "大樹藥局", 50))
        self.assertTrue(self.merged("pharmacy", "康是美永和藥局", "康是美藥妝", 40))
        self.assertFalse(self.merged("pharmacy", "甲乙藥局", "丙丁藥局", 12))

    def test_fuel(self):
        self.assertTrue(self.merged("fuel", "八德路站", "台灣中油", 100))
        self.assertFalse(self.merged("fuel", "八德路站", "台灣中油", 300))

    def test_bike_stations(self):
        self.assertTrue(self.merged("bicycle_rental", "屏東高中", "YouBike2.0_屏東高中", 80))
        self.assertTrue(self.merged("bicycle_rental", "捷運市政府站(3號出口)", "YouBike 2.0 捷運市政府站", 120))
        self.assertTrue(self.merged("bicycle_rental", "甲站", "", 10))
        self.assertFalse(self.merged("bicycle_rental", "捷運市政府站A", "捷運市政府站B", 40))      # 相鄰的兩個站
        self.assertFalse(self.merged("bicycle_rental", "屏東高中", "崇蘭國小", 60))
        self.assertFalse(self.merged("bicycle_rental", "屏東高中", "屏東高中", 300))

    def test_swap_stations(self):
        self.assertTrue(self.merged("battery_swap", "Gogoro 甲站A", "Gogoro 電池交換站", 40))
        self.assertTrue(self.merged("battery_swap", "八堵站", "Gogoro 電池交換站", 40))      # 中油名錄不分品牌
        self.assertTrue(self.merged("battery_swap", "Gogoro 全聯甲店站", "全聯甲店站A", 300))      # 門牌推算的位置有誤差
        self.assertTrue(self.merged("battery_swap", "八堵站", "Gogoro 中油八堵加油站", 300))
        self.assertFalse(self.merged("battery_swap", "Gogoro 電池交換站", "Gogoro 電池交換站", 300))
        self.assertFalse(self.merged("battery_swap", "Gogoro 甲公園站", "Gogoro 乙公園站", 300))
        self.assertFalse(self.merged("charging_station", "甲橋下(東)停車場", "甲橋下(西)停車場", 300))
        self.assertFalse(self.merged("battery_swap", "Ionex 甲站", "Gogoro 甲站", 10))
        spot = {"name": "甲站", "lat": 25.0, "lon": 121.0}
        self.assertTrue(gov.merge([{**spot, "amenity": "charging_station"}], [{**spot, "amenity": "battery_swap"}]))

    def test_clinics(self):
        self.assertTrue(self.merged("clinic", "林俊樑診所", "林俊樑診所", 50))
        self.assertFalse(self.merged("clinic", "林俊樑診所", "昌隆中醫診所", 5))
        self.assertFalse(self.merged("clinic", "德林診所", "德林診所", 900))


class Power(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_formats(self):
        (self.folder / "swap_taipei.csv").write_bytes("廠商,名稱,地址\n光捷,甲車業,台北市中山區甲路1號\n".encode("cp950"))
        (self.folder / "swap_cpc.csv").write_text('<?xml version="1.0" encoding="utf-8"?><Dataset><Table><站名>乙站</站名><地址>x</地址>'
                                                  "<經度>121.5</經度><緯度>25.1</緯度></Table></Dataset>", "utf-8")
        (self.folder / "power_taoyuan.csv").write_text("類別,名稱,地址,經度,緯度,備註\n電動二輪車,丙,x,121.2,24.9,睿能換電站\n"
                                                       "電動二輪車,丁,x,121.2,24.9,一般充電站\n汽車,戊,x,121.2,24.9,4\n汽車,己,x,0,0,4\n", "utf-8")
        (self.folder / "fuel_cpc.csv").write_text('<?xml version="1.0" encoding="utf-8"?><Dataset>' + "".join(
            f"<Table><類別>{k}</類別><站名>{n}</站名><營業中>{o}</營業中><地址>x</地址><經度>121.5</經度><緯度>25.1</緯度></Table>"
            for k, n, o in (("自營站", "庚", 1), ("漁船站", "辛", 1), ("自營站", "壬", 3))) + "</Dataset>", "utf-8")
        got = {p["name"]: (p["amenity"], p.get("lat")) for p in gov.load_power(self.folder)}
        self.assertEqual(got, {"Ionex 甲車業": ("battery_swap", None), "乙站": ("battery_swap", 25.1), "Gogoro 丙": ("battery_swap", 24.9),
                               "戊": ("charging_station", 24.9), "己": ("charging_station", None), "庚": ("fuel", 25.1)})

    def test_gogoro_excel(self):
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        words = ["站點名稱", "地址"] + [w for i in range(25) for w in (f"甲{i}站", f"臺北市中正區甲路{i}號")]
        cells = "".join(f'<row r="{r + 1}">' + "".join(f'<c r="{c}{r + 1}" t="s"><v>{r * 2 + i}</v></c>' for i, c in enumerate("AB")) + "</row>" for r in range(26))
        book = io.BytesIO()
        with zipfile.ZipFile(book, "w") as z:
            z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{w}</t></si>" for w in words) + "</sst>")
            z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{cells}</sheetData></worksheet>")
        def fetch(url):
            if url == gov.GOGORO:
                return io.BytesIO(b'<a href="https://drive.google.com/file/d/abc-123/view">')
            if url.endswith("id=abc-123"):
                return io.BytesIO(book.getvalue())
            raise OSError("離線")
        with redirect_stdout(io.StringIO()):
            gov.download_power(self.folder, fetch)
        got = gov.load_power(self.folder)
        self.assertEqual(len(got), 25)
        self.assertEqual((got[0]["name"], got[0]["brand"], got[0]["address"]), ("Gogoro 甲0站", "Gogoro", "臺北市中正區甲路0號"))

    def test_keeps_old_file_when_source_fails(self):
        old = self.folder / "swap_cpc.csv"
        old.write_text("old", "utf-8")
        def fetch(url):
            if url.endswith("/106247"):
                return io.BytesIO(json.dumps({"result": {"distribution": [{"resourceFormat": "XML", "resourceDownloadUrl": "x"}]}}).encode())
            if url == "x":
                return io.BytesIO("<html>維護中</html>".encode())
            raise OSError("離線")
        with redirect_stdout(io.StringIO()):
            gov.download_power(self.folder, fetch)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["swap_cpc.csv"])
        self.assertEqual(old.read_text("utf-8"), "old")
