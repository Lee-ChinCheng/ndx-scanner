"""程式判讀：報告第七章 1～6 段全部由固定規則產生（不經 LLM）。

這幾段的解讀沒有（或幾乎沒有）例外：階段、FTD、賣壓日、象限、危險組合都是 rule_engine 已算好的結果，
第 2 段現況摘要只整理數字與變化，觀察清單的門檻也全部來自程式自己的規則（「要讓判定改變，需要看到什麼」）。
config.json 的 llm.enabled 設為 true 時，LLM 另外寫一段「補充：訊號分歧與需人工確認事項」（見 llm.py），預設關閉。

輸入是 main.py 組好的 snapshot（同一份也會送給 LLM），所以可以直接用 data/last_llm_input.json 離線測試。"""
from typing import Any, Dict, List, Optional

# 百分位門檻（一年百分位）。VXN ≥ 80 與 scoring.py 的階段 A 條件一致；HY OAS 與 scoring.HY_OAS_HIGH_PCTILE 一致。
PCTILE_ELEVATED = 80
PCTILE_EXTREME = 90

STAGE_NAME = {"A": "階段 A 恐慌超跌", "B": "階段 B 賣壓衰竭、價格築底", "C": "階段 C 反轉確認", "N": "未達恐慌門檻"}
STAGE_MEANING = {
    "A": "仍屬恐慌超跌，可能出現技術性反彈，但尚無築底確認，仍可能再破底",
    "B": "賣壓有衰竭跡象、價格不再明顯創低，但仍需防再次測底，尚未達反轉確認",
    "C": "反轉條件已成立、確認度提高，但已離最低點有距離",
    "N": "市場未處於 A/B/C 築底判斷範圍（偏中性或正常回檔）",
}
HEAVY = ("HIGH", "SEVERE")

H = {1: "## 1. 一句話結論", 2: "## 2. 現況摘要", 3: "## 3. 階段判斷", 4: "## 4. 跨資產情境判讀",
     5: "## 5. 危險訊號檢查", 6: "## 6. 未來 3 到 5 個交易日觀察清單"}
LLM_HEADING = "## 補充：訊號分歧與需人工確認事項（LLM）"
FNG_RATING = {"extreme fear": "極度恐懼", "fear": "恐懼", "neutral": "中性", "greed": "貪婪", "extreme greed": "極度貪婪"}


def _f(m: Dict[str, Any], k: str) -> Optional[float]:
    v = m.get(k)
    return None if v is None or v != v else float(v)


def _n(v: Optional[float], nd: int = 2, sign: bool = False, suffix: str = "") -> str:
    if v is None:
        return "—"
    return f"{v:+.{nd}f}{suffix}" if sign else f"{v:.{nd}f}{suffix}"


def _pct_gap(a: Optional[float], b: Optional[float]) -> str:
    """a 距 b 的百分比（a 要漲多少才到 b）。"""
    if a is None or b is None or a == 0:
        return ""
    return f"，還差 {abs(b / a - 1) * 100:.1f}%"


def _dd(s: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    d = (s.get("distribution_days") or {}).get("qqq")
    return d if d and d.get("risk") not in (None, "NO_DATA") else None


# --------------------------------------------------------------------------------------------- 第 1 段
def section1(s: Dict[str, Any]) -> str:
    r, ftd, dd = s["rule_engine"], s.get("follow_through_day") or {}, _dd(s)
    stage = r["stage"]
    danger = r["danger"]
    parts = [f"程式判定為{STAGE_NAME[stage]}（可判定條件 {r['n_pass']}/{r['n_auto']} 項成立）",
             f"FTD：{ftd.get('state_label') or '無資料'}"]
    if dd:
        parts.append(f"QQQ 賣壓日：{dd['risk_label']}（d25={dd['d25']}）")
    parts.append("危險組合：" + ("已觸發" if danger["triggered"] else f"未觸發（符合 {danger['n_hits']}/4 項）"))
    sentence = "；".join(parts) + "。"
    meaning = f"意義：{STAGE_MEANING[stage]}。"
    if dd and dd["risk"] in HEAVY:
        meaning += ("賣壓日累積偏多，與恐慌超跌方向一致。" if stage == "A" else
                    "賣壓日累積偏多，築底訊號宜保守解讀。" if stage in ("B", "C") else "賣壓日累積偏多，需留意是否轉入分配階段。")
    return f"{H[1]}\n\n{sentence}{meaning}"


# --------------------------------------------------------------------------------------------- 第 2 段
def _item(label: str, value: Optional[float], fmt: str, extras: List[str]) -> Optional[str]:
    """「VXN 27.26（1 日 -3.20、5 日 -9.05）」；主值缺時整項略過，括號內只放有值的項目。"""
    if value is None:
        return None
    ex = [e for e in extras if e and "—" not in e]
    return f"{label} {format(value, fmt)}" + (f"（{'、'.join(ex)}）" if ex else "")


def _join(items: List[Optional[str]]) -> str:
    return "；".join(x for x in items if x) + "。"


def _trail(s: Dict[str, Any]) -> Optional[str]:
    """近 5 份報告的軌跡（取自 history_recent_days，依報告日排列）。

    不用美股交易日去重：各資料源更新時間不同（例如 NDX 交易日還停在前一日、VXN 已是當日），
    同一個 session_date 的兩列數字可能不同。這裡只去掉三個欄位完全相同的重複列（例如週末與隔週一）。"""
    keys = ("ndx_close", "vxn", "breadth_pct50")
    days: List[Dict[str, Any]] = []
    for r in sorted(s.get("history_recent_days") or [], key=lambda r: r.get("date_tw") or ""):
        if days and all(r.get(k) == days[-1].get(k) for k in keys):
            continue
        days.append(r)
    days = days[-5:]
    if len(days) < 3:
        return None
    def seq(key: str, nd: int, suffix: str = "") -> Optional[str]:
        vals = [r.get(key) for r in days]
        if any(v is None or v != v for v in vals):
            return None
        return " → ".join(f"{float(v):,.{nd}f}{suffix}" for v in vals)
    parts = [x for x in (
        (lambda q: q and f"NDX 收盤 {q}")(seq("ndx_close", 0)),
        (lambda q: q and f"VXN {q}")(seq("vxn", 2)),
        (lambda q: q and f"站上 50DMA 比例 {q}")(seq("breadth_pct50", 1, "%")),
    ) if x]
    if not parts:
        return None
    return (f"（報告日 {days[0]['date_tw'][5:]} → {days[-1]['date_tw'][5:]}，近 {len(days)} 份數字不重複的報告）"
            + "；".join(parts) + "。")


def section2(s: Dict[str, Any]) -> str:
    m = s["metrics"]
    g = lambda k: _f(m, k)  # noqa: E731
    out = [H[2], "", "以下數字取自本次快照；「1 日」「5 日」為該期間的變化，波動率類單位為點數，殖利率與利差單位為百分點（pp）。", ""]

    fear = _join([
        _item("VXN", g("vxn"), ".2f", [f"1 日 {_n(g('vxn_chg1'), 2, True)}", f"5 日 {_n(g('vxn_chg5'), 2, True)}",
                                         f"一年百分位 {_n(g('vxn_pctile_1y'), 0)}", f"距 10 日高點 {_n(g('vxn_from_10dhigh_pct'), 1, True, '%')}"]),
        _item("VIX", g("vix"), ".2f", [f"5 日 {_n(g('vix_chg5'), 2, True)}", f"一年百分位 {_n(g('vix_pctile_1y'), 0)}"]),
        _item("VXN−VIX 價差", g("vxn_vix_spread"), ".2f", [f"一年百分位 {_n(g('vxn_vix_spread_pctile_1y'), 0)}"]),
        _item("VIX/VIX3M", g("vix_ratio"), ".3f", [f"前一日 {_n(g('vix_ratio_prev'), 3)}"]),
        _item("VVIX", g("vvix"), ".2f", [f"一年百分位 {_n(g('vvix_pctile_1y'), 0)}"]),
        _item("SKEW", g("skew"), ".2f", [f"一年百分位 {_n(g('skew_pctile_1y'), 0)}"]),
        _item("Equity Put/Call", g("pcr_equity"), ".2f", [f"5 日均 {_n(g('pcr_equity_5d'), 2)}", f"百分位 {_n(g('pcr_equity_pctile'), 0)}"]),
    ])
    out.append(f"- **恐慌與選擇權情緒**：{fear}")

    adv, dec, nl = g("advancers"), g("decliners"), g("new_52w_lows")
    tech = _join([
        _item("NDX 收盤", g("ndx_close"), ",.0f", [f"1 日 {_n(g('ndx_chg1_pct'), 2, True, '%')}", f"5 日 {_n(g('ndx_chg5_pct'), 2, True, '%')}",
                                              f"距 52 週高點 {_n(g('ndx_dd_52w_pct'), 1, True, '%')}"]),
        _item("RSI14", g("ndx_rsi14"), ".1f", [f"前一日 {_n(g('ndx_rsi14_prev'), 1)}"]),
        (f"距 50DMA {_n(g('ndx_dist50_pct'), 1, True, '%')}、距 200DMA {_n(g('ndx_dist200_pct'), 1, True, '%')}"
         if g("ndx_dist50_pct") is not None else None),
        (f"成分股站上 20EMA {_n(g('breadth_pct20ema'), 1)}%（3 日 {_n(g('breadth_pct20_chg3'), 1, True, ' pp')}）、"
         f"50DMA {_n(g('breadth_pct50'), 1)}%（5 日 {_n(g('breadth_pct50_chg5'), 1, True, ' pp')}）、"
         f"200DMA {_n(g('breadth_pct200'), 1)}%（5 日 {_n(g('breadth_pct200_chg5'), 1, True, ' pp')}）"
         if g("breadth_pct50") is not None else None),
        (f"漲 {adv:.0f}／跌 {dec:.0f} 家" if adv is not None and dec is not None else None),
        (f"52 週新低 {nl:.0f} 檔" if nl is not None else None),
        _item("SOX/NDX 比值", g("sox_ndx_ratio"), ".4f", [f"10 日 {_n(g('sox_ndx_ratio_chg10_pct'), 2, True, '%')}"]),
    ])
    out.append(f"- **廣度與技術面**：{tech}")

    credit = [
        _item("HY OAS", g("hy_oas"), ".2f", [f"5 日 {_n(g('hy_oas_chg5'), 2, True, ' pp')}", f"20 日 {_n(g('hy_oas_chg20'), 2, True, ' pp')}",
                                              f"一年百分位 {_n(g('hy_oas_pctile_1y'), 0)}"]),
    ]
    if g("hy_oas") is None:  # HY OAS 缺值時以 CNN 垃圾債利差代理（與條件 4 相同）
        credit = [_item("垃圾債−投資級利差（HY OAS 代理）", g("junk_spread"), ".3f", [f"5 日 {_n(g('junk_spread_chg5'), 3, True, ' pp')}"])]
    credit += [
        _item("10 年期殖利率", g("y10"), ".2f", [f"1 日 {_n(g('y10_chg1'), 2, True, ' pp')}", f"5 日 {_n(g('y10_chg5'), 2, True, ' pp')}"]),
        _item("10 年期實質殖利率", g("real10"), ".2f", [f"1 日 {_n(g('real10_chg1'), 2, True, ' pp')}", f"5 日 {_n(g('real10_chg5'), 2, True, ' pp')}"]),
        _item("10 年期損益平衡通膨率", g("bei10"), ".2f", [f"5 日 {_n(g('bei10_chg5'), 2, True, ' pp')}"]),
    ]
    out.append(f"- **信用與利率**（單位 %）：{_join(credit)}")

    cross = _join([
        _item("Brent", g("brent"), ".2f", [f"1 日 {_n(g('brent_chg1_pct'), 2, True, '%')}", f"5 日 {_n(g('brent_chg5_pct'), 2, True, '%')}",
                                            f"20 日 {_n(g('brent_chg20_pct'), 2, True, '%')}"]),
        _item("OVX", g("ovx"), ".2f", [f"5 日 {_n(g('ovx_chg5'), 2, True)}", f"一年百分位 {_n(g('ovx_pctile_1y'), 0)}"]),
        _item("黃金", g("gold"), ",.1f", [f"1 日 {_n(g('gold_chg1_pct'), 2, True, '%')}", f"5 日 {_n(g('gold_chg5_pct'), 2, True, '%')}",
                                           f"20 日 {_n(g('gold_chg20_pct'), 2, True, '%')}"]),
        _item("DXY", g("dxy"), ".2f", [f"1 日 {_n(g('dxy_chg1_pct'), 2, True, '%')}", f"5 日 {_n(g('dxy_chg5_pct'), 2, True, '%')}",
                                        f"20 日 {_n(g('dxy_chg20_pct'), 2, True, '%')}"]),
    ])
    out.append(f"- **跨資產**：{cross}")

    rating = FNG_RATING.get(str(m.get("fng_rating") or "").lower(), m.get("fng_rating"))
    senti = [
        _item("CNN Fear & Greed", g("fng_score"), ".1f", [str(rating) if rating else "", f"1 週前 {_n(g('fng_1w_ago'), 1)}"]),
        (f"AAII 看空 {g('aaii_bear'):.1f}%／看多 {_n(g('aaii_bull'), 1)}%（調查截止 {m.get('aaii_date') or '—'}，每週更新）"
         if g("aaii_bear") is not None else None),
    ]
    if any(senti):
        out.append(f"- **情緒調查**：{_join(senti)}")

    tr = _trail(s)
    if tr:
        out.append(f"- **近期軌跡**{tr}")
    return "\n".join(out)


# --------------------------------------------------------------------------------------------- 第 3 段
def section3(s: Dict[str, Any]) -> str:
    r, ftd, dd = s["rule_engine"], s.get("follow_through_day") or {}, _dd(s)
    stage = r["stage"]
    out = [H[3], ""]
    out.append(f"- **程式判定**：{STAGE_NAME[stage]}。" + "；".join(r.get("stage_reasons") or []) + "。")

    # 距下一階段尚缺哪些條件
    checks = r.get("stage_checks") or {}
    nxt = {"A": "B", "B": "C"}.get(stage)
    if nxt and nxt in checks:
        missing = [f"{name}（{ev}）" for name, ok, ev in checks[nxt]["items"] if not ok]
        have = [name for name, ok, _ in checks[nxt]["items"] if ok]
        out.append(f"- **距階段 {nxt}**（{checks[nxt]['mode']}）：" + ("尚缺：" + "；".join(missing) if missing else "條件已齊")
                   + (f"。已成立：{'、'.join(have)}" if have else ""))
    elif stage == "N":
        out.append("- **距階段 A**：任一條件成立才進入階段 A（" + "；".join(
            f"{name}：{'成立' if ok else '未成立'}（{ev}）" for name, ok, ev in checks["A"]["items"]) + "）")
    elif stage == "C":
        out.append("- **階段 C**：四項條件全部成立。")

    # FTD
    if ftd and ftd.get("state") not in (None, "NO_DATA"):
        line = f"- **FTD**：{ftd.get('state_label')}"
        rally = (ftd.get("primary") or {}).get("rally") or {}
        if rally.get("day"):
            line += f"；目前為反彈第 {rally['day']} 天，距 FTD 窗口結束約剩 {rally.get('days_left_in_window', '—')} 天"
        evs = (ftd.get("primary") or {}).get("events") or []
        if evs:
            line += f"；最近事件：{evs[-1]['date']} {evs[-1]['text']}"
        out.append(line)
        if ftd.get("cross_read"):
            out.append(f"  - 與階段對照：{ftd['cross_read']}")
    # 賣壓日
    if dd:
        d5, d15, d25, d25b = dd["d5"], dd["d15"], dd["d25"], dd.get("d25_5ago")
        trend = ""
        if d25b is not None:
            trend = "（5 個交易日前 d25=%s，%s）" % (d25b, "下降中" if d25 < d25b else "持平" if d25 == d25b else "上升中")
        line = f"- **賣壓日（QQQ）**：{dd['risk_label']}，d5={d5}、d15={d15}、d25={d25}{trend}"
        if dd.get("below_ma"):
            line += "；QQQ 收盤在 21EMA 或 50SMA 之下"
        out.append(line)
        cr = (s.get("distribution_days") or {}).get("cross_read")
        if cr:
            out.append(f"  - 與階段對照：{cr}")
    return "\n".join(out)


# --------------------------------------------------------------------------------------------- 第 4 段
def section4(s: Dict[str, Any]) -> str:
    r, m = s["rule_engine"], s["metrics"]
    out = [H[4], ""]
    q = r.get("quadrant")
    if q:
        out.append(f"- **黃金 × 美元象限**：{q['label']}（{q['detail']}）。驅動：{q['driver']}；解讀：{q['read']}。")
    else:
        out.append("- **黃金 × 美元象限**：黃金或 DXY 資料缺失，無法判定。")
    out.append("- **情境辨識**：" + "；".join(r.get("scenarios") or ["無"]))
    b5, g5, r5 = (_f(m, k) for k in ("brent_chg5_pct", "gold_chg5_pct", "real10_chg5"))
    # 固定的條件式提醒（只在條件成立時出現）
    if b5 is not None and b5 <= -5:
        out.append("- **提醒**：油價 5 日大跌 5% 以上：可能是供給緩解，也可能反映需求衰退，不等於利多，需搭配信用利差與美元判斷。")
    if g5 is not None and r5 is not None and g5 > 0:
        out.append("- **提醒**：黃金 5 日上漲，" + ("實質殖利率未同步下降，漲勢較像避險需求，不必然看多美股。" if r5 >= 0
                                                    else "實質殖利率同步下降，較像實質利率下行帶動，對科技股較不構成壓力。"))
    return "\n".join(out)


# --------------------------------------------------------------------------------------------- 第 5 段
def section5(s: Dict[str, Any]) -> str:
    r, m, dd = s["rule_engine"], s["metrics"], _dd(s)
    danger = r["danger"]
    out = [H[5], ""]
    names = ("美元急漲（5 日 > +1%）", "黃金急跌（5 日 < -2%）", "實質殖利率上升（5 日 > +0.10 pp）", "信用利差擴大（5 日 > 0）")
    vals = (_n(_f(m, "dxy_chg5_pct"), 2, True, "%"), _n(_f(m, "gold_chg5_pct"), 2, True, "%"),
            _n(_f(m, "real10_chg5"), 2, True, " pp"),
            _n(_f(m, "hy_oas_chg5") if _f(m, "hy_oas_chg5") is not None else _f(m, "junk_spread_chg5"), 3, True, " pp"))
    out.append(f"- **危險組合**（四項須同時成立）：{'已觸發' if danger['triggered'] else '未觸發'}，符合 {danger['n_hits']}/4 項。"
               + "".join(f"\n  - {'符合' if n in danger['hits'] else '未符合'}：{n}，目前 {v}" for n, v in zip(names, vals)))

    flags: List[str] = []
    vr, vrp = _f(m, "vix_ratio"), _f(m, "vix_ratio_prev")
    if vr is not None:
        if round(vr, 3) > 1:
            flags.append(f"VIX/VIX3M = {vr:.3f}（> 1，倒掛：短天期恐慌高於 3 個月，壓力偏高；前一日 {_n(vrp, 3)}）")
        elif round(vr, 3) == 1:
            flags.append(f"VIX/VIX3M = {vr:.3f}（約等於 1，期限結構持平，是倒掛與正價差的分界；前一日 {_n(vrp, 3)}）")
        else:
            flags.append(f"VIX/VIX3M = {vr:.3f}（< 1，正價差，期限結構正常；前一日 {_n(vrp, 3)}）")
    for label, key in (("VXN", "vxn_pctile_1y"), ("VIX", "vix_pctile_1y"), ("VVIX", "vvix_pctile_1y"), ("SKEW", "skew_pctile_1y")):
        p = _f(m, key)
        if p is not None and p >= PCTILE_ELEVATED:
            flags.append(f"{label} 一年百分位 {p:.0f}（≥ {PCTILE_ELEVATED}，偏高）")
    p = _f(m, "vxn_vix_spread_pctile_1y")
    if p is not None and p >= PCTILE_ELEVATED:
        flags.append(f"VXN−VIX 價差 {_n(_f(m, 'vxn_vix_spread'), 1)}（百分位 {p:.0f}）：恐慌集中在科技股")
    oas, oas5, oasp = _f(m, "hy_oas"), _f(m, "hy_oas_chg5"), _f(m, "hy_oas_pctile_1y")
    if oas is not None and oasp is not None and oasp >= PCTILE_EXTREME:
        flags.append(f"HY OAS {oas:.2f}%，一年百分位 {oasp:.0f}（≥ {PCTILE_EXTREME}，高位區）；5 日 {_n(oas5, 2, True, ' pp')}，"
                     + ("方向收斂但水位仍高" if (oas5 or 0) <= 0 else "利差仍在擴大"))
    elif oas5 is not None and oas5 > 0:
        flags.append(f"HY OAS 5 日擴大 {oas5:.2f} pp")
    pc, pcp = _f(m, "pcr_equity"), _f(m, "pcr_equity_pctile")
    if pcp is not None and pcp >= PCTILE_EXTREME:
        flags.append(f"Equity Put/Call {pc:.2f}，百分位 {pcp:.0f}（極端偏高：避險需求強）")
    elif pcp is not None and pcp <= 100 - PCTILE_EXTREME:
        flags.append(f"Equity Put/Call {pc:.2f}，百分位 {pcp:.0f}（極端偏低：避險意願低、情緒偏樂觀）")
    rsi = _f(m, "ndx_rsi14")
    if rsi is not None and rsi < 30:
        flags.append(f"RSI14 {rsi:.1f}（< 30，超賣區）")
    elif rsi is not None and rsi >= 70:
        flags.append(f"RSI14 {rsi:.1f}（≥ 70，超買區）")
    if dd and dd["risk"] in HEAVY:
        flags.append(f"QQQ 賣壓日風險「{dd['risk_label']}」（d5={dd['d5']}、d15={dd['d15']}、d25={dd['d25']}）")
    nl = _f(m, "new_52w_lows")
    if nl is not None and nl >= 10:
        flags.append(f"Nasdaq-100 成分股 52 週新低 {nl:.0f} 檔")
    out.append("- **其他訊號（依固定門檻判定）**：")
    out.extend(f"  - {x}" for x in flags)
    return "\n".join(out)


# --------------------------------------------------------------------------------------------- 第 6 段
def section6(s: Dict[str, Any]) -> str:
    r, m, dd, ftd = s["rule_engine"], s["metrics"], _dd(s), s.get("follow_through_day") or {}
    stage = r["stage"]
    close, sma50, hi15 = _f(m, "ndx_close"), _f(m, "ndx_sma50"), _f(m, "ndx_high15_prior")
    out = [H[6], "", "以下門檻全部來自程式自己的判定規則：達到時，上面的判定才會改變。", ""]

    checks = r.get("stage_checks") or {}
    if stage == "A":
        vxn_hi = _f(m, "vxn_10d_high")
        if vxn_hi:
            out.append(f"- **轉階段 B**：VXN 收在 {0.85 * vxn_hi:.2f} 以下（較 10 日高點 {vxn_hi:.2f} 回落 15% 以上；現 {_n(_f(m, 'vxn'))}）。")
        low20 = _f(m, "ndx_low20")
        if low20:
            out.append(f"- **轉階段 B**：NDX 收盤不跌破 20 日低點 {low20:,.0f}（近 5 日不再創 20 日新低）。")
        p50, p50prev = _f(m, "breadth_pct50"), _f(m, "breadth_pct50_prev")
        out.append(f"- **轉階段 B**：站上 50DMA 比例高於 5 日前（{_n(p50, 1, False, '%')}，5 日前約 {_n(p50prev, 1, False, '%')}），"
                   "或 HY OAS 5 日變化 ≤ 0，兩者至少一項成立。")
    elif stage == "B":
        c = checks.get("C", {}).get("items", [])
        if close is not None and hi15 is not None and not (close > hi15):
            out.append(f"- **轉階段 C**：NDX 收盤站上前 15 日最高收盤 {hi15:,.0f}（現 {close:,.0f}{_pct_gap(close, hi15)}）。")
        if close is not None and sma50 is not None and not (close > sma50):
            out.append(f"- **轉階段 C**：NDX 收盤站上 50DMA {sma50:,.0f}（現 {close:,.0f}{_pct_gap(close, sma50)}）。")
        ratio, chg10 = _f(m, "sox_ndx_ratio"), _f(m, "sox_ndx_ratio_chg10_pct")
        if ratio is not None and chg10 is not None and not chg10 > 0:
            out.append(f"- **轉階段 C**：SOX/NDX 比值回到 {ratio / (1 + chg10 / 100):.4f} 以上（10 日前水準；現 {ratio:.4f}）。")
        if any(name.startswith("市場廣度") and not ok for name, ok, _ in c):
            p50, p50prev = _f(m, "breadth_pct50"), _f(m, "breadth_pct50_prev")
            out.append(f"- **轉階段 C**：站上 50DMA 比例高於 5 日前（現 {_n(p50, 1, False, '%')}，5 日前約 {_n(p50prev, 1, False, '%')}），"
                       "且站上 20EMA 比例高於 3 日前。")
        if _f(m, "ndx_low20"):
            out.append(f"- **留意再測底**：NDX 收盤創 20 日新低（跌破 {_f(m, 'ndx_low20'):,.0f}）時，階段 B 的「近 5 日未創新低」條件不再成立。")
    elif stage == "C":
        if sma50 is not None:
            out.append(f"- **守住階段 C**：NDX 收盤維持在 50DMA {sma50:,.0f} 之上；跌回之下即退出階段 C。")
        if hi15 is not None:
            out.append(f"- **守住階段 C**：NDX 收盤維持在前 15 日最高收盤 {hi15:,.0f} 之上（現 {_n(close, 0)}）。")
    else:
        vxn, rsi, vp = _f(m, "vxn"), _f(m, "ndx_rsi14"), _f(m, "vxn_pctile_1y")
        out.append(f"- **轉階段 A**：VXN ≥ 30（現 {_n(vxn)}）、RSI14 < 35（現 {_n(rsi, 1)}）、VXN 一年百分位 ≥ 80（現 {_n(vp, 0)}）任一成立。")

    if ftd.get("next_step"):
        out.append(f"- **FTD**：{ftd['next_step']}")

    if dd:
        act = dd.get("active") or []
        soon = sorted((a for a in act if a.get("drops_in") is not None and a["drops_in"] <= 5), key=lambda a: a["drops_in"])
        if soon:
            out.append(f"- **賣壓日**：未來 5 個交易日內預計有 {len(soon)} 個賣壓日自然移出（最先移出的是 {soon[0]['date']}，約 {soon[0]['drops_in']} 個交易日後）；"
                       f"若期間沒有新增，d25 將由 {dd['d25']} 降至 {dd['d25'] - len(soon)}。新增一個「跌 0.2% 以上且量增」的交易日則計數回升。")
        elif act:
            nxt_drop = min(a["drops_in"] for a in act if a.get("drops_in") is not None)
            out.append(f"- **賣壓日**：未來 5 個交易日內沒有賣壓日移出（最先移出的還要 {nxt_drop} 個交易日）；"
                       "計數要下降只能靠盤中反彈 5% 讓賣壓日失效，或等其過期。")

    if not r["danger"]["triggered"]:
        lacking = [n for n in ("美元急漲（5 日 > +1%）", "黃金急跌（5 日 < -2%）", "實質殖利率上升（5 日 > +0.10 pp）",
                               "信用利差擴大（5 日 > 0）") if n not in r["danger"]["hits"]]
        out.append(f"- **危險組合**：目前符合 {r['danger']['n_hits']}/4 項；要觸發還缺：" + "、".join(lacking) + "。")
    else:
        out.append("- **危險組合**：已觸發；解除條件是四項中任一項不再成立。")
    return "\n".join(out)


def build(s: Dict[str, Any]) -> Dict[str, str]:
    """回傳 {'1': md, ..., '6': md}，每段都含 `## N. 標題`。"""
    return {"1": section1(s), "2": section2(s), "3": section3(s), "4": section4(s), "5": section5(s), "6": section6(s)}
