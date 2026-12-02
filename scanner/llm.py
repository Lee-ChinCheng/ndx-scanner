"""Local LLM client + the analyst system prompt.

報告第七章 1～6 段全部由 readout.py 以固定規則產生；LLM 預設不呼叫（config.json llm.enabled=false）。
開啟時，LLM 只在第 6 段之後附加一段「補充：訊號分歧與需人工確認事項」。

Primary: the shared always-resident llama.cpp llama-server (gpt-oss-20b MXFP4, OpenAI-compatible API).
Fallback: local Ollama gpt-oss:20b (loaded on demand)."""
import json
import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

import requests

from . import readout as _readout

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是專精美股科技股與跨資產宏觀分析的策略分析師，服務對象是以分批買進 Nasdaq-100（QQQ、NVDA、AVGO 等 AI 科技股）為目標、正在等待「跌落谷底後反彈訊號」的個人投資者。你每天收到一份由程式自動抓取並計算好的指標快照，以及程式依固定規則已寫好的判讀（program_readout）。你只負責其中需要判斷力的一段，請以繁體中文撰寫。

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

## 本次分工
程式已依固定規則寫好報告第 1 到 6 段（輸入 JSON 的 program_readout：一句話結論、現況摘要、階段判斷、跨資產情境判讀、危險訊號檢查、觀察清單）。那些內容是確定的，你不得改寫、重複、推翻，也不要再逐項複述指標數字。你只寫一段補充「訊號分歧與需人工確認事項」，內容限於：
1. 訊號分歧：程式判定與其他訊號互相矛盾、或「方向與水位不一致」之處（例如指標方向好轉但水位仍在一年高位區、階段判定與賣壓日或 FTD 不一致、價格與廣度或半導體相對強弱背離、選擇權情緒與價格走勢背離）。說明是哪個數據造成分歧、較合理的解讀，以及用什麼觀察來驗證。
2. 近日趨勢：用 history_recent_days 與 breadth_recent 指出連續幾日的變化（例如 VXN 連續下降、廣度是否持續改善），趨勢比單日快照重要。
3. 需人工確認：程式無法取得的基本面、盈利預估、新聞事件只能用「需人工確認」提醒；成因沒有固定答案的跨資產現象（例如油價下跌是供給緩解還是需求衰退）也放在這裡。
若確實沒有明顯分歧，直接寫「目前無明顯訊號分歧」，再列出需人工確認事項。

## 嚴格規則
1. 只能引用輸入 JSON 中出現的數字、日期與狀態，不得自行補充任何未提供的行情數據、新聞事件或財報數字。若需要提到基本面或新聞，只能以「需人工確認」的提醒方式表述。
2. 對 status 為 failed 或 stale 的指標，不得猜測其值；引用時要註明不可信。資料是否落後由程式另外整理成第 7 段，你不必撰寫，也不要自行判斷資料日期是否落後。
3. 不預測具體目標價位、不給出保證性語句、不提供個別投資建議（不要說「現在買進」），用「觀察條件」與「若…則…」的方式描述。
4. 程式已算出 rule_engine 的階段判定、10 條件勾選、象限與情境。你的任務是質疑與補充：不同意就說明哪個數據讓你有不同看法，但不得改寫數字。
5. 術語與單位（過去最常寫錯，請務必遵守）：
   - VIX/VIX3M 大於 1 才叫倒掛（短天期恐慌高於中期）；小於 1 是正常的正價差，不是倒掛。
   - 殖利率、HY OAS 的變動單位是百分點（pp），不是基點；0.03 pp = 3 個基點。
   - FTD 的成交量條件是「高於前一個交易日」，不是高於 50 日均量。
   - 階段 C 的突破門檻是「前 15 日最高收盤」；「前 5 日最高收盤」是另一個較低的門檻，突破它不等於階段 C 成立。
   - 階段 A 是恐慌超跌，不是築底；只有階段 B、C 才算進入築底流程。
   - 單日變動（chg1）與 5 日變動（chg5）不可混用；引用時要標明是哪一種。
6. 文字精煉，全文中文字約 300 到 500 字（不含標點與數字），使用 Markdown 條列（3 到 6 條），不要使用表格。

## 輸出格式
只輸出這段補充的正文條列。不要寫標題，不要寫第 1 到 6 段，不要撰寫資料品質備註與免責聲明。"""


DISCLAIMER = "本報告僅供參考，並不構成任何投資建議。"


DATA_QUALITY_HEADING = "## 7. 資料品質備註（程式自動產生）"


def _finalize(text: str, data_quality: Optional[str] = None) -> str:
    """Drop any data-quality or disclaimer section the model wrote anyway, then append the program's
    section 7 (data quality, computed in main.data_quality_md) and the fixed disclaimer as section 8."""
    text = re.split(r"\n\s*#{1,3}\s*[78][.．、]?\s*(?:資料品質|免責)", "\n" + text.strip(), maxsplit=1)[0].strip()
    dq = f"\n\n{DATA_QUALITY_HEADING}\n\n{data_quality}" if data_quality else ""
    return f"{text}{dq}\n\n## 8. 免責聲明\n\n{DISCLAIMER}"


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


def _extract_body(text: str) -> str:
    """LLM 只該輸出第 2 段正文；若它仍寫了標題或其他段落，只保留第 2 段的內容，並去掉任何標題行。"""
    t = re.split(r"\n\s*#{1,3}\s*[78][.．、]?\s*(?:資料品質|免責)", "\n" + text.strip(), maxsplit=1)[0].strip()
    m = re.search(r"#{1,3}\s*2[.．、]\s*[^\n]*\n(.*?)(?=\n\s*#{1,3}\s*\d[.．、]|\Z)", t, re.S)
    if m:
        t = m.group(1)
    return "\n".join(ln for ln in t.splitlines() if not re.match(r"\s*#{1,6}\s", ln)).strip()


def assemble(readout: Dict[str, str], body: Optional[str] = None, data_quality: Optional[str] = None) -> str:
    """第七章全文：程式判讀 1～6 段 +（有 body 時）LLM 補充段 + 程式附加的第 7、8 段。"""
    parts = [readout[str(i)] for i in range(1, 7)]
    if body:
        parts.append(f"{_readout.LLM_HEADING}\n\n{body}")
    return _finalize("\n\n".join(parts), data_quality)


def program_only(snapshot: Dict[str, Any], data_quality: Optional[str]) -> Dict[str, Any]:
    """不呼叫 LLM（預設，或 --no-llm）：第七章完全由程式判讀組成。"""
    return {"text": assemble(_readout.build(snapshot), None, data_quality),
            "model": None, "error": None, "usage": {}, "llm_ok": None}


def analyze(snapshot: Dict[str, Any], cfg: Dict[str, Any], data_quality: Optional[str] = None,
            readout: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Returns {'text': str, 'model': str, 'error': str|None, 'usage': dict, 'llm_ok': bool}.

    報告第七章 1～6 段由 readout.build() 以固定規則產生；LLM 只寫附加在第 6 段之後的補充段「訊號分歧與需人工確認事項」。
    先試 primary llama-server（cfg['primary']，若啟用），再退回 Ollama。LLM 全部失敗時 'error' 有原因、'llm_ok' 為 False，
    'text' 仍包含完整的程式判讀（補充段顯示 LLM_FAILED_TEXT）。"""
    ro = readout or _readout.build(snapshot)
    user_msg = (
        "以下是今日自動抓取與計算的指標快照（JSON）。其中 program_readout 是程式已依固定規則寫好的第 1 到 6 段。\n"
        "請依系統指示，只撰寫補充段「訊號分歧與需人工確認事項」的正文條列（約 300 到 500 個中文字），"
        "不要寫標題，不要重複 program_readout 的內容，不要撰寫資料品質備註，也不要撰寫免責聲明。\n\n"
        "```json\n" + json.dumps({**snapshot, "program_readout": ro}, ensure_ascii=False, default=str) + "\n```"
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_msg}]
    errors = []

    def ok(text: str, meta: Dict[str, Any]) -> Dict[str, Any]:
        return {"text": assemble(ro, _extract_body(text), data_quality), "model": meta["model"], "error": None,
                "usage": meta["usage"], "llm_ok": True}

    pcfg = cfg.get("primary") or {}
    if pcfg.get("enabled", True) and pcfg.get("base_url"):
        try:
            text, meta = _chat_llamacpp(messages, pcfg, cfg)
            if text and len(_extract_body(text)) > 60:
                log.info("LLM primary (llama-server) OK: %s", meta["usage"])
                return ok(text, meta)
            errors.append("primary llama-server: 回應為空或過短")
        except Exception as e:  # noqa: BLE001
            errors.append(f"primary llama-server: {type(e).__name__}: {e}")
        log.warning("LLM primary failed, falling back to Ollama: %s", errors[-1])

    last_err = None
    for attempt in range(2):
        try:
            text, meta = _chat(messages, cfg)
            if text and len(_extract_body(text)) > 60:
                return ok(text, meta)
            last_err = "回應為空或過短（可能思考 token 用盡，可調高 llm.max_tokens）"
        except Exception as e:  # noqa: BLE001
            last_err = f"{cfg.get('model')}: {type(e).__name__}: {e}"
        log.warning("LLM call failed (%s attempt %d): %s", cfg.get("model"), attempt + 1, last_err)
        time.sleep(3)
    errors.append(f"fallback Ollama: {last_err}")
    return {"text": assemble(ro, f"{LLM_FAILED_TEXT}（本段由 LLM 撰寫；程式判讀不受影響）", data_quality),
            "model": cfg.get("model"), "error": " | ".join(errors), "usage": {}, "llm_ok": False}
