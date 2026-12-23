const test = require("node:test"), assert = require("node:assert");
const S = require("./public/score.js");
const O = { lat: 25.03, lon: 121.56 };
const at = (m, tags, extra) => ({ lat: O.lat + m / 110574, lon: O.lon, tags, ...extra });
const straight = pois => { const g = S.candidates(O, pois); S.applyStraight(g); return S.evaluate(g); };
const get = (pois, id) => straight(pois).find(r => r.id === id);

test("每組 picks 與 share 總和為 1，滿分才會是 100", () => {
  for (const c of S.CATEGORIES) {
    assert.ok(Math.abs(c.groups.reduce((s, g) => s + g.share, 0) - 1) < 1e-9, c.id);
    for (const g of c.groups) assert.ok(Math.abs(g.picks.reduce((a, b) => a + b) - 1) < 1e-9, c.id);
  }
});
test("沒有設施得 0 分", () => assert.equal(S.total(straight([]), S.PRESETS.general.weights), 0));
test("越遠分數越低，超過上限為 0", () => {
  const s = [50, 300, 500, 1000].map(m => get([at(m, { shop: "convenience" })], "convenience").score);
  assert.ok(s[0] > s[1] && s[1] > s[2] && s[2] > s[3]);
  assert.ok(Math.abs(s[0] - 70) < 1e-6); assert.equal(s[3], 0);
});
test("對向同名站牌只算一次", () => {
  const r = get([at(50, { highway: "bus_stop", name: "A" }), at(80, { highway: "bus_stop", name: "A" })], "transit");
  assert.equal(r.places.length, 1); assert.ok(Math.abs(r.score - 35) < 1e-6);
});
test("公園量到邊界，在公園內為 0", () => {
  const box = (s, n) => ({ lines: [[[s, -.01], [n, -.01], [n, .01], [s, .01], [s, -.01]].map(([a, b]) => [O.lat + a, O.lon + b])] });
  assert.equal(S.locate(O, at(0, {}, box(-.01, .01))).metres, 0);
  assert.ok(Math.abs(S.locate(O, at(900, {}, box(.001, .02))).metres - 110.6) < 1);
});
test("權重為 0 的項目不影響總分；全部為 0 時沒有總分", () => {
  const r = [{ id: "a", score: 100 }, { id: "b", score: 0 }];
  assert.equal(S.total(r, { a: 2, b: 0 }), 100); assert.equal(S.total(r, { a: 0, b: 0 }), null);
});
// 模擬前端流程：分批查路線直到不需要再查
function routed(pois, minutesOf) {
  const groups = S.candidates(O, pois); let asked = 0;
  for (let b; (b = S.nextBatch(groups)).length;) { assert.ok(b.length <= 100); asked += b.length; S.applyWalk(b, b.map(minutesOf)); }
  return { result: S.evaluate(groups), asked };
}
test("繞路很遠或走不到的設施，不因直線近而得分", () => {
  const shops = [at(100, { shop: "convenience", name: "對岸" }), at(150, { shop: "convenience", name: "走不到" }), at(300, { shop: "convenience", name: "同岸" })];
  const r = routed(shops, p => ({ 對岸: 30, 走不到: null, 同岸: 4 })[p.tags.name]).result.find(r => r.id === "convenience");
  assert.deepEqual(r.places.map(p => p.tags.name), ["同岸"]);
});
test("分批查詢的分數與全部查詢相同，但查得較少", () => {
  const pois = Array.from({ length: 300 }, (_, i) => at(20 + i * 3.7, { amenity: "restaurant", name: `r${i}` }));
  const detour = p => p.metres / 80 * (1 + (Number(p.tags.name.slice(1)) * 7 % 13) / 6);
  const all = S.candidates(O, pois); for (const g of all) S.applyWalk(g.places, g.places.map(detour));
  const { result, asked } = routed(pois, detour);
  assert.ok(Math.abs(result.find(r => r.id === "food").score - S.evaluate(all).find(r => r.id === "food").score) < 1e-9);
  assert.ok(asked < 150, `asked ${asked}`);
});
test("路線時間不會比直線還快", () => {
  const r = routed([at(800, { amenity: "clinic" })], () => 1).result.find(r => r.id === "medical");
  assert.ok(Math.abs(r.places[0].minutes - 10) < .1);
});
test("後端 pois.py 的設施種類與步行上限，和評分模型一致", () => {
  const out = require("node:child_process").execFileSync(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"),
    ["-c", "import json,pois;print(json.dumps([[m,k,sorted(v)] for m,k,v in pois.RULES]))"], { cwd: __dirname });
  const groups = S.CATEGORIES.flatMap(c => c.groups);
  for (const [max, key, values] of JSON.parse(out)) for (const v of values)
    assert.deepEqual(groups.filter(g => g.match({ [key]: v })).map(g => g.max), [max], `${key}=${v}`);
});
test("幼兒園與學校分開計分", () => {
  const r = straight([at(100, { amenity: "kindergarten" })]);
  assert.equal(r.find(x => x.id === "school").score, 0);
  assert.ok(Math.abs(r.find(x => x.id === "kindergarten").score - 70) < 1e-6);
  for (const p of Object.values(S.PRESETS)) assert.deepEqual(Object.keys(p.weights).sort(), S.CATEGORIES.map(c => c.id).sort());
});
test("加油、充電、換電分開計分；預設不計換電", () => {
  const r = straight([at(100, { amenity: "battery_swap" })]);
  assert.ok(Math.abs(r.find(x => x.id === "swap").score - 70) < 1e-6);
  assert.equal(r.find(x => x.id === "charging").score, 0); assert.equal(r.find(x => x.id === "fuel").score, 0);
  assert.equal(S.total(r, S.PRESETS.general.weights), 0);
  for (const amenity of ["fuel", "charging_station"])
    assert.ok(S.total(straight([at(100, { amenity })]), S.PRESETS.general.weights) > 0, amenity);
});
test("各類設施都很密集時，每批仍不超過 100 個，且全部算得完", () => {
  const kinds = [{ shop: "convenience" }, { shop: "supermarket" }, { highway: "bus_stop" }, { railway: "subway_entrance" }, { leisure: "park" },
    ...["restaurant", "clinic", "pharmacy", "school", "kindergarten", "bicycle_rental", "fuel", "charging_station", "battery_swap"].map(amenity => ({ amenity }))];
  const pois = kinds.flatMap((t, k) => Array.from({ length: 60 }, (_, i) => at(30 + i * 9, { ...t, name: `${k}-${i}` })));
  const { result } = routed(pois, p => p.metres / 60);     // routed() 會檢查每批的數量
  for (const r of result) assert.ok(r.score > 0, r.id);
});
// 自訂類別
const shop = (m, name) => ({ lat: O.lat + m / 110574, lon: O.lon, tags: { name } });
test("自訂類別看最近的一處，走太久或沒有就是 0 分", () => {
  const minutes = { 近: 8, 中: 20, 遠: 45 };
  const g = [["甲", [shop(410, "中"), shop(400, "近")]], ["乙", [shop(500, "遠")]], ["丙", [shop(9000, "太遠")]], ["丁", []]].map(([n, p]) => S.keywordGroup(O, n, p));
  for (let b; (b = S.nextBatch(g)).length;) { assert.ok(b.every(p => p.tags.name !== "太遠")); S.applyWalk(b, b.map(p => minutes[p.tags.name])); }
  assert.deepEqual(S.evaluateKeywords(g).map(r => [r.name, Math.round(r.score), r.places.map(p => p.tags.name)]), [["甲", 100, ["近", "中"]], ["乙", 0, []], ["丙", 0, []], ["丁", 0, []]]);
});
test("查詢失敗的自訂類別不計入總分", () => {
  const [r] = S.evaluateKeywords([S.keywordGroup(O, "甲", null)]);
  assert.equal(r.score, null);
  assert.equal(S.total([r, { id: "park", score: 80 }], { [r.id]: 5, park: 1 }), 80);
});
test("自訂類別的 id 不重複，也不影響內建項目", () => {
  assert.match(S.keywordId("7-ELEVEN 全聯 #1"), /^[\w-]+$/);
  assert.notEqual(S.keywordId("全聯"), S.keywordId("聯全"));
  assert.deepEqual(straight([at(100, { shop: "convenience" })]).map(r => r.id), S.CATEGORIES.map(c => c.id));
});
