#!/usr/bin/env python3
"""Risk-check current high-win candidates with quotes, fundamentals, news, and announcements."""
from __future__ import annotations

import json
import re
import time

import pandas as pd
import requests

from common import RESEARCH, UA, prefix, update_status, z6

SESSION = requests.Session()
SESSION.headers.update(UA)
EM_LAST = [0.0]
SURV_FACTORS = [
    "X_oversold_bounce",
    "X_amihud",
    "vol10",
    "X_R60",
    "X_mom_voladj",
    "X_skew10",
    "X_amt_accel",
]


def em_get(url, params=None, timeout=20):
    wait = 1.1 - (time.time() - EM_LAST[0])
    if wait > 0:
        time.sleep(wait)
    try:
        return SESSION.get(url, params=params, headers={**UA, "Referer": "https://www.eastmoney.com/"}, timeout=timeout)
    finally:
        EM_LAST[0] = time.time()


def load_candidates() -> pd.DataFrame:
    cur = pd.read_csv(RESEARCH / "current_signals_ranked.csv", dtype={"code": str})
    cur["code"] = cur["code"].map(z6)
    summary = json.loads((RESEARCH / "summary_core.json").read_text(encoding="utf-8"))
    survivors = [row["factor"] for row in summary.get("survivors") or []] or SURV_FACTORS
    oversold = cur[cur.factor == "X_oversold_bounce"].copy()
    stable = cur[(cur.factor.isin(survivors)) & (cur.unstable.astype(str).str.lower() == "false")].copy()
    stable = stable.sort_values(["hist_win_oos", "hist_n_oos"], ascending=[False, False]).drop_duplicates("code")
    cands = pd.concat([stable.head(20), oversold], ignore_index=True).drop_duplicates("code")
    if cands.empty:
        raise RuntimeError("no candidates for risk check")
    print("candidates", len(cands), flush=True)
    print(cands[["factor", "code", "name", "hist_win_oos", "hist_n_oos", "unstable"]].to_string(index=False), flush=True)
    return cands


def fetch_quotes(codes: list[str]) -> dict:
    quotes = {}
    for i in range(0, len(codes), 40):
        batch = codes[i : i + 40]
        response = SESSION.get("https://qt.gtimg.cn/q=" + ",".join(prefix(c) + c for c in batch), timeout=20)
        text = response.content.decode("gbk", "replace")
        for line in text.strip().split(";"):
            if "=" not in line or '"' not in line:
                continue
            key = line.split("=")[0].split("_")[-1]
            vals = line.split('"')[1].split("~")
            if len(vals) < 53:
                continue
            code = z6(key[2:])
            name = vals[1]
            price = float(vals[3] or 0)
            last = float(vals[4] or 0)
            quotes[code] = {
                "name": name,
                "price": price,
                "change_pct": float(vals[32] or 0),
                "pe_ttm": float(vals[39] or 0),
                "pb": float(vals[46] or 0),
                "mcap_yi": float(vals[45] or 0),
                "float_mcap_yi": float(vals[44] or 0),
                "turnover_pct": float(vals[38] or 0),
                "is_st": ("ST" in name.upper()) or name.startswith("*"),
                "is_stale": (float(vals[37] or 0) == 0 and price == last and price > 0),
            }
        time.sleep(0.15)
    if len(quotes) < max(1, int(0.8 * len(codes))):
        raise RuntimeError(f"tencent quotes incomplete: {len(quotes)}/{len(codes)}")
    return quotes


def sina_news(code: str, limit=8):
    url = "https://vip.stock.finance.sina.com.cn/corp/view/vCB_AllNewsStock.php"
    try:
        response = SESSION.get(url, params={"symbol": prefix(code) + code, "Page": 1}, timeout=20)
        titles = re.findall(r'<a href="(https?://[^"]+)"[^>]*target="_blank">([^<]{6,80})</a>', response.text)
        out = []
        for href, title in titles:
            title = re.sub(r"\s+", "", title)
            if "行情" in title or "资金流向" in title:
                continue
            out.append({"title": title, "url": href, "source": "sina_corp_news"})
            if len(out) >= limit:
                break
        return out
    except Exception as exc:
        return [{"error": str(exc)}]


def eastmoney_anns(code: str, limit=6):
    try:
        response = SESSION.get(
            "https://np-anotice-stock.eastmoney.com/api/security/ann",
            params={
                "page_size": limit,
                "page_index": 1,
                "ann_type": "A",
                "client_source": "web",
                "stock_list": code,
            },
            headers={**UA, "Referer": "https://data.eastmoney.com/"},
            timeout=20,
        )
        payload = response.json().get("data") or {}
        items = payload.get("list") or []
        out = []
        for item in items[:limit]:
            out.append(
                {
                    "title": item.get("title") or item.get("notice_title"),
                    "date": (item.get("notice_date") or item.get("display_time") or "")[:10],
                    "url": f"https://data.eastmoney.com/notices/detail/{code}/" + str(item.get("art_code") or ""),
                    "source": "eastmoney_notice",
                }
            )
        return out
    except Exception as exc:
        return [{"error": f"ann:{exc}"}]


def classify_risk(quote, news, anns, row):
    reasons = []
    verdict = "pass"
    name = (quote or {}).get("name") or row.get("name") or ""
    if (quote or {}).get("is_st") or ("ST" in str(name).upper()):
        verdict = "exclude"
        reasons.append("ST/*ST")
    if (quote or {}).get("is_stale"):
        verdict = "exclude"
        reasons.append("stale_quote")
    pe = (quote or {}).get("pe_ttm") or 0
    if pe < 0:
        reasons.append(f"PE_TTM负({pe})")
        verdict = "caution" if verdict == "pass" else verdict
    caution_hits = []
    exclude_hits = []
    texts = []
    for item in news or []:
        if item.get("title"):
            texts.append(("news", item["title"], item.get("url")))
    for item in anns or []:
        if item.get("title"):
            texts.append(("ann", item["title"], item.get("url")))
    for kind, title, url in texts:
        if re.search(r"解除(冻结|质押)|解押", title):
            continue
        if re.search(r"立案调查|证监会调查|警[示告].*退市|终止上市", title):
            exclude_hits.append(f"{kind}:{title}")
        elif any(key in title for key in ["立案", "处罚", "违规", "预亏", "亏损", "减持", "质押", "冻结"]):
            caution_hits.append(f"{kind}:{title}")
    if exclude_hits:
        verdict = "exclude"
        reasons.extend(exclude_hits[:3])
    elif caution_hits:
        if verdict == "pass":
            verdict = "caution"
        reasons.extend(caution_hits[:4])
    unstable = row.get("unstable") is True or str(row.get("unstable")).lower() == "true"
    if unstable:
        reasons.append("历史信号样本不足(unstable)")
        if verdict == "pass":
            verdict = "caution"
    incomplete = []
    if not news or (news and news[0].get("error")):
        incomplete.append("news_empty_or_failed")
    if not anns or (anns and anns[0].get("error")):
        incomplete.append("announcements_incomplete")
    notes = []
    change_pct = (quote or {}).get("change_pct")
    joined = " ".join(title for _, title, _ in texts)
    if "异常波动" in joined:
        notes.append("近期公告含股票交易异常波动，不可视为低风险")
    if change_pct is not None and abs(float(change_pct)) >= 9.5:
        notes.append(f"信号日涨跌幅 {float(change_pct):+.2f}%，波动显著，不可视为低风险")
    not_low_risk = bool(notes) or verdict != "pass"
    return verdict, reasons, incomplete, texts[:8], notes, not_low_risk


def run() -> dict:
    cands = load_candidates()
    codes = cands["code"].tolist()
    quotes = fetch_quotes(codes)
    print("quotes", len(quotes), flush=True)
    rows_out = []
    news_fail = ann_fail = 0
    for _, row in cands.iterrows():
        code = z6(row["code"])
        quote = quotes.get(code) or {}
        print(f"risk {code} {quote.get('name') or row.get('name')}", flush=True)
        news = sina_news(code)
        time.sleep(0.25)
        anns = eastmoney_anns(code)
        time.sleep(0.25)
        if not news or (news and news[0].get("error")):
            news_fail += 1
        if not anns or (anns and anns[0].get("error")):
            ann_fail += 1
        verdict, reasons, incomplete, texts, notes, not_low_risk = classify_risk(quote, news, anns, row)
        rows_out.append(
            {
                "signal_date": row.get("signal_date"),
                "factor": row.get("factor"),
                "code": code,
                "name": quote.get("name") or row.get("name"),
                "industry": row.get("industry"),
                "hist_win_oos": row.get("hist_win_oos"),
                "hist_n_oos": row.get("hist_n_oos"),
                "unstable": row.get("unstable"),
                "price": quote.get("price"),
                "change_pct": quote.get("change_pct"),
                "pe_ttm": quote.get("pe_ttm"),
                "pb": quote.get("pb"),
                "mcap_yi": quote.get("mcap_yi"),
                "is_st": quote.get("is_st"),
                "verdict": verdict,
                "reasons": " | ".join(reasons) if reasons else "",
                "incomplete": ",".join(incomplete),
                "recent_titles": " || ".join(item[1] for item in texts[:5]),
                "notes": " | ".join(notes),
                "not_low_risk": not_low_risk,
                "sources": "tencent_quote;sina_corp_news;eastmoney_notice",
            }
        )

    risk_df = pd.DataFrame(rows_out)
    risk_df.to_csv(RESEARCH / "risk_checks.csv", index=False, float_format="%.6f")
    rank = {"pass": 0, "caution": 1, "exclude": 2}
    final = risk_df.copy()
    final["_r"] = final["verdict"].map(rank).fillna(9)
    final = final.sort_values(["_r", "unstable", "hist_win_oos", "hist_n_oos"], ascending=[True, True, False, False])
    final = final.drop(columns=["_r"])
    final.to_csv(RESEARCH / "final_list_risk_checked.csv", index=False, float_format="%.6f")

    cur = pd.read_csv(RESEARCH / "current_signals_ranked.csv", dtype={"code": str})
    cur["code"] = cur["code"].map(z6)
    summary = json.loads((RESEARCH / "summary_core.json").read_text(encoding="utf-8"))
    survivors = [row["factor"] for row in summary.get("survivors") or []] or SURV_FACTORS
    top = cur[cur.factor.isin(survivors)].sort_values(
        ["unstable", "hist_win_oos", "hist_n_oos"], ascending=[True, False, False]
    )
    top.drop_duplicates("code").head(40).to_csv(
        RESEARCH / "highest_winrate_current_signals.csv", index=False, float_format="%.6f"
    )

    detail = {
        "n_candidates": int(len(final)),
        "pass": int((final.verdict == "pass").sum()),
        "caution": int((final.verdict == "caution").sum()),
        "exclude": int((final.verdict == "exclude").sum()),
        "news_fail": news_fail,
        "ann_fail": ann_fail,
        "quotes": len(quotes),
    }
    print("RISK DONE", detail, flush=True)
    print(final[["code", "name", "factor", "hist_win_oos", "hist_n_oos", "verdict", "reasons"]].to_string(index=False), flush=True)
    if detail["pass"] + detail["caution"] + detail["exclude"] == 0:
        update_status("risk_check", False, detail, "risk check produced no rows")
        raise RuntimeError("risk_check failed: no rows")
    update_status("risk_check", True, detail)
    return detail


if __name__ == "__main__":
    run()
