#!/usr/bin/env python3
"""生活便利性評分：靜態網頁 + OpenStreetMap 代理（快取、重試、換站）與步行路線。只用標準函式庫。"""
import hashlib, json, math, os, sqlite3, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
from collections import defaultdict
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import tdx
from updater import Updater
from pois import CELL, RULES, radius, reach, simplify

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"
LOCAL_DB = HERE / ".data" / "taiwan.sqlite"     # 由 import_taiwan.py 產生；沒有就全部線上查詢
CUSTOM = HERE / ".data" / "custom.json"         # 使用者存下的自訂權重
SAVED = HERE / ".data" / "saved.json"           # 加入比較的地點
KEYWORDS = HERE / ".data" / "keywords.json"     # 使用者自訂的類別
TDX_KEY = HERE / ".data" / "tdx.json"           # 交通部 TDX 金鑰，只存在本機
PORT = int(os.environ.get("PORT", 8642))
UA = os.environ.get("APP_USER_AGENT", "livability-score/0.1")
OVERPASS = os.environ.get(
    "OVERPASS_URLS",
    "https://overpass-api.de/api/interpreter,https://overpass.private.coffee/api/interpreter",
).split(",")
VALHALLA = os.environ.get("VALHALLA_URL", "https://valhalla1.openstreetmap.de")
NOMINATIM = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org")
POI_TTL, GEO_TTL = 14 * 86400, 30 * 86400

updater = Updater(LOCAL_DB)
overpass_slots = threading.Semaphore(2)
key_locks = defaultdict(threading.Lock)
saved_lock = threading.Lock()


class Upstream(Exception):
    pass


class Throttle:
    """公開服務的使用規範：每秒最多一次。"""
    def __init__(self):
        self.lock, self.last = threading.Lock(), 0.0

    def __call__(self, *args, **kwargs):
        with self.lock:
            time.sleep(max(0, self.last + 1.1 - time.time()))
            try:
                return http_json(*args, **kwargs)
            finally:
                self.last = time.time()


ask_nominatim, ask_valhalla = Throttle(), Throttle()


def http_json(url, data=None, timeout=60):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)   # Overpass 故障時可能回 200 加 HTML，會在這裡變成 ValueError
    except (OSError, ValueError) as e:
        raise Upstream(f"{urllib.parse.urlsplit(url).netloc}: {e}") from e


def cached(key, ttl, fetch):
    with key_locks[key]:         # 相同查詢同時進來時只抓一次
        return _cached(key, ttl, fetch)


def _cached(key, ttl, fetch):
    """有效快取直接用；上游失敗時退回過期快取。"""
    path = CACHE / (hashlib.sha256(key.encode()).hexdigest() + ".json")
    if path.exists() and time.time() - path.stat().st_mtime < ttl:
        return json.loads(path.read_text("utf-8"))
    try:
        value = fetch()
    except Upstream:
        if path.exists():
            return json.loads(path.read_text("utf-8"))
        raise
    CACHE.mkdir(exist_ok=True)
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
    tmp.replace(path)
    return value


def load_custom():
    """沒存過或檔案損壞時回傳 None。"""
    try:
        return check_custom(json.loads(CUSTOM.read_text("utf-8")))
    except (OSError, ValueError):
        return None


def check_custom(weights):
    if not (isinstance(weights, dict) and 0 < len(weights) <= 50 and all(type(w) is int and 0 <= w <= 5 for w in weights.values())):
        raise ValueError
    return weights


def save_custom(weights):
    return write_json(CUSTOM, check_custom(weights))


def write_json(path, value):
    """先寫暫存檔再換上，中途失敗時舊檔不變。"""
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
    tmp.replace(path)
    return value


def number(v, low, high):
    if type(v) not in (int, float) or not low <= v <= high:      # NaN 也會在這裡擋下
        raise ValueError
    return v


def check_place(p):
    """只留下比較表用得到的欄位。"""
    if not (isinstance(p, dict) and isinstance(p.get("name"), str) and 0 < len(p["name"]) <= 500
            and isinstance(p.get("scores"), list) and 0 < len(p["scores"]) <= 50):
        raise ValueError
    scores = []
    for s in p["scores"]:
        if not (isinstance(s, dict) and isinstance(s.get("id"), str) and 0 < len(s["id"]) <= 50):
            raise ValueError
        scores.append({"id": s["id"], "score": number(s.get("score"), 0, 100.001)})      # 容許浮點誤差
    return {"routed": p.get("routed") is True, "lat": number(p.get("lat"), -90, 90), "lon": number(p.get("lon"), -180, 180),
            "name": p["name"], "scores": scores}


def load_saved():
    """沒存過或檔案損壞時回傳空清單；讀不到檔案則是錯誤，以免之後被空清單蓋掉。"""
    try:
        places = json.loads(SAVED.read_text("utf-8"))
        if not isinstance(places, list):
            raise ValueError
        return [check_place(p) for p in places]
    except (FileNotFoundError, ValueError):
        return []


def change_saved(q):
    """加入或移除一個地點，回傳新清單。每次只改一筆，多個分頁才不會互相覆蓋。"""
    if not (isinstance(q, dict) and len(q) == 1 and isinstance(p := q.get("add", q.get("remove")), dict)):
        raise ValueError
    if "add" in q:
        p = check_place(p)
    with saved_lock:
        places = [s for s in load_saved() if (s["lat"], s["lon"]) != (p.get("lat"), p.get("lon"))]
        if "add" in q:
            places.append(p)
        if len(places) > 200:
            raise ValueError
        return write_json(SAVED, places)


def check_keyword(name):
    if not (isinstance(name, str) and 0 < len(name := " ".join(name.split())) <= 50):
        raise ValueError
    return name


def load_keywords():
    """和 load_saved() 一樣：沒存過或檔案損壞時回傳空清單。"""
    try:
        names = json.loads(KEYWORDS.read_text("utf-8"))
        if not isinstance(names, list):
            raise ValueError
        return [check_keyword(n) for n in names]
    except (FileNotFoundError, ValueError):
        return []


def change_keywords(q):
    """加入或移除一個自訂類別，回傳新清單。"""
    if not (isinstance(q, dict) and len(q) == 1 and ("add" in q or "remove" in q)):
        raise ValueError
    name = check_keyword(q.get("add", q.get("remove")))
    with saved_lock:
        names = load_keywords()
        if "remove" in q:
            names = [n for n in names if n != name]
        elif name.lower() not in [n.lower() for n in names]:
            names.append(name)
        if len(names) > 20:
            raise ValueError
        return write_json(KEYWORDS, names)


def tdx_status():
    """只告訴網頁有沒有設定，金鑰本身不會傳回去。"""
    try:
        return {"configured": tdx.read_key(TDX_KEY) is not None}
    except (OSError, ValueError, LookupError, AttributeError):
        return {"configured": False, "broken": True}


def check_tdx_value(v):
    if not isinstance(v, str):
        raise ValueError
    v = v.strip()
    if not (0 < len(v) <= 200 and v.isascii() and v.isprintable() and " " not in v):
        raise ValueError
    return v


def save_tdx(q):
    """先實際登入 TDX，成功才儲存。回傳 (HTTP 狀態, 內容)。"""
    try:
        if not isinstance(q, dict):
            raise ValueError
        user, secret = check_tdx_value(q.get("client_id")), check_tdx_value(q.get("client_secret"))
    except ValueError:
        return 400, {"error": "兩個欄位都要填，而且只能有英文字母、數字和符號"}
    try:
        tdx.login(user, secret)
    except urllib.error.HTTPError as e:
        e.close()
        if e.code in (400, 401, 403):
            return 400, {"error": "TDX 不接受這組金鑰。請確認兩個值是同一組、沒有漏字，而且金鑰仍在啟用中。"}
        return 502, {"error": f"TDX 暫時無法使用（{e.code}），金鑰未儲存，請稍後再試。"}
    except (OSError, ValueError, LookupError, TypeError):
        return 502, {"error": "無法連到 TDX，金鑰未儲存，請確認網路後再試。"}
    try:
        tdx.save_key(TDX_KEY, user, secret)
    except OSError:
        return 500, {"error": "無法寫入金鑰檔"}
    return 200, tdx_status()


def from_overpass(el):
    if not reach(el.get("tags", {})):
        return None
    parts = [el.get("geometry")] + [m.get("geometry") for m in el.get("members", []) if m.get("role") != "inner"]
    lines = [[(p["lat"], p["lon"]) for p in g if p] for g in parts if g]
    c = el.get("center", el)
    center = (c["lat"], c["lon"]) if "lat" in c else None
    return simplify(el["type"], el["id"], el.get("tags", {}), lines, center)


def local_pois(lat, lon):
    """本機台灣資料；不在資料範圍內則回傳 None。"""
    if not LOCAL_DB.exists():
        return None
    db = sqlite3.connect(f"{LOCAL_DB.as_uri()}?mode=ro", uri=True)
    try:
        if not db.execute("SELECT 1 FROM cell WHERE y=? AND x=?", (int(lat // CELL), int(lon // CELL))).fetchone():
            return None
        found = []
        for minutes in sorted({m for m, _, _ in RULES}):
            dy = radius(minutes) / 110574
            dx = radius(minutes) / (111320 * math.cos(math.radians(lat)))
            found += db.execute("""SELECT json FROM box JOIN poi USING(id) WHERE minutes=?
                AND lat1>=? AND lat0<=? AND lon1>=? AND lon0<=?""", (minutes, lat - dy, lat + dy, lon - dx, lon + dx))
        return [json.loads(r[0]) for r in found]
    finally:
        db.close()


def fetch_pois(lat, lon):
    def select(rules):
        return "\n".join(
            f'  {"node" if key == "highway" else "nwr"}(around:{radius(m)},{lat},{lon})[{key}~"^({"|".join(sorted(values))})$"];'
            for m, key, values in rules)
    parks = [r for r in RULES if r[1] == "leisure"]      # 公園需要邊界，其他只要中心點
    query = f"""[out:json][timeout:40];
(
{select([r for r in RULES if r not in parks])}
);
out tags center;
(
{select(parks)}
);
out tags geom;"""
    body = urllib.parse.urlencode({"data": query}).encode()
    errors = []
    with overpass_slots:
        for wait in (0, 3, 8):
            time.sleep(wait)
            for url in OVERPASS:
                try:
                    data = http_json(url, body)
                    # 逾時會回 200 和不完整的資料，只在 remark 說明，不能拿來評分
                    if "error" in data.get("remark", ""):
                        raise Upstream(data["remark"])
                    return [p for p in map(from_overpass, data["elements"]) if p]
                except Upstream as e:
                    errors.append(str(e))
    print("Overpass 全部失敗:", errors, flush=True)
    raise Upstream("; ".join(errors))


def nominatim(path, **params):
    qs = urllib.parse.urlencode({"format": "jsonv2", "accept-language": "zh-TW", **params})
    return cached(f"{path}?{qs}", GEO_TTL, lambda: ask_nominatim(f"{NOMINATIM}/{path}?{qs}", timeout=15))


# 搜尋只比對名稱，但「健身房」這類統稱很少寫在店名裡，所以另外用設施分類找
KINDS = {
    "健身房": "leisure=fitness_centre", "銀行": "amenity=bank", "郵局": "amenity=post_office", "提款機": "amenity=atm", "atm": "amenity=atm",
    "咖啡": "amenity=cafe", "咖啡店": "amenity=cafe", "咖啡廳": "amenity=cafe", "圖書館": "amenity=library", "電影院": "amenity=cinema",
    "停車場": "amenity=parking", "警察局": "amenity=police", "牙醫": "amenity=dentist", "動物醫院": "amenity=veterinary", "獸醫": "amenity=veterinary",
    "書店": "shop=books", "麵包店": "shop=bakery", "寵物店": "shop=pet", "理髮店": "shop=hairdresser", "美髮": "shop=hairdresser",
    "洗衣店": "shop=laundry", "五金行": "shop=hardware",
}


def nearby(keyword, lat, lon):
    """步行 30 分鐘內（直線 2.4 公里）符合關鍵字的地方。位置取整到約 100 m，鄰近的點共用快取。"""
    lat, lon = round(lat, 3), round(lon, 3)
    found = {}
    kind = KINDS.get(keyword.lower())
    for text in [keyword] + ([f"[{kind}]"] if kind else []):
        metres = 2500
        for _ in range(4):
            dy, dx = metres / 110574, metres / (111320 * max(math.cos(math.radians(lat)), .01))
            hits = nominatim("search", q=text, limit=40, bounded=1, addressdetails=1,
                             viewbox=f"{lon - dx:.4f},{lat - dy:.4f},{lon + dx:.4f},{lat + dy:.4f}")
            for r in hits:
                if r.get("category") not in ("highway", "boundary"):      # 同名的道路、站牌、行政區不算
                    found[r["lat"], r["lon"]] = r
            if len(hits) < 40:
                break
            metres /= 2          # 單次最多 40 筆，滿了表示可能漏掉較近的，縮小範圍再查
    def name(r):
        road = r.get("address", {}).get("road")
        return (r.get("name") or keyword) + (f"（{road}）" if road else "")
    return [{"lat": float(r["lat"]), "lon": float(r["lon"]), "tags": {"name": name(r)}} for r in found.values()]


def valhalla(path, **body):
    body |= {"costing": "pedestrian", "costing_options": {"pedestrian": {"walking_speed": 4.8}}}
    data = json.dumps(body, sort_keys=True).encode()
    return cached(f"{path}:{data.decode()}", POI_TTL, lambda: ask_valhalla(f"{VALHALLA}/{path}", data, timeout=20))


def point(lat, lon):
    lat, lon = float(lat), float(lon)
    if not (-85 <= lat <= 85 and -180 <= lon <= 180):
        raise ValueError
    return {"lat": round(lat, 5), "lon": round(lon, 5)}


def walk_minutes(origin, targets):
    """起點到每個目的地的步行分鐘數；走不到的為 None。"""
    r = valhalla("sources_to_targets", sources=[origin], targets=targets)
    out = [None] * len(targets)
    for x in r["sources_to_targets"][0]:
        if x.get("time") is not None:
            out[x["to_index"]] = x["time"] / 60
    return out


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"       # 在 Windows 會讓兩個伺服器同時占用同一個連接埠


class Handler(SimpleHTTPRequestHandler):
    # Windows 會從登錄檔讀取類型，可能被其他軟體改錯
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".css": "text/css"}

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def reply(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return super().do_GET()
        self.api(url, dict(urllib.parse.parse_qsl(url.query)))

    def from_own_page(self):
        """只接受本機網頁送出的操作，避免其他網站在背後觸發下載。"""
        host = self.headers.get("Host", "")
        return host.rsplit(":", 1)[0] in ("localhost", "127.0.0.1") and self.headers.get("Origin") == f"http://{host}"

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/api/update/start", "/api/update/cancel"):
            if not self.from_own_page():
                return self.reply(403, {"error": "只能從本機網頁操作"})
            updater.start() if path.endswith("start") else updater.cancel()
            return self.reply(200, updater.status())
        try:
            size = int(self.headers.get("Content-Length", 0))
            q = json.loads(self.rfile.read(size)) if 0 < size <= 20000 else {}
        except ValueError:
            q = {}
        if path in ("/api/tdx", "/api/tdx/remove"):
            if not self.from_own_page():
                return self.reply(403, {"error": "只能從本機網頁操作"})
            if path == "/api/tdx":
                return self.reply(*save_tdx(q))
            try:
                TDX_KEY.unlink(missing_ok=True)
            except OSError:
                return self.reply(500, {"error": "無法刪除金鑰檔"})
            return self.reply(200, tdx_status())
        save = {"/api/custom": save_custom, "/api/saved": change_saved, "/api/keywords": change_keywords}.get(path)
        if save:
            if not self.from_own_page():
                return self.reply(403, {"error": "只能從本機網頁操作"})
            try:
                return self.reply(200, save(q))
            except ValueError:
                return self.reply(400, {"error": "參數不正確"})
            except OSError:
                return self.reply(500, {"error": "無法寫入檔案"})
        self.api(urllib.parse.urlsplit(self.path), q)

    def api(self, url, q):
        try:
            if url.path == "/api/update":
                result = updater.status()
            elif url.path == "/api/custom":
                result = load_custom()
            elif url.path == "/api/keywords":
                result = load_keywords()
            elif url.path == "/api/nearby":
                p = point(q["lat"], q["lon"])
                result = nearby(check_keyword(q["q"]), p["lat"], p["lon"])
            elif url.path == "/api/saved":
                result = load_saved()
            elif url.path == "/api/tdx":
                result = tdx_status()
            elif url.path == "/api/pois":
                # 線上查詢取整到約 100 m，鄰近的點共用快取；精確距離由前端計算
                p = point(q["lat"], q["lon"])
                result = local_pois(p["lat"], p["lon"])
                if result is None:
                    lat, lon = round(p["lat"], 3), round(p["lon"], 3)
                    result = cached(f"pois:v5:{lat}:{lon}", POI_TTL, lambda: fetch_pois(lat, lon))
            elif url.path == "/api/walk":
                if not 0 < len(q["targets"]) <= 100:     # 公開 Valhalla 的單次上限
                    raise ValueError
                result = walk_minutes(point(*q["origin"]), [point(*t) for t in q["targets"]])
            elif url.path == "/api/search":
                text = q.get("q", "").strip()
                if not 0 < len(text) <= 200:
                    raise ValueError
                result = [{"name": r["display_name"], "lat": float(r["lat"]), "lon": float(r["lon"])}
                          for r in nominatim("search", q=text, limit=5)]
            elif url.path == "/api/reverse":
                p = point(q["lat"], q["lon"])
                result = {"name": nominatim("reverse", lat=round(p["lat"], 4), lon=round(p["lon"], 4), zoom=18).get("display_name")}
            elif url.path == "/api/reach":      # 5／10／15 分鐘可步行範圍（GeoJSON）
                result = valhalla("isochrone", locations=[point(q["lat"], q["lon"])], polygons=True,
                                  contours=[{"time": t} for t in (5, 10, 15)])
            elif url.path == "/api/route":
                r = valhalla("route", locations=[point(q["lat"], q["lon"]), point(q["tolat"], q["tolon"])])
                result = {"shape": r["trip"]["legs"][0]["shape"]}
            else:
                return self.reply(404, {"error": "not found"})
        except (KeyError, ValueError, TypeError):
            return self.reply(400, {"error": "參數不正確"})
        except Upstream:
            return self.reply(502, {"error": "地圖資料服務忙線中"})
        except OSError:
            return self.reply(500, {"error": "無法讀取檔案"})
        try:
            self.reply(200, result)
        except (BrokenPipeError, ConnectionResetError):
            pass                 # 使用者已改查別處；結果仍已進快取


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # Windows 終端機預設可能不是 UTF-8
    address, show = f"http://localhost:{PORT}", "--open" in sys.argv
    try:
        server = Server(("127.0.0.1", PORT), partial(Handler, directory=HERE / "public"))
    except OSError as e:
        if show:
            webbrowser.open(address)
        sys.exit(f"無法使用連接埠 {PORT}，可能已經啟動過了：{address}（{e}）")
    print(address, flush=True)
    if show:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
