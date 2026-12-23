import email.message, io, json, tempfile, unittest, urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
import tdx


def station(i, **more):
    return {"StationID": str(i), "StationName": {"Zh_tw": f"站{i}"}, "Description": "", "PositionLat": 25.0, "PositionLon": 121.5, **more}


def bike(uid, name, lat=22.68):
    return {"StationUID": uid, "StationName": {"Zh_tw": name}, "StationPosition": {"PositionLat": lat, "PositionLon": 120.49}}


def failure(code, **headers):
    h = email.message.Message()
    for k, v in headers.items():
        h[k.replace("_", "-")] = v
    return urllib.error.HTTPError("x", code, "", h, io.BytesIO())


class Tdx(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.key = self.folder / "key.json"
        self.key.write_text('{"client_id": "me", "client_secret": "hush"}', "utf-8")

    def download(self, answer):
        out = io.StringIO()
        with mock.patch.object(tdx, "request", side_effect=answer) as request, redirect_stdout(out):
            tdx.download(self.folder, self.key)
        self.assertNotIn("hush", out.getvalue())
        return request

    def test_closed_stations(self):
        for text in ("不對外開放。", "僅提供月租客戶使用", "只提供月租客戶使用充電樁", "僅供月租車主使用", "充電格數1格，月租車位", "本場為月租場，未開放臨時停車。", "場地整修暫停充電服務"):
            self.assertIsNone(tdx.tidy(station(1, Description=text)), text)
        for text in ("24H 40元/半小時 月租:4000/每月", "本充電站限會員使用", "公告：設備暫停服務"):
            self.assertIsNotNone(tdx.tidy(station(1, Description=text)), text)

    def test_address_and_bad_coordinates(self):
        p = tdx.tidy(station(1, PositionLat=0, UsageRestriction=None, Location={"Address": {"City": "台北市", "Town": "松山區", "Road": "甲路", "Lane": "", "No": "7號"}}))
        self.assertEqual(p["address"], "台北市松山區甲路7號")
        self.assertNotIn("lat", p)

    def test_failed_area_keeps_old_data(self):
        self.download(lambda url, *a, **k: {"access_token": "t"} if url == tdx.LOGIN else {"Stations": [station(1 if "Taipei" in url else 2)]})
        self.assertEqual({p["id"] for p in tdx.load(self.folder)}, {"tdx/1", "tdx/2"})      # 重複的站只留一筆
        def broken(url, *a, **k):
            if url == tdx.LOGIN:
                return {"access_token": "t"}
            if "Taipei" in url:
                raise failure(500)
            return {"Stations": [station(3)]}
        self.download(broken)
        self.assertEqual({p["id"] for p in tdx.load(self.folder)}, {"tdx/1", "tdx/3"})

    def test_bike_stations(self):
        def answer(url, *a, **k):
            if url == tdx.LOGIN:
                return {"access_token": "t"}
            if url.startswith(tdx.BIKES + "PingtungCounty"):
                return [bike("PIF1", "YouBike2.0_屏東高中"), bike("PIF2", "壞座標", lat=0)]
            if url.startswith(tdx.BIKES + "ChanghuaCounty"):
                return [bike("CHA1", "烏溪堤岸")]
            return [] if url.startswith(tdx.BIKES) else {"Stations": []}
        self.download(answer)
        got = {p["id"]: p for p in tdx.load(self.folder)}
        self.assertEqual(set(got), {"tdx-bike/PIF1", "tdx-bike/CHA1"})
        self.assertEqual((got["tdx-bike/PIF1"]["name"], got["tdx-bike/PIF1"]["tags"]["brand"]), ("屏東高中", "YouBike 2.0"))
        self.assertNotIn("brand", got["tdx-bike/CHA1"]["tags"])
        from pois import reach
        for p in got.values():      # 沒有品牌的站也要算公共自行車
            self.assertEqual(reach({**p["tags"], "amenity": p["amenity"], "name": p["name"]}), 10)

    def test_without_usable_key(self):
        request = self.download(lambda *a, **k: (_ for _ in ()).throw(failure(401)))
        self.assertEqual(request.call_count, 1)
        self.key.write_text('{"client_id": "", "client_secret": ""}', "utf-8")
        self.assertEqual(self.download(None).call_count, 0)
        self.key.unlink()
        self.assertEqual(self.download(None).call_count, 0)
        self.assertEqual(tdx.load(self.folder), [])

    def test_waits_when_rate_limited(self):
        answers = [failure(429, Retry_After="7"), failure(429), io.BytesIO(json.dumps({"ok": 1}).encode())]
        with mock.patch("urllib.request.urlopen", side_effect=answers), mock.patch("time.sleep") as sleep:
            self.assertEqual(tdx.request("https://x"), {"ok": 1})
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [7, 20])
