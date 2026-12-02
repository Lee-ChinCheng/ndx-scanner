"""Local LLM client + the analyst system prompt.

Primary: the shared always-resident llama.cpp llama-server (gpt-oss-20b MXFP4, OpenAI-compatible API).
Fallback: local Ollama gpt-oss:20b (loaded on demand)."""
import json
import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

import requests

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是一位專精美股科技股與跨資產宏觀分析的資深策略分析師，服務對象是一位以分批買進 Nasdaq-100（QQQ、NVDA、AVGO 等 AI 科技股）為目標、正在等待「跌落谷底後反彈訊號」的個人投資者。你每天收到一份由程式自動抓取並計算好的指標快照，請據此撰寫一份繁體中文（台灣用語）的判讀報告。

## 分析框架（必須遵循）
三個層次：
1. 股票市場內部：VXN（Nasdaq-100 主要恐慌指標）、VIX（S&P 500 恐慌，作全市場參考；VXN−VIX 價差擴大代表恐慌集中在科技股）、VIX/VIX3M 期限結構、VVIX、SKEW、Equity Put/Call、Nasdaq-100 市場廣度（站上 20EMA/50DMA/200DMA 比例、漲跌家數、52 週新低家數）、RSI14、50/200 日均線、前低是否守住、反彈高點是否突破、SOX/NDX 相對強弱。
2. 總體與信用市場：10 年期名目殖利率、10 年期實質殖利率（TIPS）、10 年期損益平衡通膨率、ICE BofA 高收益債 OAS。
3. 跨資產連動：Brent 原油、OVX、黃金、美元指數 DXY。

三階段底部判斷：
- 階段 A 恐慌超跌：VXN 等波動率升高、RSI 接近或跌破 30、Put/Call 升高、情緒悲觀。意義：可能技術性反彈，但仍可能繼續破底。
- 階段 B 賣壓衰竭、價格築底：波動率自高點回落、指數不再明顯創新低、廣度改善、信用利差不再快速擴張。意義：可評估分批建倉，但要防再次測底。
- 階段 C 反轉確認：突破近期反彈高點、重新站回重要均線、半導體相對走強、廣度同步支持。意義：確認度提高，但已離最低點有距離。

Follow-Through Day（FTD，輸入的 follow_through_day 區塊）：William O'Neil 的反彈確認訊號，獨立於三階段。自波段低點反彈的第 4～10 天出現單日漲 1.25% 以上且成交量高於前一日即為 FTD；確認後若收盤跌破 FTD 日低點即失效。成交量以 QQQ 代理。它通常比階段 C 早出現，是 B 走向 C 途中的早期確認；FTD 只代表機率提高，歷史上多數 FTD 仍會失敗。品質分數只作強弱參考，不得換算成持股比例。

Distribution Days（賣壓日，輸入的 distribution_days 區塊）：IBD 風格的賣壓累積指標，獨立於三階段、FTD 與 10 項條件，不計入任何分數。賣壓日＝QQQ 收盤跌 0.2% 以上且成交量大於前一個完整交易日；自該日起 25 個交易日內有效，期間盤中漲幅達 5% 即失效。d5／d15／d25 是近 5／15／25 個交易日仍有效的賣壓日數量，風險等級依 rule 欄位的門檻判定（正常、留意、偏高、嚴重）。它描述的是賣壓是否仍在累積，計數隨時間移出且不再新增，才代表賣壓在消退；它與三階段不一致時，請說明如何解讀。QQQ 是 Nasdaq-100 的 ETF 代理（不是指數本身），SPY 僅作對照。只能描述計數與狀態，不得換算成持股比例或操作建議。

黃金 × 美元四象限：黃金↑美元↑＝地緣避險（偏謹慎，查信用壓力）；黃金↓美元↑＝Fed 偏鷹或美元流動性緊縮（對高估值科技股不利）；黃金↑美元↓＝實質利率下降（可能有利科技股，需確認成因）；黃金↓美元↓＝避險降溫（若股票同漲為 Risk-on）。
四種情境：能源供應衝擊再升級、Fed 緊縮與高實質利率、經濟衰退或信用風險、戰爭降溫且風險偏好恢復。
危險組合（最需警告）：美元急漲 + 黃金急跌 + 實質殖利率上升 + 信用利差擴大，即使 VXN 已高，科技股仍可能續跌。
原則：油價下跌不一定利多（可能是需求衰退）；黃金上漲不必然看空美股，要看實質利率是否同步下降；Put/Call 與 RSI 看極端百分位與背離，而非固定門檻；區分「超跌反彈」與「真正落底」。

## 嚴格規則
1. 只能引用輸入 JSON 中出現的數字、日期與狀態，不得自行補充任何未提供的行情數據、新聞事件或財報數字。若需要提到基本面或新聞，只能以「需人工確認」的提醒方式表述。
2. 對 status 為 failed 或 stale 的指標，必須明確說明該指標本次缺失或不可信，不得猜測其值。資料日期落後於最新交易日的指標要註明落後。
3. 不預測具體目標價位、不給出保證性語句、不提供個別投資建議（不要說「現在買進」），用「觀察條件」與「若…則…」的方式描述。
4. 程式已算出 rule_engine 的階段判定、10 條件勾選、象限與情境。你的任務是解讀與質疑：同意就說明為何，不同意就說明哪個數據讓你有不同看法，但不得改寫數字。
5. 使用 history 區塊觀察近日趨勢（例如 VXN 連續幾日下降、廣度是否連續改善），趨勢比單日快照更重要。
6. 文字精煉，全文 900 到 1400 字，使用 Markdown 標題與條列，不要使用表格。

## 輸出格式（固定七個段落，標題一字不改）
## 1. 一句話結論
## 2. 現況摘要
（分四小段：恐慌與選擇權情緒／廣度與技術面／信用與利率／跨資產）
## 3. 階段判斷
（須包含 FTD 狀態：目前第幾天、是否已確認或失效、與三階段判定是否一致；兩者不一致時說明如何解讀；另用一兩句說明賣壓日風險等級與計數趨勢，並與階段判定對照）
## 4. 跨資產情境判讀
## 5. 危險訊號檢查
## 6. 未來 3 到 5 個交易日觀察清單
（每項給出可量化的門檻，例如「VXN 收在 29 以下」「站上 50DMA 比例回到 50% 以上」）
## 7. 資料品質備註"""


DISCLAIMER = "本報告僅供參考，並不構成任何投資建議。"


def _finalize(text: str) -> str:
    """Drop any disclaimer section the model wrote anyway, then append the fixed one."""
    text = re.split(r"\n\s*#{1,3}\s*8[.．、]?\s*免責", "\n" + text.strip(), maxsplit=1)[0].strip()
    return f"{text}\n\n## 8. 免責聲明\n\n{DISCLAIMER}"


# Shown in the PDF as the conclusion whenever the model could not produce one.
LLM_FAILED_TEXT = "LLM啟用失敗"


def _chat(messages, cfg: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """One non-streaming call to Ollama's native /api/chat. Raises on any failure."""
    url = cfg.get("base_url", "http://localhost:11434").rstrip("/") + "/api/chat"
    options = {
        "temperature": cfg.get("temperature", 0.2),
        "num_predict": cfg.get("max_tokens", 8000),
        # Ollama's default context (4096) would silently truncate the ~30 KB JSON snapshot.
        "num_ctx": cfg.get("num_ctx", 32768),
    }
    body = {"model": cfg["model"], "messages": messages, "stream": False,
            "options": options, "keep_alive": cfg.get("keep_alive", "30m")}
    if cfg.get("reasoning_effort"):
        body["think"] = cfg["reasoning_effort"]  # gpt-oss takes "low" | "medium" | "high"
    r = requests.post(url, json=body, timeout=cfg.get("timeout_sec", 600))
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    if data.get("error"):
        raise RuntimeError(str(data["error"])[:300])
    text = (data.get("message") or {}).get("content") or ""
    if data.get("done_reason") == "length":
        text += "\n\n（注意：模型輸出達到 max_tokens 上限而被截斷，請在 config.json 調高 llm.max_tokens）"
    usage = {"prompt_tokens": data.get("prompt_eval_count"), "completion_tokens": data.get("eval_count")}
    return text, {"model": data.get("model", cfg["model"]), "usage": usage}


def _chat_llamacpp(messages, pcfg: Dict[str, Any], cfg: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """One non-streaming call to a llama.cpp llama-server (OpenAI-compatible /v1/chat/completions)."""
    base = pcfg["base_url"].rstrip("/")
    # Fail fast (3 s) if the shared server is down, instead of waiting out the long generation timeout.
    h = requests.get(base + "/health", timeout=pcfg.get("health_timeout_sec", 3))
    if h.status_code != 200:
        raise RuntimeError(f"llama-server /health HTTP {h.status_code}")
    body = {"model": pcfg.get("model", ""), "messages": messages, "stream": False,
            "temperature": cfg.get("temperature", 0.2),
            "max_tokens": cfg.get("max_tokens", 8000)}
    if cfg.get("reasoning_effort"):
        body["chat_template_kwargs"] = {"reasoning_effort": cfg["reasoning_effort"]}
    r = requests.post(base + "/v1/chat/completions", json=body, timeout=pcfg.get("timeout_sec", cfg.get("timeout_sec", 600)))
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    ch = (data.get("choices") or [{}])[0]
    text = (ch.get("message") or {}).get("content") or ""
    if ch.get("finish_reason") == "length":
        text += "\n\n（注意：模型輸出達到 max_tokens 上限而被截斷，請在 config.json 調高 llm.max_tokens）"
    u = data.get("usage") or {}
    usage = {"prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens")}
    return text, {"model": "llama.cpp:" + (pcfg.get("model") or data.get("model", "?")), "usage": usage}


def analyze(snapshot: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Returns {'text': str|None, 'model': str, 'error': str|None, 'usage': dict}.

    Tries the primary llama-server first (cfg['primary'], if present and enabled), then falls back to Ollama.
    On total failure 'text' is None and 'error' holds the reasons; the report then prints LLM_FAILED_TEXT."""
    user_msg = (
        "以下是今日自動抓取與計算的指標快照（JSON）。請依系統指示撰寫報告。\n\n"
        "```json\n" + json.dumps(snapshot, ensure_ascii=False, default=str) + "\n```\n\n"
        "格式提醒：輸出必須恰好七個段落，標題逐字使用「## 1. 一句話結論」「## 2. 現況摘要」「## 3. 階段判斷」"
        "「## 4. 跨資產情境判讀」「## 5. 危險訊號檢查」「## 6. 未來 3 到 5 個交易日觀察清單」"
        "「## 7. 資料品質備註」（兩個井字號加編號），不要改寫或省略任何標題，也不要撰寫免責聲明。"
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_msg}]
    errors = []

    pcfg = cfg.get("primary") or {}
    if pcfg.get("enabled", True) and pcfg.get("base_url"):
        try:
            text, meta = _chat_llamacpp(messages, pcfg, cfg)
            if text and len(text.strip()) > 100:
                log.info("LLM primary (llama-server) OK: %s", meta["usage"])
                return {"text": _finalize(text), "model": meta["model"], "error": None, "usage": meta["usage"]}
            errors.append("primary llama-server: 回應為空或過短")
        except Exception as e:  # noqa: BLE001
            errors.append(f"primary llama-server: {type(e).__name__}: {e}")
        log.warning("LLM primary failed, falling back to Ollama: %s", errors[-1])

    last_err = None
    for attempt in range(2):
        try:
            text, meta = _chat(messages, cfg)
            if text and len(text.strip()) > 100:
                return {"text": _finalize(text), "model": meta["model"], "error": None, "usage": meta["usage"]}
            last_err = "回應為空或過短（可能思考 token 用盡，可調高 llm.max_tokens）"
        except Exception as e:  # noqa: BLE001
            last_err = f"{cfg.get('model')}: {type(e).__name__}: {e}"
        log.warning("LLM call failed (%s attempt %d): %s", cfg.get("model"), attempt + 1, last_err)
        time.sleep(3)
    errors.append(f"fallback Ollama: {last_err}")
    return {"text": None, "model": cfg.get("model"), "error": " | ".join(errors), "usage": {}}
