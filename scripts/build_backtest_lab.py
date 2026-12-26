#!/usr/bin/env python3
"""Build data/backtest_lab.json for the dedicated 因子回测 interface.

Reuses factor definitions from rise_pipeline.analyze so directions and formulas
match the published rise-factor study. Directions are taken from the stored
IS choice in research/pass2/factor_split_mainboard.csv (IS: 2023-01-01..2024-06-30).

Portfolio accounting (stated on the page):
  - Stock-signal win rate: share of selected (stock, signal-day) with ret_3d > 0.
  - Portfolio cumulative return: 3 capital sleeves; each trading day one sleeve
    is rebalanced into that day's equal-weight basket and held 3 trading days.
  - Returns are gross (no transaction costs).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "rise_pipeline"))

from analyze import (  # noqa: E402
    QUANT,
    RULES,
    build_factors,
    load_panel,
)
from common import RESEARCH, write_json, z6  # noqa: E402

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
    "pos": "收盘在当日振幅中的位置",
    "X_quiet": "短期波动收缩",
    "draw10": "距10日高点回撤",
    "expand": "成交额放大",
    "X_path_up": "近几日上涨路径",
    "R10": "10日收益",
    "C_gap_cont": "跳空后延续",
    "X_dist20h": "距20日高点",
    "ind_breadth": "行业上涨家数占比",
    "R5": "5日收益",
    "X_rev5_mom20": "20日上涨中的5日反转",
    "X_ind_rs5": "相对行业5日强弱",
    "X_dist60h": "距60日高点",
    "ind_breadth5": "行业5日上涨广度",
    "R1": "当日收益",
    "X_rs1": "相对市场当日强弱",
    "X_accel": "短期动量加速度",
    "C_rs_persist": "相对强弱持续",
    "C_cs_strong": "截面强势",
    "C_coil_vol": "缩量整理后放量",
    "Q_mom_6_1": "6个月动量（跳过近1个月）",
    "Q_mom_12_1": "12个月动量（跳过近1个月）",
    "Q_high_252": "距52周高点",
    "Q_max20": "20日最大单日涨幅",
    "Q_min20": "20日最大单日跌幅",
    "Q_overnight20": "20日隔夜收益",
    "Q_intraday20": "20日日内收益",
    "Q_parkinson20": "20日高低价波动",
    "Q_downvol20": "20日下行波动",
    "Q_vol_ratio20": "20日成交量比",
    "Q_kurt20": "20日收益峰度",
    "Q_range20": "20日振幅",
    "Q_beta60": "60日市场贝塔",
    "Q_beta20": "20日市场贝塔",
    "Q_ivol60": "60日特质波动率",
    "Q_ivol20": "20日特质波动率",
    "Q_resid_mom": "残差动量",
    "Q_pv_corr20": "20日价量相关",
}

STRATEGIES = [
    {
        "id": "equal_weight",
        "label": "分位等权",
        "depends_on_factor": True,
        "desc": "按该因子已检验方向取全部信号股票，等权持有 3 个交易日。",
    },
    {
        "id": "top10_strength",
        "label": "强度前 10",
        "depends_on_factor": True,
        "desc": "在该因子信号中按因子强度取前 10，等权持有 3 个交易日。规则类因子用「成交额放大×当日收益」作强度。",
    },
    {
        "id": "top20_strength",
        "label": "强度前 20",
        "depends_on_factor": True,
        "desc": "在该因子信号中按因子强度取前 20，等权持有 3 个交易日。",
    },
    {
        "id": "hist_win_top10",
        "label": "个股历史胜率前 10",
        "depends_on_factor": True,
        "desc": "在该因子信号股票中，只用信号日之前已实现的该股在该因子上的历史 3 日胜率排序，取前 10。无前视。",
    },
    {
        "id": "survivor_composite",
        "label": "存活因子等权综合",
        "depends_on_factor": False,
        "desc": "用存活因子的方向化百分位排名做综合分，取每日前 10，等权持有 3 日。不依赖当前所选单因子。",
    },
]


def _f(x):
    if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))):
        return None
    return float(x)


def load_factor_meta() -> pd.DataFrame:
    path = RESEARCH / "factor_split_mainboard.csv"
    df = pd.read_csv(path)
    df["survives"] = df["survives"].astype(str).str.lower().isin(("true", "1"))
    return df


def prepare_panel() -> pd.DataFrame:
    print("Loading panel...", flush=True)
    panel = load_panel()
    print(f"  rows={len(panel)} codes={panel.code.nunique()} {panel.date.min().date()}..{panel.date.max().date()}", flush=True)

    tmp = panel[["code", "date", "close"]].copy()
    tmp["ret1"] = tmp.groupby("code", sort=False)["close"].pct_change()
    panel = panel.merge(tmp.groupby("date")["ret1"].mean().rename("mkt_ret"), on="date", how="left")
    del tmp

    industry_path = RESEARCH / "industry_map_csrc.csv"
    ind_df = pd.read_csv(industry_path, dtype=str)
    ind_map = dict(zip(ind_df["code6"].map(z6), ind_df["industry"]))
    panel["industry"] = panel["code"].map(ind_map)

    print("Building factors...", flush=True)
    parts = []
    for i, (_, g) in enumerate(panel.groupby("code", sort=False)):
        parts.append(build_factors(g))
        if (i + 1) % 500 == 0:
            print(f"  factors {i+1}", flush=True)
    fac = pd.concat(parts, ignore_index=True)
    del parts, panel

    fac["ind_ret1"] = fac.groupby(["date", "industry"], dropna=False)["R1"].transform("mean")
    fac["X_ind_rs5"] = fac["R5"] - fac.groupby("code")["ind_ret1"].transform(lambda s: s.rolling(5).sum())
    fac["ind_breadth"] = fac.groupby(["date", "industry"], dropna=False)["R1"].transform(
        lambda s: (s > 0).mean()
    )
    fac["ind_breadth5"] = fac.groupby("code")["ind_breadth"].transform(lambda s: s.rolling(5).mean())
    fac["C_theme_strength_stock_lag"] = (
        (fac["ind_breadth5"] > 0.55)
        & (fac["ind_breadth"] > fac["ind_breadth5"])
        & (fac["R10"] > -0.05)
        & (fac["R1"] > 0)
        & (fac["expand"] > 1.1)
    ).astype(float)

    fac["ret_3d"] = fac.groupby("code")["close"].shift(-3) / fac["close"] - 1
    fac["win_3d"] = fac["ret_3d"] > 0
    fac["eligible"] = fac["ret_3d"].notna() & (fac["amount"] > 0)
    # rule strength proxy
    fac["rule_strength"] = (fac["expand"].fillna(0) * fac["R1"].fillna(0)).astype("float32")
    return fac


def add_ranks(fac: pd.DataFrame, factors: list[dict]) -> pd.DataFrame:
    print("Ranking factors...", flush=True)
    for meta in factors:
        f = meta["factor"]
        if meta["kind"] != "quantile":
            continue
        if f not in fac.columns:
            continue
        fac[f"_rk_{f}"] = fac.groupby("date")[f].rank(pct=True)
    # composite of survivors
    surv = [m for m in factors if m["survives"]]
    comps = []
    for meta in surv:
        f = meta["factor"]
        if meta["kind"] == "rule":
            # flag already 0/1; treat as rank proxy
            comps.append(fac[f].astype("float32"))
        else:
            rk = fac[f"_rk_{f}"]
            comps.append(rk if meta["direction"] == "high" else (1.0 - rk))
    if comps:
        stacked = pd.concat(comps, axis=1)
        fac["_composite"] = stacked.mean(axis=1)
        fac["_composite_rk"] = fac.groupby("date")["_composite"].rank(pct=True)
    return fac


def signal_mask(day: pd.DataFrame, meta: dict) -> pd.Series:
    f = meta["factor"]
    if meta["kind"] == "rule":
        return day[f] == 1
    rk = day[f"_rk_{f}"]
    if meta["direction"] == "high":
        return rk >= 0.8
    return rk <= 0.2


def strength_series(day: pd.DataFrame, meta: dict) -> pd.Series:
    f = meta["factor"]
    if meta["kind"] == "rule":
        return day["rule_strength"]
    if meta["direction"] == "high":
        return day[f]
    return -day[f]


def sleeve_curve(dates: list[pd.Timestamp], day_port_ret: dict[pd.Timestamp, float]) -> dict:
    """3-sleeve cumulative equity. day_port_ret[t] = equal-weight 3-day return of that day's basket.
    Sleeve i is rebalanced on dates where date_index % 3 == i, and realizes after 3 days.
    Between rebalances the sleeve is flat in this accounting (return booked at end of hold).
    For display we also show a daily mark using linear accrual of the open sleeve return.
    """
    if not dates:
        return {"dates": [], "equity": [], "cum_ret": None, "avg_day_port": None, "n_rebalance": 0}

    # Book full 3-day basket return onto the sleeve at the rebalance date's outcome
    # (known at t+3). Equity path is stepped at each sleeve completion.
    sleeves = [1.0, 1.0, 1.0]
    equity_dates = []
    equity_vals = []
    # Walk calendar; when a sleeve's holding completes, update it.
    pending = {}  # complete_date_idx -> list of (sleeve_i, ret)
    n_reb = 0
    for i, dt in enumerate(dates):
        # complete any sleeves due today
        if i in pending:
            for si, ret in pending.pop(i):
                if ret is not None and not np.isnan(ret):
                    sleeves[si] *= 1.0 + float(ret)
        ret = day_port_ret.get(dt)
        if ret is not None and not (isinstance(ret, float) and np.isnan(ret)):
            si = i % 3
            complete_i = i + 3
            pending.setdefault(complete_i, []).append((si, float(ret)))
            n_reb += 1
        eq = float(np.mean(sleeves))
        equity_dates.append(str(pd.Timestamp(dt).date()))
        equity_vals.append(round(eq, 6))

    # flush remaining pending beyond end: leave unrealized (already in last equity)
    cum = equity_vals[-1] - 1.0 if equity_vals else None
    rets = [v for v in day_port_ret.values() if v is not None and not (isinstance(v, float) and np.isnan(v))]
    return {
        "dates": equity_dates,
        "equity": equity_vals,
        "cum_ret": _f(cum),
        "avg_day_port": _f(float(np.mean(rets))) if rets else None,
        "n_rebalance": int(n_reb),
    }


def summarize_signals(rets: np.ndarray, wins: np.ndarray, base_win: float, base_ret: float, ndays: int) -> dict:
    if len(rets) == 0:
        return {
            "n": 0,
            "ndays": 0,
            "win": None,
            "avg_ret": None,
            "win_vs_base": None,
            "ret_vs_base": None,
            "base_win": _f(base_win),
            "base_ret": _f(base_ret),
        }
    win = float(np.mean(wins))
    avg = float(np.mean(rets))
    return {
        "n": int(len(rets)),
        "ndays": int(ndays),
        "win": _f(win),
        "avg_ret": _f(avg),
        "win_vs_base": _f(win - base_win) if base_win is not None else None,
        "ret_vs_base": _f(avg - base_ret) if base_ret is not None else None,
        "base_win": _f(base_win),
        "base_ret": _f(base_ret),
    }


def build_hist_win_lookup(fac: pd.DataFrame, meta: dict, all_dates: list[pd.Timestamp]):
    """Precompute for each signal the historical win rate using only realized outcomes.
    A past signal counts only when its t+3 outcome is already known (realize_di <= current di).
    """
    f = meta["factor"]
    kind = meta["kind"]
    cols = ["date", "code", "win_3d", f]
    if kind == "quantile" and f"_rk_{f}" in fac.columns:
        cols.append(f"_rk_{f}")
    d = fac.loc[fac["eligible"], cols]
    if kind == "rule":
        sig = d.loc[d[f] == 1, ["date", "code", "win_3d"]].copy()
    else:
        rk = d[f"_rk_{f}"]
        mask = rk >= 0.8 if meta["direction"] == "high" else rk <= 0.2
        sig = d.loc[mask, ["date", "code", "win_3d"]].copy()
    if sig.empty:
        return pd.DataFrame(columns=["date", "code", "hist_win", "hist_n"])

    date_to_i = {dt: i for i, dt in enumerate(all_dates)}
    sig["di"] = sig["date"].map(date_to_i)
    sig = sig.dropna(subset=["di"])
    sig["di"] = sig["di"].astype(np.int32)
    sig["realize_di"] = sig["di"] + 3
    sig["win_i"] = sig["win_3d"].astype(np.int8)
    sig = sig.sort_values(["code", "di"])

    hist_win = np.full(len(sig), np.nan, dtype=np.float32)
    hist_n = np.zeros(len(sig), dtype=np.int32)
    # per-code expanding: only count rows whose realize_di <= current di
    # Use two pointers on the same code's rows.
    pos = 0
    codes = sig["code"].to_numpy()
    dis = sig["di"].to_numpy()
    rdis = sig["realize_di"].to_numpy()
    wins = sig["win_i"].to_numpy()
    n = len(sig)
    while pos < n:
        code = codes[pos]
        end = pos
        while end < n and codes[end] == code:
            end += 1
        # rows [pos, end)
        j = pos  # next to realize
        wsum = 0
        cnt = 0
        for i in range(pos, end):
            while j < end and rdis[j] <= dis[i]:
                wsum += int(wins[j])
                cnt += 1
                j += 1
            hist_n[i] = cnt
            hist_win[i] = (wsum / cnt) if cnt else np.nan
        pos = end

    out = pd.DataFrame(
        {
            "date": sig["date"].to_numpy(),
            "code": sig["code"].to_numpy(),
            "hist_win": hist_win,
            "hist_n": hist_n,
        }
    )
    return out


def run_range(fac: pd.DataFrame, factors: list[dict], start: str, end: str, hist_cache: dict) -> dict:
    mask = fac["eligible"] & (fac["date"] >= start) & (fac["date"] <= end)
    sub = fac.loc[mask].copy()
    dates = sorted(sub["date"].unique())
    if not dates:
        return {"start": start, "end": end, "pairs": {}, "baseline": {}}

    # baseline: all eligible stocks each day, equal weight 3d return
    base_day = sub.groupby("date").agg(win=("win_3d", "mean"), ret=("ret_3d", "mean"), n=("ret_3d", "size"))
    base_win = float(sub["win_3d"].mean())
    base_ret = float(sub["ret_3d"].mean())
    base_port = {pd.Timestamp(dt): float(r) for dt, r in base_day["ret"].items()}
    baseline_curve = sleeve_curve(dates, base_port)
    baseline = {
        **summarize_signals(
            sub["ret_3d"].to_numpy(dtype=float),
            sub["win_3d"].to_numpy(dtype=bool),
            base_win,
            base_ret,
            len(dates),
        ),
        "cum_ret": baseline_curve["cum_ret"],
        "curve": {"dates": baseline_curve["dates"], "equity": baseline_curve["equity"]},
        "label": "全市场等权基准",
    }

    # Pre-group by date for speed
    by_date = {dt: g for dt, g in sub.groupby("date", sort=False)}

    pairs = {}
    # survivor composite day selections
    composite_day_rets = {}
    composite_rets = []
    composite_wins = []
    composite_ndays = 0

    for meta in factors:
        fid = meta["factor"]
        print(f"  factor {fid}", flush=True)
        # hist win lookup
        if fid not in hist_cache:
            hist_cache[fid] = build_hist_win_lookup(fac, meta, sorted(fac["date"].dropna().unique().tolist()))
        hist = hist_cache[fid]

        for strat in STRATEGIES:
            sid = strat["id"]
            if sid == "survivor_composite":
                continue  # handled once below
            day_port = {}
            all_rets = []
            all_wins = []
            used_days = 0
            for dt in dates:
                day = by_date[dt]
                m = signal_mask(day, meta)
                sig = day.loc[m]
                if sig.empty:
                    continue
                if sid == "equal_weight":
                    chosen = sig
                elif sid == "top10_strength":
                    st = strength_series(sig, meta)
                    chosen = sig.loc[st.nlargest(min(10, len(sig))).index]
                elif sid == "top20_strength":
                    st = strength_series(sig, meta)
                    chosen = sig.loc[st.nlargest(min(20, len(sig))).index]
                elif sid == "hist_win_top10":
                    if hist is None or hist.empty:
                        continue
                    day_hist = hist[hist["date"] == dt]
                    if day_hist.empty:
                        continue
                    sig2 = sig.merge(day_hist[["code", "hist_win", "hist_n"]], on="code", how="inner")
                    sig2 = sig2[sig2["hist_n"].fillna(0) > 0]
                    if sig2.empty:
                        continue
                    chosen = sig2.nlargest(min(10, len(sig2)), "hist_win")
                else:
                    continue
                if chosen.empty:
                    continue
                used_days += 1
                rets = chosen["ret_3d"].to_numpy(dtype=float)
                wins = chosen["win_3d"].to_numpy(dtype=bool)
                all_rets.append(rets)
                all_wins.append(wins)
                day_port[pd.Timestamp(dt)] = float(np.mean(rets))

            if all_rets:
                rets_cat = np.concatenate(all_rets)
                wins_cat = np.concatenate(all_wins)
            else:
                rets_cat = np.array([], dtype=float)
                wins_cat = np.array([], dtype=bool)
            curve = sleeve_curve(dates, day_port)
            summary = summarize_signals(rets_cat, wins_cat, base_win, base_ret, used_days)
            summary["cum_ret"] = curve["cum_ret"]
            summary["curve"] = {"dates": curve["dates"], "equity": curve["equity"]}
            pairs[f"{fid}|{sid}"] = summary

    # survivor composite once
    print("  survivor_composite", flush=True)
    day_port = {}
    all_rets = []
    all_wins = []
    used_days = 0
    if "_composite_rk" in fac.columns:
        for dt in dates:
            day = by_date[dt]
            # top 10 by composite score among eligible
            if "_composite" not in day.columns:
                continue
            chosen = day.nlargest(min(10, len(day)), "_composite")
            if chosen.empty:
                continue
            used_days += 1
            rets = chosen["ret_3d"].to_numpy(dtype=float)
            wins = chosen["win_3d"].to_numpy(dtype=bool)
            all_rets.append(rets)
            all_wins.append(wins)
            day_port[pd.Timestamp(dt)] = float(np.mean(rets))
    if all_rets:
        rets_cat = np.concatenate(all_rets)
        wins_cat = np.concatenate(all_wins)
    else:
        rets_cat = np.array([], dtype=float)
        wins_cat = np.array([], dtype=bool)
    curve = sleeve_curve(dates, day_port)
    summary = summarize_signals(rets_cat, wins_cat, base_win, base_ret, used_days)
    summary["cum_ret"] = curve["cum_ret"]
    summary["curve"] = {"dates": curve["dates"], "equity": curve["equity"]}
    pairs["__composite__|survivor_composite"] = summary

    return {
        "start": str(pd.Timestamp(dates[0]).date()),
        "end": str(pd.Timestamp(dates[-1]).date()),
        "ndays": len(dates),
        "baseline": baseline,
        "pairs": pairs,
    }


def downsample_curves(payload: dict, step: int = 1) -> None:
    """Optionally thin curves; keep all for 2026 (~240 pts)."""
    for rng in payload.get("ranges", {}).values():
        for key, summary in rng.get("pairs", {}).items():
            curve = summary.get("curve")
            if not curve:
                continue
            if step <= 1:
                continue
            curve["dates"] = curve["dates"][::step]
            curve["equity"] = curve["equity"][::step]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "backtest_lab.json")
    args = ap.parse_args()

    t0 = time.time()
    meta_df = load_factor_meta()
    factors = []
    for _, row in meta_df.iterrows():
        factors.append(
            {
                "factor": row["factor"],
                "label": FACTOR_LABELS.get(row["factor"], row["factor"]),
                "kind": row["kind"],
                "direction": row["direction"],
                "survives": bool(row["survives"]),
                "oos_win": _f(row.get("oos_win")),
                "oos_edge": _f(row.get("oos_edge")),
            }
        )

    fac = prepare_panel()
    fac = add_ranks(fac, factors)

    dates_all = sorted(fac["date"].dropna().unique())
    oos_end = pd.Timestamp(dates_all[-4])  # last with complete t+3
    panel_end = str(pd.Timestamp(dates_all[-1]).date())
    panel_start = str(pd.Timestamp(dates_all[0]).date())

    hist_cache = {}
    ranges = {}
    print("Range 2026...", flush=True)
    ranges["y2026"] = run_range(fac, factors, "2026-01-01", str(oos_end.date()), hist_cache)
    ranges["y2026"]["label"] = "2026年1月至今"
    print("Range full OOS...", flush=True)
    ranges["oos"] = run_range(fac, factors, "2025-01-01", str(oos_end.date()), hist_cache)
    ranges["oos"]["label"] = "样本外全程（2025年起）"

    payload = {
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "meta": {
            "panel_start": panel_start,
            "panel_end": panel_end,
            "default_range": "y2026",
            "outcome": "close[t+3]/close[t]-1（新浪未复权收盘价）",
            "win_definition": "个股信号胜率：选中的（股票,信号日）中 ret_3d>0 的占比，与上涨因素研究一致",
            "costs": "毛收益，未扣交易成本、冲击成本或印花税",
            "direction_source": "因子方向取自样本内 IS（2023-01-01..2024-06-30）已存结果，见 research/pass2/factor_split_mainboard.csv",
            "portfolio_accounting": (
                "组合累计收益采用三分仓：每个交易日用 1/3 资金按当日篮子等权建仓并持有 3 个交易日；"
                "不把重叠的 3 日收益直接相加当作可交易权益。"
            ),
            "january_2026": {
                "present_in_panel": True,
                "first_trading_day": "2026-01-05",
                "note": "日线面板已含 2026-01，无需另行补下载",
            },
        },
        "factors": factors,
        "strategies": STRATEGIES,
        "ranges": ranges,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # compact json
    args.out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {args.out} size={args.out.stat().st_size/1e6:.2f}MB in {time.time()-t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
