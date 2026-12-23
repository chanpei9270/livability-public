"""政府開放資料：健保特約診所、藥局、各級學校，以及加油站、充電站、換電站名錄。只有地址的，座標由 OpenStreetMap 的門牌點推得。"""
import csv, io, json, math, re, unicodedata, zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import date

DATASETS = {"clinic": 39283, "pharmacy": 39284, "elementary": 6087, "junior": 6088, "senior": 6089, "kindergarten": 6086}     # data.gov.tw 資料集編號
# 牙醫不能處理一般病痛，和 OpenStreetMap 的 dentist 一樣不計；檢驗所等不看診的機構也排除
# 充電站與換電站沒有免金鑰的全國名錄（有金鑰時充電站另用 tdx.py），只能用各縣市與中油的：(名稱, 資料集, 檔案說明須包含, 種類)。
# 順序即優先順序：Gogoro 只有地址，排在有座標的之後；中油座標只到秒，也不分品牌，排最後。編號為 None 的是 Gogoro 名單。種類為 None 表示混合，逐筆判斷
POWER = [("swap_taipei", 146689, "換電站", "battery_swap"), ("swap_chiayi", 173471, "交換", "battery_swap"),
         ("power_taoyuan", 173673, "", None), ("swap_gogoro", None, "", "battery_swap"), ("swap_cpc", 106247, "", "battery_swap"),
         ("car_taipei", 146689, "電動車充電站", "charging_station"), ("car_taichung", 84006, "", "charging_station"),
         ("car_chiayi", 160163, "", "charging_station"), ("fuel_cpc", 6065, "", "fuel")]
# Gogoro（睿能創意）經 TDX 資料市集公開的全台名單，放在 Google 雲端硬碟；換檔後檔案代碼會變，所以從資料夾找
GOGORO = "https://drive.google.com/embeddedfolderview?id=1MQrc9CWfHscFkebLY7DTUEzLjmPXc6fN"
SKIP_KINDS = re.compile("牙醫|檢驗|病理|放射|影像")
BRANDS = {"Gogoro": "gogoro|睿能|gostation", "Ionex": "ionex|光陽|光捷"}      # 換電站的電池互不相容
CN = "零一二三四五六七八九"


def download(folder, fetch):
    folder.mkdir(parents=True, exist_ok=True)
    for name, number in DATASETS.items():
        with fetch(f"https://data.gov.tw/api/v2/rest/dataset/{number}") as r:
            files = json.load(r)["result"]["distribution"]
        urls = [f["resourceDownloadUrl"] for f in files if f["resourceFormat"] == "CSV"]
        url = max(urls, key=lambda u: int((re.search(r"/school/(\d+)/", u) or [0, 0])[1]))     # 最新學年
        with fetch(url) as r:
            data = r.read()
        if len(rows_of(data)) < 100:
            raise SystemExit(f"{url} 內容不正確，原有資料未變動")
        (folder / f"{name}.csv").write_bytes(data)
        print(f"下載 {url}（{len(data) / 1e6:.1f} MB）", flush=True)


    download_power(folder, fetch)


def download_power(folder, fetch):
    """各縣市的網站較不穩定，抓不到時沿用上次的檔案，不影響其他資料。"""
    for name, number, about, _ in POWER:
        try:
            if number is None:
                with fetch(GOGORO) as r:
                    file = re.search(r"drive\.google\.com/file/d/([\w-]+)", r.read().decode("utf-8", "replace"))
                url = f"https://drive.google.com/uc?export=download&id={file[1]}"
            else:
                with fetch(f"https://data.gov.tw/api/v2/rest/dataset/{number}") as r:
                    files = json.load(r)["result"]["distribution"]
                url = next(f["resourceDownloadUrl"] for f in files
                           if f["resourceFormat"] in ("CSV", "XML") and about in (f.get("resourceDescription") or ""))
            with fetch(url) as r:
                data = r.read()
            if len(power_rows(data)) < 20:
                raise ValueError("內容不正確")
            (folder / f"{name}.csv").write_bytes(data)
            print(f"下載 {url}（{len(data) / 1e6:.1f} MB）", flush=True)
        except (OSError, ValueError, LookupError, TypeError, StopIteration, ET.ParseError, csv.Error, zipfile.BadZipFile) as e:
            print(f"能源設施名錄 {name} 無法更新，沿用舊檔：{str(e)[:200]}", flush=True)


def xlsx_rows(data):
    """讀 Excel 第一張工作表，第一列是欄位名稱。"""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    text = lambda node: "".join(t.text or "" for t in node.iter(ns + "t"))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared = [text(s) for s in ET.fromstring(z.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in z.namelist() else []
        sheet = ET.fromstring(z.read(min(n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml"))))
    rows = []
    for row in sheet.iter(ns + "row"):
        cells = {}
        for c in row.iter(ns + "c"):
            value = c.findtext(ns + "v")
            cells[re.match("[A-Z]+", c.get("r"))[0]] = shared[int(value)] if c.get("t") == "s" else text(c) if value is None else value
        rows.append(cells)
    return [{name: row.get(column, "") for column, name in rows[0].items()} for row in rows[1:]]


def power_rows(data):
    """CSV、Excel 或中油的 XML → [{欄位: 值}]，只留下看得懂的格式。"""
    if data.startswith(b"PK"):
        rows = [{k: v.strip() for k, v in r.items()} for r in xlsx_rows(data)]
    elif data.lstrip(b"\xef\xbb\xbf \r\n").startswith(b"<?xml"):
        rows = [{c.tag: (c.text or "").strip() for c in t} for t in ET.fromstring(data)]
    else:
        rows = [{k.strip("\ufeff"): (v or "").strip() for k, v in r.items() if k} for r in rows_of(data)]
    return [r for r in rows if (r.get("名稱") or r.get("站名") or r.get("站點名稱") or r.get("停車場名稱")) and (r.get("地址") or r.get("緯度"))]


def load_power(folder):
    out = []
    for source, _, _, kind in POWER:
        path = folder / f"{source}.csv"
        if not path.exists():
            continue
        for i, r in enumerate(power_rows(path.read_bytes())):
            note = r.get("備註", "")
            amenity = kind or ("charging_station" if r.get("類別") == "汽車" else "battery_swap" if "換電" in note else None)
            if not amenity or "漁船" in r.get("類別", "") or r.get("營業中", "1") != "1":
                continue        # 機車的一般充電插座、漁船加油站、停業的都不計
            name = r.get("名稱") or r.get("站名") or r.get("站點名稱") or r["停車場名稱"]
            brand = "Gogoro" if source == "swap_gogoro" else brand_of(f"{r.get('廠商', '')} {note} {name}")
            place = {"id": f"{source}/{i}", "name": f"{brand} {name}" if brand and brand.lower() not in name.lower() else name,
                     "amenity": amenity, "brand": brand, "address": r.get("縣市", "") * (kind == "fuel") + r.get("鄉鎮區", "") + r.get("地址", "")}
            try:
                lat, lon = float(r.get("緯度") or r["緯度座標"]), float(r.get("經度") or r["經度座標"])
                if 20 < lat < 27 and 117 < lon < 123:
                    place["lat"], place["lon"] = lat, lon
            except (KeyError, ValueError):
                pass
            out.append(place)
    return out


def rows_of(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp950", errors="replace")       # 臺北市的部分檔案是 Big5
    return list(csv.DictReader(io.StringIO(text)))


def load(folder):
    """回傳 [{id, name, amenity, address}]。"""
    out, today = [], date.today().strftime("%Y%m%d")
    for kind in ("clinic", "pharmacy"):
        for r in rows_of((folder / f"{kind}.csv").read_bytes()):
            end = r["終止合約或歇業日期"]
            if not SKIP_KINDS.search(r["醫事機構種類"]) and not (end.isdigit() and end < today):
                out.append({"id": f"nhi/{r['醫事機構代碼']}", "name": r["醫事機構名稱"], "amenity": kind, "address": r["地址"]})
    for level in ("elementary", "junior", "senior", "kindergarten"):
        rows = [r for r in rows_of((folder / f"{level}.csv").read_bytes()) if r["學年度"].isdigit()]
        latest = max(int(r["學年度"]) for r in rows)
        for r in rows:
            if int(r["學年度"]) == latest and "進修學校" not in r["學校名稱"]:
                out.append({"id": f"moe/{level}/{r['代碼']}", "name": r["學校名稱"], "amenity": "kindergarten" if level == "kindergarten" else "school", "address": r["地址"]})
    return out + load_power(folder)


def tidy(s):
    s = re.sub(r"\s", "", unicodedata.normalize("NFKC", s)).replace("台", "臺").replace("舘", "館").replace("内", "內").replace("敍", "敘")
    return re.sub("[‐-―−－]", "-", s)


def to_cn(n):
    n = int(n)
    if n < 10:
        return CN[n]
    if n > 99:
        return str(n)
    return (CN[n // 10] if n >= 20 else "") + "十" + (CN[n % 10] if n % 10 else "")


def to_digits(s):
    if "十" not in s:
        return "".join(str(CN.index(c)) for c in s)
    a, b = s.split("十", 1)
    return str((CN.index(a) if a else 1) * 10 + (CN.index(b) if b else 0))


ADDRESS = re.compile(r"^(?:\[\d+\]|\d+)?(?P<city>..[縣市])(?P<town>前鎮區|平鎮區|左鎮區|新市區|.{1,3}?[鄉鎮市區])(?P<rest>.+)$")
VILLAGE = re.compile(r"^(?P<v>.{1,4}?[里村])(?P<n>\d+鄰)?")
NUMBER = re.compile(r"^(?P<road>.*?)(?P<no>\d+)(?:[之-](?P<sub>\d+))?(?:號(?:之(?P<sub2>\d+))?|[、及,.-])")


def parse(address):
    """地址 → [((縣市, 鄉鎮市區, 路段巷弄), 號, 之)]，由最可能的解讀排起。"""
    m = ADDRESS.match(tidy(address))
    if not m:
        return []
    rest = re.sub(r"[一二三四五六七八九十]+(?=[巷弄號鄰])", lambda x: to_digits(x[0]) if x[0].count("十") < 2 else x[0], m["rest"])
    rest = re.sub(r"^\d+鄰", "", rest)
    rest = re.sub(r"\d+(?=[街路段])", lambda x: to_cn(x[0]), rest)
    v = VILLAGE.match(rest)
    forms = [rest]
    if v:
        bare = rest[v.end():]
        forms = [bare] if v["n"] else [rest, bare]      # 沒有「鄰」時，「里」可能是路名的一部分
        if not re.search("[路街道]", bare):
            forms.append(v["v"] + re.sub(r"^\D*", "", bare))      # 鄉間以村里編門牌
    out = []
    for f in forms:
        n = NUMBER.match(f)
        if n and n["road"]:
            key = (m["city"], m["town"], n["road"]), int(n["no"]), int(n["sub"] or n["sub2"] or 0)
            if key not in out:
                out.append(key)
    return out


def metres_between(a, b):
    return math.hypot((a["lat"] - b["lat"]) * 110574, (a["lon"] - b["lon"]) * 111320 * math.cos(math.radians(a["lat"])))


def geocode(places, addresses):
    """addresses 產生 (地址, lat, lon)。為 places 補上 lat、lon，回傳定位方式統計。

    已有座標的，只在門牌完全相符卻相差超過 1 公里時改正（名錄偶有座標填錯）。"""
    for p in places:
        p["keys"] = parse(p["address"])
    roads = {k[0]: defaultdict(dict) for p in places for k in p["keys"]}
    for text, lat, lon in addresses:
        for road, no, sub in parse(text):
            if road in roads:
                roads[road][no].setdefault(sub, (lat, lon))
    stats = Counter()
    for p in places:
        how, spot = locate(p.pop("keys"), roads)
        if "lat" in p:
            if how != "門牌相符" or metres_between(p, {"lat": spot[0], "lon": spot[1]}) < 1000:
                continue
            how = "改正座標"
        stats[p["amenity"], how] += 1
        if spot:
            p["lat"], p["lon"] = spot
    return stats


def locate(keys, roads):
    for road, no, sub in keys:
        if sub in roads[road].get(no, {}):
            return "門牌相符", roads[road][no][sub]
    for road, no, sub in keys:
        if no in roads[road]:
            return "同號", next(iter(roads[road][no].values()))
    for road, no, sub in keys:      # 同一條路上同側、差 10 號以內的門牌，通常在數十公尺內
        near = [n for n in roads[road] if n % 2 == no % 2 and abs(n - no) <= 10]
        if near:
            return "鄰近門牌", next(iter(roads[road][min(near, key=lambda n: abs(n - no))].values()))
    return "無法定位", None


LEVELS = [("國中小", "ej"), ("中小學", "ejs"), ("國小", "e"), ("實小", "e"), ("小學", "e"), ("國中", "j"), ("附中", "js"), ("中學", "js")] + [
    (w, "s") for w in ("高中", "高職", "高商", "高工", "工商", "家商", "商工", "商水", "農工", "商職", "工家", "海事", "體中")]


def school_key(name):
    """學校名稱 → (主名, 學制)。例：臺北市信義區信義國民小學、市立信義國小 → ("信義", {"e"})"""
    s = re.sub(r"[((].*?[))]", "", tidy(name))
    s = re.sub(r"^..[縣市](?=.{2})", "", s)
    s = re.sub(r"^(?:公立|私立|國立|縣立|市立|立|財團法人)", "", s)
    s = re.sub(r"^(?:前鎮區|平鎮區|左鎮區|新市區|(?!前鎮).{1,3}?[鄉鎮市區])(?=.{2,}[學中小])", "", s)
    s = re.sub(r"^(?:私立|市立|縣立|立)", "", s).replace("實驗", "")
    s = s.replace("國民中小學", "國中小").replace("國民小學", "國小").replace("國民中學", "國中")
    s = re.sub("高級(?:中等學校|中學)", "高中", s)
    s = re.sub("高級(?:工業|商業|工商|家事|農工|海事)*職業學校", "高職", s)
    hits = [(s.find(word), level) for word, level in LEVELS if word in s]
    return (s[:min(hits)[0]], set(min(hits)[1])) if hits else (s, set("ejs"))


def clinic_key(name):
    return re.sub("醫療社團法人|醫療財團法人|聯合|專科|診所|醫院", "", tidy(name)) or tidy(name)


def kindergarten_key(name):
    s = re.sub(r"[((].*?[))]", "", tidy(name)).replace("國民小學", "國小").replace("幼稚園", "幼兒園")
    s = re.sub(r"^..[縣市](?=.{2})", "", s)
    s = re.sub(r"^(?:公立|私立|國立|縣立|市立|立)", "", s)
    return re.sub("財團法人|附設|附屬|附幼|幼兒園|托兒所|非營利|實驗|私立|市立|縣立", "", s) or s


def pharmacy_key(name):
    return re.sub("健保|特約|連鎖|藥師|藥局|藥房", "", tidy(name)) or tidy(name)


def brand_of(name):
    return next((b for b, words in BRANDS.items() if re.search(words, name, re.I)), "")


def power_key(name):
    """「Gogoro 中油八堵加油站」、「八堵站」→「八堵」；只有品牌的則為空字串。"""
    s = re.sub(r"gogoro|ionex|network|台灣中油|臺灣中油|中油|加油站|電池交換站|換電站", "", re.sub(r"[((].*?[))]", "", tidy(name)), flags=re.I)
    return re.sub("站[A-Z]?$", "", s)


def bike_key(name):
    """「YouBike2.0_捷運市政府站(3號出口)」→「捷運市政府站」"""
    return re.sub(r"[((].*?[))]", "", re.sub(r"^you ?bike ?\d?\.?\d?_?", "", tidy(name), flags=re.I))


def same(a, b, metres):
    """a、b 是否為同一處：(amenity, 名稱)。"""
    if a["amenity"] == "bicycle_rental":
        if b["amenity"] != "bicycle_rental":
            return False
        # 大站常分成相鄰的兩個站（如 A、B 站），只在名稱相同或幾乎同一點時才算重複
        x, y = bike_key(a["name"]), bike_key(b["name"])
        return metres < 20 or metres < 150 and x != "" and x == y
    if a["amenity"] in ("battery_swap", "charging_station"):
        if a["amenity"] != b["amenity"]:
            return False
        x, y = a.get("brand") or brand_of(a["name"]), b.get("brand") or brand_of(b["name"])
        if x and y and x != y:
            return False        # 不同品牌的換電站常設在一起，要分開算
        # 換電站在各名錄的站名一致，但門牌推算的位置可能差數百公尺；充電站則常有同名的不同停車場
        return metres < 60 or a["amenity"] == "battery_swap" and metres < 1000 and power_key(a["name"]) == power_key(b["name"]) != ""
    if a["amenity"] == "fuel":
        return b["amenity"] == "fuel" and metres < 150      # 兩邊取點位置不同，站體也大
    if a["amenity"] == "school":
        if b["amenity"] != "school":
            return False
        if not b["name"]:
            return metres < 200
        (x, lx), (y, ly) = school_key(a["name"]), school_key(b["name"])
        if not lx & ly:
            return bool(x) and x == y and metres < 150      # 國中小合校在名錄中分列兩筆
        # 簡稱與全名：近處只要有兩個字相連相同；較遠則要主名相同（門牌可能定位到同村別處）
        alike = any(x[i:i + 2] in y for i in range(len(x) - 1))
        return metres < 60 or metres < 300 and alike or metres < 2500 and bool(x) and x == y
    if a["amenity"] == "kindergarten":
        if b["amenity"] != "kindergarten":
            return False
        x, y = kindergarten_key(a["name"]), kindergarten_key(b["name"])
        if not b["name"]:
            return metres < 60
        if "id" not in b:      # 與 OpenStreetMap 比對：同一棟多半是改名前後的同一家
            if metres < 30 or metres < 60 and any(x[i:i + 2] in y for i in range(len(x) - 1)):
                return True
        return metres < 200 and (x in y or y in x)
    if a["amenity"] == "pharmacy":
        if b["amenity"] != "pharmacy":
            return False
        if not b["name"]:
            return metres < 30
        x, y = pharmacy_key(a["name"]), pharmacy_key(b["name"])
        # 醫院旁常有多家藥局相鄰，所以不能只看距離；簡稱（如「大樹」）只和 OpenStreetMap 比對
        alike = "id" not in b and any(x[i:i + 2] in y for i in range(len(x) - 1))
        return metres < 200 and (x in y or y in x) or metres < 60 and alike
    if b["amenity"] not in ("clinic", "doctors", "hospital"):
        return False
    if not b["name"]:
        return metres < 30
    x, y = clinic_key(a["name"]), clinic_key(b["name"])
    return metres < 200 and (x in y or y in x)


def merge(places, existing):
    """places 中不在 existing、也不彼此重複者。每項需有 amenity、name、lat、lon。"""
    size, grid, added = .01, defaultdict(list), []
    def cell(p):
        return int(p["lat"] // size), int(p["lon"] // size)
    for p in existing:
        grid[cell(p)].append(p)
    for p in places:
        y, x = cell(p)
        near = (q for i in range(-3, 4) for j in range(-3, 4) for q in grid.get((y + i, x + j), ()))
        if not any(same(p, q, metres_between(p, q)) for q in near):
            added.append(p)
            grid[y, x].append(p)
    return added
