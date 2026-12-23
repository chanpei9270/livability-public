import Foundation

/// 線上查詢時的設施規則，與 pois.py 相同；改動時兩邊要一起改（測試會對照 score.js）。
enum PoiRules {
    static let rules: [(minutes: Int, key: String, values: Set<String>)] = [
        (12, "shop", ["convenience"]),
        (18, "shop", ["supermarket", "greengrocer"]),
        (18, "amenity", ["marketplace", "pharmacy"]),
        (15, "amenity", ["restaurant", "fast_food", "cafe", "food_court"]),
        (20, "amenity", ["school", "kindergarten", "clinic", "doctors", "hospital"]),
        (20, "railway", ["station", "halt", "tram_stop", "subway_entrance"]),
        (10, "highway", ["bus_stop"]),
        (10, "amenity", ["bicycle_rental"]),
        (15, "leisure", ["park", "playground"]),
        (20, "amenity", ["fuel", "charging_station"]),
        (15, "amenity", ["battery_swap"]),
    ]
    private static let kept = ["name", "name:zh", "ref", "shop", "amenity", "leisure", "railway", "highway"]

    static func radius(_ minutes: Int) -> Int { minutes * 80 + 80 }

    private static func has(_ text: String, _ pattern: String) -> Bool {
        text.range(of: pattern, options: [.regularExpression, .caseInsensitive]) != nil
    }

    static func isBikeshare(_ t: [String: String]) -> Bool {
        let text = ["brand", "network", "operator", "name"].map { t[$0] ?? "" }.joined(separator: " ")
        if has(text, "pbike") { return false }
        return t["rental"] == "city_bike" || t["bicycle_rental"] == "docking_station" || has(text, "you ?bike|微笑單車|moovo|k-?bike")
    }

    private static func energy(_ t: [String: String]) -> String? {
        let text = ["name", "brand", "network", "operator", "description"].map { t[$0] ?? "" }.joined(separator: " ")
        if ["private", "no"].contains(t["access"]) { return nil }
        if t["amenity"] == "fuel" { return text.contains("漁船") ? nil : "fuel" }
        if t["amenity"] == "battery_swap" || has(text, #"gogoro|睿能|gostation|ionex|光陽|換電|電池交換|ez ?swap|\bbes\b|城市動力"#) { return "battery_swap" }
        return has(text, "手機|電動機車|電動自行車|電動二輪") || t["motorcar"] == "no" ? nil : "charging_station"
    }

    /// 改成評分用的標籤；與評分無關則為 nil。
    static func tags(_ raw: [String: String]) -> [String: String]? {
        var t = raw
        if ["fuel", "charging_station", "battery_swap"].contains(raw["amenity"]) {
            t["amenity"] = energy(raw)
            if t["amenity"] != nil { t["name"] = raw["name"] ?? raw["brand"] ?? raw["operator"] }
        }
        if t["amenity"] == "bicycle_rental" && !isBikeshare(t) { return nil }
        guard rules.contains(where: { t[$0.key].map($0.values.contains) ?? false }) else { return nil }
        return t.filter { kept.contains($0.key) }
    }

    static func overpassQuery(lat: Double, lon: Double) -> String {
        func select(_ list: [(minutes: Int, key: String, values: Set<String>)]) -> String {
            list.map { "  \($0.key == "highway" ? "node" : "nwr")(around:\(radius($0.minutes)),\(lat),\(lon))[\($0.key)~\"^(\($0.values.sorted().joined(separator: "|")))$\"];" }
                .joined(separator: "\n")
        }
        return """
        [out:json][timeout:40];
        (
        \(select(rules.filter { $0.key != "leisure" }))
        );
        out tags center;
        (
        \(select(rules.filter { $0.key == "leisure" }))
        );
        out tags geom;
        """
    }

    /// 只有公園保留邊界，其他設施只留中心點。
    static func place(_ el: [String: Any]) -> [String: Any]? {
        guard let raw = el["tags"] as? [String: String], let tags = tags(raw) else { return nil }
        let members = (el["members"] as? [[String: Any]] ?? []).filter { $0["role"] as? String != "inner" }
        let lines = ([el["geometry"]] + members.map { $0["geometry"] }).compactMap { ring -> [[Double]]? in
            let points = (ring as? [Any])?.compactMap { p -> [Double]? in
                guard let p = p as? [String: Double], let lat = p["lat"], let lon = p["lon"] else { return nil }
                return [lat, lon]
            }
            return points?.isEmpty == false ? points : nil
        }
        let points = lines.flatMap { $0 }
        var out: [String: Any] = ["tags": tags]
        let center = el["center"] as? [String: Any] ?? el
        if let lat = center["lat"] as? Double, let lon = center["lon"] as? Double {
            out["lat"] = lat; out["lon"] = lon
        } else if !points.isEmpty {
            let lats = points.map { $0[0] }, lons = points.map { $0[1] }
            out["lat"] = (lats.min()! + lats.max()!) / 2; out["lon"] = (lons.min()! + lons.max()!) / 2
        } else { return nil }
        if points.count > 1, ["park", "playground"].contains(tags["leisure"]) { out["lines"] = lines }
        return out
    }
}
