import SwiftUI

struct PanelView: View {
    @Environment(AppModel.self) private var model
    @State private var text = ""
    @State private var hits: [Place] = []
    @State private var message: String?
    @State private var path: [Page] = []
    @State private var locator = Locator()
    @State private var searching: Task<Void, Never>?
    @FocusState private var typing: Bool
    let collapse: () -> Void

    enum Page: Hashable { case weights, keywords, compare, about }

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if message != nil || !hits.isEmpty { hitList }
                ScoreCard()
                if model.status == .ready { scores }
                Section {
                    NavigationLink(value: Page.weights) { Label("你重視什麼", systemImage: "slider.horizontal.3") }
                    NavigationLink(value: Page.keywords) { Label("自訂類別", systemImage: "star").badge(model.keywords.count) }
                    NavigationLink(value: Page.compare) { Label("地點比較", systemImage: "square.split.2x1").badge(model.saved.count) }
                    NavigationLink(value: Page.about) { Label("計算方式與資料說明", systemImage: "info.circle") }
                } footer: { Text("設施、地址與路線資料 © OpenStreetMap 貢獻者") }
            }
            .listSectionSpacing(.compact)
            .contentMargins(.top, 8, for: .scrollContent)
            .safeAreaInset(edge: .top, spacing: 0) { searchBar }
            .toolbar(.hidden, for: .navigationBar)
            .navigationDestination(for: Page.self) { page in
                switch page {
                case .weights: WeightsView()
                case .keywords: KeywordsView()
                case .compare: CompareView { p in path = []; model.pick(lat: p.lat, lon: p.lon, name: p.name) }
                case .about: AboutView()
                }
            }
        }
    }

    private var searchBar: some View {
        HStack(spacing: 8) {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                TextField("輸入地址或地標", text: $text).focused($typing).submitLabel(.search).autocorrectionDisabled().onSubmit(search)
                if !text.isEmpty || !hits.isEmpty || message != nil {
                    Button("清除", systemImage: "xmark.circle.fill") { searching?.cancel(); text = ""; clear() }.labelStyle(.iconOnly).foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 12).frame(minHeight: 44).background(Color(.secondarySystemGroupedBackground), in: .rect(cornerRadius: 12))
            Button("目前位置", systemImage: "location.fill", action: locate).labelStyle(.iconOnly).frame(width: 44, height: 44)
                .background(Color(.secondarySystemGroupedBackground), in: .rect(cornerRadius: 12))
        }
        .buttonStyle(.borderless)
        .padding(.horizontal, 20).padding(.top, 20).padding(.bottom, 8)
        .background(.bar)
    }

    private var hitList: some View {
        Section {
            if let message { Text(message).foregroundStyle(.secondary) }
            ForEach(hits, id: \.self) { h in
                Button(h.name) { text = ""; clear(); collapse(); model.pick(lat: h.lat, lon: h.lon, name: h.name) }.foregroundStyle(.primary)
            }
        }
    }

    private var scores: some View {
        Section {
            ForEach(model.results) { CategoryRow(result: $0, collapse: collapse) }
        } header: {
            HStack {
                Text("各項分數")
                Spacer()
                Button(model.isSaved ? "已加入比較" : "加入比較") { model.savePlace() }.disabled(model.isSaved).font(.subheadline)
            }.textCase(nil)
        } footer: {
            Text("點選項目看最近的設施，再點設施可看步行路線。" + (model.results.contains { model.weight($0.id) == 0 } ? "淡色的項目不計入總分。" : ""))
        }
    }

    private func clear() { hits = []; message = nil; typing = false }

    private func search() {
        let q = text.trimmingCharacters(in: .whitespacesAndNewlines)
        clear()
        if q.isEmpty { return }
        message = "搜尋中…"
        searching?.cancel()
        searching = Task {
            do {
                let found = try await Services.search(String(q.prefix(200)))
                if Task.isCancelled { return }
                hits = found
                message = found.isEmpty ? "找不到這個地點。試試路名或附近地標，或直接點地圖。" : nil
            } catch { if !Task.isCancelled { message = "地址搜尋暫時無法使用，請直接點地圖選位置。" } }
        }
    }

    private func locate() {
        clear()
        message = "定位中…"
        searching?.cancel()
        searching = Task {
            let c = await locator.current()
            if Task.isCancelled { return }
            message = c == nil ? "無法取得目前位置，請確認定位權限，或改用搜尋、點地圖。" : nil
            if let c { collapse(); model.pick(lat: c.latitude, lon: c.longitude) }
        }
    }
}

private struct ScoreCard: View {
    @Environment(AppModel.self) private var model
    @ScaledMetric private var big = 56.0

    var body: some View {
        let total = model.status == .ready ? model.total : nil
        Section {
            VStack(alignment: .leading, spacing: 8) {
                Text(model.place.name).font(.subheadline).lineLimit(3)
                switch model.status {
                case .loading(let text): HStack { ProgressView().tint(.white); Text(text) }
                case .failed: Text("暫時無法取得地圖資料，所以沒有計算分數。請稍後重試。")
                case .ready:
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(total.map { "\(Int($0.rounded()))" } ?? "–").font(.system(size: big, weight: .bold)).monospacedDigit()
                        Text(total.map(model.grade) ?? "請至少重視一個項目").font(.title3.bold())
                    }.accessibilityElement(children: .combine)
                    ProgressView(value: total ?? 0, total: 100).tint(.white).accessibilityHidden(true)
                    if !model.summary.isEmpty { Text(model.summary).font(.subheadline) }
                    if model.estimated { Text("步行路線服務暫時無法使用，這次以直線距離估算，山區或河邊的分數可能偏高。").font(.subheadline.bold()) }
                }
                if model.status == .failed || (model.status == .ready && model.incomplete) {
                    Button("重試") { model.retry() }.buttonStyle(.bordered).tint(.white)
                }
            }
            .foregroundStyle(.white).frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 6)
        }
        .listRowBackground(Color.card(total))
    }
}

private struct CategoryRow: View {
    @Environment(AppModel.self) private var model
    let result: CategoryResult
    let collapse: () -> Void

    var body: some View {
        let isOpen = model.openCategory == result.id, off = model.weight(result.id) == 0
        Button { withAnimation { model.openCategory = isOpen ? nil : result.id } } label: {
            VStack(spacing: 6) {
                HStack {
                    Text(result.name).lineLimit(1)
                    Spacer()
                    Text(result.places.first.map { "步行 \($0.walk)" } ?? (result.score == nil ? "查詢失敗" : "附近沒有")).font(.subheadline).foregroundStyle(.secondary)
                    Text(result.score.map { "\(Int($0.rounded()))" } ?? "–").bold().monospacedDigit().frame(minWidth: 34, alignment: .trailing)
                        .foregroundStyle(off ? .secondary : Color.tone(result.score ?? 0))
                    Image(systemName: "chevron.down").font(.caption.bold()).foregroundStyle(.tertiary).rotationEffect(.degrees(isOpen ? 180 : 0))
                }
                ProgressView(value: min(100, result.score ?? 0), total: 100).tint(off ? .gray : .tone(result.score ?? 0)).accessibilityHidden(true)
            }
            .opacity(off ? 0.6 : 1).contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityValue(isOpen ? "已展開" : "已收合")

        if isOpen {
            ForEach(Array(result.places.enumerated()), id: \.offset) { _, spot in
                let on = model.routeSpot == spot
                Button { collapse(); model.showRoute(spot) } label: {
                    HStack {
                        Image(systemName: "figure.walk").foregroundStyle(on ? Color.route : .secondary)
                        Text(spot.label)
                        Spacer()
                        Text(on && model.routeFailed ? "路線無法顯示" : spot.walk).foregroundStyle(.secondary).monospacedDigit()
                    }
                    .font(.subheadline.weight(on ? .semibold : .regular)).foregroundStyle(on ? Color.route : .primary).contentShape(.rect)
                }
                .buttonStyle(.plain)
            }
        }
    }
}
