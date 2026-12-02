# Nasdaq-100 築底訊號掃描器

每天自動抓取美國股市相關的恐慌、廣度、信用/利率與跨資產指標，套用規則引擎
（10 條件追蹤表、階段 A/B/C、黃金×美元象限、四情境、危險組合），再交給本機 Ollama 上的
gpt-oss:20b 撰寫判讀，最後輸出 PDF 到 `output/nasdaq_<日>.pdf`（台灣日期的「日」，每月同日覆蓋）。

## 執行

```bash
.venv/bin/python main.py                 # 完整執行（約 3～5 分鐘）
.venv/bin/python main.py --no-llm        # llm.enabled=true 時，單次略過 LLM 補充段
.venv/bin/python main.py --no-breadth    # 略過 100 檔成分股廣度計算（快很多）
.venv/bin/python main.py --date 2026-11-08   # 指定檔名用的台灣日期
.venv/bin/python main.py --as-of 2026-11-23  # 補算停擺那天的報告（預設不寄信）
./run.sh                                 # crontab 用的包裝（flock 防重疊，log 到 logs/cron.log）
```

### 補算停擺的日子（`--as-of`）

`--date` 只改檔名，抓取邏輯一律取「最新值」，所以單用它補舊日期會把今天的數值貼上過去的日期標籤。
`--as-of YYYY-MM-DD` 才是真正的補算：重建「該日 20:30 台灣時間原本會產出的報告」。
因為那個時點是美東 07:30、當天美股還沒開盤，程式會把所有序列回捲到**前一天**為止
（也就是該次執行最多能看到的最後一個美股交易日），與 `history.csv` 既有慣例一致
（`date_tw` 2026-11-20 這列存的是 2026-11-19 的收盤）。

各轉接器本來就回傳完整歷史、指標層只讀尾端（`.iloc[-1]`、滾動窗），所以截斷尾端就足以重現過去的執行；
`history.csv` 與送給 LLM 的歷史也會濾掉該日之後的列。無法回捲的部分會在報告開頭標明：

- 成分股名單用補跑當日的名單，廣度有輕微存活者偏誤。
- CNN Fear & Greed 的 7 項分項分數只公布當日值，補算時顯示「—」；綜合分數、評級與一週前／一月前的值由歷史序列回推。
- Put/Call 以 `data/cache/pcr_history.csv` 的逐日快取為準，快取沒涵蓋到的日子會缺值。

補算預設**不寄信**（避免把舊報告當成今天的寄出去），要寄請加 `--email`。

排程（台灣時間週一到週五 20:30，美股開盤前 1～2 小時，前一交易日所有資料已齊）：

```
MAILTO=""
30 20 * * 1-5 /home/cclee/ndx-scanner/run.sh
```

`run.sh` 自己會 `cd` 到專案目錄並設定 `TZ=Asia/Taipei`，所以 crontab 只需要絕對路徑。
`MAILTO=""` 是避免 cron 另外寄本機信；程式輸出都進 `logs/cron.log`。

## 設定

- `.env`：`FRED_API_KEY`。LLM 改走本機 Ollama，不再需要任何 API key。
- **LLM 來源**：預設直接使用本機 Ollama `gpt-oss:20b`，不會嘗試 llama-server。`config.json` 的 `llm.primary`（llama.cpp `llama-server`，`http://localhost:8082`）預設為 `enabled=false`；若設為 `true`，會先試它，失敗時自動退回 Ollama。目前停用的原因：該伺服器每個 slot 只有 8192 token context，放不下約 17k token 的快照。
- `config.json` 的 `llm` 區塊（以下為 Ollama 備用設定）：`model` 預設 `gpt-oss:20b`、`base_url` 預設 `http://localhost:11434`（Ollama）；`num_ctx` 須夠大（預設 32768），否則 Ollama 預設的 4096 會把約 30 KB 的指標快照截斷；`reasoning_effort` 設 `low` 以節省推理 token；`report.chart_days` 趨勢圖天數。
- **報告第七章（綜合判讀）全部由程式產生**：`scanner/readout.py` 依固定規則寫出第 1～6 段（一句話結論、現況摘要、階段判斷、跨資產情境、危險訊號、觀察清單），不經 LLM。現況摘要只整理數字與變化（含近期軌跡）；觀察清單的門檻全部取自 `scoring.py`／`ftd.py`／`distribution.py` 自己的判定規則。第 7 段資料品質備註與第 8 段免責聲明也由程式附加。
- **LLM（預設關閉）**：`config.json` 的 `llm.enabled` 預設 `false`，不呼叫任何模型。設為 `true` 時，LLM 只在第 6 段之後附加一段「補充：訊號分歧與需人工確認事項」（約 300–500 字，看得到程式已寫好的各段，不得重複或推翻）；失敗時只有這段顯示「LLM啟用失敗」並附原因，其餘不受影響。`--no-llm` 可在開啟時單次略過。2026-12 的測試中 gpt-oss:20b 寫這段常出現編造的趨勢與方向錯誤，因此預設關閉。
- **HY OAS 條件 4**：勾選仍只看 5 日變化 ≤ 0（方向），但證據文字會標示一年百分位；達 90 以上時註明「水位仍偏高」，危險訊號段也會列出。這不影響階段判定。
- `config.json` 的 `ftd` 區塊：Follow-Through Day 偵測參數（修正門檻、FTD 窗口天數、最低漲幅等）；`ftd.enabled` 設 `false` 可關閉。

## 輸出

- **`output/nasdaq_<日>.pdf`**：報告，內容包含
  - 總覽、三階段路線圖、Follow-Through Day、Distribution Days、10 條件表
  - 指標總表（含來源與更新時間）、趨勢圖
  - 綜合判讀（程式判讀）、歷史軌跡、來源明細
- **`data/nasdaq_<日>.json`**：同一份資料的機器可讀快照
- **`data/history.csv`**：每日一列的指標歷史，供趨勢判讀與日後回測
- **`data/last_llm_input.json`**：最近一次送給 LLM 的完整輸入（僅在 `llm.enabled=true` 時寫入）
- **`data/cache/`**：Put/Call 逐日快取、AAII 調查快取、成分股名單快取、圖檔（含 `dd_chart.png` 賣壓日圖）
- **`logs/`**：`scanner.log`（程式）與 `cron.log`（排程輸出）

## User-Agent 注意事項（別把它統一掉）

`scanner/http.py` 的預設 User-Agent 是瀏覽器字串，多數來源需要它才不會被擋；但有兩個來源**反而**會因為它失效，
所以 `scanner/fetchers.py` 針對它們各自送 `ndx-scanner/1.0`（`_FRED_HEADERS`、`_YAHOO_HEADERS`）：

### FRED：`fred.stlouisfed.org/graph/fredgraph.csv`

- **用瀏覽器 UA**：連線被接受後不回應，耗盡 25 秒讀取逾時 → 觸發斷路器，整批 FRED 系列被跳過
- **用 `ndx-scanner/1.0`**：0.1 秒回 200

### Yahoo：`query1.finance.yahoo.com/v8/finance/chart/`

- **用瀏覽器 UA**：429 限流 → 觸發斷路器，Brent／黃金／美元被降級成 BNO／GLD／UUP ETF 代理
- **用 `ndx-scanner/1.0`**：正常回 200

2026-11-27 實測。改動 HTTP 層時請保留這兩組 header，否則 HY OAS 會再度缺值、跨資產指標會再度變成 ETF 代理。

## 資料來源與備援

沒有列出「備援」的項目，代表目前沒有備援來源。

### 價格與市場廣度

- **NDX、SOX、成分股收盤**
  - 主要：Nasdaq Data API
  - 備援：Yahoo Finance chart API
- **Nasdaq-100 市場廣度**
  - 主要：用成分股名單與各檔歷史價自行計算（非官方廣度）
- **FTD 用日線（NDX 開高低收、QQQ 成交量、SPY）**
  - 主要：Nasdaq Data API
  - 缺值時：FTD 章節標「無資料」，不影響其他章節

### 波動率與選擇權

- **VIX、VXN、VIX3M、VVIX、SKEW、OVX**
  - 主要：Cboe CDN 歷史 CSV
- **Equity／Total／Index Put/Call**
  - 主要：Cboe 每日市場統計 JSON（逐日快取，累積百分位樣本）

VOLQ 已移除：公開來源自 2023-10 起全部停更，Nasdaq-100 恐慌面以 VXN 為主、VIX 為輔（含 VXN−VIX 價差）。

### 信用與利率

- **高收益債 OAS（HY OAS）**
  - 主要：FRED API（需 key）
  - 備援：FRED 公開 CSV（`fredgraph.csv`）
  - 仍缺值時：改用下方的 CNN 代理指標；兩者皆缺時，條件標「無資料」
- **垃圾債與投資級債利差（HY OAS 代理）**
  - 主要：CNN Fear & Greed 的 `junk_bond_demand` 分項
  - 用途：HY OAS 缺值時，自動用於條件 4 與危險組合
- **10 年期名目／實質殖利率**
  - 主要：FRED API → FRED 公開 CSV
  - 備援：美國財政部每日殖利率曲線 CSV
- **10 年期損益平衡通膨率**
  - 主要：FRED API → FRED 公開 CSV
  - 備援：用名目殖利率減實質殖利率推算

### 跨資產

- **Brent、黃金、DXY**
  - 主要：Yahoo Finance
  - 備援：ETF 代理 BNO、GLD、UUP（報告會明確標示「代理」）

### Distribution Days（賣壓日）

- **QQQ、SPY 日線（價量都用 ETF 自己的資料）**
  - 主要：Nasdaq Data API（與 FTD 共用同一份資料，不需額外金鑰）
  - 缺值時：賣壓日章節標「無資料」，不影響其他章節

### 市場情緒

- **AAII 多空調查**
  - 主要：aaii.com 官方 `sentiment.xls`（1987 年起完整歷史）
  - 備援：aaii.com/sentimentsurvey/sent_results 網頁表格（約一年）
  - 兩者都失敗時：使用本機快取 `data/cache/aaii_history.csv`（狀態標「可疑/停更」）
- **CNN Fear & Greed**
  - 主要：production.dataviz.cnn.io JSON（綜合分數 + 7 分項，250 日歷史）

### 未抓取：NAAIM 經理人持倉指數

本專案**目前沒有抓取** [NAAIM Exposure Index](https://naaim.org/programs/naaim-exposure-index/)，原因如下（政策可能變動）：

- **即時資料需付費**：官方自 2026-08-01 起改為訂閱制；符合資格的 NAAIM 會員仍可免費使用。
- **免費資料太舊**：官方頁面註明資料延遲三個月，無法用來判斷目前是否築底。
- **使用授權有限制**：官方頁面表示資料供追蹤使用（"for use in tracking only"），商業用途需取得明確許可。

報告的「指標總表」最後一列保留了 NAAIM 的佔位列：來源更新寫「無免費公開來源」、數值寫 `none`、狀態為「未接入」。
這一列由 `main.py` 的 `_naaim_placeholder_row()` 產生，狀態用 `pending`，所以不會算成抓取失敗，也不會送給 LLM。
待訂閱並取得 API 後，在 `scanner/fetchers.py` 新增轉接器、改用 `make_row()` 產生這一列，並移除佔位函式。

## Follow-Through Day（FTD）

`scanner/ftd.py` 實作 William O'Neil 的反彈確認訊號，獨立於三階段判定與 10 項條件：

- 狀態機：無訊號 → 修正（自 40 日內高點回落 3% 以上且至少 3 個下跌日）→ 反彈嘗試（第 1–3 天）→ FTD 觀察窗（第 4–10 天）→ FTD 確認。
- FTD 條件：第 4–10 天、單日漲 1.25% 以上、成交量高於前一日。確認後收盤跌破 FTD 日低點即失效。
- 價格用 NDX 指數，成交量用 QQQ 代理（指數沒有成交量）；SPY 另跑一次，只用於雙指數確認加分。
- 每次執行從兩年日線重算，不保存狀態檔。報告另列出近兩年同一規則回算的 FTD 紀錄。
- 規則依 [tradermonty/claude-trading-skills](https://github.com/tradermonty/claude-trading-skills) 的 ftd-detector 方法文件（MIT 授權）重新實作；
  刻意不輸出原方法的建議持股水位，也不引用其未附出處的失敗率統計。

## Distribution Days（賣壓日）

`scanner/distribution.py` 實作 IBD 風格的賣壓累積監控，獨立於三階段判定、FTD 與 10 項條件，**不計分**：

- 賣壓日：QQQ 收盤較前一日跌 0.2% 以上，且成交量**大於**前一個完整交易日。半日市（感恩節次日、12/24、7/3）當天與其次一日，改與最近一個完整交易日比較。
- 有效期：自該日起 25 個交易日內有效（第 25 天仍計入，第 26 天移出）。期間盤中最高價達該日收盤的 +5% 即失效；5% 漲幅若發生在 25 日窗口之後，算過期。
- 計數：d5／d15／d25 為近 5／15／25 個交易日仍有效的賣壓日數量。
- 風險等級：正常（d25 ≤ 2）、留意（d25 ≥ 3）、偏高（d25 ≥ 5 或 d15 ≥ 3 或 d5 ≥ 2）、嚴重（d25 ≥ 6 或 d15 ≥ 4，或跌破均線且 d25 ≥ 5）。QQQ 為主、SPY 對照，兩者共用門檻。
- 資料與報告的「對應美股交易日」對齊：ETF 日線若已有較新的一天（指數資料尚未更新），會截到該日為止。
- 規則依 [tradermonty/claude-trading-skills](https://github.com/tradermonty/claude-trading-skills) 的 ibd-distribution-day-monitor 方法文件（MIT 授權）重新實作。
  刻意不輸出原方法的 TQQQ／QQQ 建議持股比例與停損，也不處理原方法 v1 標明不納入的「停滯日」。
- **均線過濾的詮釋**：原文件的旗標名稱是「低於 21EMA 或 50MA」，內文卻寫「兩條均線都在最新收盤之下」，兩者互相矛盾。
  這裡採旗標名稱的字面意思：QQQ 收盤跌破 21EMA **或** 50SMA 任一條，即視為跌破均線。
- 風險等級是啟發式的經驗規則，不是事件機率，也沒有經過本專案的回測；QQQ 是 Nasdaq-100 的 ETF 代理，計數不等於官方指數的計數。
- 設定：`config.json` 的 `distribution` 區塊（`enabled` 設 `false` 可關閉；`drop_pct`、`expire_sessions`、`invalidation_gain_pct`、`invalidation_price` 可調）。
  `data/history.csv` 另記 `dd_d25`（QQQ 的 d25）與 `dd_risk`，舊資料沒有這兩欄的值。

## Email 通知

每次報告 PDF 產出後，`scanner/notifier.py` 會透過 SMTP over SSL（預設 `smtp.gmail.com:465`）把 PDF 當附件寄給 `.env` 的 `NOTIFY_RECIPIENTS`（逗號分隔多人；未設定時才改讀 `config.json` 的 `notify.recipients`）。

- 帳密與收件人都放在 `.env`：`SMTP_SENDER`（寄件人／登入帳號）、`SMTP_APP_PASS`（Gmail／Workspace 須用 16 碼應用程式密碼）、`NOTIFY_RECIPIENTS`（收件人）。舊名稱 `EVAS_EMAIL` / `EVAS_PASSWORD` 仍可用作後備。
- `.env` 已被 `.gitignore` 排除；請參考 `.env.example` 複製一份填入實際值。
- 關閉：`config.json` 設 `notify.enabled: false`，或單次執行加 `--no-email`。
- 寄信失敗只記到 log（`logs/scanner.log`），不會讓整次掃描失敗；連線錯誤會重試 3 次。
- 補寄舊報告：`.venv/bin/python -m scanner.notifier output/nasdaq_10.pdf [--to a@x.com,b@y.com]`
