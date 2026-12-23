import Foundation
import SQLite3

/// import_taiwan.py 產生的 taiwan.sqlite，建置時放進 app；沒有就全部線上查詢。
enum TaiwanData {
    private static let url = Bundle.main.url(forResource: "taiwan", withExtension: "sqlite")
    private static let cell = 0.01

    private static func query(_ sql: String, _ args: [Double], row: (OpaquePointer) -> Void) -> Bool {
        guard let url else { return false }
        var db: OpaquePointer?, statement: OpaquePointer?
        defer { sqlite3_finalize(statement); sqlite3_close(db) }
        guard sqlite3_open_v2(url.absoluteString + "?immutable=1", &db, SQLITE_OPEN_READONLY | SQLITE_OPEN_URI, nil) == SQLITE_OK,
              sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK, let statement else { return false }
        for (i, value) in args.enumerated() { sqlite3_bind_double(statement, Int32(i + 1), value) }
        var status = sqlite3_step(statement)
        while status == SQLITE_ROW { row(statement); status = sqlite3_step(statement) }
        return status == SQLITE_DONE
    }

    private static func text(_ s: OpaquePointer) -> String { sqlite3_column_text(s, 0).map { String(cString: $0) } ?? "" }

    /// 地圖資料日期；沒有本機資料時為 nil。
    static let date: String? = {
        var out: String?
        _ = query("SELECT value FROM meta WHERE key='timestamp'", []) { out = String(text($0).prefix(10)) }
        return out
    }()

    /// 設施的 JSON 陣列；不在資料範圍內或讀取失敗則為 nil。
    static func pois(lat: Double, lon: Double) -> String? {
        var covered = false
        guard query("SELECT 1 FROM cell WHERE y=? AND x=?", [floor(lat / cell), floor(lon / cell)], row: { _ in covered = true }), covered else { return nil }
        var found: [String] = []
        for minutes in Set(PoiRules.rules.map(\.minutes)) {
            let r = Double(PoiRules.radius(minutes)), dy = r / 110574, dx = r / (111320 * cos(lat * .pi / 180))
            guard query("SELECT json FROM box JOIN poi USING(id) WHERE minutes=? AND lat1>=? AND lat0<=? AND lon1>=? AND lon0<=?",
                        [Double(minutes), lat - dy, lat + dy, lon - dx, lon + dx], row: { found.append(text($0)) }) else { return nil }
        }
        return "[" + found.joined(separator: ",") + "]"
    }
}
