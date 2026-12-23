import SwiftUI

@main
struct LivabilityApp: App {
    @State private var model = AppModel()
    // 單元測試時不連線
    private let testing = ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] != nil

    var body: some Scene {
        WindowGroup {
            if testing { Color.clear } else { RootView().environment(model).task { model.retry() } }
        }
    }
}

/// iPhone 用底部面板，iPad 用側欄。
struct RootView: View {
    @Environment(\.horizontalSizeClass) private var width
    @State private var detent = PresentationDetent.medium
    private static let small = PresentationDetent.height(150)

    var body: some View {
        if width == .regular {
            HStack(spacing: 0) {
                PanelView(collapse: {}).frame(width: 400)
                Divider().ignoresSafeArea()
                MapView(covered: 0, onPick: {})
            }
        } else {
            GeometryReader { screen in
                MapView(covered: detent == Self.small ? 150 : screen.size.height * 0.5) { if detent == Self.small { detent = .medium } }
                    .sheet(isPresented: .constant(true)) {
                        PanelView { if detent == .large { detent = .medium } }
                            .presentationDetents([Self.small, .medium, .large], selection: $detent)
                            .presentationBackgroundInteraction(.enabled(upThrough: .medium))
                            .presentationContentInteraction(.scrolls)
                            .interactiveDismissDisabled()
                    }
            }
            .ignoresSafeArea(.keyboard)         // 鍵盤彈出時地圖不要跟著縮放
        }
    }
}

extension Color {
    init(_ light: UInt32, dark: UInt32) {
        self.init(uiColor: UIColor { t in
            let h = t.userInterfaceStyle == .dark ? dark : light
            return UIColor(red: Double(h >> 16) / 255, green: Double(h >> 8 & 255) / 255, blue: Double(h & 255) / 255, alpha: 1)
        })
    }
    static let fill = Color(0x26415A, dark: 0x8FB4D6)
    static let route = Color(0xC2255C, dark: 0xFF6B9A)
    static let own = Color(0x7B3FA0, dark: 0xC48BE6)

    /// 文字與長條用的顏色。
    static func tone(_ score: Double) -> Color {
        score >= 70 ? Color(0x1F6B45, dark: 0x5CC48F) : score >= 50 ? Color(0x7A5A00, dark: 0xE0B84A) : Color(0xA13A22, dark: 0xF08A70)
    }
    /// 總分卡片的底色，上面固定是白字。
    static func card(_ score: Double?) -> Color {
        guard let score else { return Color(0x26415A, dark: 0x26415A) }
        return score >= 70 ? Color(0x1F6B45, dark: 0x1F6B45) : score >= 50 ? Color(0x7A5A00, dark: 0x7A5A00) : Color(0xA13A22, dark: 0xA13A22)
    }
}
