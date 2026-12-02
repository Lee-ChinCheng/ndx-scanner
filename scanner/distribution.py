"""Distribution Days（賣壓日）累積監控：IBD 風格的「頭部／賣壓」指標，獨立於三階段與 10 項條件。

規則取自 tradermonty/claude-trading-skills 的 ibd-distribution-day-monitor（MIT 授權）之方法文件，
依本專案的資料源重新實作（沿用 FTD 已抓好的日線，不需額外金鑰）：
  - 賣壓日：收盤較前一日跌 0.2% 以上，且成交量「大於」前一個完整交易日（嚴格大於）。
    半日市（感恩節次日、12/24、7/3）當天與其次一個交易日，量能比較對象改為「最近一個完整交易日」。
  - 有效期：自該日起算 25 個交易日內有效（第 25 天仍計入，第 26 天移出）。
  - 失效：該日之後、25 個交易日窗口內，盤中最高價 ≥ 該日收盤 × 1.05；若 5% 漲幅發生在窗口之後，算「過期」而非「失效」。
  - 計數：d5／d15／d25 = 年齡 ≤ 5／15／25 個交易日的有效賣壓日（今天為年齡 0）。
  - 價量都用該 ETF 自己的資料：QQQ 為主（Nasdaq-100 的 ETF 代理，不是指數本身）、SPY 為對照。
  - 風險等級（QQQ 與 SPY 共用門檻）：
      正常 d25≤2 ／ 留意 d25≥3 ／ 偏高 d25≥5 或 d15≥3 或 d5≥2 ／ 嚴重 d25≥6 或 d15≥4 或（收盤跌破均線且 d25≥5）

與原方法的差異（刻意的）：
  - 不輸出 TQQQ／QQQ 的建議持股比例與停損，只呈現計數與風險等級（與 FTD 的處理一致）。
  - 均線過濾：原文件的旗標名稱是「低於 21EMA 或 50MA」，內文卻寫「兩條均線都在最新收盤之下」，兩者互相矛盾；
    這裡採旗標名稱的字面意思：QQQ 收盤跌破 21EMA **或** 50SMA 任一條，即視為「跌破均線」。
  - 原方法有「停滯日」（量增價平）但標明 v1 不納入，這裡同樣不處理。
"""
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd

DEFAULTS: Dict[str, Any] = {
    "drop_pct": 0.2,                 # 單日跌幅門檻（%）
    "expire_sessions": 25,           # 有效交易日數（年齡 > 此值即過期）
    "invalidation_gain_pct": 5.0,    # 自賣壓日收盤上漲此幅度即失效（%）
    "invalidation_price": "high",    # 判斷失效用盤中最高價（"high"）或收盤價（"close"）
    "trail_days": 10,                # 報告列出最近幾個交易日的計數變化
}

RISK_LABEL = {"NORMAL": "正常", "CAUTION": "留意", "HIGH": "偏高", "SEVERE": "嚴重", "NO_DATA": "無資料"}
RISK_ORDER = {"NORMAL": 0, "CAUTION": 1, "HIGH": 2, "SEVERE": 3}
RULE_TEXT = ("正常：d25 ≤ 2　｜　留意：d25 ≥ 3　｜　偏高：d25 ≥ 5，或 d15 ≥ 3，或 d5 ≥ 2　｜　"
             "嚴重：d25 ≥ 6，或 d15 ≥ 4，或（收盤跌破 21EMA／50SMA 任一條 且 d25 ≥ 5）")
_EPS = 1e-12


def _d(ts) -> str:
    return pd.Timestamp(ts).date().isoformat()


def _num(x) -> Optional[float]:
    return None if x is None or x != x else float(x)


def _early_close(ts) -> bool:
    """NYSE 半日市（下午 1 點收盤）：感恩節次日、12/24、7/3（皆須為週一至週四；遇週末或補假則無半日市）。"""
    d = pd.Timestamp(ts).date()
    if d.month == 11:
        # 感恩節 = 11 月第四個週四；次日為週五
        first = date(d.year, 11, 1)
        thanksgiving = first + timedelta(days=(3 - first.weekday()) % 7 + 21)
        return d == thanksgiving + timedelta(days=1)
    if d.month == 12:
        return d.day == 24 and d.weekday() <= 3
    if d.month == 7:
        return d.day == 3 and d.weekday() <= 3
    return False


def classify_risk(d5: int, d15: int, d25: int, below_ma: Optional[bool]) -> str:
    """先判斷嚴重、再偏高、再留意、最後正常。均線無法計算時（None）不啟動『均線＋d25≥5』這條嚴重條件。"""
    if d25 >= 6 or d15 >= 4 or (below_ma is True and d25 >= 5):
        return "SEVERE"
    if d25 >= 5 or d15 >= 3 or d5 >= 2:
        return "HIGH"
    if d25 >= 3:
        return "CAUTION"
    return "NORMAL"


def _records(df: pd.DataFrame, p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """找出所有賣壓日，並標出各自的失效位置（窗口內第一個達到 +5% 的交易日）。"""
    C, V, idx = df["close"].values, df["volume"].values, df.index
    H = df["high"].values if p["invalidation_price"] == "high" else C
    n = len(df)
    early = [_early_close(t) for t in idx]
    out: List[Dict[str, Any]] = []
    for i in range(1, n):
        c, pc = C[i], C[i - 1]
        if not (c == c and pc == pc and pc > 0):
            continue
        j = i - 1
        while j > 0 and early[j]:          # 比較對象：最近一個完整交易日
            j -= 1
        if early[j]:
            continue
        v, rv = V[i], V[j]
        if not (v == v and rv == rv and v > 0 and rv > 0):
            continue
        chg = c / pc - 1
        if not (chg <= -p["drop_pct"] / 100 + _EPS and v > rv):
            continue
        level = c * (1 + p["invalidation_gain_pct"] / 100)
        inv = next((k for k in range(i + 1, min(n - 1, i + p["expire_sessions"]) + 1) if H[k] >= level - _EPS), None)
        out.append({"i": i, "date": _d(idx[i]), "close": float(c), "chg_pct": round(chg * 100, 2),
                    "volume": float(v), "ref_volume": float(rv), "ref_date": _d(idx[j]),
                    "vol_vs_ref_pct": round((v / rv - 1) * 100, 1), "invalidation_level": float(level), "inv_i": inv})
    return out


def _active_at(recs: List[Dict[str, Any]], t: int, expire: int) -> List[Dict[str, Any]]:
    return [r for r in recs if r["i"] <= t and t - r["i"] <= expire and (r["inv_i"] is None or r["inv_i"] > t)]


def _counts(active: List[Dict[str, Any]], t: int) -> Dict[str, int]:
    return {f"d{n}": sum(1 for r in active if t - r["i"] <= n) for n in (5, 15, 25)}


def analyze(df: Optional[pd.DataFrame], cfg: Optional[Dict[str, Any]] = None, symbol: str = "") -> Dict[str, Any]:
    """df：index 為日期（遞增），欄位 close/high/volume。回傳最後一個交易日的賣壓日計數、明細與近日變化。"""
    p = {**DEFAULTS, **(cfg or {})}
    out: Dict[str, Any] = {"symbol": symbol, "risk": "NO_DATA", "risk_label": RISK_LABEL["NO_DATA"]}
    if df is None or len(df) < 60 or "volume" not in df or df["volume"].dropna().empty:
        out["error"] = "日線或成交量不足（需至少 60 筆）"
        return out
    df = df.sort_index()
    C, V, idx = df["close"].values, df["volume"].values, df.index
    n, last, E = len(df), len(df) - 1, p["expire_sessions"]
    recs = _records(df, p)
    act = _active_at(recs, last, E)
    cnt = _counts(act, last)

    ema21 = float(df["close"].ewm(span=21, adjust=False).mean().iloc[-1]) if n >= 21 else None
    sma50 = float(df["close"].rolling(50).mean().iloc[-1]) if n >= 50 else None
    below = (bool(C[last] < ema21 or C[last] < sma50) if ema21 is not None and sma50 is not None else None)
    risk = classify_risk(cnt["d5"], cnt["d15"], cnt["d25"], below)

    def _row(r: Dict[str, Any]) -> Dict[str, Any]:
        age = last - r["i"]
        post = (df["high"] if p["invalidation_price"] == "high" else df["close"]).values[r["i"] + 1:last + 1]
        top = float(post.max()) if len(post) else float(r["close"])
        return {"date": r["date"], "chg_pct": r["chg_pct"], "close": r["close"], "volume": r["volume"],
                "ref_volume": r["ref_volume"], "ref_date": r["ref_date"], "vol_vs_ref_pct": r["vol_vs_ref_pct"],
                "age": age, "drops_in": E + 1 - age, "invalidation_level": r["invalidation_level"],
                "post_high": top, "gap_to_invalidation_pct": round((r["invalidation_level"] / top - 1) * 100, 2)}

    active_rows = sorted((_row(r) for r in act), key=lambda x: x["date"], reverse=True)

    ended: List[Dict[str, Any]] = []      # 最近 15 個交易日內剛移出計數的賣壓日
    for r in recs:
        if r["inv_i"] is not None:
            end_i, why = r["inv_i"], "已失效（盤中漲幅達 5%）" if p["invalidation_price"] == "high" else "已失效（漲幅達 5%）"
        else:
            end_i, why = r["i"] + E + 1, "已過期（超過 25 個交易日）"
        if end_i <= last and last - end_i < 15:
            ended.append({"date": r["date"], "chg_pct": r["chg_pct"], "reason": why,
                          "ended_on": _d(idx[end_i])})
    ended.sort(key=lambda x: x["ended_on"], reverse=True)

    trail: List[Dict[str, Any]] = []      # 近幾日計數變化（用同一套紀錄回推各日的有效狀態）
    for t in range(max(last - p["trail_days"] + 1, 1), last + 1):
        c = _counts(_active_at(recs, t, E), t)
        m_ = None
        if t >= 49:
            m_ = bool(C[t] < df["close"].iloc[:t + 1].ewm(span=21, adjust=False).mean().iloc[-1]
                      or C[t] < df["close"].iloc[t - 49:t + 1].mean())
        trail.append({"date": _d(idx[t]), "close": float(C[t]), **c, "risk": classify_risk(c["d5"], c["d15"], c["d25"], m_)})

    # 圖表用：最近 60 個交易日內所有賣壓日及其狀態
    chart_recs = []
    for r in recs:
        if last - r["i"] > 60:
            continue
        st = "active" if (r["i"] > last - E - 1 and (r["inv_i"] is None or r["inv_i"] > last)) else "ended"
        chart_recs.append({"date": r["date"], "status": st})

    out.update(risk=risk, risk_label=RISK_LABEL[risk], d5=cnt["d5"], d15=cnt["d15"], d25=cnt["d25"],
               last_date=_d(idx[last]), last_close=float(C[last]), last_volume=_num(V[last]),
               ema21=ema21, sma50=sma50, below_ma=below, active=active_rows, ended=ended[:6], trail=trail,
               d25_5ago=(trail[-6]["d25"] if len(trail) >= 6 else None), chart_records=chart_recs, n_sessions=n)
    return out


def cross_read(stage: str, risk: str) -> str:
    """賣壓日風險等級與三階段判定並排時的解讀（只描述，不下操作建議）。"""
    if risk == "NO_DATA":
        return "賣壓日資料不足，無法與三階段對照。"
    heavy = risk in ("HIGH", "SEVERE")
    if stage == "A":
        # 階段 A＝恐慌超跌，還不是築底：賣壓日多與階段 A 方向一致，不能說成「已進入築底流程」。
        if heavy:
            return ("三階段仍在恐慌超跌（階段 A），賣壓日累積也偏多，兩者方向一致：機構賣出尚未消退，"
                    "尚無築底證據；要等計數隨時間移出、不再新增，賣壓才算在消退。")
        return ("三階段在恐慌超跌（階段 A），但賣壓日累積不多：恐慌主要反映在波動率與價格，"
                "尚未見到集中的機構賣出；仍需等築底條件（階段 B）出現。")
    if stage in ("B", "C") and heavy:
        return ("三階段已進入築底流程，但近期賣壓日累積仍多（機構賣出尚未明顯消退），"
                "兩者不一致時，築底訊號宜保守解讀，等計數隨時間移出、不再新增。")
    if stage in ("B", "C"):
        return "三階段已進入築底流程，且賣壓日累積不多，兩者方向一致；仍要觀察是否出現新的放量下跌日。"
    if heavy:
        return "三階段尚未進入築底流程，但賣壓日累積偏多，市場可能仍處於下跌或震盪的分配階段。"
    return "三階段未進入築底流程，賣壓日累積也不多，市場未見明顯的集中賣壓。"


def evaluate(primary_df: Optional[pd.DataFrame], reference_df: Optional[pd.DataFrame], stage: str,
             cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """QQQ 為主、SPY 為對照。回傳可直接放進報告與 JSON 的結果。"""
    p = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k in DEFAULTS}}
    prim = analyze(primary_df, p, "QQQ")
    ref = analyze(reference_df, p, "SPY") if reference_df is not None else {"symbol": "SPY", "risk": "NO_DATA",
                                                                              "risk_label": RISK_LABEL["NO_DATA"], "error": "SPY 無資料"}
    res: Dict[str, Any] = {"params": p, "rule_text": RULE_TEXT, "primary": prim, "reference": ref,
                           "state": prim["risk"], "state_label": prim["risk_label"]}
    if prim["risk"] == "NO_DATA":
        res["error"] = prim.get("error", "無資料")
    else:
        res["cross_read"] = cross_read(stage, prim["risk"])
    return res
