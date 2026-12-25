#!/usr/bin/env python3
"""Discover rise factors on next-3-day outcomes and rank current signals."""
from __future__ import annotations

import json
import time
import warnings

import numpy as np
import pandas as pd
import requests

from common import RAW_DAILY, RESEARCH, UA, load_universe, prefix, update_status, write_json, z6

warnings.filterwarnings("ignore", category=FutureWarning)

SESSION = requests.Session()
SESSION.headers.update(UA)

QUANT = [
    "R1", "R5", "R10", "R20", "vol10", "pos", "expand", "draw10", "X_R60", "X_rev5_mom20",
    "X_accel", "X_quiet", "X_amt_accel", "X_gap", "X_dist20h", "X_dist60h", "X_rs1", "X_skew10",
    "X_upfreq10", "X_amihud", "X_mom_voladj", "X_ind_rs5", "X_path_up", "ind_breadth", "ind_breadth5",
    "Q_mom_6_1", "Q_mom_12_1", "Q_high_252", "Q_max20", "Q_min20",
    "Q_overnight20", "Q_intraday20", "Q_parkinson20", "Q_downvol20",
    "Q_vol_ratio20", "Q_kurt20", "Q_range20", "Q_beta60", "Q_beta20",
    "Q_ivol60", "Q_ivol20", "Q_resid_mom", "Q_pv_corr20",
]
RULES = [
    "X_oversold_bounce", "C_trend_pull", "C_coil_vol", "C_rs_persist", "C_gap_cont", "C_mild_pos",
    "C_cs_strong", "C_strength_no_bounce", "C_theme_candidate", "C_theme_strength_stock_lag",
]
SURVIVOR_FALLBACK = [
    "X_oversold_bounce", "X_amihud", "vol10", "X_R60", "X_mom_voladj", "X_skew10", "X_amt_accel",
]
MIN_N = 8


def load_panel() -> pd.DataFrame:
    files = sorted(RAW_DAILY.glob("*.json"))
    if len(files) < 2000:
        raise RuntimeError(f"daily panel too small: {len(files)} files")
    rows = []
    for i, fp in enumerate(files):
        code = fp.stem
        try:
            bars = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        for bar in bars:
            rows.append(
                {
                    "code": code,
                    "date": bar.get("day"),
                    "open": bar.get("open"),
                    "high": bar.get("high"),
                    "low": bar.get("low"),
                    "close": bar.get("close"),
                    "volume": bar.get("volume"),
                }
            )
        if (i + 1) % 1000 == 0:
            print(f"  loaded {i+1}/{len(files)}", flush=True)
    panel = pd.DataFrame(rows)
    for col in ["open", "high", "low", "close", "volume"]:
        panel[col] = pd.to_numeric(panel[col], errors="coerce").astype("float32")
    panel["date"] = pd.to_datetime(panel["date"])
    panel = panel.dropna(subset=["close", "date"]).sort_values(["code", "date"]).reset_index(drop=True)
    panel["amount"] = (panel["close"] * panel["volume"]).astype("float32")
    return panel


def fetch_names(codes: list[str]) -> dict[str, str]:
    names = {row["code"]: row["name"] for row in load_universe()}
    for i in range(0, len(codes), 80):
        batch = codes[i : i + 80]
        try:
            response = SESSION.get(
                "https://qt.gtimg.cn/q=" + ",".join(prefix(c) + c for c in batch),
                timeout=20,
            )
            text = response.content.decode("gbk", "replace")
            for line in text.strip().split(";"):
                if "=" not in line or '"' not in line:
                    continue
                key = line.split("=")[0].split("_")[-1]
                vals = line.split('"')[1].split("~")
                if len(vals) >= 2 and vals[1]:
                    names[z6(key[2:])] = vals[1]
        except Exception as exc:
            print("name err", exc, flush=True)
        time.sleep(0.08)
    return names


def build_factors(g: pd.DataFrame) -> pd.DataFrame:
    g = g.sort_values("date").copy()
    c, o, h, l, a = g["close"], g["open"], g["high"], g["low"], g["amount"]
    r1 = c.pct_change()
    g["R1"] = r1
    g["R3"] = c / c.shift(3) - 1
    g["R5"] = c / c.shift(5) - 1
    g["R10"] = c / c.shift(10) - 1
    g["R20"] = c / c.shift(20) - 1
    g["vol10"] = r1.rolling(10).std()
    g["pos"] = (c - l) / (h - l).replace(0, np.nan)
    g["expand"] = a / (a.shift(1).rolling(5).mean() + 1)
    g["draw10"] = c / h.rolling(10).max() - 1
    g["X_R60"] = c / c.shift(60) - 1
    g["X_rev5_mom20"] = (-g["R5"]) * (g["R20"] > 0).astype(float)
    g["X_accel"] = g["R5"] - (c.shift(5) / c.shift(10) - 1)
    vol5 = r1.rolling(5).std()
    vol20 = r1.rolling(20).std()
    g["X_quiet"] = vol5 / (vol20 + 1e-8)
    g["X_amt_accel"] = a.rolling(3).mean() / (a.shift(3).rolling(10).mean() + 1)
    gap = o / c.shift(1) - 1
    g["X_gap"] = gap
    g["X_dist20h"] = c / h.rolling(20).max() - 1
    g["X_dist60h"] = c / h.rolling(60).max() - 1
    g["X_rs1"] = r1 - g["mkt_ret"]
    g["X_skew10"] = r1.rolling(10).skew()
    g["X_upfreq10"] = (r1 > 0).rolling(10).mean()
    g["X_amihud"] = (r1.abs() / (a.replace(0, np.nan) + 1)).rolling(10).mean()
    g["X_mom_voladj"] = g["R10"] / (g["vol10"] + 1e-6)
    g["X_path_up"] = (
        (g["R1"] > 0).astype(float) + (g["R3"] > 0).astype(float) + (g["R5"] > 0).astype(float)
    ) / 3
    g["X_oversold_bounce"] = ((g["R10"] < -0.08) & (r1 > 0) & (g["expand"] > 1.2)).astype(float)
    g["C_trend_pull"] = (
        (g["R20"] > 0.05) & (g["R5"] < 0) & (g["R5"] > -0.05) & (g["R10"] > -0.08) & (r1 > 0)
    ).astype(float)
    g["C_coil_vol"] = ((g["X_quiet"] < 0.7) & (g["expand"] > 1.3) & (r1 > 0) & (g["R10"] > -0.05)).astype(float)
    g["C_rs_persist"] = ((g["X_rs1"].rolling(5).mean() > 0) & (g["R20"] > 0) & (g["R10"] > -0.05)).astype(float)
    g["C_gap_cont"] = ((gap > 0.01) & (r1 > 0) & (g["R10"] > -0.05)).astype(float)
    g["C_mild_pos"] = ((g["pos"] < 0.35) & (r1 > 0) & (g["R10"] > -0.05) & (g["expand"] > 1.0)).astype(float)
    g["C_cs_strong"] = ((g["R5"] > 0) & (g["X_dist20h"] > -0.03) & (g["expand"] > 1.1) & (g["R10"] > -0.05)).astype(float)
    g["C_strength_no_bounce"] = (
        (g["R20"] > 0.03) & (g["R10"] > -0.05) & (g["R5"] > 0) & (g["expand"] > 1.15) & (g["pos"] > 0.55)
    ).astype(float)
    g["C_theme_candidate"] = ((g["R5"] > 0) & (g["R10"] > -0.05) & (g["expand"] > 1.2) & (g["X_rs1"] > 0)).astype(float)

    # Established price/volume factor families, scored on the same next-3-day split.
    overnight = o / c.shift(1) - 1
    intraday = c / o.replace(0, np.nan) - 1
    g["Q_mom_6_1"] = c.shift(21) / c.shift(126) - 1
    g["Q_mom_12_1"] = c.shift(21) / c.shift(252) - 1
    g["Q_high_252"] = c / h.rolling(252, min_periods=180).max() - 1
    g["Q_max20"] = r1.rolling(20, min_periods=15).max()
    g["Q_min20"] = r1.rolling(20, min_periods=15).min()
    g["Q_overnight20"] = overnight.rolling(20, min_periods=15).mean()
    g["Q_intraday20"] = intraday.rolling(20, min_periods=15).mean()
    park = (np.log(h / l.replace(0, np.nan)) ** 2) / (4 * np.log(2))
    g["Q_parkinson20"] = np.sqrt(park.rolling(20, min_periods=15).mean())
    neg2 = np.where(r1 < 0, r1 ** 2, 0.0)
    g["Q_downvol20"] = np.sqrt(pd.Series(neg2, index=g.index).rolling(20, min_periods=15).mean())
    g["Q_vol_ratio20"] = g["volume"] / g["volume"].shift(1).rolling(20, min_periods=15).mean()
    g["Q_kurt20"] = r1.rolling(20, min_periods=15).kurt()
    rng = (h - l) / c.replace(0, np.nan)
    g["Q_range20"] = rng.rolling(20, min_periods=15).mean()
    mkt = g["mkt_ret"]
    for win, minp, beta_name, ivol_name in (
        (60, 40, "Q_beta60", "Q_ivol60"),
        (20, 15, "Q_beta20", "Q_ivol20"),
    ):
        cov = r1.rolling(win, min_periods=minp).cov(mkt)
        varx = mkt.rolling(win, min_periods=minp).var()
        vary = r1.rolling(win, min_periods=minp).var()
        g[beta_name] = cov / varx.replace(0, np.nan)
        g[ivol_name] = np.sqrt((vary - (cov ** 2) / varx.replace(0, np.nan)).clip(lower=0))
    resid = r1 - g["Q_beta60"] * mkt
    g["Q_resid_mom"] = resid.shift(5).rolling(60, min_periods=40).sum()
    g["Q_pv_corr20"] = r1.rolling(20, min_periods=15).corr(g["volume"].pct_change())
    return g


def period_stats_q(df, factor, direction, q=0.8):
    d = df.dropna(subset=[factor, "win_3d", "ret_3d"])
    if len(d) < 500:
        return None
    d = d.copy()
    d["rk"] = d.groupby("date")[factor].rank(pct=True)
    sub = d[d["rk"] >= q] if direction == "high" else d[d["rk"] <= (1 - q)]
    if len(sub) < 50:
        return None
    return {
        "n": int(len(sub)),
        "ndays": int(sub.date.nunique()),
        "win": float(sub.win_3d.mean()),
        "win_base": float(d.win_3d.mean()),
        "ret_mean": float(sub.ret_3d.mean()),
        "ret_med": float(sub.ret_3d.median()),
        "ret_base": float(d.ret_3d.mean()),
        "high_up": float(sub.high_up_3d.mean()),
    }


def period_stats_rule(df, factor):
    d = df.dropna(subset=["win_3d", "ret_3d"])
    if factor not in d.columns:
        return None
    sub = d[d[factor] == 1]
    if len(sub) < 30:
        return None
    return {
        "n": int(len(sub)),
        "ndays": int(sub.date.nunique()),
        "win": float(sub.win_3d.mean()),
        "win_base": float(d.win_3d.mean()),
        "ret_mean": float(sub.ret_3d.mean()),
        "ret_med": float(sub.ret_3d.median()),
        "ret_base": float(d.ret_3d.mean()),
        "high_up": float(sub.high_up_3d.mean()),
    }


def choose_dir(is_df, factor):
    hi = period_stats_q(is_df, factor, "high")
    lo = period_stats_q(is_df, factor, "low")
    if hi is None and lo is None:
        return None, None
    if hi is None:
        return "low", lo
    if lo is None:
        return "high", hi
    return ("high", hi) if (hi["win"] - hi["win_base"]) >= (lo["win"] - lo["win_base"]) else ("low", lo)


def signals_for(df, factor, direction, kind):
    d = df.dropna(subset=["win_3d"]).copy()
    if kind == "rule":
        return d[d[factor] == 1]
    d["rk"] = d.groupby("date")[factor].rank(pct=True)
    return d[d["rk"] >= 0.8] if direction == "high" else d[d["rk"] <= 0.2]


def fill_stats(row, prefix, stats):
    if not stats:
        return
    row[f"{prefix}_win"] = stats["win"]
    row[f"{prefix}_win_base"] = stats["win_base"]
    row[f"{prefix}_edge"] = stats["win"] - stats["win_base"]
    row[f"{prefix}_ret_mean"] = stats["ret_mean"]
    row[f"{prefix}_n"] = stats["n"]
    row[f"{prefix}_ndays"] = stats["ndays"]
    if prefix == "oos":
        row["oos_high_up"] = stats["high_up"]


def run() -> dict:
    RESEARCH.mkdir(parents=True, exist_ok=True)
    print("Loading panel...", flush=True)
    panel = load_panel()
    coverage = {
        "source": "sina getKLineData scale=240 datalen=1023",
        "adjust": "none(raw)",
        "codes": int(panel.code.nunique()),
        "dates": int(panel.date.nunique()),
        "start": str(panel.date.min().date()),
        "end": str(panel.date.max().date()),
        "rows": int(len(panel)),
        "includes_latest": True,
    }
    print("coverage", coverage, flush=True)
    write_json(RESEARCH / "coverage.json", coverage)

    print("Names...", flush=True)
    name_map = fetch_names(panel["code"].unique().tolist())
    panel["name"] = panel["code"].map(name_map)

    tmp = panel[["code", "date", "close"]].copy()
    tmp["ret1"] = tmp.groupby("code", sort=False)["close"].pct_change()
    panel = panel.merge(tmp.groupby("date")["ret1"].mean().rename("mkt_ret"), on="date", how="left")

    industry_path = RESEARCH / "industry_map_csrc.csv"
    if not industry_path.exists():
        raise RuntimeError("industry map missing; run industry.py first")
    ind_df = pd.read_csv(industry_path, dtype=str)
    ind_map = dict(zip(ind_df["code6"].map(z6), ind_df["industry"]))
    panel["industry"] = panel["code"].map(ind_map)
    industry_meta = json.loads((RESEARCH / "industry_meta.json").read_text(encoding="utf-8"))
    coverage["industry_source"] = industry_meta.get("source")
    write_json(RESEARCH / "coverage.json", coverage)

    print("Factors...", flush=True)
    parts = []
    for i, (code, g) in enumerate(panel.groupby("code", sort=False)):
        parts.append(build_factors(g))
        if (i + 1) % 500 == 0:
            print(f"  factors {i+1}", flush=True)
    fac = pd.concat(parts, ignore_index=True)
    del parts, panel

    fac["ind_ret1"] = fac.groupby(["date", "industry"], dropna=False)["R1"].transform("mean")
    fac["X_ind_rs5"] = fac["R5"] - fac.groupby("code")["ind_ret1"].transform(lambda s: s.rolling(5).sum())
    fac["ind_breadth"] = fac.groupby(["date", "industry"], dropna=False)["R1"].transform(lambda s: (s > 0).mean())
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
    fut_h = pd.concat([fac.groupby("code")["high"].shift(-i) for i in range(1, 4)], axis=1)
    fac["high_up_3d"] = fut_h.max(axis=1) > fac["close"]
    fac["eligible"] = fac["ret_3d"].notna() & (fac["amount"] > 0)

    dates = sorted(fac["date"].dropna().unique())
    signal_date = pd.Timestamp(dates[-1])
    if len(dates) < 4:
        raise RuntimeError("not enough trading days for 3-day outcomes")
    oos_end = pd.Timestamp(dates[-4])  # last date with a complete t+3 close
    IS = (fac.date >= "2023-01-01") & (fac.date <= "2024-06-30") & fac.eligible
    VAL = (fac.date >= "2024-07-01") & (fac.date <= "2024-12-31") & fac.eligible
    OOS = (fac.date >= "2025-01-01") & (fac.date <= oos_end) & fac.eligible
    split = {
        "IS": "2023-01-01..2024-06-30",
        "VAL": "2024-07-01..2024-12-31",
        "OOS": f"2025-01-01..{oos_end.date()}",
        "oos_end": str(oos_end.date()),
        "signal_date": str(signal_date.date()),
    }
    print("split", int(IS.sum()), int(VAL.sum()), int(OOS.sum()), "signal", signal_date.date(), "oos_end", oos_end.date(), flush=True)

    print("Scoring...", flush=True)
    rows = []
    for factor in QUANT:
        direction, is_s = choose_dir(fac[IS], factor)
        if direction is None:
            continue
        row = {"factor": factor, "kind": "quantile", "direction": direction}
        fill_stats(row, "is", is_s)
        fill_stats(row, "val", period_stats_q(fac[VAL], factor, direction))
        fill_stats(row, "oos", period_stats_q(fac[OOS], factor, direction))
        rows.append(row)
    for factor in RULES:
        is_s = period_stats_rule(fac[IS], factor)
        if is_s is None:
            continue
        row = {"factor": factor, "kind": "rule", "direction": "flag"}
        fill_stats(row, "is", is_s)
        fill_stats(row, "val", period_stats_rule(fac[VAL], factor))
        fill_stats(row, "oos", period_stats_rule(fac[OOS], factor))
        rows.append(row)

    fres = pd.DataFrame(rows)
    fres["survives"] = (
        fres.get("val_edge", pd.Series(dtype=float)).fillna(-1).gt(0)
        & fres.get("oos_edge", pd.Series(dtype=float)).fillna(-1).gt(0)
        & fres["is_edge"].gt(0)
    )
    fres = fres.sort_values(["survives", "oos_edge", "val_edge"], ascending=[False, False, False])
    fres.to_csv(RESEARCH / "factor_split_mainboard.csv", index=False, float_format="%.6f")
    non_os = fres[fres.survives & ~fres.factor.eq("X_oversold_bounce")]
    non_os.to_csv(RESEARCH / "non_oversold_survivors.csv", index=False, float_format="%.6f")
    survivors = fres.loc[fres.survives, "factor"].tolist()
    print("SURVIVORS", survivors, flush=True)

    print("Theme OOS...", flush=True)
    theme_rows = []
    focus_factors = survivors or fres.head(5)["factor"].tolist()
    extra = fres[~fres.factor.isin(focus_factors)].sort_values("oos_edge", ascending=False).head(5)["factor"].tolist()
    for _, fr in fres[fres.factor.isin(set(focus_factors) | set(extra))].iterrows():
        sub = signals_for(fac[OOS], fr.factor, fr.direction, fr.kind)
        grouped = (
            sub.dropna(subset=["industry"])
            .groupby(["date", "industry"])
            .agg(n=("code", "count"), win=("win_3d", "mean"), ret=("ret_3d", "mean"))
            .reset_index()
        )
        grouped = grouped[grouped.n >= 2]
        base = (
            fac[OOS]
            .dropna(subset=["industry"])
            .groupby(["date", "industry"])["win_3d"]
            .mean()
            .reset_index(name="win_base")
        )
        grouped = grouped.merge(base, on=["date", "industry"], how="left")
        theme_rows.append(
            {
                "factor": fr.factor,
                "survives": bool(fr.survives),
                "theme_unit": "csrc_industry",
                "oos_theme_events": int(len(grouped)),
                "oos_theme_win": float(grouped.win.mean()) if len(grouped) else None,
                "oos_theme_win_base": float(grouped.win_base.mean()) if len(grouped) else None,
                "oos_theme_edge": float((grouped.win - grouped.win_base).mean()) if len(grouped) else None,
                "top_themes": ",".join(
                    grouped.groupby("industry")["win"].mean().sort_values(ascending=False).head(8).index.astype(str)
                )
                if len(grouped)
                else "",
            }
        )
    pd.DataFrame(theme_rows).to_csv(RESEARCH / "theme_oos.csv", index=False, float_format="%.6f")

    print("Current signals...", flush=True)
    latest = fac[fac.date == signal_date].copy()
    primary = list(survivors)
    for factor in fres[~fres.factor.isin(["X_oversold_bounce"])].sort_values("oos_edge", ascending=False).head(3)["factor"]:
        if factor not in primary:
            primary.append(factor)
    if "X_oversold_bounce" in set(fres.factor) and "X_oversold_bounce" not in primary:
        primary.append("X_oversold_bounce")

    current_rows = []
    hist_rows = []
    for _, fr in fres[fres.factor.isin(primary)].iterrows():
        factor, direction, kind = fr.factor, fr.direction, fr.kind
        hist = signals_for(fac[OOS], factor, direction, kind)
        stock_hist = (
            hist.groupby("code")
            .agg(
                n=("win_3d", "count"),
                win=("win_3d", "mean"),
                ret_mean=("ret_3d", "mean"),
                name=("name", "first"),
                industry=("industry", "first"),
            )
            .reset_index()
        )
        stock_hist["factor"] = factor
        stock_hist["unstable"] = stock_hist["n"] < MIN_N
        hist_rows.append(stock_hist)
        if kind == "rule":
            cur = latest[latest[factor] == 1].copy()
        else:
            day = latest.dropna(subset=[factor]).copy()
            day["rk"] = day[factor].rank(pct=True)
            cur = day[day["rk"] >= 0.8] if direction == "high" else day[day["rk"] <= 0.2]
        if cur.empty:
            print(f"  {factor}: 0 current triggers", flush=True)
            continue
        merged = cur.merge(stock_hist[["code", "n", "win", "ret_mean", "unstable"]], on="code", how="left")
        merged["factor"] = factor
        merged["signal_date"] = str(signal_date.date())
        merged["hist_win_oos"] = merged["win"]
        merged["hist_n_oos"] = merged["n"].fillna(0).astype(int)
        merged["unstable"] = merged["unstable"].fillna(True)
        current_rows.append(merged)
        print(f"  {factor}: {len(merged)} current triggers", flush=True)

    hist_all = pd.concat(hist_rows, ignore_index=True) if hist_rows else pd.DataFrame()
    hist_all.to_csv(RESEARCH / "stock_winrate_oos_by_factor.csv", index=False, float_format="%.6f")
    if not current_rows:
        update_status("factor_test", False, {"coverage": coverage, "split": split}, "no current signals")
        raise RuntimeError("stock selection produced no current signals")

    cur_all = pd.concat(current_rows, ignore_index=True)
    cur_all = cur_all.sort_values(["factor", "unstable", "hist_win_oos", "hist_n_oos"], ascending=[True, True, False, False])
    keep = [
        "signal_date", "factor", "code", "name", "industry", "hist_win_oos", "hist_n_oos", "unstable",
        "R10", "R5", "R1", "expand", "pos", "close",
    ]
    for col in keep:
        if col not in cur_all.columns:
            cur_all[col] = np.nan
    cur_all[keep].to_csv(RESEARCH / "current_signals_ranked.csv", index=False, float_format="%.6f")
    oversold = cur_all[cur_all.factor == "X_oversold_bounce"].sort_values(
        ["unstable", "hist_win_oos", "hist_n_oos"], ascending=[True, False, False]
    )
    oversold[keep].to_csv(RESEARCH / "current_oversold_bounce.csv", index=False, float_format="%.6f")

    surv_set = set(survivors) or set(SURVIVOR_FALLBACK)
    focus = cur_all[cur_all.factor.isin(surv_set)] if surv_set else cur_all
    if focus.empty:
        focus = cur_all
    focus = focus.sort_values(["unstable", "hist_win_oos", "hist_n_oos"], ascending=[True, False, False]).drop_duplicates("code").head(30)
    focus.to_csv(RESEARCH / "focus_for_risk.csv", index=False, float_format="%.6f")

    summary = {
        "coverage": coverage,
        "signal_date": str(signal_date.date()),
        "split": split,
        "outcome": "close[t+3]/close[t]-1 > 0 (raw sina close)",
        "industry_source": industry_meta.get("source"),
        "theme_unit": "CSRC industry; concept membership unavailable",
        "survivors": fres[fres.survives][
            ["factor", "kind", "direction", "is_edge", "val_edge", "oos_edge", "oos_win", "oos_win_base", "oos_ret_mean", "oos_n"]
        ].to_dict("records"),
        "non_oversold_survivors": non_os[
            ["factor", "kind", "direction", "oos_edge", "oos_win", "oos_win_base", "oos_ret_mean", "oos_n"]
        ].to_dict("records")
        if len(non_os)
        else [],
        "theme_oos": theme_rows,
        "n_current_signal_rows": int(len(cur_all)),
        "n_oversold_current": int(len(oversold)),
        "strongest_stock_factor": survivors[0] if survivors else None,
    }
    write_json(RESEARCH / "summary_core.json", summary)
    update_status(
        "factor_test",
        True,
        {
            "coverage": coverage,
            "split": split,
            "survivors": survivors,
            "n_current_signal_rows": int(len(cur_all)),
        },
    )
    update_status(
        "stock_selection",
        True,
        {
            "signal_date": str(signal_date.date()),
            "n_current_signal_rows": int(len(cur_all)),
            "n_focus": int(len(focus)),
            "n_oversold_current": int(len(oversold)),
        },
    )
    print("CORE DONE", flush=True)
    return summary


if __name__ == "__main__":
    run()
