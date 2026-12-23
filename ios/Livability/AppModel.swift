import CoreLocation
import Observation
import SwiftUI

struct SavedPlace: Codable, Identifiable {
    struct Item: Codable { let id: String; let score: Double }
    var place: Place
    var routed: Bool
    var scores: [Item]
    var id: String { "\(place.lat),\(place.lon)" }
}

@MainActor @Observable
final class AppModel {
    enum Status: Equatable { case loading(String), ready, failed }
    struct Info: Decodable { let categories: [Category]; let keywordWeight: Int; let presets: [Preset] }

    static let levels = ["不考慮", "很低", "低", "普通", "重視", "很重視"]
    static let maxKeywords = 20

    private(set) var place: Place
    private(set) var status = Status.loading("")
    private(set) var results: [CategoryResult] = []
    private(set) var routed = true
    private(set) var areas: [ReachArea] = []
    private(set) var route: [[Double]] = []
    private(set) var routeSpot: Spot?
    private(set) var routeFailed = false
    var openCategory: String? { didSet { if openCategory != oldValue { clearRoute() } } }

    private(set) var weights: [String: Int] { didSet { store(weights, "weights") } }
    private(set) var custom: [String: Int]? { didSet { store(custom, "custom") } }
    private(set) var keywords: [String] { didSet { store(keywords, "keywords") } }
    private(set) var saved: [SavedPlace] { didSet { store(saved, "saved") } }
    private var keywordScores: [String: CategoryResult] = [:]       // 算過的留著，增減類別時只需要查新的

    let info: Info
    @ObservationIgnored private let script = ScoreScript()
    @ObservationIgnored private let scorer = Scorer()
    @ObservationIgnored private var job: Task<Void, Never>?
    @ObservationIgnored private var routeJob: Task<Void, Never>?
    @ObservationIgnored private var fillJob: Task<Void, Never>?

    init() {
        info = try! script.decode(Info.self, "info")
        weights = Self.load("weights") ?? [:]
        custom = Self.load("custom")
        keywords = Self.load("keywords") ?? []
        saved = Self.load("saved") ?? []
        place = Self.load("last") ?? Place(lat: 25.0338352, lon: 121.5644995, name: "台北101, 信義路五段, 信義區, 臺北市")
        weights = filled(weights)
    }

    private static func load<T: Decodable>(_ key: String) -> T? {
        UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode(T.self, from: $0) }
    }
    private func store<T: Encodable>(_ value: T, _ key: String) {
        UserDefaults.standard.set(try? JSONEncoder().encode(value), forKey: key)
    }

    // MARK: 評分

    /// 所有計分項目，自訂類別排在前面。
    var categories: [Category] {
        keywords.map { Category(id: script.keywordId($0), name: $0, weight: info.keywordWeight) } + info.categories
    }
    var total: Double? { script.total(results.map { ($0.id, $0.score) }, weights: weights) }
    func grade(_ score: Double) -> String { script.grade(score) }
    var estimated: Bool { !routed || results.contains { $0.routed == false } }
    var incomplete: Bool { estimated || results.contains { $0.score == nil } }

    var summary: String {
        let used = results.filter { weight($0.id) > 0 && $0.score != nil }
        if used.isEmpty { return "" }
        let weak = used.filter { $0.score! < 50 }
            .sorted { Double(weight($0.id)) * (100 - $0.score!) > Double(weight($1.id)) * (100 - $1.score!) }.prefix(3)
        return weak.isEmpty ? "你重視的項目都在 50 分以上。" : "主要弱項：" + weak.map(\.name).joined(separator: "、")
    }

    func pick(lat: Double, lon: Double, name: String? = nil) {
        job?.cancel()
        clearRoute()
        let start = Place(lat: lat, lon: lon, name: name ?? String(format: "%.5f, %.5f", lat, lon))
        place = start
        results = []; areas = []; openCategory = nil
        status = .loading("正在查詢附近設施…")
        job = Task {
            if name == nil {
                Task {      // 查不到地址時保留座標
                    guard let found = try? await Services.reverse(lat: lat, lon: lon), place.lat == lat, place.lon == lon else { return }
                    place.name = found
                    if status == .ready { store(place, "last") }
                }
            }
            let slow = Task {
                try await Task.sleep(for: .seconds(5))
                status = .loading("正在查詢附近設施…第一次查這一帶可能要 1 分鐘左右。")
            }
            defer { slow.cancel() }
            do {
                let pois = try await Task.detached { try await Services.pois(lat: lat, lon: lon) }.value
                try Task.checkCancellation()
                slow.cancel()
                status = .loading("正在計算實際步行路線…")
                for n in keywords where !complete(keywordScores[key(start, n)]) { keywordScores[key(start, n)] = nil }      // 上次沒查成的再試
                let used = keywords
                async let own = keywordResults(start)
                let main = try await scorer.score(lat: lat, lon: lon, pois: pois) { try await Services.walkMinutes(lat: lat, lon: lon, targets: $0) }
                let mine = try await own
                try Task.checkCancellation()
                results = mine + main.results
                routed = main.routed
                status = .ready
                store(place, "last")
                if used != keywords { refreshKeywords() }       // 計算途中改了類別
                fillSaved()
                if routed {
                    let found = (try? await Services.reach(lat: lat, lon: lon)) ?? []      // 範圍只是輔助，畫不出來不影響分數
                    if !Task.isCancelled { areas = found }
                } else { areas = [5, 10, 15].map { ReachArea(minutes: $0, polygons: [[Self.circle(start, minutes: $0)]]) } }
            } catch {
                if !Task.isCancelled { status = .failed }
            }
        }
    }

    func retry() { pick(lat: place.lat, lon: place.lon, name: place.name) }

    /// 路線服務失效時，以直線估算的範圍。
    private static func circle(_ p: Place, minutes: Int) -> [[Double]] {
        let r = Double(minutes) * 80 / 1.3
        return (0...72).map { i in
            let a = Double(i) * .pi / 36
            return [p.lon + r * sin(a) / (111320 * cos(p.lat * .pi / 180)), p.lat + r * cos(a) / 110574]
        }
    }

    // MARK: 路線

    private func clearRoute() { routeJob?.cancel(); route = []; routeSpot = nil; routeFailed = false }

    func showRoute(_ spot: Spot) {
        clearRoute()
        routeSpot = spot
        let from = place
        routeJob = Task {
            do {
                let line = try await Services.route(lat: from.lat, lon: from.lon, to: spot.target)
                if !Task.isCancelled { route = line }
            } catch { if !Task.isCancelled { routeFailed = true } }
        }
    }

    // MARK: 重視程度

    func weight(_ id: String) -> Int { weights[id] ?? 0 }
    func setWeight(_ id: String, _ value: Int) { weights[id] = value }

    /// 組合裡沒有的項目（多半是自訂類別）沿用目前的重視程度。
    private func filled(_ w: [String: Int]) -> [String: Int] {
        Dictionary(uniqueKeysWithValues: categories.map { ($0.id, w[$0.id] ?? weights[$0.id] ?? $0.weight) })
    }
    func apply(_ w: [String: Int]) { weights = filled(w) }
    func matches(_ w: [String: Int]) -> Bool { filled(w) == weights }
    func saveCustom() { custom = weights }

    // MARK: 自訂類別

    private func key(_ p: Place, _ name: String) -> String { "\(p.lat),\(p.lon),\(name)" }
    private func complete(_ r: CategoryResult?) -> Bool { r?.routed == true && r?.score != nil }

    private func keywordResults(_ p: Place) async throws -> [CategoryResult] {
        let names = keywords, todo = names.filter { keywordScores[key(p, $0)] == nil }
        if !todo.isEmpty {
            var found: [(name: String, places: [[String: Any]]?)] = []
            for name in todo {
                found.append((name, try? await Services.nearby(name, lat: p.lat, lon: p.lon)))
                try Task.checkCancellation()
            }
            let scored = try await scorer.keywords(lat: p.lat, lon: p.lon, found: found) { try await Services.walkMinutes(lat: p.lat, lon: p.lon, targets: $0) }
            for r in scored { keywordScores[key(p, r.name)] = r }
        }
        return names.compactMap { keywordScores[key(p, $0)] }
    }

    private func refreshKeywords() {
        weights = filled(weights)
        guard status == .ready else { return }
        let start = place, used = keywords
        Task {
            guard let own = try? await keywordResults(start), place.lat == start.lat, place.lon == start.lon, used == keywords, status == .ready else { return }
            results = own + results.filter { !$0.isKeyword }
            fillSaved()             // 公開服務有限速，先算目前地點
        }
    }

    /// 成功時回傳 nil，否則是原因。
    func addKeyword(_ text: String) -> String? {
        let name = String(text.split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(50))
        if name.isEmpty { return "請輸入名稱。" }
        if keywords.contains(where: { $0.lowercased() == name.lowercased() }) { return "已經有「\(name)」了。" }
        if keywords.count >= Self.maxKeywords { return "最多 \(Self.maxKeywords) 個自訂類別，請先移除不需要的。" }
        keywords.append(name)
        refreshKeywords()
        return nil
    }

    func removeKeyword(_ name: String) {
        let id = script.keywordId(name)
        keywords.removeAll { $0 == name }
        weights[id] = nil
        results.removeAll { $0.id == id }
        if openCategory == id { openCategory = nil }
    }

    func keywordStatus(_ name: String) -> String {
        guard status == .ready else { return "" }
        guard let r = results.first(where: { $0.isKeyword && $0.name == name }) else { return "正在找附近的「\(name)」…" }
        if r.score == nil { return "查詢失敗" }
        return r.places.first.map { "最近的一處步行 \($0.walk)" } ?? "步行 30 分鐘內沒有找到"
    }

    // MARK: 地點比較

    var isSaved: Bool { saved.contains { $0.place.lat == place.lat && $0.place.lon == place.lon && ($0.routed || !routed) && !outdated($0) } }

    func savePlace() {
        guard status == .ready else { return }
        let entry = SavedPlace(place: place, routed: routed, scores: results.filter { !$0.isKeyword }.map { .init(id: $0.id, score: $0.score ?? 0) })
        if let i = saved.firstIndex(where: { $0.id == entry.id }) { saved[i] = entry } else { saved.append(entry) }
    }
    func removeSaved(_ p: SavedPlace) { saved.removeAll { $0.id == p.id } }

    /// 評分項目改變前存的紀錄，要重算才能公平比較。
    func outdated(_ p: SavedPlace) -> Bool { info.categories.contains { c in !p.scores.contains { $0.id == c.id } } }
    func estimated(_ p: SavedPlace) -> Bool { !p.routed || keywords.contains { keywordScores[key(p.place, $0)]?.routed == false } }

    func score(_ p: SavedPlace, _ category: Category) -> Double? {
        p.scores.first { $0.id == category.id }?.score ?? keywordScores[key(p.place, category.name)]?.score
    }
    /// 自訂類別還沒算完時為 nil。
    func total(_ p: SavedPlace) -> Double? {
        guard keywords.allSatisfy({ keywordScores[key(p.place, $0)] != nil }) else { return nil }
        return script.total(categories.map { ($0.id, score(p, $0)) }, weights: weights)
    }

    /// 比較清單的自訂類別不存檔，一律用目前的類別計算。
    private func fillSaved() {
        fillJob?.cancel()
        fillJob = Task { for p in saved { if Task.isCancelled { return }; _ = try? await keywordResults(p.place) } }
    }
}

/// 只取一次目前位置。
@MainActor
final class Locator: NSObject, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var waiting: CheckedContinuation<CLLocationCoordinate2D?, Never>?
    private var timeout: Task<Void, Error>?

    func current() async -> CLLocationCoordinate2D? {
        finish(nil)
        return await withCheckedContinuation {
            waiting = $0
            manager.delegate = self
            manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
            timeout?.cancel()
            authorized()
        }
    }
    private func finish(_ c: CLLocationCoordinate2D?) { waiting?.resume(returning: c); waiting = nil }

    private func authorized() {
        guard waiting != nil else { return }
        switch manager.authorizationStatus {
        case .notDetermined: manager.requestWhenInUseAuthorization()
        case .authorizedWhenInUse, .authorizedAlways:
            manager.requestLocation()
            timeout?.cancel()
            timeout = Task { try await Task.sleep(for: .seconds(15)); finish(nil) }
        default: finish(nil)
        }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) { Task { @MainActor in authorized() } }
    nonisolated func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        let c = locations.last?.coordinate
        Task { @MainActor in finish(c) }
    }
    nonisolated func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) { Task { @MainActor in finish(nil) } }
}
