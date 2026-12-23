{
const $ = s => document.querySelector(s);
const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
const store = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 無痕模式 */ } };
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };

const LEVELS = ["不考慮", "很低", "低", "普通", "重視", "很重視"];
const GRADES = [[70, "#1f6b45"], [50, "#7a5a00"], [0, "#a13a22"]];
// 存檔後才新增的項目，沿用與存檔相符的預設組合，否則用一般值
const kept = load("weights", {});
if ("youbike" in kept) { kept.bikeshare = kept.youbike; delete kept.youbike; }      // 項目改名前的存檔
const base = Object.values(Score.PRESETS).find(p => Object.entries(kept).every(([id, w]) => !(id in p.weights) || p.weights[id] === w)) || Score.PRESETS.general;
let weights = { ...base.weights, ...kept };
let custom = null;       // 使用者存下的一組權重，由伺服器存在 .data/custom.json
let saved = [];          // 加入比較的地點，由伺服器存在 .data/saved.json
let keywords = [];       // 使用者自訂的類別，由伺服器存在 .data/keywords.json
let current = null;      // {lat, lon, name, results}
let open = null;         // 展開中的項目 id
let job = null, timer = 0, origin = null;

const map = L.map("map").setView([25.0338, 121.5645], 15);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> 貢獻者',
}).addTo(map);
new ResizeObserver(() => map.invalidateSize()).observe($("#map"));
const overlay = L.layerGroup().addTo(map), path = L.layerGroup().addTo(map), dots = L.layerGroup().addTo(map);
let routeTurn = 0;

async function api(path, params, signal, post) {
  const r = post ? await fetch(`api/${path}`, { signal, method: "POST", body: JSON.stringify(params) })
    : await fetch(`api/${path}?${new URLSearchParams(params)}`, { signal });
  const body = await r.json();
  if (!r.ok) throw new Error(body.error);
  return body;
}

// 所有計分項目，自訂類別排在前面
const categories = () => [...keywords.map(name => ({ id: Score.keywordId(name), name, weight: Score.KEYWORD.weight })), ...Score.CATEGORIES];

// 自訂類別在某個地點的分數。算過的留著，增減類別時只需要查新的
const keywordScores = new Map();
const keywordKey = (place, name) => [place.lat, place.lon, name].join();
async function keywordResults(place, signal) {
  const names = keywords, todo = names.filter(n => !keywordScores.has(keywordKey(place, n)));
  if (todo.length) {
    const groups = await Promise.all(todo.map(async name => {
      let found = null;
      try { found = await api("nearby", { q: name, lat: place.lat, lon: place.lon }, signal); } catch (e) { if (signal?.aborted) throw e; }
      return Score.keywordGroup(place, name, found);
    }));
    let routed = true;
    try {
      for (let i = 0, batch; i < 8 && (batch = Score.nextBatch(groups)).length; i++)
        Score.applyWalk(batch, await api("walk", { origin: [place.lat, place.lon], targets: batch.map(p => p.target) }, signal, true));
    } catch (e) {
      if (signal?.aborted) throw e;
      Score.applyStraight(groups);
      routed = false;
    }
    for (const r of Score.evaluateKeywords(groups)) keywordScores.set(keywordKey(place, r.name), { ...r, routed });
  }
  return names.map(n => keywordScores.get(keywordKey(place, n)));
}
const complete = results => results.every(r => r.routed && r.score !== null);

async function pick(lat, lon, name) {
  job?.abort();
  const mine = job = new AbortController();
  clearInterval(timer);
  lon = L.latLng(lat, lon).wrap().lng;
  current = { lat, lon, name: name || `${lat.toFixed(5)}, ${lon.toFixed(5)}` };
  $("#hits").hidden = $("#result").hidden = $("#details").hidden = $("#retry").hidden = true;
  $("#card").style.removeProperty("--grade");
  $("#keyword-msg").textContent = "";
  $("#place").textContent = current.name;
  $("#status").hidden = false;
  $("#status").textContent = "正在查詢附近設施…";
  const started = Date.now();
  timer = setInterval(() => {
    const s = Math.round((Date.now() - started) / 1000);
    if (current.walking) $("#status").textContent = "正在計算實際步行路線…";
    else if (s >= 5) $("#status").textContent = `正在查詢附近設施… ${s} 秒。第一次查這一帶可能要 1 分鐘左右。`;
  }, 1000);
  history.replaceState(null, "", `#${lat.toFixed(5)},${lon.toFixed(5)}`);
  drawOrigin();

  if (!name) api("reverse", { lat, lon }, mine.signal).then(r => {
    if (job !== mine || !r.name) return;
    current.name = r.name;
    $("#place").textContent = r.name;
    store("last", { lat, lon, name: r.name });
  }).catch(() => {});       // 查不到地址時保留座標

  try {
    const [pois] = await Promise.all([api("pois", { lat, lon }, mine.signal), keywordsReady]);
    if (job !== mine) return;
    current.walking = true;
    const used = keywords;
    for (const n of used) if (!complete([keywordScores.get(keywordKey(current, n)) ?? { routed: false }])) keywordScores.delete(keywordKey(current, n));      // 上次沒查成的再試
    const ownJob = keywordResults(current, mine.signal);
    ownJob.catch(() => {});   // 改查別處時會中斷，下面 await 時才處理
    const groups = Score.candidates(current, pois);
    current.routed = true;
    try {
      for (let i = 0, batch; i < 8 && (batch = Score.nextBatch(groups)).length; i++)
        Score.applyWalk(batch, await api("walk", { origin: [lat, lon], targets: batch.map(p => p.target) }, mine.signal, true));
    } catch (e) {
      if (job !== mine) return;
      Score.applyStraight(groups);
      current.routed = false;
    }
    if (job !== mine) return;
    const own = await ownJob;
    if (job !== mine) return;
    current.results = [...own, ...Score.evaluate(groups)];
    store("last", { lat, lon, name: current.name });
    $("#status").hidden = true;
    $("#result").hidden = $("#details").hidden = false;
    $("#estimate").hidden = current.routed && own.every(r => r.routed);
    $("#retry").hidden = current.routed && complete(own);
    render();
    drawReach(mine);
    if (used !== keywords) refreshKeywords();      // 計算途中改了類別
  } catch (e) {
    if (job !== mine) return;
    $("#status").textContent = "暫時無法取得地圖資料，所以沒有計算分數。請稍後重試。";
    $("#retry").hidden = false;
  } finally {
    if (job === mine) clearInterval(timer);
  }
}

const AREAS = { 5: "#1f9d4d", 10: "#e6b800", 15: "#d93636" };   // 綠、黃、紅

function drawOrigin() {
  overlay.clearLayers(); dots.clearLayers(); path.clearLayers();
  const c = [current.lat, current.lon];
  origin = L.circleMarker(c, { radius: 9, color: "#fff", weight: 3, fillColor: "#15202b", fillOpacity: 1, interactive: false }).addTo(overlay);
  map.fitBounds(L.latLng(c).toBounds(2000));
}

const circle = min => Array.from({ length: 72 }, (_, i) => {
  const r = min * Score.WALK_SPEED / Score.DETOUR, a = i * Math.PI / 36;
  return [current.lat + r * Math.cos(a) / 110574, current.lon + r * Math.sin(a) / (111320 * Math.cos(current.lat * Math.PI / 180))];
});

// 5／10／15 分鐘內實際走得到的範圍；用直線估算時改畫圓
async function drawReach(mine) {
  let areas;                 // [分鐘, 邊界環[]]，由小到大
  if (current.routed) {
    try {
      const r = await api("reach", { lat: current.lat, lon: current.lon }, mine.signal);
      areas = r.features.map(({ properties, geometry: g }) => [properties.contour,
        (g.type === "MultiPolygon" ? g.coordinates.flat() : g.coordinates).map(ring => ring.map(([lon, lat]) => [lat, lon]))]);
    } catch { return; }      // 範圍只是輔助，畫不出來不影響分數
    if (job !== mine) return;
  } else areas = [5, 10, 15].map(min => [min, [circle(min)]]);
  areas.sort((a, b) => a[0] - b[0]);

  let inner = [];
  for (const [min, rings] of areas) {
    // 挖掉內圈（evenodd），顏色才不會疊在一起
    L.polygon([...rings, ...inner], { stroke: false, fillColor: AREAS[min], fillOpacity: .22, interactive: false }).addTo(overlay).bringToBack();
    L.polygon(rings, { color: AREAS[min], weight: 2, fill: false, interactive: false }).addTo(overlay).bringToBack();
    inner = rings;
    const top = rings.flat().reduce((a, b) => b[0] > a[0] ? b : a);
    L.marker(top, { interactive: false, keyboard: false,
      icon: L.divIcon({ className: "ring", html: `${Number(min)} 分鐘`, iconSize: [64, 22], iconAnchor: [32, 26] }) }).addTo(overlay);
  }
}

function decodeShape(s) {   // Valhalla 的 polyline，精度 6 位
  const out = []; let i = 0, lat = 0, lon = 0;
  const next = () => { let r = 0, shift = 0, b; do { b = s.charCodeAt(i++) - 63; r |= (b & 31) << shift; shift += 5; } while (b >= 32); return r & 1 ? ~(r >> 1) : r >> 1; };
  while (i < s.length) { lat += next(); lon += next(); out.push([lat / 1e6, lon / 1e6]); }
  return out;
}

async function showRoute(p, button) {
  const mine = job, turn = ++routeTurn;
  path.clearLayers();
  for (const b of document.querySelectorAll(".places button")) b.setAttribute("aria-pressed", b === button);
  try {
    const r = await api("route", { lat: current.lat, lon: current.lon, tolat: p.target[0], tolon: p.target[1] }, mine.signal);
    if (job !== mine || turn !== routeTurn) return;
    const line = decodeShape(r.shape);
    L.polyline(line, { color: "#fff", weight: 9, interactive: false }).addTo(path);
    const main = L.polyline(line, { color: "#c2255c", weight: 5, interactive: false }).addTo(path);
    map.fitBounds(main.getBounds().extend([current.lat, current.lon]).extend([p.lat, p.lon]), { padding: [50, 50], maxZoom: 17 });
  } catch { if (job === mine && turn === routeTurn) button.lastChild.textContent = "路線無法顯示"; }
}

const label = p => p.tags["name:zh"] || p.tags.name ||
  (p.tags.railway === "subway_entrance" ? `捷運出口 ${p.tags.ref || ""}` : ({ bicycle_rental: "公共自行車站", fuel: "加油站", charging_station: "充電站", battery_swap: "換電站" }[p.tags.amenity] || "未命名設施"));
const mins = p => `${Math.max(1, Math.round(p.minutes))} 分鐘`;

function drawDots() {
  dots.clearLayers();
  for (const r of current.results) for (const p of r.places) {
    const on = r.id === open;
    if (open && !on) continue;
    L.circleMarker([p.lat, p.lon], { radius: on || r.keyword ? 7 : 4, color: "#fff", weight: 1.5, fillColor: on ? "#c2255c" : r.keyword ? "#7b3fa0" : "#26415a", fillOpacity: .9 })
      .bindTooltip(el("span", { textContent: `${label(p)}，步行約 ${mins(p)}` })).addTo(dots);
  }
  origin.bringToFront();
}

const tone = score => GRADES.find(g => score >= g[0])[1];

function render() {
  if (!current?.results) return;
  path.clearLayers(); routeTurn++;
  const t = Score.total(current.results, weights);
  $("#score b").textContent = t === null ? "–" : Math.round(t);
  $("#score span").textContent = t === null ? "請至少重視一個項目" : Score.grade(t);
  $("#card").style.setProperty("--grade", t === null ? "#26415a" : tone(t));
  $("#scale").style.setProperty("--s", `${t ?? 0}%`);
  const used = current.results.filter(r => weights[r.id] && r.score !== null);
  const weak = used.filter(r => r.score < 50).sort((a, b) => weights[b.id] * (100 - b.score) - weights[a.id] * (100 - a.score)).slice(0, 3);
  $("#summary").textContent = !used.length ? "" : weak.length ? `主要弱項：${weak.map(r => r.name).join("、")}` : "你重視的項目都在 50 分以上。";

  $("#off-hint").hidden = current.results.every(r => weights[r.id]);
  $("#cats").replaceChildren(...current.results.map(r => {
    const near = r.places[0], isOpen = r.id === open;
    const b = el("button", { type: "button", className: weights[r.id] ? "cat" : "cat off", onclick: () => { open = isOpen ? null : r.id; render(); $(`#cat-${r.id}`).focus(); } },
      el("span", { textContent: r.name, title: r.keyword ? r.name : "" }), el("i"),
      el("small", { textContent: near ? `步行 ${mins(near)}` : r.score === null ? "查詢失敗" : "附近沒有", title: near ? "走到最近一處的時間" : "步行範圍內沒有找到資料" }),
      el("b", { textContent: r.score === null ? "–" : Math.round(r.score) }));
    b.id = `cat-${r.id}`;
    b.setAttribute("aria-expanded", isOpen);
    b.style.setProperty("--w", `${r.score ?? 0}%`);
    b.style.setProperty("--tone", tone(r.score ?? 0));
    const head = r.keyword ? [el("div", { className: "mine" },
      el("button", { type: "button", className: "x", textContent: "✕", ariaLabel: `移除 ${r.name}`, title: `移除「${r.name}」`, onclick: () => removeKeyword(r.name) }), b)] : [b];
    if (!isOpen || !near) return el("div", { className: "item" }, ...head);
    return el("div", { className: "item" }, ...head, el("ul", { className: "places" }, ...r.places.map(p =>
      el("li", {}, el("button", { type: "button", onclick: e => showRoute(p, e.currentTarget) },
        el("span", { textContent: label(p) }), el("span", { textContent: mins(p) }))))));
  }));
  drawDots(); renderWeights(); renderCompare();
}

// 組合裡沒有的項目（多半是自訂類別）沿用目前的重視程度；已移除的類別順便清掉
const fillWeights = w => Object.fromEntries(categories().map(c => [c.id, w[c.id] ?? weights[c.id] ?? c.weight]));
function setWeights(w) { weights = fillWeights(w); store("weights", weights); render(); }

// 存檔後才新增的項目用一般值
const customWeights = () => custom && { ...Score.PRESETS.general.weights, ...custom };

function renderWeights() {
  const same = w => !!w && categories().every(c => (w[c.id] ?? weights[c.id]) === weights[c.id]);
  for (const b of $("#presets").children)
    b.setAttribute("aria-pressed", same(b.value === "custom" ? customWeights() : Score.PRESETS[b.value].weights));
  const kept = same(customWeights());
  $("#presets [value=custom]").disabled = !custom;
  $("#presets [value=custom]").title = custom ? "" : "調整滑桿後按「存成自訂」，之後就能從這裡套用";
  $("#save-custom").disabled = kept;
  $("#save-custom").textContent = kept ? "已存成自訂" : "存成自訂";
  for (const c of categories()) {
    $(`#w-${c.id}`).value = weights[c.id];
    $(`#w-${c.id}`).setAttribute("aria-valuetext", LEVELS[weights[c.id]]);
    $(`#w-${c.id}`).nextElementSibling.textContent = LEVELS[weights[c.id]];
    $(`#w-${c.id}`).parentElement.classList.toggle("off", !weights[c.id]);
  }
}

// 評分項目改變前存的紀錄，要重算才能公平比較
const outdated = p => Score.CATEGORIES.some(c => !p.scores.some(s => s.id === c.id));

// 依序送出，較慢的回應才不會蓋掉較新的清單
let savedTurn = Promise.resolve();
const inTurn = job => savedTurn = savedTurn.catch(() => {}).then(job);
const changeSaved = change => inTurn(async () => { saved = await api("saved", change, undefined, true); renderCompare(); fillSaved(); });

async function loadSaved() {
  saved = await api("saved", {});
  // 以前存在瀏覽器裡的地點搬到伺服器；搬不過去的留著，下次再試
  const old = load("saved", []), left = [];
  for (const p of old) {
    if (saved.some(s => s.lat === p.lat && s.lon === p.lon)) continue;
    try { saved = await api("saved", { add: p }, undefined, true); } catch { left.push(p); }
  }
  if (old.length) store("saved", left);
  renderCompare();
  fillSaved();
}

// 比較清單的自訂類別不存檔，一律用目前的類別計算，增減後才能公平比較
let filling = false;
async function fillSaved() {
  if (filling) return;
  filling = true;
  try {
    for (let p; (p = saved.find(p => keywords.some(n => !keywordScores.has(keywordKey(p, n)))));) {
      await keywordResults(p);
      renderCompare();
    }
  } finally { filling = false; }
}

// 自訂類別增減後，只重算這些類別
async function refreshKeywords() {
  weights = fillWeights(weights);
  store("weights", weights);
  buildWeights(); renderWeights(); renderCompare();
  const place = current, used = keywords;
  if (!place?.results) { fillSaved(); return; }
  const own = await keywordResults(place);
  fillSaved();             // 公開服務有限速，先算目前地點
  if (place !== current || used !== keywords) return;
  place.results = [...own, ...place.results.filter(r => !r.keyword)];
  if (own.some(r => !r.routed)) $("#estimate").hidden = false;
  if (!complete(own)) $("#retry").hidden = false;
  if (!place.results.some(r => r.id === open)) open = null;
  render();
}

const changeKeywords = async change => {
  await inTurn(async () => { keywords = await api("keywords", change, undefined, true); });
  await refreshKeywords();
};
const removeKeyword = name => changeKeywords({ remove: name }).then(() => { $("#keyword-msg").textContent = ""; },
  () => { $("#keyword-msg").textContent = `「${name}」移除失敗，請再試一次。`; $("#keyword-msg").scrollIntoView({ block: "nearest" }); });

$("#keyword-form").onsubmit = async e => {
  e.preventDefault();
  const name = $("#keyword").value.trim().replace(/\s+/g, " "), msg = $("#keyword-msg");
  if (!name) return;
  if (keywords.some(k => k.toLowerCase() === name.toLowerCase())) { msg.textContent = `已經有「${name}」了。`; return; }
  if (keywords.length >= 20) { msg.textContent = "最多 20 個自訂類別，請先移除不需要的。"; return; }
  msg.textContent = `正在找附近的「${name}」…`;
  try {
    await changeKeywords({ add: name });
    $("#keyword").value = "";
    const r = current?.results?.find(r => r.id === Score.keywordId(name));
    msg.textContent = !r ? `已加入「${name}」。`
      : r.score === null ? `已加入「${name}」，但暫時查不到附近的資料，請稍後重試。`
      : r.places.length ? `已加入「${name}」，最近的一處步行 ${mins(r.places[0])}。`
      : `已加入「${name}」，但這個地點步行 30 分鐘內沒有找到。`;
  } catch { msg.textContent = "加入失敗，請再試一次。"; }
};

function renderCompare() {
  $("#compare").hidden = !saved.length;
  const here = p => current && p.lat === current.lat && p.lon === current.lon;
  // 直線估算的舊紀錄，可以用路線結果更新
  const done = saved.some(p => here(p) && !outdated(p) && (p.routed || !current.routed));
  $("#save").disabled = done;
  $("#save").textContent = done ? "已加入" : "加入比較";
  if (!saved.length) return;
  const own = p => keywords.map(n => keywordScores.get(keywordKey(p, n)));      // undefined 表示還在算
  const scoreOf = (p, id) => [...own(p), ...p.scores].find(s => s?.id === id)?.score ?? null;
  const totalOf = p => own(p).every(Boolean) ? Score.total([...own(p), ...p.scores].filter(s => s.id in weights), weights) : null;
  const row = (name, vals, cls) => {
    const shown = vals.map(v => v == null ? null : Math.round(v)), best = Math.max(...shown);
    const differ = shown.some(v => v !== best);      // 全部同分就不必標示
    return el("tr", { className: cls || "" }, el("th", { scope: "row", textContent: name }),
      ...shown.map((v, i) => el("td", { textContent: v ?? "–", className: `${differ && v === best ? "best" : ""} ${here(saved[i]) ? "here" : ""}` })));
  };
  $("#compare table").replaceChildren(
    el("thead", {}, el("tr", {}, el("th"), ...saved.map(p => el("th", { scope: "col", className: here(p) ? "here" : "" },
      el("div", {},
        el("button", { type: "button", className: "x", textContent: "✕", ariaLabel: `移除 ${p.name}`, title: "從比較中移除", onclick: e => {
          const b = e.currentTarget;
          changeSaved({ remove: { lat: p.lat, lon: p.lon } }).catch(() => { b.className = ""; b.textContent = "移除失敗，再試一次"; });
        } }),
        el("button", { type: "button", textContent: p.name.split(",").slice(0, 2).join(" ") + (!p.routed || own(p).some(r => r && !r.routed) ? "（直線估算）" : outdated(p) ? "（舊版計分）" : ""), onclick: () => pick(p.lat, p.lon, p.name) })))))),
    el("tbody", {}, row("總分", saved.map(totalOf), "sum"),
      ...categories().map(c => row(c.name, saved.map(p => scoreOf(p, c.id))))));
}

$("#presets").append(...Object.entries(Score.PRESETS).map(([id, p]) =>
  el("button", { type: "button", value: id, textContent: p.name, onclick: () => setWeights(p.weights) })),
  el("button", { type: "button", value: "custom", textContent: "自訂", onclick: () => setWeights(customWeights()) }));
$("#save-custom").onclick = async () => {
  try { custom = await api("custom", weights, undefined, true); renderWeights(); }
  catch { $("#save-custom").textContent = "儲存失敗，再試一次"; }
};
const buildWeights = () => $("#weights").replaceChildren(...categories().map(c => el("label", {}, el("span", { textContent: c.name, title: c.name }),
  el("input", { type: "range", min: 0, max: 5, step: 1, id: `w-${c.id}`, oninput: e => setWeights({ ...weights, [c.id]: +e.target.value }) }),
  el("output"))));
buildWeights();

$("#save").onclick = () => {
  const place = { routed: current.routed, lat: current.lat, lon: current.lon, name: current.name, scores: current.results.filter(r => !r.keyword).map(({ id, score }) => ({ id, score })) };
  changeSaved({ add: place }).catch(() => { $("#save").textContent = "儲存失敗，再試一次"; });
};
$("#retry").onclick = () => pick(current.lat, current.lon, current.name);
map.on("click", e => pick(e.latlng.lat, e.latlng.lng));

const message = text => { $("#hits").replaceChildren(el("li", { textContent: text })); $("#hits").hidden = false; };
$("#search").onsubmit = async e => {
  e.preventDefault();
  const q = $("#q").value.trim();
  if (!q) return;
  message("搜尋中…");
  try {
    const hits = await api("search", { q });
    if (!hits.length) return message("找不到這個地點。試試路名或附近地標，或直接點地圖。");
    $("#hits").replaceChildren(...hits.map(h => el("li", {}, el("button", { type: "button", textContent: h.name, onclick: () => pick(h.lat, h.lon, h.name) }))));
  } catch { message("地址搜尋暫時無法使用，請直接點地圖選位置。"); }
};
$("#locate").onclick = () => {
  if (!navigator.geolocation) return message("這個瀏覽器不支援定位，請改用搜尋或點地圖。");
  message("定位中…");
  navigator.geolocation.getCurrentPosition(p => pick(p.coords.latitude, p.coords.longitude),
    () => message("無法取得目前位置，請改用搜尋或點地圖。"), { timeout: 10000 });
};

// 一鍵更新台灣設施資料。不論從哪個分頁或指令匯入，資料換新後都重算目前地點。
let updating = false, dataVersion, staleData = false;
function checkVersion(version) {
  if (dataVersion !== undefined && version !== dataVersion) staleData = true;
  dataVersion = version;
  if (staleData && current && !document.hidden) {
    staleData = false;
    pick(current.lat, current.lon, current.name);
    if (!updating) $("#data-status").textContent = "資料已更新，已重新計算目前地點。";
  }
}
function showUpdate(u) {
  const running = u.state === "running";
  $("#data-date").textContent = u.date ? `地圖資料日期：${u.date}` : "尚未匯入，目前使用較慢的線上查詢。";
  $("#update").textContent = u.date ? "更新資料" : "匯入台灣資料";
  $("#update").disabled = running;
  $("#cancel").hidden = $("#data-bar").hidden = !running;
  if (u.percent === null) $("#data-bar").removeAttribute("value"); else $("#data-bar").value = u.percent;
  $("#data-status").textContent = running ? `步驟 ${u.number}／${u.steps}：${u.step}${u.percent === null ? "" : ` ${u.percent}%`}`
    : !updating ? "" : u.state === "done" ? "更新完成，已用新資料重新計算目前地點。"
    : u.state === "cancelled" ? "已取消，原有資料沒有變動。"
    : u.state === "failed" ? `更新失敗，原有資料沒有變動。原因：${u.error}` : "更新已中斷，請再試一次。";
  if (updating && !running) updating = false;
  checkVersion(u.version);
  if (running) updating = true;
}
let pollTimer;
async function pollUpdate() {
  clearTimeout(pollTimer);
  let wait = 30000;      // 沒在更新時，每 30 秒看一次資料有沒有換新
  try {
    const u = await api("update", {});
    showUpdate(u);
    if (u.state === "running") wait = 1000;
  } catch {
    if (updating) { $("#data-status").textContent = "暫時連不上伺服器，正在重試…"; wait = 3000; }
  }
  pollTimer = setTimeout(pollUpdate, wait);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) pollUpdate(); });      // 切回分頁時馬上檢查
$("#update").onclick = async () => {
  $("#update").disabled = true;
  try { showUpdate(await api("update/start", {}, undefined, true)); pollUpdate(); }
  catch { $("#data-status").textContent = "無法開始更新，請確認伺服器仍在執行。"; $("#update").disabled = false; }
};
// TDX 金鑰：伺服器只回答有沒有設定，不會把金鑰傳回網頁
function showTdx(t, message, bad) {
  $("#tdx-state").textContent = t.configured ? "已設定" : t.broken ? "金鑰檔格式錯誤，請重新填寫" : "未設定";
  $("#tdx-remove").hidden = !t.configured;
  $("#tdx-msg").textContent = message || "";
  $("#tdx-msg").classList.toggle("bad", !!bad);
}
$("#tdx-form").onsubmit = async e => {
  e.preventDefault();
  const form = e.target, save = $("#tdx-save");
  save.disabled = true;
  save.textContent = "測試中…";
  try {
    showTdx(await api("tdx", { client_id: form.client_id.value, client_secret: form.client_secret.value }, undefined, true),
      "金鑰可以使用，已儲存。按「更新資料」後就會加入全國充電站。");
    form.reset();
  } catch (err) {
    $("#tdx-msg").textContent = err.message || "無法連到伺服器，金鑰未儲存。";
    $("#tdx-msg").classList.add("bad");
  } finally {
    save.disabled = false;
    save.textContent = "測試並儲存";
  }
};
$("#tdx-remove").onclick = async () => {
  if (!confirm("確定要移除 TDX 金鑰嗎？之後更新資料時，只會有部分縣市的充電站。")) return;
  try { showTdx(await api("tdx/remove", {}, undefined, true), "已移除金鑰。"); }
  catch (err) { $("#tdx-msg").textContent = err.message || "無法移除，請再試一次。"; $("#tdx-msg").classList.add("bad"); }
};
api("tdx", {}).then(t => { showTdx(t); $("#tdx").open = !t.configured && !!t.broken; }).catch(() => { $("#tdx-state").textContent = "無法取得狀態"; });

$("#cancel").onclick = () => api("update/cancel", {}, undefined, true).catch(() => {});
pollUpdate();

api("custom", {}).then(w => { custom = w; renderWeights(); }).catch(() => {});
const keywordsReady = api("keywords", {}).then(k => { keywords = k; refreshKeywords(); }).catch(() => {});
inTurn(loadSaved).catch(() => {});

// 側欄寬度：拖曳、方向鍵調整，按兩下還原
{
  const split = $("#split"), panel = $("#panel"), root = document.documentElement;
  const limits = () => [340, Math.max(340, root.clientWidth - 330)];     // 與 style.css 的 clamp 一致
  const describe = () => {
    const [min, max] = limits();
    split.setAttribute("aria-valuemin", min);
    split.setAttribute("aria-valuemax", max);
    split.setAttribute("aria-valuenow", Math.round(panel.offsetWidth));
  };
  const resize = (width, keep = true) => {
    const [min, max] = limits();
    width = Math.round(Math.min(max, Math.max(min, width)));
    root.style.setProperty("--panel", `${width}px`);
    if (keep) store("panel", width);
  };
  const width = load("panel", null);
  if (Number.isFinite(width)) root.style.setProperty("--panel", `${width}px`);
  new ResizeObserver(describe).observe(panel);

  let grab = null;           // 按下時游標與側欄邊緣的距離
  split.onpointerdown = e => {
    if (e.button) return;
    grab = e.clientX - panel.offsetWidth;
    split.setPointerCapture(e.pointerId);
    split.classList.add("drag");
    document.body.classList.add("resizing");
  };
  split.onpointermove = e => { if (grab !== null) resize(e.clientX - grab, false); };
  split.onlostpointercapture = () => {
    if (grab === null) return;
    grab = null;
    split.classList.remove("drag");
    document.body.classList.remove("resizing");
    if (root.style.getPropertyValue("--panel")) store("panel", panel.offsetWidth);
  };
  split.ondblclick = () => { root.style.removeProperty("--panel"); store("panel", null); };
  split.onkeydown = e => {
    const [min, max] = limits(), now = panel.offsetWidth, step = e.shiftKey ? 80 : 20;
    const to = { ArrowLeft: now - step, ArrowRight: now + step, Home: min, End: max }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    resize(to);
  };
}

const hash = location.hash.slice(1).split(",").map(Number);
const last = load("last", { lat: 25.0338352, lon: 121.5644995, name: "台北101, 信義路五段, 信義區, 臺北市" });
renderCompare();
if (hash.length === 2 && hash.every(Number.isFinite) && Math.abs(hash[0]) <= 85 && Math.abs(hash[1]) <= 180) pick(...hash);
else pick(last.lat, last.lon, last.name);
}
