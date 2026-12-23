#!/usr/bin/env python3
"""下載台灣的 OpenStreetMap 資料與政府的診所、學校、加油站與充換電站名錄，挑出評分用的設施存進 SQLite。

用法：.venv/bin/python -I import_taiwan.py [--no-download]
"""
import hashlib, json, os, sqlite3, sys, time, urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))       # -I 模式不會自動加入
import osmium
from osmium import filter as of, osm
import gov, tdx
from pois import CELL, RULES, reach, simplify

URL = "https://download.geofabrik.de/asia/taiwan-latest.osm.pbf"
DOWNLOAD = HERE / ".data" / "download"
GOV = DOWNLOAD / "gov"
TDX_KEY = HERE / ".data" / "tdx.json"
PBF, DB = DOWNLOAD / "taiwan.osm.pbf", HERE / ".data" / "taiwan.sqlite"
KEYS = sorted({key for _, key, _ in RULES})
MIN_NODES = 20      # 格內節點太少視為不在資料範圍內（例如延伸到境外的航線）


def progress(step, percent=None):
    """網頁按鈕啟動時，供 updater.py 讀取的進度。"""
    if os.environ.get("LIVABILITY_PROGRESS"):
        print("@" + json.dumps({"step": step, "percent": percent}), flush=True)


def lock(file):
    """鎖定檔案；已被另一個匯入鎖定時丟出 OSError。程式結束時自動解除。"""
    try:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:             # Windows
        import msvcrt
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)


def swap(new, old):
    """以新檔取代舊檔。Windows 不能取代正被讀取的檔案，所以等查詢結束再試。"""
    for _ in range(100):
        try:
            return os.replace(new, old)
        except PermissionError:
            time.sleep(.1)
    os.replace(new, old)


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "livability-score/0.1"}), timeout=60)


def download():
    DOWNLOAD.mkdir(parents=True, exist_ok=True)
    progress("下載地圖資料", 0)
    if PBF.exists():
        with fetch(URL + ".md5") as r, open(PBF, "rb") as f:
            if hashlib.file_digest(f, "md5").hexdigest() == r.read().decode().split()[0]:
                print("地圖資料已是最新，不必重新下載", flush=True)
                return
    tmp, md5, size = PBF.with_suffix(".part"), hashlib.md5(), 0
    with fetch(URL) as r, open(tmp, "wb") as f:
        final = r.url                # 轉址後的當日檔名，MD5 要取同一天的
        total = int(r.headers.get("Content-Length") or 0)
        print("下載", final, flush=True)
        while chunk := r.read(1 << 20):
            f.write(chunk); md5.update(chunk)
            if total and size * 100 // total != (size + len(chunk)) * 100 // total:
                progress("下載地圖資料", (size + len(chunk)) * 100 // total)
            size += len(chunk)
    with fetch(final + ".md5") as r:
        expected = r.read().decode().split()[0]
    if md5.hexdigest() != expected:
        tmp.unlink()
        sys.exit("MD5 不符，已刪除下載檔，原有資料未變動")
    swap(tmp, PBF)
    print(f"完成 {size / 1e6:.0f} MB，MD5 相符", flush=True)


def coords(way):
    return [(n.lat, n.lon) for n in way.nodes if n.location.valid()]


def extract():
    """產生 (分鐘, 設施)。"""
    path = str(PBF)
    relations, wanted = [], set()
    for r in osmium.FileProcessor(path, osm.RELATION).with_filter(of.KeyFilter(*KEYS)):
        tags = dict(r.tags)
        if reach(tags) and tags.get("highway") != "bus_stop":
            ways = [m.ref for m in r.members if m.type == "w" and m.role != "inner"]
            relations.append((r.id, tags, ways)); wanted.update(ways)

    shapes = {}
    if wanted:
        for w in osmium.FileProcessor(path, osm.NODE | osm.WAY).with_locations().with_filter(of.IdFilter(wanted)):
            if w.is_way():
                shapes[w.id] = coords(w)
    for rid, tags, ways in relations:
        yield reach(tags), simplify("relation", rid, tags, [shapes[w] for w in ways if shapes.get(w)])

    for o in osmium.FileProcessor(path, osm.NODE | osm.WAY).with_locations().with_filter(of.KeyFilter(*KEYS)):
        tags = dict(o.tags)
        minutes = reach(tags)
        if not minutes:
            continue
        if o.is_node():
            yield minutes, simplify("node", o.id, tags, [], (o.lat, o.lon))
        elif tags.get("highway") != "bus_stop":
            yield minutes, simplify("way", o.id, tags, [coords(o)])


def addresses():
    """OpenStreetMap 的門牌點：(完整地址, 緯度, 經度)。"""
    for n in osmium.FileProcessor(str(PBF), osm.NODE).with_filter(of.KeyFilter("addr:full")):
        yield n.tags["addr:full"], n.lat, n.lon


def official(existing):
    """政府名錄中，OpenStreetMap 還沒有的設施。"""
    progress("以門牌定位政府名錄")
    places = tdx.load(GOV) + gov.load(GOV)     # 排前面的優先，重複的留 TDX
    stats = gov.geocode(places, addresses())
    print("政府名錄定位：", {" ".join(k): n for k, n in sorted(stats.items())}, flush=True)
    added = gov.merge([p for p in places if "lat" in p], existing)
    print("新增：", dict(Counter(p["amenity"] for p in added)), flush=True)
    for p in added:
        yield {"id": p["id"], "tags": {**p.get("tags", {}), "name": p["name"], "amenity": p["amenity"]}, "lat": round(p["lat"], 6), "lon": round(p["lon"], 6)}


def build():
    started = time.time()
    tmp = DB.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE poi(id INTEGER PRIMARY KEY, minutes INTEGER, json TEXT);
        CREATE VIRTUAL TABLE box USING rtree(id, lat0, lat1, lon0, lon1);
        CREATE TABLE cell(y INTEGER, x INTEGER, PRIMARY KEY(y, x)) WITHOUT ROWID;
    """)
    kinds = Counter()
    progress("擷取設施")
    found = [(m, p) for m, p in extract() if p]
    if not found:
        sys.exit("沒有取得任何設施，原有資料未變動")
    print(f"OpenStreetMap 設施 {len(found)} 筆，{time.time() - started:.0f} 秒", flush=True)
    existing = [{"amenity": p["tags"]["amenity"], "name": p["tags"].get("name", ""), "lat": p["lat"], "lon": p["lon"]}
                for _, p in found if p["tags"].get("amenity") in ("school", "kindergarten", "clinic", "doctors", "hospital", "pharmacy", "fuel", "charging_station", "battery_swap", "bicycle_rental")]
    found += [(reach(p["tags"]), p) for p in official(existing)]
    for minutes, p in found:
        pts = [q for line in p.get("lines", []) for q in line] or [(p["lat"], p["lon"])]
        i = db.execute("INSERT INTO poi(minutes, json) VALUES(?, ?)", (minutes, json.dumps(p, ensure_ascii=False))).lastrowid
        db.execute("INSERT INTO box VALUES(?, ?, ?, ?, ?)", (i, min(q[0] for q in pts), max(q[0] for q in pts),
                                                              min(q[1] for q in pts), max(q[1] for q in pts)))
        for _, key, values in RULES:
            if p["tags"].get(key) in values:
                kinds[p["tags"][key]] += 1
    progress("計算涵蓋範圍")
    cells = Counter()
    for n in osmium.FileProcessor(str(PBF), osm.NODE):
        cells[int(n.lat // CELL), int(n.lon // CELL)] += 1
    db.executemany("INSERT INTO cell VALUES(?, ?)", [c for c, n in cells.items() if n >= MIN_NODES])
    stamp = osmium.io.Reader(str(PBF)).header().get("osmosis_replication_timestamp", "")
    db.execute("INSERT INTO meta VALUES('timestamp', ?)", (stamp,))
    db.commit(); db.close()
    swap(tmp, DB)             # 執行中的伺服器下次查詢就會用新資料
    print(dict(kinds.most_common()))
    print(f"{DB.name}: {DB.stat().st_size / 1e6:.0f} MB，資料時間 {stamp}，共 {time.time() - started:.0f} 秒")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # Windows 終端機預設可能不是 UTF-8
    DB.parent.mkdir(exist_ok=True)
    try:
        lock_file = open(DB.parent / "lock", "w")       # 保持開啟，直到程式結束
        lock(lock_file)
    except OSError:
        sys.exit("另一個匯入正在進行中")
    if "--no-download" not in sys.argv:
        download()
        progress("下載政府名錄")
        gov.download(GOV, fetch)
        tdx.download(GOV, TDX_KEY, lambda percent: progress("下載政府名錄", percent))
    build()
