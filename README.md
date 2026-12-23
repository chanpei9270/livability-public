# 生活便利性評分

輸入地址或點地圖，依實際步行路線的時間，用附近的生活設施算出 0–100 分。

這是在自己電腦上使用的工具，只接受本機連線，不能直接架成公開網站（見[使用限制](#使用限制)）。分數只供參考，設施資料可能缺漏或過時。

```bash
python3 server.py          # 開啟 http://localhost:8642，不需安裝套件
node --test score.test.js       # 評分模型測試
python3 -m unittest             # 設施規則、地址解析與去重測試
```

**Windows**：安裝 [Python](https://www.python.org/downloads/) 3.11 以上，再雙擊 `start.bat`，會啟動並開啟瀏覽器。

| 檔案 | 內容 |
|---|---|
| `public/score.js` | 評分模型：設施類別、理想與最長步行時間、權重。調整評分只改這裡 |
| `public/app.js` | 地圖、搜尋、權重滑桿、地點比較 |
| `server.py` | 設施、地址與步行路線的代理：快取 14 天、限速；台灣的設施查本機資料庫，境外才線上查詢 |
| `pois.py` | 設施種類與最長步行時間，須與 `score.js` 一致（測試會檢查） |
| `import_taiwan.py` | 下載並匯入台灣設施資料 |
| `updater.py` | 網頁更新按鈕：啟動匯入、回報進度、取消 |
| `tdx.py` | 交通部 TDX 的全國充電站與公共自行車站（選用，需要金鑰） |
| `gov.py` | 政府診所、藥局、學校、幼兒園、加油站與充換電站名錄：下載、地址定位、與 OpenStreetMap 去重 |

環境變數：`PORT`、`OVERPASS_URLS`（逗號分隔）、`NOMINATIM_URL`、`VALHALLA_URL`、`APP_USER_AGENT`。

調整權重滑桿後按「存成自訂」，會存到 `.data/custom.json`（不會進 git），之後按「自訂」套用。只保留一組。

在「自訂類別」可以加入你在意的店家或設施（最多 20 個），例如「麥當勞」「健身房」。只存名稱，每個地點都會重新到 OpenStreetMap 搜尋附近符合的地方，依最近的一處計分：步行 10 分鐘內滿分，30 分鐘以上 0 分。店名直接比對；「健身房」這類統稱另外用設施分類找（對照表在 `server.py` 的 `KINDS`）。類別存在 `.data/keywords.json`（不會進 git）。

按「加入比較」的地點會存到 `.data/saved.json`（不會進 git），重新啟動或換瀏覽器都會自動載入。以前存在瀏覽器裡的地點，開啟網頁時會自動搬過去。

拖曳側欄與地圖之間的分隔線可調整寬度，也可以選取後用左右方向鍵；按兩下還原。寬度記在瀏覽器裡。手機等窄畫面是上下排列，沒有分隔線。

## 台灣設施資料

開啟網頁後，按最下方的「匯入台灣資料」（已匯入過則是「更新資料」）。會自動安裝匯入工具、下載最新資料（最多約 360 MB）並重建資料庫，可看進度也可取消。

也可以用指令執行，適合排程：

```bash
uv venv .venv && uv pip install --python .venv/bin/python osmium==4.4.0   # 只需一次，用過網頁按鈕就不必
.venv/bin/python -I import_taiwan.py
```

Windows 的指令路徑不同：把 `.venv/bin/python` 換成 `.venv\Scripts\python.exe`，`python3` 換成 `py -3`。

- 地圖檔若已是最新就不會重新下載；政府名錄每次都會重抓。
- 來源是 OpenStreetMap，加上健保特約診所、藥局（data.gov.tw 39283、39284）與國小、國中、高中、幼兒園名錄（6087、6088、6089、6086）。
- 加油站另用中油名錄（6065）補充，含加盟站；其他品牌只靠 OpenStreetMap。
- 充電站與換電站另用嘉義市（160163、173471）、桃園市（173673）、臺中市（84006）、臺北市（146689）與中油（106247）的名錄。單一來源抓不到時沿用舊檔。
- Gogoro 換電站另用睿能創意在 [TDX 資料市集](https://tdx.transportdata.tw/data-mart/detail/4277c06c-d536-4a8f-9c9e-861ccf222aaf)公開的全台名單，不需要金鑰。名單只有地址，約九成能定位。Ionex 等其他品牌在上述縣市以外缺漏很多，因此換電站預設權重為 0。
- 充電站預設計入總分，建議設定 TDX 金鑰取得全國資料，否則其他縣市的分數會偏低。
- 換電站不分品牌；機車用的一般充電插座不計。
- 官方名錄多半只有地址，座標用 OpenStreetMap 的門牌點推算，地址不會傳給外部服務。宜蘭縣幾乎沒有門牌點，因此大多無法補充。
- 牙醫、檢驗所不計。公共自行車包含 YouBike、Moovo、K-Bike 等有固定站點的系統，不含一般租車店和已停止營運的 Pbike。
- 成品是 `.data/taiwan.sqlite`，伺服器不必重新啟動就會使用新資料。匯入失敗時，原有資料不變。
- 原始檔在 `.data/download/`，匯入後可以刪除；保留的話，可用 `--no-download` 直接重新匯入。
- 沒有這個資料庫，或查詢的位置不在涵蓋範圍內，會自動改用線上查詢。
- 改了 `pois.py` 後要重新匯入（加 `--no-download`），並刪除 `.cache/`（或調高 `server.py` 裡 `pois:v5` 的版本）。

### 全國充電站與公共自行車站（選用）

到[交通部 TDX](https://tdx.transportdata.tw/) 免費註冊並取得 API 金鑰，在網頁「台灣設施資料」下方的「TDX 金鑰」填入，會先實際登入測試，成功才儲存，再按「更新資料」。也可以自己存成 `.data/tdx.json`（不會進 git）：

```json
{ "client_id": "…", "client_secret": "…" }
```

- 資料來源：交通部運輸資料流通服務平臺（TDX）。依[授權條款](https://tdx.transportdata.tw/term)，公開展示時必須標示來源。
- 免費方案有每分鐘次數限制，更新會多花約 5 分鐘。金鑰只會傳給 TDX。
- 月租專用、不對外開放、整修中的充電站不計。沒有連江縣的資料。
- 公共自行車站只補 OpenStreetMap 沒有的站（名稱相同且在 150 公尺內，或相距 20 公尺內，視為同一站）。TDX 有 16 個縣市，沒有宜蘭縣、南投縣、基隆市與離島。
- 沒有金鑰、登入失敗或某個地區抓不到時，沿用上次的資料，其他匯入照常進行。

## 步行時間

由 Valhalla 依道路、步道與坡度計算，平地時速 4.8 公里。只替可能影響分數的設施查路線，通常每個地點 2–4 次請求。
路線服務失效時，改用「直線距離 × 1.3 ÷ 每分鐘 80 公尺」估算，並在畫面上標示。

## 使用限制

- **公開服務有用量限制**：地址搜尋、路線、境外設施查詢和地圖底圖都使用志工或社群維運的公開服務，請勿大量或自動化查詢。請遵守 [Nominatim](https://operations.osmfoundation.org/policies/nominatim/) 與[地圖底圖](https://operations.osmfoundation.org/policies/tiles/)的使用規範；用量大時，可用上面的環境變數改接自己架設的 Nominatim、Valhalla 與 Overpass。
- **查詢內容會傳到外部**：搜尋的文字、查詢的位置和自訂類別的名稱會傳給上述服務。比較清單、自訂權重等設定只存在本機。
- **不能直接公開架站**：所有人會共用同一份比較清單、自訂類別與 TDX 金鑰，也沒有登入和流量限制。

## 授權

程式碼採用 [MIT 授權](LICENSE)，**不包含**程式下載的資料。這個專案不附資料；匯入後產生的 `.data/taiwan.sqlite` 混合了多個來源，散布或公開展示前請先確認各來源的條款：

| 資料 | 條款 |
|---|---|
| OpenStreetMap（地圖、設施、地址、路線） | [ODbL](https://www.openstreetmap.org/copyright)，須標示「© OpenStreetMap 貢獻者」；散布衍生的資料庫時須以相同條款釋出 |
| 政府開放資料（data.gov.tw） | [政府資料開放授權條款](https://data.gov.tw/license)，須標示來源 |
| 交通部 TDX | [TDX 授權條款](https://tdx.transportdata.tw/term)，須標示來源 |
| Gogoro 換電站（睿能創意） | 依 [TDX 資料市集頁面](https://tdx.transportdata.tw/data-mart/detail/4277c06c-d536-4a8f-9c9e-861ccf222aaf)的說明 |
