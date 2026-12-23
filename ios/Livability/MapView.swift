import MapKit
import SwiftUI

struct MapView: View {
    @Environment(AppModel.self) private var model
    @State private var camera = MapCameraPosition.automatic
    let covered: CGFloat            // 被底部面板蓋住的高度
    let onPick: () -> Void

    private static let colors: [Int: Color] = [5: Color(0x1F9D4D, dark: 0x1F9D4D), 10: Color(0xE6B800, dark: 0xE6B800), 15: Color(0xD93636, dark: 0xD93636)]

    var body: some View {
        MapReader { proxy in
            Map(position: $camera) {
                ForEach(bands, id: \.minutes) { b in
                    ForEach(b.shapes, id: \.self) { shape in
                        MapPolygon(shape).foregroundStyle(b.color.opacity(0.2))
                    }
                    ForEach(b.outlines, id: \.self) { MapPolyline($0).stroke(b.color, lineWidth: 2) }
                }
                if !model.route.isEmpty {
                    let line = model.route.map { CLLocationCoordinate2D(latitude: $0[0], longitude: $0[1]) }
                    MapPolyline(coordinates: line).stroke(.white, lineWidth: 9).mapOverlayLevel(level: .aboveLabels)
                    MapPolyline(coordinates: line).stroke(Color.route, lineWidth: 5).mapOverlayLevel(level: .aboveLabels)
                }
                ForEach(dots) { d in
                    Annotation(d.spot.label, coordinate: d.spot.coordinate, anchor: .center) {
                        Circle().fill(d.color).stroke(.white, lineWidth: 1.5).frame(width: d.size, height: d.size)
                            .frame(width: 28, height: 28).contentShape(.circle)
                            .onTapGesture { model.openCategory = d.category; model.showRoute(d.spot) }
                            .accessibilityLabel("\(d.spot.label)，步行約 \(d.spot.walk)")
                            .accessibilityAddTraits(.isButton)
                    }
                    .annotationTitles(d.titled ? .automatic : .hidden)
                }
                ForEach(bands, id: \.minutes) { b in
                    Annotation("", coordinate: b.top, anchor: .bottom) {
                        Text("\(b.minutes) 分鐘").font(.caption.bold()).padding(.horizontal, 8).padding(.vertical, 3)
                            .background(.background, in: .capsule).shadow(radius: 1).allowsHitTesting(false)
                    }
                }
                Annotation("", coordinate: center, anchor: .center) {
                    Circle().fill(.black).stroke(.white, lineWidth: 3).frame(width: 18, height: 18)
                        .allowsHitTesting(false).accessibilityLabel("評分地點")
                }
            }
            .mapStyle(.standard(emphasis: .muted, pointsOfInterest: .excludingAll))
            .mapControls { MapCompass(); MapScaleView() }
            .safeAreaPadding(.bottom, covered)
            .onTapGesture { point in
                guard let c = proxy.convert(point, from: .local), abs(c.latitude) <= 85 else { return }
                onPick()
                model.pick(lat: c.latitude, lon: c.longitude)
            }
        }
        .accessibilityLabel("地圖，點選任一位置即可評分")
        .onChange(of: [model.place.lat, model.place.lon], initial: true) {
            withAnimation { camera = .region(.init(center: center, latitudinalMeters: 2400, longitudinalMeters: 2400)) }
        }
        .onChange(of: model.route) { _, line in
            guard let first = line.first else { return }
            let start = MKMapRect(origin: MKMapPoint(.init(latitude: first[0], longitude: first[1])), size: .init())
            var box = line.reduce(start) { $0.union(MKMapRect(origin: MKMapPoint(.init(latitude: $1[0], longitude: $1[1])), size: .init())) }
            let least = 300 * MKMapPointsPerMeterAtLatitude(first[0])
            box = box.insetBy(dx: -max(box.width * 0.2, (least - box.width) / 2), dy: -max(box.height * 0.2, (least - box.height) / 2))
            withAnimation { camera = .rect(box) }
        }
    }

    private var center: CLLocationCoordinate2D { .init(latitude: model.place.lat, longitude: model.place.lon) }

    private struct Dot: Identifiable { let id: String; let spot: Spot; let category: String; let color: Color; let size: CGFloat; let titled: Bool }

    private var dots: [Dot] {
        model.results.filter { model.openCategory == nil || $0.id == model.openCategory }.flatMap { r in
            r.places.enumerated().map { i, spot in
                let on = r.id == model.openCategory
                return Dot(id: "\(r.id)-\(i)", spot: spot, category: r.id, color: on ? .route : r.isKeyword ? .own : .fill, size: on || r.isKeyword ? 14 : 9, titled: on)
            }
        }
    }

    private struct Band { let minutes: Int; let color: Color; let shapes: [MKPolygon]; let outlines: [MKPolyline]; let top: CLLocationCoordinate2D }

    /// 每圈挖掉內圈，顏色才不會疊在一起。
    private var bands: [Band] {
        var inner: [MKPolygon] = [], out: [Band] = []
        for area in model.areas {
            let rings = area.polygons.map { $0.map { ring in ring.map { CLLocationCoordinate2D(latitude: $0[1], longitude: $0[0]) } } }.filter { !$0.isEmpty }
            guard let top = rings.joined().joined().max(by: { $0.latitude < $1.latitude }) else { continue }
            let shapes = rings.enumerated().map { i, polygon in
                MKPolygon(coordinates: polygon[0], count: polygon[0].count,
                          interiorPolygons: polygon.dropFirst().map { MKPolygon(coordinates: $0, count: $0.count) } + (i == 0 ? inner : []))
            }
            out.append(Band(minutes: area.minutes, color: Self.colors[area.minutes] ?? .gray, shapes: shapes,
                            outlines: rings.joined().map { MKPolyline(coordinates: $0, count: $0.count) }, top: top))
            inner = rings.map { MKPolygon(coordinates: $0[0], count: $0[0].count) }
        }
        return out
    }
}

extension Spot {
    var coordinate: CLLocationCoordinate2D { .init(latitude: lat, longitude: lon) }
}
