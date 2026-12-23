import Foundation
import JavaScriptCore

struct Spot: Decodable, Hashable {
    let lat, lon, minutes: Double
    let target: [Double]
    let tags: [String: String]

    var label: String {
        if let name = tags["name:zh"] ?? tags["name"] { return name }
        if tags["railway"] == "subway_entrance" { return "捷運出口 \(tags["ref"] ?? "")" }
        return ["bicycle_rental": "公共自行車站", "fuel": "加油站", "charging_station": "充電站", "battery_swap": "換電站"][tags["amenity"] ?? ""] ?? "未命名設施"
    }
    var walk: String { "\(max(1, Int(minutes.rounded()))) 分鐘" }
}

struct CategoryResult: Decodable, Identifiable {
    let id, name: String
    let score: Double?          // 自訂類別查詢失敗時為 nil
    let places: [Spot]
    var keyword: Bool?
    var routed: Bool?
    var isKeyword: Bool { keyword == true }
}

struct Category: Decodable, Identifiable, Hashable {
    let id, name: String
    let weight: Int
}

struct Preset: Decodable, Identifiable {
    let id, name: String
    let weights: [String: Int]
}

/// 直接執行網頁版的 public/score.js，兩邊的分數才會一致。
final class ScoreScript {
    private let context = JSContext()!

    /// 計算中的設施留在 JavaScript 裡，Swift 只拿編號。
    private static let glue = """
    const jobs = {}; let last = 0;
    const open = groups => { jobs[++last] = { groups }; return last; };
    const slim = r => ({ ...r, places: r.places.map(({ lat, lon, minutes, target, tags }) => ({ lat, lon, minutes, target, tags })) });
    var App = {      // 用 var 才會是全域物件的屬性，Swift 才取得到
      info: () => JSON.stringify({ categories: Score.CATEGORIES.map(({ id, name, weight }) => ({ id, name, weight })), keywordWeight: Score.KEYWORD.weight,
        presets: Object.entries(Score.PRESETS).map(([id, p]) => ({ id, ...p })) }),
      start: (origin, pois) => open(Score.candidates(origin, JSON.parse(pois))),
      startKeywords: (origin, list) => open(JSON.parse(list).map(k => Score.keywordGroup(origin, k.name, k.places ?? null))),
      batch: id => { const j = jobs[id]; j.batch = Score.nextBatch(j.groups); return JSON.stringify(j.batch.map(p => p.target)); },
      walk: (id, minutes) => Score.applyWalk(jobs[id].batch, JSON.parse(minutes)),
      straight: id => Score.applyStraight(jobs[id].groups),
      finish: id => { const r = Score.evaluate(jobs[id].groups); delete jobs[id]; return JSON.stringify(r.map(slim)); },
      finishKeywords: id => { const r = Score.evaluateKeywords(jobs[id].groups); delete jobs[id]; return JSON.stringify(r.map(slim)); },
      drop: id => { delete jobs[id]; },
      total: (scores, weights) => Score.total(JSON.parse(scores), JSON.parse(weights)),
    };
    """

    init() {
        let url = Bundle.main.url(forResource: "score", withExtension: "js")!
        context.evaluateScript(try! String(contentsOf: url, encoding: .utf8), withSourceURL: url)
        context.evaluateScript(Self.glue)
        precondition(context.exception == nil, "score.js: \(context.exception!)")
    }

    @discardableResult
    func call(_ name: String, _ args: Any...) -> JSValue {
        let value = context.objectForKeyedSubscript("App").invokeMethod(name, withArguments: args)!
        if let error = context.exception { assertionFailure("\(name): \(error)"); context.exception = nil }
        return value
    }

    func decode<T: Decodable>(_ type: T.Type, _ name: String, _ args: Any...) throws -> T {
        let value = context.objectForKeyedSubscript("App").invokeMethod(name, withArguments: args)
        context.exception = nil
        return try JSONDecoder().decode(type, from: Data((value?.toString() ?? "").utf8))
    }

    func keywordId(_ name: String) -> String {
        context.objectForKeyedSubscript("Score").invokeMethod("keywordId", withArguments: [name]).toString()
    }

    func grade(_ score: Double) -> String {
        context.objectForKeyedSubscript("Score").invokeMethod("grade", withArguments: [score]).toString()
    }

    /// 全部不考慮時為 nil。
    func total(_ results: [(id: String, score: Double?)], weights: [String: Int]) -> Double? {
        let list = results.map { ["id": $0.id, "score": $0.score as Any? ?? NSNull()] as [String: Any] }
        let value = call("total", json(list), json(weights))
        return value.isNull ? nil : value.toDouble()
    }
}

func json(_ value: Any) -> String {
    String(decoding: (try? JSONSerialization.data(withJSONObject: value)) ?? Data("null".utf8), as: UTF8.self)
}

/// 在背景計算一個地點的分數；流程與 public/app.js 相同。
actor Scorer {
    typealias Walk = @Sendable (_ targets: [[Double]]) async throws -> [Double?]
    private let script = ScoreScript()

    func score(lat: Double, lon: Double, pois: String, walk: Walk) async throws -> (results: [CategoryResult], routed: Bool) {
        let id = script.call("start", ["lat": lat, "lon": lon], pois).toInt32()
        let routed = try await route(id, walk)
        return (try script.decode([CategoryResult].self, "finish", id), routed)
    }

    /// places 為 nil 表示查詢失敗。
    func keywords(lat: Double, lon: Double, found: [(name: String, places: [[String: Any]]?)], walk: Walk) async throws -> [CategoryResult] {
        let list = found.map { ["name": $0.name, "places": $0.places as Any? ?? NSNull()] as [String: Any] }
        let id = script.call("startKeywords", ["lat": lat, "lon": lon], json(list)).toInt32()
        let routed = try await route(id, walk)
        return try script.decode([CategoryResult].self, "finishKeywords", id).map { var r = $0; r.routed = routed; return r }
    }

    /// 路線服務失效時改用直線估算，回傳 false。
    private func route(_ id: Int32, _ walk: Walk) async throws -> Bool {
        do {
            for _ in 0..<8 {
                let targets = try script.decode([[Double]].self, "batch", id)
                if targets.isEmpty { break }
                let minutes = try await walk(targets)
                script.call("walk", id, json(minutes.map { $0 as Any? ?? NSNull() }))
            }
            return true
        } catch {
            if Task.isCancelled { script.call("drop", id); throw CancellationError() }
            script.call("straight", id)
            return false
        }
    }
}
