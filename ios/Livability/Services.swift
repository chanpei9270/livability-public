import CryptoKit
import Foundation

struct Place: Codable, Hashable {
    let lat, lon: Double
    var name: String
}

struct ReachArea {
    let minutes: Int
    let polygons: [[[[Double]]]]        // 多邊形 → 環 → [經度, 緯度]
}

struct ServiceError: Error {}

/// 公開服務的使用規範：每秒最多一次。
private actor Throttle {
    private var next = ContinuousClock.now
    func wait() async throws {
        let slot = max(next, .now)
        next = slot + .milliseconds(1100)
        try await Task.sleep(until: slot, clock: .continuous)
    }
}

/// OpenStreetMap 的公開服務，行為與 server.py 相同：快取、限速、重試。
enum Services {
    private static let overpass = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
    private static let nominatimBase = "https://nominatim.openstreetmap.org", valhallaBase = "https://valhalla1.openstreetmap.de"
    private static let nominatimTurn = Throttle(), valhallaTurn = Throttle()
    private static let day = 86400.0
    private static let folder = URL.cachesDirectory.appending(path: "services")

    // MARK: 基礎

    private static func fetch(_ url: String, body: Data? = nil, type: String? = nil, timeout: TimeInterval) async throws -> Data {
        var request = URLRequest(url: URL(string: url)!, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.setValue("livability-score-ios/0.1", forHTTPHeaderField: "User-Agent")
        if let body { request.httpMethod = "POST"; request.httpBody = body; request.setValue(type, forHTTPHeaderField: "Content-Type") }
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200, (try? JSONSerialization.jsonObject(with: data)) != nil else { throw ServiceError() }
        return data
    }

    /// 有效快取直接用；上游失敗時退回過期快取。
    private static func cached(_ key: String, days: Double, _ load: () async throws -> Data) async throws -> Data {
        let name = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
        let file = folder.appending(path: name)
        let saved = (try? file.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
        if let saved, Date.now.timeIntervalSince(saved) < days * day, let data = try? Data(contentsOf: file) { return data }
        do {
            let data = try await load()
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try? data.write(to: file, options: .atomic)
            return data
        } catch {
            if !Task.isCancelled, let data = try? Data(contentsOf: file) { return data }
            throw error
        }
    }

    private static func query(_ params: [String: String]) -> String {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        return params.sorted { $0.key < $1.key }
            .map { "\($0.key)=\($0.value.addingPercentEncoding(withAllowedCharacters: allowed)!)" }.joined(separator: "&")
    }

    // MARK: 地址

    private struct Hit: Decodable {
        let lat, lon: String
        let display_name: String
        let name, category: String?
        let address: Address?
        struct Address: Decodable { let road: String? }
    }

    private static func nominatim(_ path: String, _ params: [String: String]) async throws -> Data {
        let url = "\(nominatimBase)/\(path)?" + query(params.merging(["format": "jsonv2", "accept-language": "zh-TW"]) { a, _ in a })
        return try await cached(url, days: 30) {
            try await nominatimTurn.wait()
            return try await fetch(url, timeout: 15)
        }
    }

    static func search(_ text: String) async throws -> [Place] {
        try JSONDecoder().decode([Hit].self, from: await nominatim("search", ["q": text, "limit": "5"])).compactMap {
            guard let lat = Double($0.lat), let lon = Double($0.lon) else { return nil }
            return Place(lat: lat, lon: lon, name: $0.display_name)
        }
    }

    static func reverse(lat: Double, lon: Double) async throws -> String {
        try JSONDecoder().decode(Hit.self, from: await nominatim("reverse", ["lat": String(format: "%.4f", lat), "lon": String(format: "%.4f", lon), "zoom": "18"])).display_name
    }

    /// 「健身房」這類統稱很少寫在店名裡，另外用設施分類找。與 server.py 的 KINDS 相同（測試會檢查）。
    static let kinds = [
        "健身房": "leisure=fitness_centre", "銀行": "amenity=bank", "郵局": "amenity=post_office", "提款機": "amenity=atm", "atm": "amenity=atm",
        "咖啡": "amenity=cafe", "咖啡店": "amenity=cafe", "咖啡廳": "amenity=cafe", "圖書館": "amenity=library", "電影院": "amenity=cinema",
        "停車場": "amenity=parking", "警察局": "amenity=police", "牙醫": "amenity=dentist", "動物醫院": "amenity=veterinary", "獸醫": "amenity=veterinary",
        "書店": "shop=books", "麵包店": "shop=bakery", "寵物店": "shop=pet", "理髮店": "shop=hairdresser", "美髮": "shop=hairdresser",
        "洗衣店": "shop=laundry", "五金行": "shop=hardware",
    ]

    /// 步行 30 分鐘內（直線 2.4 公里）符合關鍵字的地方。
    static func nearby(_ keyword: String, lat: Double, lon: Double) async throws -> [[String: Any]] {
        let lat = (lat * 1000).rounded() / 1000, lon = (lon * 1000).rounded() / 1000
        var found: [String: Hit] = [:]
        for text in [keyword] + (kinds[keyword.lowercased()].map { ["[\($0)]"] } ?? []) {
            var metres = 2500.0
            for _ in 0..<4 {
                let dy = metres / 110574, dx = metres / (111320 * max(cos(lat * .pi / 180), 0.01))
                let box = [lon - dx, lat - dy, lon + dx, lat + dy].map { String(format: "%.4f", $0) }.joined(separator: ",")
                let hits = try JSONDecoder().decode([Hit].self, from: await nominatim("search", ["q": text, "limit": "40", "bounded": "1", "addressdetails": "1", "viewbox": box]))
                for h in hits where !["highway", "boundary"].contains(h.category) { found["\(h.lat),\(h.lon)"] = h }     // 同名的道路、站牌、行政區不算
                if hits.count < 40 { break }
                metres /= 2         // 單次最多 40 筆，滿了表示可能漏掉較近的，縮小範圍再查
            }
        }
        return found.values.compactMap { h in
            guard let lat = Double(h.lat), let lon = Double(h.lon) else { return nil }
            let name = (h.name?.isEmpty == false ? h.name! : keyword) + (h.address?.road.map { "（\($0)）" } ?? "")
            return ["lat": lat, "lon": lon, "tags": ["name": name]]
        }
    }

    // MARK: 設施

    /// 設施的 JSON 陣列。
    static func pois(lat: Double, lon: Double) async throws -> String {
        if let local = TaiwanData.pois(lat: lat, lon: lon) { return local }
        // 取整到約 100 m，鄰近的點共用快取；精確距離由評分模型計算
        let lat = (lat * 1000).rounded() / 1000, lon = (lon * 1000).rounded() / 1000
        let data = try await cached("pois:v1:\(lat):\(lon)", days: 14) {
            let body = Data(query(["data": PoiRules.overpassQuery(lat: lat, lon: lon)]).utf8)
            for wait in [0, 3, 8] {
                try await Task.sleep(for: .seconds(wait))
                for url in overpass {
                    do {
                        let data = try await fetch(url, body: body, type: "application/x-www-form-urlencoded", timeout: 60)
                        // 逾時會回 200 和不完整的資料，只在 remark 說明，不能拿來評分
                        guard let reply = try JSONSerialization.jsonObject(with: data) as? [String: Any], let elements = reply["elements"] as? [[String: Any]],
                              !(reply["remark"] as? String ?? "").contains("error") else { throw ServiceError() }
                        return try JSONSerialization.data(withJSONObject: elements.compactMap(PoiRules.place))
                    } catch { try Task.checkCancellation() }
                }
            }
            throw ServiceError()
        }
        return String(decoding: data, as: UTF8.self)
    }

    // MARK: 步行路線

    private static func valhalla(_ path: String, _ params: [String: Any]) async throws -> Data {
        var params = params
        params["costing"] = "pedestrian"
        params["costing_options"] = ["pedestrian": ["walking_speed": 4.8]]
        let body = try JSONSerialization.data(withJSONObject: params, options: .sortedKeys)
        return try await cached("\(path):\(String(decoding: body, as: UTF8.self))", days: 14) {
            try await valhallaTurn.wait()
            return try await fetch("\(valhallaBase)/\(path)", body: body, type: "application/json", timeout: 20)
        }
    }

    private static func point(_ lat: Double, _ lon: Double) -> [String: Double] {
        ["lat": (lat * 1e5).rounded() / 1e5, "lon": (lon * 1e5).rounded() / 1e5]
    }

    /// 走不到的為 nil。
    static func walkMinutes(lat: Double, lon: Double, targets: [[Double]]) async throws -> [Double?] {
        struct Reply: Decodable {
            struct Cell: Decodable { let time: Double?; let to_index: Int }
            let sources_to_targets: [[Cell]]
        }
        let data = try await valhalla("sources_to_targets", ["sources": [point(lat, lon)], "targets": targets.map { point($0[0], $0[1]) }])
        var out = [Double?](repeating: nil, count: targets.count)
        for c in try JSONDecoder().decode(Reply.self, from: data).sources_to_targets.first ?? [] where out.indices.contains(c.to_index) {
            out[c.to_index] = c.time.map { $0 / 60 }
        }
        return out
    }

    /// 5／10／15 分鐘內走得到的範圍，由小到大。
    static func reach(lat: Double, lon: Double) async throws -> [ReachArea] {
        let data = try await valhalla("isochrone", ["locations": [point(lat, lon)], "polygons": true, "contours": [5, 10, 15].map { ["time": $0] }])
        let features = (try JSONSerialization.jsonObject(with: data) as? [String: Any])?["features"] as? [[String: Any]] ?? []
        return features.compactMap { f in
            guard let g = f["geometry"] as? [String: Any], let minutes = ((f["properties"] as? [String: Any])?["contour"] as? NSNumber)?.intValue else { return nil }
            if let polygon = g["coordinates"] as? [[[Double]]] { return ReachArea(minutes: minutes, polygons: [polygon]) }
            return (g["coordinates"] as? [[[[Double]]]]).map { ReachArea(minutes: minutes, polygons: $0) }
        }.sorted { $0.minutes < $1.minutes }
    }

    /// 步行路線，[[緯度, 經度]]。
    static func route(lat: Double, lon: Double, to target: [Double]) async throws -> [[Double]] {
        struct Reply: Decodable {
            struct Trip: Decodable { struct Leg: Decodable { let shape: String }; let legs: [Leg] }
            let trip: Trip
        }
        let data = try await valhalla("route", ["locations": [point(lat, lon), point(target[0], target[1])]])
        guard let shape = try JSONDecoder().decode(Reply.self, from: data).trip.legs.first?.shape else { throw ServiceError() }
        return decodeShape(shape)
    }

    /// Valhalla 的 polyline，精度 6 位。
    static func decodeShape(_ shape: String) -> [[Double]] {
        var bytes = shape.utf8.makeIterator(), lat = 0, lon = 0, out: [[Double]] = []
        func next() -> Int? {
            var result = 0, shift = 0
            while let c = bytes.next() {
                let b = Int(c) - 63
                result |= (b & 31) << shift
                shift += 5
                if b < 32 { return result & 1 == 1 ? ~(result >> 1) : result >> 1 }
            }
            return nil
        }
        while let dy = next(), let dx = next() {
            lat += dy; lon += dx
            out.append([Double(lat) / 1e6, Double(lon) / 1e6])
        }
        return out
    }
}
