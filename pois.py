"""評分用到的設施種類。線上查詢與本機匯入共用；分鐘數對應 public/score.js 的 max。"""
import re

RULES = [   # (最長步行分鐘, 標籤, 值)
    (12, "shop", {"convenience"}),
    (18, "shop", {"supermarket", "greengrocer"}),
    (18, "amenity", {"marketplace", "pharmacy"}),
    (15, "amenity", {"restaurant", "fast_food", "cafe", "food_court"}),
    (20, "amenity", {"school", "kindergarten", "clinic", "doctors", "hospital"}),
    (20, "railway", {"station", "halt", "tram_stop", "subway_entrance"}),
    (10, "highway", {"bus_stop"}),
    (10, "amenity", {"bicycle_rental"}),     # 只收公共自行車，見 is_bikeshare()
    (15, "leisure", {"park", "playground"}),
    (20, "amenity", {"fuel", "charging_station"}),     # 充電站只收汽車用的，見 energy()
    (15, "amenity", {"battery_swap"}),       # 自訂值：OpenStreetMap 把機車換電站也標成 charging_station
]
TAGS = ("name", "name:zh", "ref", "shop", "amenity", "leisure", "railway", "highway")
BIKESHARE = re.compile("you ?bike|微笑單車|moovo|k-?bike", re.I)
DEFUNCT = re.compile("pbike", re.I)     # 屏東 Pbike 已於 2023-02-28 停止營運，地圖上仍有舊站點
SWAP = re.compile(r"gogoro|睿能|gostation|ionex|光陽|換電|電池交換|ez ?swap|\bbes\b|城市動力", re.I)
NOT_CAR = re.compile("手機|電動機車|電動自行車|電動二輪")
CELL = 0.01      # 判斷某處是否在本機資料範圍內的格子大小（度）


def radius(minutes):
    return minutes * 80 + 80     # 每分鐘 80 m，加上座標取整的誤差


def is_bikeshare(tags):
    """有固定站點的公共自行車（YouBike、Moovo、K-Bike 等），不含一般租車店。"""
    text = " ".join(tags.get(k, "") for k in ("brand", "network", "operator", "name"))
    if DEFUNCT.search(text):
        return False
    return (tags.get("rental") == "city_bike" or tags.get("bicycle_rental") == "docking_station"
            or bool(BIKESHARE.search(text)))


def energy(tags):
    """加油站、充電站、換電站的種類；不對外開放、船用、手機或機車插座則為 None。"""
    text = " ".join(tags.get(k, "") for k in ("name", "brand", "network", "operator", "description"))
    if tags.get("access") in ("private", "no"):
        return None
    if tags["amenity"] == "fuel":
        return None if "漁船" in text else "fuel"
    if tags["amenity"] == "battery_swap" or SWAP.search(text):
        return "battery_swap"
    return None if NOT_CAR.search(text) or tags.get("motorcar") == "no" else "charging_station"


def normalize(tags):
    """把能源設施改成評分用的種類；沒有名稱時以品牌代替。"""
    if tags.get("amenity") not in ("fuel", "charging_station", "battery_swap"):
        return tags
    out = {k: v for k, v in tags.items() if k != "amenity"}
    kind = energy(tags)
    if kind:
        out["amenity"] = kind
        name = tags.get("name") or tags.get("brand") or tags.get("operator")
        if name:
            out["name"] = name
    return out


def reach(tags):
    """設施會影響評分的最長步行分鐘；與評分無關則為 None。"""
    tags = normalize(tags)
    if tags.get("amenity") == "bicycle_rental" and not is_bikeshare(tags):
        return None
    return max((m for m, key, values in RULES if tags.get(key) in values), default=None)


def simplify(kind, osm_id, tags, lines, center=None):
    """lines 是座標環的清單。只有公園保留邊界，其他設施取外框中心。"""
    tags = normalize(tags)
    out = {"id": f"{kind}/{osm_id}", "tags": {k: tags[k] for k in TAGS if k in tags}}
    pts = [p for line in lines for p in line]
    if center is None:
        if not pts:
            return None
        lats, lons = [p[0] for p in pts], [p[1] for p in pts]
        center = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
    if len(pts) > 1 and tags.get("leisure") in ("park", "playground"):
        out["lines"] = [[[round(a, 5), round(b, 5)] for a, b in line] for line in lines if line]
    out["lat"], out["lon"] = round(center[0], 6), round(center[1], 6)
    return out
