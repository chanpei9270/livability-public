import SwiftUI

struct WeightsView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        List {
            Section {
                ForEach(model.info.presets) { p in preset(p.name, p.weights) }
                if let custom = model.custom { preset("自訂", custom) }
            } header: { Text("套用組合") }
            Section {
                ForEach(model.categories) { c in
                    let level = model.weight(c.id)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack { Text(c.name); Spacer(); Text(AppModel.levels[level]).foregroundStyle(.secondary) }.accessibilityHidden(true)
                        Slider(value: Binding(get: { Double(level) }, set: { model.setWeight(c.id, Int($0)) }), in: 0...5, step: 1)
                            .accessibilityLabel(c.name).accessibilityValue(AppModel.levels[level])
                    }
                }
            } header: { Text("各項重視程度") }
        }
        .navigationTitle("你重視什麼").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            let kept = model.custom.map(model.matches) ?? false
            Button(kept ? "已存成自訂" : "存成自訂") { model.saveCustom() }.disabled(kept)
        }
    }

    private func preset(_ name: String, _ weights: [String: Int]) -> some View {
        let on = model.matches(weights)
        return Button { model.apply(weights) } label: {
            HStack { Text(name).foregroundStyle(.primary); Spacer(); if on { Image(systemName: "checkmark").foregroundStyle(.tint) } }.contentShape(.rect)
        }
        .buttonStyle(.plain).accessibilityAddTraits(on ? .isSelected : [])
    }
}

struct KeywordsView: View {
    @Environment(AppModel.self) private var model
    @State private var name = ""
    @State private var problem: String?

    var body: some View {
        List {
            Section {
                HStack {
                    TextField("例如：麥當勞、健身房", text: $name).submitLabel(.done).onSubmit(add).autocorrectionDisabled()
                    Button("加入", action: add).disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                if let problem { Text(problem).foregroundStyle(.red) }
            } footer: { Text("加入你在意的店家或設施，每個地點都會重新找附近最近的一處來計分。步行 10 分鐘內滿分，30 分鐘以上 0 分。") }
            if !model.keywords.isEmpty {
                Section {
                    ForEach(model.keywords, id: \.self) { k in
                        VStack(alignment: .leading) { Text(k); Text(model.keywordStatus(k)).font(.subheadline).foregroundStyle(.secondary) }
                    }
                    .onDelete { rows in rows.map { model.keywords[$0] }.forEach(model.removeKeyword) }
                } footer: { Text("向左滑可以移除。") }
            }
        }
        .navigationTitle("自訂類別").navigationBarTitleDisplayMode(.inline)
        .toolbar { if !model.keywords.isEmpty { EditButton() } }
    }

    private func add() {
        problem = model.addKeyword(name)
        if problem == nil { name = "" }
    }
}

struct CompareView: View {
    @Environment(AppModel.self) private var model
    @ScaledMetric private var row = 40.0
    @ScaledMetric private var head = 84.0
    let open: (Place) -> Void

    var body: some View {
        Group {
            if model.saved.isEmpty {
                ContentUnavailableView("還沒有地點", systemImage: "square.split.2x1", description: Text("在「各項分數」按「加入比較」，就能並排比較多個地點。"))
            } else {
                ScrollView {
                    HStack(alignment: .top, spacing: 0) {
                        VStack(alignment: .leading, spacing: 0) {
                            Color.clear.frame(width: 1, height: head)
                            cell(.leading) { Text("總分").bold() }
                            ForEach(model.categories) { c in cell(.leading) { Text(c.name).lineLimit(1) } }
                        }.frame(width: 110, alignment: .leading).accessibilityHidden(true)
                        ScrollView(.horizontal) { HStack(alignment: .top, spacing: 0) { ForEach(model.saved) { column($0) } } }
                    }.padding(.horizontal)
                }
            }
        }
        .navigationTitle("地點比較").navigationBarTitleDisplayMode(.inline)
    }

    private func cell(_ align: HorizontalAlignment = .center, @ViewBuilder _ content: () -> some View) -> some View {
        VStack(alignment: align, spacing: 0) { Spacer(minLength: 0); content(); Spacer(minLength: 0); Divider() }.frame(height: row)
    }

    private func column(_ p: SavedPlace) -> some View {
        let short = p.place.name.split(separator: ",").prefix(2).map { $0.trimmingCharacters(in: .whitespaces) }.joined(separator: " ")
        let here = p.place.lat == model.place.lat && p.place.lon == model.place.lon
        return VStack(spacing: 0) {
            VStack(spacing: 4) {
                Button { open(p.place) } label: {
                    Text(short + (model.estimated(p) ? "（直線估算）" : model.outdated(p) ? "（舊版計分）" : "")).font(.caption.bold()).lineLimit(3).multilineTextAlignment(.center)
                }
                Spacer(minLength: 0)
                Button("移除 \(short)", systemImage: "xmark") { model.removeSaved(p) }.labelStyle(.iconOnly).font(.caption).foregroundStyle(.secondary).frame(minWidth: 44, minHeight: 28)
            }.frame(height: head)
            cell { value(model.total(p), model.saved.map(model.total)).font(.title3.bold()).accessibilityLabel("總分").accessibilityValue(spoken(model.total(p))) }
            ForEach(model.categories) { c in
                cell { value(model.score(p, c), model.saved.map { model.score($0, c) }).accessibilityLabel(c.name).accessibilityValue(spoken(model.score(p, c))) }
            }
        }
        .frame(width: 104).background(here ? Color(.secondarySystemBackground) : .clear)
    }

    private func spoken(_ v: Double?) -> String { v.map { "\(Int($0.rounded())) 分" } ?? "沒有分數" }

    /// 每項最高分以綠色標示；全部同分就不必標示。
    private func value(_ v: Double?, _ all: [Double?]) -> Text {
        let shown = all.map { $0?.rounded() }, best = shown.compactMap { $0 }.max(), differ = Set(shown).count > 1
        guard let v = v?.rounded() else { return Text("–") }
        let text = Text("\(Int(v))").monospacedDigit()
        return differ && v == best ? text.bold().foregroundStyle(Color.tone(100)) : text
    }
}

struct AboutView: View {
    var body: some View {
        List {
            Section("台灣設施資料") {
                Text(TaiwanData.date.map { "地圖資料日期：\($0)" } ?? "沒有內建台灣資料，使用較慢的線上查詢。")
                Text("要更新資料，請在電腦上重新匯入，再重新建置 app。").foregroundStyle(.secondary)
            }
            Section("計算方式") {
                Text("步行時間依實際道路與坡度計算，平地每分鐘 80 公尺，路線由 Valhalla 提供。公園以最近的邊界為目的地，不一定是入口。")
                Text("牙醫不計入診所。換電站不分品牌，因各地資料完整度差異大，預設不計入總分。資料可能有缺漏，分數低不一定代表附近真的沒有。")
            }
            Section("隱私") {
                Text("搜尋的文字、查詢的位置和自訂類別的名稱會傳給 OpenStreetMap 的公開服務（Nominatim、Valhalla，以及台灣以外的 Overpass），底圖由 Apple 地圖提供。比較清單和設定只存在這台裝置。")
            }
            Section("資料來源") {
                Link("© OpenStreetMap 貢獻者（ODbL）", destination: URL(string: "https://www.openstreetmap.org/copyright")!)
                Link("政府開放資料", destination: URL(string: "https://data.gov.tw/license")!)
                Link("交通部運輸資料流通服務平臺（TDX）", destination: URL(string: "https://tdx.transportdata.tw/")!)
                Text("Gogoro 換電站：睿能創意股份有限公司，經 TDX 資料市集提供")
            }
        }
        .navigationTitle("說明").navigationBarTitleDisplayMode(.inline)
    }
}
