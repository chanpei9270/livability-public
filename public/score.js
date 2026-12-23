// 評分模型：純函式，瀏覽器與 Node 測試共用。
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.Score = factory();
})(typeof self !== "undefined" ? self : this, function () {
  const DETOUR = 1.3;       // 只在路線服務無法使用時，用來由直線距離估算
  const MAX_BATCH = 100;    // 路線服務單次的目的地上限，與 server.py 一致
  const WALK_SPEED = 80;    // 公尺／分鐘

  // ideal 分鐘內得滿分，超過 max 分鐘得 0 分。
  // picks：第 1、2、3…近的設施各佔多少分（總和為 1），代表「多一個選擇」的邊際價值遞減。
  const CATEGORIES = [
    { id: "convenience", name: "便利商店", weight: 4, groups: [
      { share: 1, ideal: 3, max: 12, picks: [.7, .3], match: t => t.shop === "convenience" }] },
    { id: "grocery", name: "超市與市場", weight: 4, groups: [
      { share: 1, ideal: 6, max: 18, picks: [.7, .3],
        match: t => ["supermarket", "greengrocer"].includes(t.shop) || t.amenity === "marketplace" }] },
    { id: "food", name: "餐廳", weight: 4, groups: [
      { share: 1, ideal: 5, max: 15, picks: [.25, .15, .12, .1, .1, .08, .06, .05, .05, .04],
        match: t => ["restaurant", "fast_food", "cafe", "food_court"].includes(t.amenity) }] },
    { id: "medical", name: "診所與醫院", weight: 4, groups: [
      { share: 1, ideal: 8, max: 20, picks: [.6, .25, .15],
        match: t => ["clinic", "doctors", "hospital"].includes(t.amenity) }] },
    { id: "pharmacy", name: "藥局", weight: 2, groups: [
      { share: 1, ideal: 6, max: 18, picks: [1], match: t => t.amenity === "pharmacy" }] },
    { id: "school", name: "學校", weight: 3, groups: [
      { share: 1, ideal: 8, max: 20, picks: [.7, .3], merge: 150,
        match: t => t.amenity === "school" }] },
    { id: "kindergarten", name: "幼兒園", weight: 1, groups: [
      { share: 1, ideal: 8, max: 20, picks: [.7, .3], merge: 150, match: t => t.amenity === "kindergarten" }] },
    { id: "transit", name: "大眾運輸", weight: 5, groups: [
      { share: .5, ideal: 8, max: 20, picks: [1], merge: 150,
        match: t => ["station", "halt", "tram_stop", "subway_entrance"].includes(t.railway) },
      { share: .5, ideal: 3, max: 10, picks: [.7, .3], merge: 150, match: t => t.highway === "bus_stop" }] },
    { id: "bikeshare", name: "公共自行車", weight: 2, groups: [      // 後端已排除一般租車店
      { share: 1, ideal: 3, max: 10, picks: [.7, .3], merge: 100, match: t => t.amenity === "bicycle_rental" }] },
    { id: "park", name: "公園", weight: 2, groups: [
      { share: 1, ideal: 5, max: 15, picks: [.8, .2],
        match: t => ["park", "playground"].includes(t.leisure) }] },
    { id: "fuel", name: "加油站", weight: 1, groups: [
      { share: 1, ideal: 8, max: 20, picks: [.8, .2], merge: 100, match: t => t.amenity === "fuel" }] },
    { id: "charging", name: "汽車充電站", weight: 1, groups: [
      { share: 1, ideal: 8, max: 20, picks: [.7, .3], merge: 60, match: t => t.amenity === "charging_station" }] },
    // 換電站各地資料完整度差很多，所以預設不計入總分
    { id: "swap", name: "機車換電站", weight: 0, groups: [      // battery_swap 由後端 pois.py 判定
      { share: 1, ideal: 5, max: 15, picks: [.7, .3], merge: 60, match: t => t.amenity === "battery_swap" }] },
  ];

  // 使用者自訂的類別：以關鍵字在每個地點附近重新搜尋，看最近的一處
  const KEYWORD = { weight: 3, ideal: 10, max: 30 };
  const keywordId = name => `kw-${[...name].map(c => c.codePointAt(0).toString(36)).join("-")}`;      // 可直接當成元素 id

  const PRESETS = {
    general: { name: "一般", weights: Object.fromEntries(CATEGORIES.map(c => [c.id, c.weight])) },
    family: { name: "有小孩", weights: { convenience: 3, grocery: 4, food: 2, medical: 5, pharmacy: 3, school: 5, kindergarten: 4, transit: 3, bikeshare: 2, park: 5, fuel: 2, charging: 2, swap: 0 } },
    senior: { name: "長輩", weights: { convenience: 3, grocery: 5, food: 3, medical: 5, pharmacy: 5, school: 0, kindergarten: 0, transit: 4, bikeshare: 1, park: 4, fuel: 0, charging: 0, swap: 0 } },
    commuter: { name: "單身通勤", weights: { convenience: 5, grocery: 2, food: 5, medical: 2, pharmacy: 1, school: 0, kindergarten: 0, transit: 5, bikeshare: 4, park: 1, fuel: 1, charging: 1, swap: 0 } },
  };

  // 小範圍等距投影，以查詢點為原點，單位公尺
  function project(o, lat, lon) {
    return [(lon - o.lon) * 111320 * Math.cos(o.lat * Math.PI / 180), (lat - o.lat) * 110574];
  }

  function unproject(o, [x, y]) {
    return [o.lat + y / 110574, o.lon + x / (111320 * Math.cos(o.lat * Math.PI / 180))];
  }

  // 線段上離原點最近的點
  function nearestOn([ax, ay], [bx, by]) {
    const dx = bx - ax, dy = by - ay, len = dx * dx + dy * dy;
    const k = len ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / len)) : 0;
    return [ax + k * dx, ay + k * dy];
  }

  // 直線距離與步行目的地。公園這類大面積設施取最近的邊界；人在裡面則距離為 0
  function locate(origin, poi) {
    if (!poi.lines || !poi.lines.length)
      return { metres: Math.hypot(...project(origin, poi.lat, poi.lon)), target: [poi.lat, poi.lon] };
    let best = null, metres = Infinity, inside = false;
    const consider = q => { const d = Math.hypot(...q); if (d < metres) { metres = d; best = q; } };
    for (const line of poi.lines) {
      const p = line.map(([lat, lon]) => project(origin, lat, lon));
      if (p.length === 1) consider(p[0]);
      for (let i = 1; i < p.length; i++) {
        const [ax, ay] = p[i - 1], [bx, by] = p[i];
        consider(nearestOn(p[i - 1], p[i]));
        if ((ay > 0) !== (by > 0) && ax - ay * (bx - ax) / (by - ay) > 0) inside = !inside;
      }
    }
    return inside ? { metres: 0, target: [origin.lat, origin.lon] } : { metres, target: unproject(origin, best) };
  }

  function decay(min, ideal, max) {
    if (min <= ideal) return 1;
    if (min >= max) return 0;
    return (1 + Math.cos(Math.PI * (min - ideal) / (max - ideal))) / 2;
  }

  // 同名且相鄰的點視為同一處（對向站牌、同校的點與面），保留最近的
  function dedupe(sorted, origin, merge) {
    const kept = [];
    for (const p of sorted) {
      const [x, y] = project(origin, p.lat, p.lon);
      const dup = p.tags.name && kept.some(k => {
        const [kx, ky] = project(origin, k.lat, k.lon);
        return k.tags.name === p.tags.name && Math.hypot(kx - x, ky - y) <= merge;
      });
      if (!dup) kept.push(p);
    }
    return kept;
  }

  // 直線走都超過上限的設施不可能得分，先排除。minutes 為 undefined 表示還沒算路線
  function candidates(origin, pois) {
    const measured = pois.map(p => ({ ...p, ...locate(origin, p) })).sort((a, b) => a.metres - b.metres);
    for (const p of measured) if (p.metres === 0) p.minutes = 0;
    return CATEGORIES.flatMap(c => c.groups.map(g => ({
      cat: c.id, ...g, want: Math.max(3, g.picks.length),
      places: dedupe(measured.filter(p => g.match(p.tags) && p.metres / WALK_SPEED < g.max), origin, g.merge || 30),
    })));
  }

  // places：附近符合關鍵字的地方；null 表示查詢失敗，不能當成附近沒有
  function keywordGroup(origin, name, places) {
    const measured = (places || []).map(p => ({ ...p, ...locate(origin, p) })).sort((a, b) => a.metres - b.metres);
    return { cat: keywordId(name), name, failed: !places, share: 1, ideal: KEYWORD.ideal, max: KEYWORD.max, want: 3, picks: [1],
      places: dedupe(measured.filter(p => p.metres / WALK_SPEED < KEYWORD.max), origin, 30) };
  }

  const reachable = g => g.places.filter(p => p.minutes < g.max).sort((a, b) => a.minutes - b.minutes);

  // 下一批要算路線的設施。直線步行時間是路線時間的下限，
  // 所以下限已經比目前第 want 名還久的設施，不必再算。
  function nextBatch(groups) {
    return groups.flatMap(g => {
      const limit = reachable(g)[g.want - 1]?.minutes ?? g.max;
      return g.places.filter(p => p.minutes === undefined && p.metres / WALK_SPEED < limit).slice(0, g.want * 2 + 2);
    }).slice(0, MAX_BATCH);      // 沒排進的留到下一批
  }

  function applyWalk(batch, minutes) {
    // 路線會從最近的道路起算，因此不能比直線還快
    batch.forEach((p, i) => { p.minutes = minutes[i] === null ? Infinity : Math.max(minutes[i], p.metres / WALK_SPEED); });
  }

  function applyStraight(groups) {
    for (const g of groups) for (const p of g.places) p.minutes = p.metres * DETOUR / WALK_SPEED;
  }

  function evaluate(groups, categories = CATEGORIES) {
    return categories.map(c => {
      let score = 0;
      const places = [];
      for (const g of groups.filter(g => g.cat === c.id)) {
        const near = reachable(g);
        score += 100 * g.share * g.picks.reduce((s, w, i) => s + (near[i] ? w * decay(near[i].minutes, g.ideal, g.max) : 0), 0);
        places.push(...near.slice(0, g.want));
      }
      places.sort((a, b) => a.minutes - b.minutes);
      return { id: c.id, name: c.name, score, places };
    });
  }

  function evaluateKeywords(groups) {
    return evaluate(groups, groups.map(g => ({ id: g.cat, name: g.name })))
      .map((r, i) => ({ ...r, keyword: true, score: groups[i].failed ? null : r.score }));
  }

  // 沒查到分數（null）的項目不計入
  function total(results, weights) {
    let sum = 0, w = 0;
    for (const r of results) if (r.score !== null) { sum += r.score * weights[r.id]; w += weights[r.id]; }
    return w ? sum / w : null;
  }

  function grade(s) {
    return s >= 85 ? "非常便利" : s >= 70 ? "便利" : s >= 50 ? "尚可" : s >= 30 ? "不太便利" : "日常需要開車或騎車";
  }

  return { CATEGORIES, KEYWORD, PRESETS, DETOUR, WALK_SPEED, locate, decay, candidates, keywordId, keywordGroup, nextBatch, applyWalk, applyStraight, evaluate, evaluateKeywords, total, grade };
});
