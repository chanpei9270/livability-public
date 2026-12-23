import JavaScriptCore
import XCTest
@testable import Livability

final class LivabilityTests: XCTestCase {
    private let lat = 25.03, lon = 121.56
    private func at(_ metres: Double, _ tags: [String: String]) -> [String: Any] { ["lat": lat + metres / 110574, "lon": lon, "tags": tags] }

    func testRulesMatchScoreJS() throws {
        let js = JSContext()!
        js.evaluateScript(try String(contentsOf: XCTUnwrap(Bundle.main.url(forResource: "score", withExtension: "js")), encoding: .utf8))
        for rule in PoiRules.rules {
            for value in rule.values {
                let max = js.evaluateScript("JSON.stringify(Score.CATEGORIES.flatMap(c => c.groups).filter(g => g.match({'\(rule.key)': '\(value)'})).map(g => g.max))")!.toString()
                XCTAssertEqual(max, "[\(rule.minutes)]", "\(rule.key)=\(value)")
            }
        }
    }

    /// 直接讀原始碼對照，避免 Python 與 Swift 兩份清單不一致。
    func testListsMatchPython() throws {
        let root = URL(filePath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let server = try String(contentsOf: root.appending(path: "server.py"), encoding: .utf8)
        let block = try XCTUnwrap(server.firstMatch(of: /KINDS = \{(.*?)\n\}/.dotMatchesNewlines())).1
        let kinds = Dictionary(uniqueKeysWithValues: block.matches(of: /"([^"]+)": "([^"]+)"/).map { (String($0.1), String($0.2)) })
        XCTAssertEqual(kinds, Services.kinds)
        let pois = try String(contentsOf: root.appending(path: "pois.py"), encoding: .utf8)
        let rules = pois.matches(of: /\n    \((\d+), "(\w+)", \{([^}]*)\}\)/).map { m in
            "\(m.1) \(m.2) " + m.3.matches(of: /"(\w+)"/).map { String($0.1) }.sorted().joined(separator: ",")
        }
        XCTAssertEqual(rules, PoiRules.rules.map { "\($0.minutes) \($0.key) " + $0.values.sorted().joined(separator: ",") })
    }

    func testBikeshareAndEnergy() {
        XCTAssertNotNil(PoiRules.tags(["amenity": "bicycle_rental", "brand": "YouBike 2.0"]))
        XCTAssertNil(PoiRules.tags(["amenity": "bicycle_rental", "name": "Giant單車租借站"]))
        XCTAssertNil(PoiRules.tags(["amenity": "bicycle_rental", "network": "Pbike", "rental": "city_bike"]))
        XCTAssertEqual(PoiRules.tags(["amenity": "charging_station", "brand": "Gogoro 電池交換站"])?["amenity"], "battery_swap")
        XCTAssertEqual(PoiRules.tags(["amenity": "charging_station", "brand": "Tesla"])?["name"], "Tesla")
        XCTAssertNil(PoiRules.tags(["amenity": "charging_station", "name": "手機充電站"]))
        XCTAssertNil(PoiRules.tags(["amenity": "fuel", "name": "和平島漁船加油站"]))
        XCTAssertEqual(PoiRules.tags(["amenity": "fuel", "access": "private", "shop": "convenience"]), ["shop": "convenience"])
    }

    func testOverpassPlace() throws {
        let park = try XCTUnwrap(PoiRules.place(["type": "way", "id": 1, "tags": ["leisure": "park"], "geometry": [["lat": 1.0, "lon": 2.0], ["lat": 3.0, "lon": 4.0]]]))
        XCTAssertEqual(park["lat"] as? Double, 2)
        XCTAssertEqual(park["lines"] as? [[[Double]]], [[[1, 2], [3, 4]]])
        XCTAssertNil(PoiRules.place(["type": "node", "id": 1, "lat": 1.0, "lon": 2.0, "tags": ["shop": "books"]]))
    }

    func testScoreUsesRoutes() async throws {
        let shops = json([at(100, ["shop": "convenience", "name": "對岸"]), at(150, ["shop": "convenience", "name": "走不到"]), at(300, ["shop": "convenience", "name": "同岸"])])
        let (results, routed) = try await Scorer().score(lat: lat, lon: lon, pois: shops) { targets in
            targets.map { t in let m = (t[0] - 25.03) * 110574; return m < 120 ? 30 : m < 200 ? nil : 4 }
        }
        let shop = try XCTUnwrap(results.first { $0.id == "convenience" })
        XCTAssertTrue(routed)
        XCTAssertEqual(shop.places.map(\.label), ["同岸"])
        XCTAssertEqual(results.count, 13)
    }

    func testFallsBackToStraightLine() async throws {
        let (results, routed) = try await Scorer().score(lat: lat, lon: lon, pois: json([at(100, ["amenity": "pharmacy"])])) { _ in throw ServiceError() }
        XCTAssertFalse(routed)
        XCTAssertEqual(try XCTUnwrap(results.first { $0.id == "pharmacy" }?.score), 100, accuracy: 0.001)
    }

    func testKeywords() async throws {
        let r = try await Scorer().keywords(lat: lat, lon: lon, found: [("近", [at(400, ["name": "近"])]), ("無", []), ("失敗", nil)]) { $0.map { _ in 8 } }
        XCTAssertEqual(r.map(\.score), [100, 0, nil])
        XCTAssertTrue(r.allSatisfy(\.isKeyword))
        let script = ScoreScript()
        XCTAssertEqual(script.total([("a", nil), ("b", 80)], weights: ["a": 5, "b": 1]), 80)
        XCTAssertNil(script.total([("a", 50)], weights: ["a": 0]))
    }

    func testDecodeShape() {
        XCTAssertEqual(Services.decodeShape("_izlhA~rlgdF_{geC~ywl@_kwzCn`{nI"), [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]])
        XCTAssertEqual(Services.decodeShape(""), [])
    }

    func testTaiwanData() throws {
        try XCTSkipIf(TaiwanData.date == nil, "沒有匯入台灣資料")
        let text = try XCTUnwrap(TaiwanData.pois(lat: 25.03384, lon: 121.5645))
        let list = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(text.utf8)) as? [Any])
        XCTAssertGreaterThan(list.count, 100)
        XCTAssertNil(TaiwanData.pois(lat: 35.68, lon: 139.76))
    }
}
