"""交通部 TDX 的全國充電站與公共自行車站。需要免費金鑰，放在 .data/tdx.json；沒有金鑰就略過。"""
import json, os, re, time, urllib.error, urllib.parse, urllib.request

LOGIN = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
STATIONS = "https://tdx.transportdata.tw/api/basic/v1/EV/Station/"
AREAS = [f"City/{c}" for c in (     # 沒有連江縣
    "Taipei", "NewTaipei", "Taoyuan", "Taichung", "Tainan", "Kaohsiung", "Keelung", "Hsinchu", "HsinchuCounty", "MiaoliCounty", "ChanghuaCounty",
    "NantouCounty", "YunlinCounty", "ChiayiCounty", "Chiayi", "PingtungCounty", "YilanCounty", "HualienCounty", "TaitungCounty", "KinmenCounty", "PenghuCounty")
] + ["Tourism", "Freeway/ServiceArea", "Rail/Station/TRA", "Rail/Station/TRTC", "Rail/Station/TMRT", "Air/Airport/CAA", "Ship/Port/TIPC"]
BIKES = "https://tdx.transportdata.tw/api/basic/v2/Bike/Station/City/"
BIKE_CITIES = ("Taipei", "NewTaipei", "Taoyuan", "Taichung", "Tainan", "Kaohsiung", "Hsinchu", "HsinchuCounty", "MiaoliCounty",      # TDX 只有這些縣市
               "ChanghuaCounty", "YunlinCounty", "ChiayiCounty", "Chiayi", "PingtungCounty", "TaitungCounty", "HualienCounty")
BRAND = re.compile(r"^(YouBike)\s*(\d\.\d)?_", re.I)       # 「YouBike2.0_屏東高中」
# 一般人不能使用的站，只寫在說明文字裡，沒有專用欄位
CLOSED = re.compile("不對外開放|月租(?:專用|場|車位|停車場)|[僅只](?:提供|供|開放)(?:給)?(?:月租|醫院員工|員工|住戶)|不開放臨停|無臨停|教職員工停車場|整修暫停")
ERRORS = (OSError, ValueError, LookupError, TypeError, AttributeError)      # 連線失敗或格式不符


def request(url, data=None, token=None):
    headers = {"User-Agent": "livability-score/0.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for wait in (15, 20, 30, 30, None):         # 免費方案每分鐘只能查幾次
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 or wait is None:
                raise
            after = e.headers.get("Retry-After") or ""
            time.sleep(min(int(after), 60) if after.isdigit() else wait)


def read_key(key_file):
    """回傳 (client_id, client_secret)；沒有檔案或沒填則回傳 None。格式錯誤會丟出 ValueError。"""
    if not key_file.exists():
        return None
    key = json.loads(key_file.read_text("utf-8-sig"))
    user, secret = key["client_id"].strip(), key["client_secret"].strip()
    return (user, secret) if user and secret else None


def login(user, secret):
    """回傳存取權杖。金鑰錯誤時丟出 HTTPError 400 或 401。"""
    return request(LOGIN, urllib.parse.urlencode(
        {"grant_type": "client_credentials", "client_id": user, "client_secret": secret}).encode())["access_token"]


def save_key(key_file, user, secret):
    """只有這台電腦的使用者能讀。"""
    key_file.parent.mkdir(exist_ok=True)
    tmp = key_file.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump({"client_id": user, "client_secret": secret}, f)
    os.replace(tmp, key_file)


def tidy(s):
    """只留下匯入需要的欄位；不開放的站回傳 None。"""
    name = (s.get("StationName") or {}).get("Zh_tw") or ""
    if CLOSED.search(" ".join((name, s.get("Description") or "", s.get("UsageRestriction") or ""))):
        return None
    a = (s.get("Location") or {}).get("Address") or {}
    out = {"id": f"tdx/{s['StationID']}", "name": name, "amenity": "charging_station",
           "address": "".join(a.get(k) or "" for k in ("City", "Town", "Road", "Lane", "Alley", "No"))}
    lat, lon = s.get("PositionLat") or 0, s.get("PositionLon") or 0
    if 20 < lat < 27 and 117 < lon < 123:
        out["lat"], out["lon"] = lat, lon
    return out


def tidy_bike(s):
    """公共自行車站；名稱去掉系統前綴，品牌另外記在 tags，計分時才認得是公共自行車。"""
    name = (s.get("StationName") or {}).get("Zh_tw") or ""
    m = BRAND.match(name)
    tags = {"rental": "city_bike", "bicycle_rental": "docking_station"}
    if m:
        tags["brand"] = f"YouBike {m.group(2)}" if m.group(2) else "YouBike"
    p = s.get("StationPosition") or {}
    lat, lon = p.get("PositionLat") or 0, p.get("PositionLon") or 0
    if not (20 < lat < 27 and 117 < lon < 123):
        return None
    return {"id": f"tdx-bike/{s['StationUID']}", "name": name[m.end():] if m else name, "amenity": "bicycle_rental", "address": "",      # 地址多半是路口，用不到
            "lat": lat, "lon": lon, "tags": tags}


def download(folder, key_file, progress=lambda percent: None):
    """各地區分開抓；抓不到的沿用上次的資料，不影響其他匯入。"""
    try:
        key = read_key(key_file)
        if not key:
            return
        token = login(*key)
    except ERRORS as e:
        print(f"TDX 無法登入，沿用舊資料。請檢查 {key_file.name}（{type(e).__name__} {getattr(e, 'code', '')}）", flush=True)
        return
    path = folder / "tdx.json"
    areas = json.loads(path.read_text("utf-8")) if path.exists() else {}
    jobs = [(area, f"{STATIONS}{area}", lambda r: map(tidy, r["Stations"])) for area in AREAS]
    jobs += [(f"Bike/{city}", f"{BIKES}{city}", lambda r: map(tidy_bike, r)) for city in BIKE_CITIES]
    for i, (area, url, parse) in enumerate(jobs):
        progress(i * 100 // len(jobs))
        try:
            areas[area] = [p for p in parse(request(f"{url}?%24format=JSON", token=token)) if p]
        except ERRORS as e:
            print(f"TDX {area} 無法更新，沿用舊資料（{type(e).__name__} {getattr(e, 'code', '')}）", flush=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(areas, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)
    bikes = sum(len(v) for k, v in areas.items() if k.startswith("Bike/"))
    print(f"TDX 充電站 {sum(map(len, areas.values())) - bikes} 筆、公共自行車站 {bikes} 筆", flush=True)


def load(folder):
    path = folder / "tdx.json"
    if not path.exists():
        return []
    return list({p["id"]: p for area in json.loads(path.read_text("utf-8")).values() for p in area}.values())      # 同一站可能列在兩個地區
