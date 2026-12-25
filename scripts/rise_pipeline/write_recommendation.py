#!/usr/bin/env python3
"""Write the recommendation JSON consumed by the 股票推荐 view."""
from __future__ import annotations

import json

import pandas as pd

from common import RECOMMENDATION, RESEARCH, STATUS, read_json, update_status, utc_now, write_json, z6

FACTOR_LABELS = {
    "X_oversold_bounce": "超跌反弹",
    "X_amihud": "Amihud 非流动性",
    "vol10": "10日波动率",
    "X_R60": "60日动量",
    "X_mom_voladj": "波动调整动量",
    "X_skew10": "10日偏度",
    "X_amt_accel": "成交额加速度",
    "C_trend_pull": "趋势回踩",
    "C_theme_strength_stock_lag": "题材加强且个股滞后",
    "C_theme_candidate": "题材候选",
    "C_strength_no_bounce": "相对强且非深跌",
    "R20": "20日收益",
    "X_upfreq10": "10日上涨频率",
    "X_gap": "缺口",
    "C_mild_pos": "温和位置",
}


def records(df: pd.DataFrame) -> list[dict]:
    rows = []
    for rec in df.to_dict("records"):
        item = {}
        for key, value in rec.items():
            if pd.isna(value):
                item[key] = None
            elif hasattr(value, "item"):
                item[key] = value.item()
            else:
                item[key] = value
        if "code" in item and item["code"] is not None:
            item["code"] = z6(item["code"])
        if "unstable" in item:
            item["unstable"] = str(item["unstable"]).lower() in ("true", "1")
        if "not_low_risk" in item:
            item["not_low_risk"] = str(item["not_low_risk"]).lower() in ("true", "1")
        if "is_st" in item:
            item["is_st"] = str(item["is_st"]).lower() in ("true", "1")
        item["factor_label"] = FACTOR_LABELS.get(item.get("factor"), item.get("factor"))
        rows.append(item)
    return rows


def run() -> dict:
    status = read_json(STATUS, default={})
    required = ["data_refresh", "industry", "factor_test", "stock_selection", "risk_check"]
    missing = [step for step in required if not (status.get("steps") or {}).get(step, {}).get("ok")]
    if missing:
        payload = {
            "ok": False,
            "generated_at": utc_now(),
            "failed_step": missing[0],
            "error": f"pipeline incomplete: {', '.join(missing)}",
            "pipeline": status,
        }
        write_json(RECOMMENDATION, payload)
        update_status("write_recommendation", False, payload, payload["error"])
        raise RuntimeError(payload["error"])

    summary = json.loads((RESEARCH / "summary_core.json").read_text(encoding="utf-8"))
    coverage = json.loads((RESEARCH / "coverage.json").read_text(encoding="utf-8"))
    industry_meta = json.loads((RESEARCH / "industry_meta.json").read_text(encoding="utf-8"))
    factors = pd.read_csv(RESEARCH / "factor_split_mainboard.csv")
    themes = pd.read_csv(RESEARCH / "theme_oos.csv")
    final = pd.read_csv(RESEARCH / "final_list_risk_checked.csv", dtype={"code": str})
    oversold = pd.read_csv(RESEARCH / "current_oversold_bounce.csv", dtype={"code": str})

    survivors = factors[factors["survives"] == True].copy()
    strongest = None
    if len(survivors):
        strongest = survivors.sort_values("oos_edge", ascending=False).iloc[0].to_dict()

    recs = records(final)
    passed = [row for row in recs if row.get("verdict") == "pass"]
    caution = [row for row in recs if row.get("verdict") == "caution"]
    excluded = [row for row in recs if row.get("verdict") == "exclude"]
    passed = sorted(passed, key=lambda r: (-float(r.get("hist_win_oos") or 0), -int(r.get("hist_n_oos") or 0), r["code"]))
    caution_stable = [row for row in caution if not row.get("unstable")]
    caution_unstable = [row for row in caution if row.get("unstable")]
    caution = sorted(caution_stable, key=lambda r: (-float(r.get("hist_win_oos") or 0), r["code"])) + sorted(
        caution_unstable, key=lambda r: (-float(r.get("hist_win_oos") or 0), r["code"])
    )

    payload = {
        "ok": True,
        "generated_at": utc_now(),
        "signal_date": summary["signal_date"],
        "source": "rise_factor_pipeline",
        "disclaimer": "本研究仅供观察，不构成投资建议。个股历史胜率不是对未来三日的预测。",
        "method": {
            "flow": [
                "刷新主板日线",
                "在未来3日结局上测试上涨因子",
                "按个股样本外3日胜率挑选当前信号",
                "用基本面与新闻公告做风控",
                "输出股票推荐",
            ],
            "outcome": summary.get("outcome"),
            "split": summary.get("split"),
            "coverage": coverage,
            "industry_source": industry_meta.get("source"),
            "industry_notes": industry_meta.get("notes") or [],
            "theme_unit": "证监会行业（CSRC）",
            "concept_membership": "unavailable",
            "theme_note": "全市场概念成分未能取得，主题用证监会行业近似，不是游资题材热度。",
        },
        "factor_summary": {
            "strongest_stock_factor": strongest.get("factor") if strongest else None,
            "strongest_stock_factor_label": FACTOR_LABELS.get(strongest.get("factor"), strongest.get("factor")) if strongest else None,
            "oversold_still_strongest": bool(strongest and strongest.get("factor") == "X_oversold_bounce"),
            "survivors": records(survivors),
            "all_factors": records(factors),
            "themes": records(themes),
        },
        "recommendations": passed,
        "caution": caution,
        "excluded": excluded,
        "oversold_current": records(oversold),
        "counts": {
            "pass": len(passed),
            "caution": len(caution),
            "exclude": len(excluded),
        },
        "pipeline": status,
    }
    write_json(RECOMMENDATION, payload)
    update_status(
        "write_recommendation",
        True,
        {
            "signal_date": payload["signal_date"],
            "pass": len(passed),
            "caution": len(caution),
            "exclude": len(excluded),
        },
    )
    print(
        f"wrote {RECOMMENDATION} signal={payload['signal_date']} pass={len(passed)} caution={len(caution)} exclude={len(excluded)}",
        flush=True,
    )
    return payload


if __name__ == "__main__":
    run()
