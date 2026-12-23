import json, os, tempfile, threading, unittest, urllib.error, urllib.request
from pathlib import Path
from unittest import mock
import server, tdx


class Custom(unittest.TestCase):
    path = "custom"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / ".data" / "custom.json"      # 還沒匯入資料時，資料夾不存在
        for p in (mock.patch.object(server, "CUSTOM", self.file), mock.patch.object(server.Handler, "log_message")):
            p.start()
            self.addCleanup(p.stop)
        s = server.Server(("127.0.0.1", 0), server.Handler)
        self.url = f"http://127.0.0.1:{s.server_port}"
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    def call(self, body=None, origin=None):
        data = None if body is None else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{self.url}/api/{self.path}", data, {"Origin": origin or self.url})) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, None

    def test_save_then_load(self):
        self.assertEqual(self.call(), (200, None))
        self.assertEqual(self.call({"food": 5, "fuel": 0}), (200, {"food": 5, "fuel": 0}))
        self.assertEqual(self.call(), (200, {"food": 5, "fuel": 0}))

    def test_rejected_save_keeps_old_file(self):
        self.call({"food": 3})
        for bad in ({}, [], {"food": 6}, {"food": "5"}, {"food": True}):
            self.assertEqual(self.call(bad)[0], 400, bad)
        self.assertEqual(self.call({"food": 1}, origin="http://example.com")[0], 403)
        self.assertEqual(self.call(), (200, {"food": 3}))

    def test_damaged_file(self):
        self.file.parent.mkdir()
        self.file.write_text("{", "utf-8")
        self.assertEqual(self.call(), (200, None))


class Saved(unittest.TestCase):
    """加入比較的地點存在本機檔案，重新啟動後還在。"""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / ".data" / "saved.json"
        for p in (mock.patch.object(server, "SAVED", self.file), mock.patch.object(server.Handler, "log_message")):
            p.start()
            self.addCleanup(p.stop)
        self.start()

    def start(self):
        s = server.Server(("127.0.0.1", 0), server.Handler)
        self.url = f"http://127.0.0.1:{s.server_port}"
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    call = Custom.call
    path = "saved"

    @staticmethod
    def place(lat, **more):
        return {"routed": True, "lat": lat, "lon": 121.5644995, "name": "台北101", "scores": [{"id": "food", "score": 87.25}], **more}

    def test_survives_restart(self):
        a, b = self.place(25.0338352), self.place(24.5)
        self.assertEqual(self.call(), (200, []))
        self.assertEqual(self.call({"add": a}), (200, [a]))
        self.assertEqual(self.call({"add": b}), (200, [a, b]))
        self.start()
        self.assertEqual(self.call(), (200, [a, b]))
        self.assertEqual(self.call({"remove": {"lat": a["lat"], "lon": a["lon"]}}), (200, [b]))
        self.assertEqual(self.call(), (200, [b]))

    def test_same_place_is_replaced(self):
        self.call({"add": self.place(25, routed=False)})
        self.assertEqual(self.call({"add": self.place(25)}), (200, [self.place(25)]))

    def test_simultaneous_adds_are_all_kept(self):
        threads = [threading.Thread(target=self.call, args=({"add": self.place(i)},)) for i in range(20)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(sorted(p["lat"] for p in self.call()[1]), list(range(20)))

    def test_rejected_change_keeps_old_file(self):
        a = self.place(25)
        self.call({"add": a})
        for bad in ({}, [], {"add": None}, {"remove": 1}, {"add": a, "remove": a}, {"add": self.place(91)}, {"add": self.place(float("nan"))},
                    {"add": self.place(24, name="")}, {"add": self.place(24, scores=[])}, {"add": self.place(24, scores=[{"id": "food", "score": None}])}):
            self.assertEqual(self.call(bad)[0], 400, bad)
        self.assertEqual(self.call({"remove": a}, origin="http://example.com")[0], 403)
        self.assertEqual(self.call(), (200, [a]))

    def test_damaged_file(self):
        self.file.parent.mkdir()
        for text in ("{", "{}", "[1]"):
            self.file.write_text(text, "utf-8")
            self.assertEqual(self.call(), (200, []))


if __name__ == "__main__":
    unittest.main()


class Keywords(unittest.TestCase):
    """使用者自訂的類別存在本機檔案。"""
    path = "keywords"
    call = Custom.call

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / ".data" / "keywords.json"
        for p in (mock.patch.object(server, "KEYWORDS", self.file), mock.patch.object(server.Handler, "log_message")):
            p.start()
            self.addCleanup(p.stop)
        Saved.start(self)

    def test_add_remove(self):
        self.assertEqual(self.call(), (200, []))
        self.call({"add": " 麥當勞 "})
        self.assertEqual(self.call({"add": "IKEA"}), (200, ["麥當勞", "IKEA"]))
        self.assertEqual(self.call({"add": "ikea"})[1], ["麥當勞", "IKEA"])      # 重複的不再加
        self.assertEqual(self.call({"remove": "麥當勞"}), (200, ["IKEA"]))
        self.assertEqual(self.call({"remove": "沒有"}), (200, ["IKEA"]))
        self.assertEqual(self.call(), (200, ["IKEA"]))

    def test_rejected(self):
        for bad in ({}, [], {"add": ""}, {"add": "  "}, {"add": 5}, {"add": "長" * 51}, {"add": "a", "remove": "b"}):
            self.assertEqual(self.call(bad)[0], 400, bad)
        self.assertEqual(self.call({"add": "a"}, origin="http://example.com")[0], 403)
        for i in range(20):
            self.assertEqual(self.call({"add": f"k{i}"})[0], 200)
        self.assertEqual(self.call({"add": "k20"})[0], 400)       # 最多 20 個
        self.assertEqual(len(self.call()[1]), 20)

    def test_damaged_file(self):
        self.file.parent.mkdir()
        self.file.write_text("{", "utf-8")
        self.assertEqual(self.call(), (200, []))


class Nearby(unittest.TestCase):
    def nearby(self, keyword, answers):
        with mock.patch.object(server, "nominatim", side_effect=answers) as n:
            return server.nearby(keyword, 25.03384, 121.5645), [c.kwargs for c in n.call_args_list]

    @staticmethod
    def hits(n, start=0, **more):
        return [{"lat": str(i), "lon": "121", "name": "麥當勞", "category": "amenity", **more} for i in range(start, start + n)]

    def test_only_around_the_place(self):
        got, calls = self.nearby("麥當勞", [self.hits(1, address={"road": "松仁路"}) + self.hits(1, 5) + self.hits(1, 9, category="highway")])
        self.assertEqual([p["tags"]["name"] for p in got], ["麥當勞（松仁路）", "麥當勞"])
        self.assertEqual((len(calls), calls[0]["bounded"]), (1, 1))
        w, s, e, n = map(float, calls[0]["viewbox"].split(","))
        self.assertTrue(w < 121.5645 < e and s < 25.03384 < n and n - s < .05)

    def test_nothing_nearby(self):
        self.assertEqual(self.nearby("麥當勞", [[]])[0], [])

    def test_full_page_searches_closer(self):
        got, calls = self.nearby("麥當勞", [self.hits(40), self.hits(5, 38)])
        self.assertEqual((len(got), len(calls)), (43, 2))        # 重複的只留一筆

    def test_kind_of_place(self):
        got, calls = self.nearby("健身房", [[], self.hits(1, name="")])
        self.assertEqual(calls[1]["q"], "[leisure=fitness_centre]")
        self.assertEqual(got[0]["tags"]["name"], "健身房")


class TdxKey(unittest.TestCase):
    """金鑰先登入測試才儲存，而且不會傳回網頁。"""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / ".data" / "tdx.json"
        self.logins = []
        def login(user, secret):
            self.logins.append(user)
            if user == "bad":
                raise urllib.error.HTTPError(tdx.LOGIN, 400, "invalid_client", {}, None)
            if user == "offline":
                raise urllib.error.URLError("no network")
            return "token"
        for p in (mock.patch.object(server, "TDX_KEY", self.file), mock.patch.object(server.Handler, "log_message"),
                  mock.patch.object(tdx, "login", login)):
            p.start()
            self.addCleanup(p.stop)
        s = server.Server(("127.0.0.1", 0), server.Handler)
        self.url = f"http://127.0.0.1:{s.server_port}"
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

    def call(self, path="tdx", body=None, origin=None):
        data = None if body is None else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{self.url}/api/{path}", data, {"Origin": origin or self.url})) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_save_only_after_login_succeeds(self):
        self.assertEqual(json.loads(self.call()[1]), {"configured": False})
        for body, status in (({"client_id": "bad", "client_secret": "s"}, 400), ({"client_id": "offline", "client_secret": "s"}, 502),
                             ({"client_id": "", "client_secret": "s"}, 400), ({"client_id": "a b", "client_secret": "s"}, 400),
                             ({"client_id": "u"}, 400), ([], 400), ("x", 400), ({"client_id": "中文", "client_secret": "s"}, 400)):
            self.assertEqual(self.call(body=body)[0], status, body)
            self.assertFalse(self.file.exists())
        self.assertEqual(self.logins, ["bad", "offline"])         # 格式不對的不會送去 TDX
        status, text = self.call(body={"client_id": " user ", "client_secret": "secret-123\n"})
        self.assertEqual((status, json.loads(text)), (200, {"configured": True}))
        self.assertNotIn("secret-123", text + self.call()[1])
        self.assertEqual(json.loads(self.file.read_text()), {"client_id": "user", "client_secret": "secret-123"})
        if os.name != "nt":
            self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_failed_test_keeps_old_key(self):
        self.call(body={"client_id": "user", "client_secret": "old"})
        self.call(body={"client_id": "bad", "client_secret": "new"})
        self.assertEqual(json.loads(self.file.read_text())["client_secret"], "old")

    def test_other_sites_and_remove(self):
        self.assertEqual(self.call(body={"client_id": "user", "client_secret": "s"}, origin="http://example.com")[0], 403)
        self.assertEqual(self.call("tdx/remove", {}, origin="http://example.com")[0], 403)
        self.assertFalse(self.file.exists())
        self.call(body={"client_id": "user", "client_secret": "s"})
        self.assertEqual(self.call("tdx/remove", {}, origin="http://example.com")[0], 403)
        self.assertTrue(self.file.exists())
        self.assertEqual(json.loads(self.call("tdx/remove", {})[1]), {"configured": False})
        self.assertFalse(self.file.exists())

    def test_broken_file(self):
        self.file.parent.mkdir()
        self.file.write_text('{ "client_id": "a, "client_secret": "b" }')
        self.assertEqual(json.loads(self.call()[1]), {"configured": False, "broken": True})
