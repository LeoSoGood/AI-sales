#!/usr/bin/env python3
"""Build the static rise-factor research page from pass-2 CSV outputs."""
from __future__ import annotations

import csv
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "research" / "pass2"
OUT = ROOT / "rise-factors.html"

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
    "C_rs_persist": "相对强持续",
    "C_mild_pos": "温和位置",
    "R20": "20日收益",
    "X_upfreq10": "10日上涨频率",
    "X_gap": "缺口",
    "Q_ivol20": "20日特质波动率",
    "Q_ivol60": "60日特质波动率",
    "Q_max20": "20日最大单日涨幅",
    "Q_pv_corr20": "20日价量相关",
    "Q_parkinson20": "20日高低价波动",
    "Q_range20": "20日振幅",
    "Q_vol_ratio20": "20日成交量比",
    "Q_intraday20": "20日日内收益",
    "Q_resid_mom": "残差动量",
    "Q_min20": "20日最大单日跌幅",
    "Q_downvol20": "20日下行波动",
    "Q_mom_6_1": "6个月动量（跳过近1个月）",
    "Q_beta60": "60日市场贝塔",
    "Q_overnight20": "20日隔夜收益",
    "Q_high_252": "距52周高点",
    "Q_kurt20": "20日收益峰度",
    "Q_beta20": "20日市场贝塔",
    "Q_mom_12_1": "12个月动量（跳过近1个月）",
}

DIRECTION_LABELS = {
    ("X_oversold_bounce", "flag"): "规则：R10<-8% 且当日涨且放量>1.2",
    ("X_amihud", "high"): "高分位（高非流动性）",
    ("vol10", "low"): "低分位（低波动）",
    ("X_R60", "low"): "低分位（60日动量偏低）",
    ("X_mom_voladj", "low"): "低分位",
    ("X_skew10", "low"): "低分位",
    ("X_amt_accel", "low"): "低分位",
    ("flag",): "规则触发",
    ("high",): "高分位",
    ("low",): "低分位",
}

FAILED_COMBOS = [
    "C_trend_pull",
    "C_theme_strength_stock_lag",
    "C_theme_candidate",
    "C_strength_no_bounce",
]

VERDICT_LABELS = {"pass": "通过", "caution": "谨慎", "exclude": "排除"}


def read_csv(name: str) -> list[dict[str, str]]:
    with (SRC / name).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def e(value: object) -> str:
    return html.escape(str(value), quote=True)


def pct(value: str | float, digits: int = 2) -> str:
    return f"{float(value) * 100:.{digits}f}%"


def pp(value: str | float, digits: int = 2) -> str:
    number = float(value) * 100
    return f"{number:+.{digits}f}个百分点"


def ret(value: str | float, digits: int = 2) -> str:
    number = float(value) * 100
    return f"{number:+.{digits}f}%"


def nfmt(value: str | int) -> str:
    return f"{int(value):,}"


def signed_pct_points(value: str | float, digits: int = 2) -> str:
    return f"{float(value):+.{digits}f}%"


def factor_name(code: str) -> str:
    label = FACTOR_LABELS.get(code)
    return f"{label}（{code}）" if label else code


def direction_label(factor: str, direction: str) -> str:
    return DIRECTION_LABELS.get((factor, direction)) or DIRECTION_LABELS.get((direction,), direction)


def table(headers: list[str], rows: list[list[str]], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    head = "".join(
        f'<th class="num">{e(h)}</th>' if i in numeric else (f'<th class="wrap">{e(h)}</th>' if i == len(headers) - 1 else f"<th>{e(h)}</th>")
        for i, h in enumerate(headers)
    )
    body = []
    for row in rows:
        cells = []
        for i, cell in enumerate(row):
            classes = []
            if i in numeric:
                classes.append("num")
            if i not in numeric and i == len(row) - 1:
                classes.append("wrap")
            cls = f' class="{" ".join(classes)}"' if classes else ""
            cells.append(f"<td{cls}>{cell}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return (
        '<div class="scroll"><table><thead><tr>'
        + head
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div>"
        + '<p class="swipe">左右滑动可查看完整表格。</p>'
    )


def factor_rows(records: list[dict[str, str]]) -> list[list[str]]:
    rows = []
    for rec in records:
        rows.append(
            [
                e(factor_name(rec["factor"])),
                e(direction_label(rec["factor"], rec["direction"])),
                pct(rec["oos_win"]),
                pct(rec["oos_win_base"]),
                pp(rec["oos_edge"]),
                ret(rec["oos_ret_mean"]),
                nfmt(rec["oos_n"]),
            ]
        )
    return rows


def build() -> str:
    coverage = json.loads((SRC / "coverage.json").read_text(encoding="utf-8"))
    factors = read_csv("factor_split_mainboard.csv")
    survivors = [r for r in factors if str(r["survives"]) in ("True", "true", "1")]
    non_oversold = read_csv("non_oversold_survivors.csv")
    failed = [r for r in factors if r["factor"] in FAILED_COMBOS]
    themes = read_csv("theme_oos.csv")
    theme_survivors = [r for r in themes if str(r["survives"]) in ("True", "true", "1")]
    signals = read_csv("final_list_risk_checked.csv")
    signals_ranked = sorted(signals, key=lambda r: (-float(r["hist_win_oos"]), r["code"]))
    oversold = read_csv("current_oversold_bounce.csv")
    signal_date = coverage.get("end") or (signals[0]["signal_date"] if signals else "")

    survivor_table = table(
        ["因子", "方向", "样本外胜率", "样本外基准", "样本外边", "样本外均收益", "样本数"],
        factor_rows(survivors),
        numeric={2, 3, 4, 5, 6},
    )
    non_oversold_table = table(
        ["因子", "方向", "样本外胜率", "样本外基准", "样本外边", "样本外均收益", "样本数"],
        factor_rows(non_oversold),
        numeric={2, 3, 4, 5, 6},
    )
    failed_table = table(
        ["组合", "样本外胜率", "样本外基准", "样本外边", "是否存活"],
        [
            [
                e(factor_name(r["factor"])),
                pct(r["oos_win"]),
                pct(r["oos_win_base"]),
                pp(r["oos_edge"]),
                "未存活",
            ]
            for r in failed
        ],
        numeric={1, 2, 3},
    )
    theme_table = table(
        ["因子", "是否存活", "主题事件数", "主题胜率", "主题基准", "主题边", "样本外靠前行业"],
        [
            [
                e(factor_name(r["factor"])),
                "存活" if r["survives"] == "True" else "未存活",
                nfmt(r["oos_theme_events"]),
                pct(r["oos_theme_win"]),
                pct(r["oos_theme_win_base"]),
                pp(r["oos_theme_edge"]),
                e(r["top_themes"]),
            ]
            for r in themes
        ],
        numeric={2, 3, 4, 5},
    )

    signal_rows = []
    for rec in signals_ranked:
        notes = []
        if rec["code"] == "603360" or rec["verdict"] == "exclude":
            notes.append("已排除，不进入推荐展示")
        if rec["unstable"] == "True" or int(rec["hist_n_oos"]) < 8:
            notes.append(f"历史信号仅 {rec['hist_n_oos']} 次，样本不足，标为不稳定")
        if rec.get("notes"):
            notes.append(rec["notes"])
        elif rec["code"] == "001326" or "异常波动" in (rec.get("recent_titles") or ""):
            notes.append("近期存在异常波动或大幅涨跌，虽标记为通过，不可视为低风险")
        if rec["reasons"]:
            notes.append(rec["reasons"])
        verdict = rec["verdict"]
        badge = f'<span class="pill {e(verdict)}">{e(VERDICT_LABELS[verdict])}</span>'
        name_html = e(rec["name"])
        if rec["verdict"] == "exclude":
            name_html = f'<span class="excluded-name">{name_html}</span>'
        signal_rows.append(
            [
                e(rec["code"]),
                name_html + f"<small>{e(rec['industry'])}</small>",
                e(factor_name(rec["factor"])),
                pct(rec["hist_win_oos"]),
                nfmt(rec["hist_n_oos"]),
                signed_pct_points(rec["change_pct"]),
                f"{float(rec['price']):.2f}",
                badge,
                e("；".join(notes) if notes else "—"),
            ]
        )
    signal_table = table(
        ["代码", "股票", "当日因子", "个股样本外3日胜率", "样本数", "信号日涨跌", "收盘价", "风控", "说明"],
        signal_rows,
        numeric={3, 4, 5, 6},
    )

    oversold_table = table(
        ["代码", "股票", "行业", "个股样本外胜率", "样本数", "状态"],
        [
            [
                e(r["code"]),
                e(r["name"]),
                e(r["industry"]),
                pct(r["hist_win_oos"]),
                nfmt(r["hist_n_oos"]),
                "不稳定（历史信号少于 8 次）",
            ]
            for r in oversold
        ],
        numeric={3, 4},
    )

    oversold_edge = next(r for r in survivors if r["factor"] == "X_oversold_bounce")
    amihud = next(r for r in non_oversold if r["factor"] == "X_amihud")
    theme_bounce = next(r for r in theme_survivors if r["factor"] == "X_oversold_bounce")
    pass_n = sum(1 for r in signals if r["verdict"] == "pass")
    caution_n = sum(1 for r in signals if r["verdict"] == "caution")
    exclude_n = sum(1 for r in signals if r["verdict"] == "exclude")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>上涨因素 · A股因子雷达</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;color:#132d38;background:#f3f6f8;font:16px/1.55 "Microsoft YaHei UI","PingFang SC",sans-serif;font-variant-numeric:tabular-nums;--accent:#007765;--line:#dce5e9;--muted:#526875}}
header{{background:#102c37;color:white}}header>div,main{{margin:auto;width:min(1180px,93%)}}header>div,.row,nav,.brand,.brand i{{display:flex;align-items:center;gap:14px}}header>div{{height:76px;gap:36px}}.brand{{font-size:20px;font-weight:700;white-space:nowrap;gap:11px;color:white}}.brand i{{width:32px;height:32px;border-radius:100%;background:repeating-radial-gradient(circle,transparent 0 5px,#62e1be 6px 7px),conic-gradient(from 22deg,#62e1be,transparent 25%);border:1px solid #6ee3cb;justify-content:center}}.brand i:after{{content:'';background:#8ef3cf;height:5px;width:5px;border-radius:50%}}
nav{{height:100%;gap:22px;overflow:auto}}a{{text-decoration:none;color:var(--accent)}}nav a{{color:#c4d4db;display:flex;gap:8px;align-items:center;height:100%;border-bottom:3px solid transparent;padding-top:3px;white-space:nowrap}}nav a[aria-current]{{border-color:#60dec0;color:white;font-weight:bold}}nav a:hover{{color:white}}.source{{margin-left:auto;font-size:14px;color:#a9c0c9}}.source:hover{{color:white}}
main{{padding:34px 0 60px}}.row{{justify-content:space-between;flex-wrap:wrap}}h1,h2,h3,p{{margin:0}}h1{{font-size:28px;letter-spacing:.02em}}h2{{font-size:19px}}h3{{font-size:16px}}.sub,small,.note{{color:var(--muted);font-size:14px}}.sub{{margin:5px 0 0}}.note{{margin-top:16px;line-height:1.9}}
.box{{border:1px solid var(--line);border-radius:13px;background:white;margin-top:20px;overflow:hidden;box-shadow:0 2px 5px #14394a04}}.pad{{padding:23px 26px}}
table{{border-collapse:collapse;width:100%;text-align:left}}th{{font-size:14px;color:#50636f;background:#f7f9fa;font-weight:500;white-space:nowrap}}th,td{{padding:13px 16px;border-bottom:1px solid #e5ecef;vertical-align:top;white-space:nowrap}}tr:last-child td{{border:none}}tbody tr:hover{{background:#f9fcfc}}td small{{display:block;font-size:13px;letter-spacing:.04em}}.num{{text-align:right;white-space:nowrap}}.wrap{{white-space:normal;min-width:220px;max-width:360px;line-height:1.6}}
.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:0}}.metrics>div{{padding:20px 24px;border-right:1px solid var(--line)}}.metrics>div:last-child{{border:none}}.metrics b{{display:block;font-size:26px;margin-top:6px}}
.notice,.risk{{background:#fff6df;color:#805019;border-radius:7px;padding:12px 16px;font-size:14px;margin-top:16px;line-height:1.8}}.risk{{background:#fff1dc;color:#713a10}}
.scroll{{overflow:auto;-webkit-overflow-scrolling:touch}}.scroll table{{font-size:14px;white-space:nowrap}}.scroll th{{position:sticky;top:0}}.scroll td.wrap,.scroll th.wrap{{white-space:normal}}.swipe{{display:none;margin:8px 0 0;color:var(--muted);font-size:13px}}
.pill{{display:inline-block;border-radius:6px;padding:3px 8px;font-size:13px;background:#eef2f5;color:var(--muted);white-space:nowrap}}.pill.pass{{background:#d2f4e9;color:#006658}}.pill.caution{{background:#fff1dc;color:#8a5a12}}.pill.exclude{{background:#f8d7d3;color:#8a3126}}
.excluded-name{{text-decoration:line-through;color:#8a3126}}ol.steps,ul.notes{{margin:12px 0 0;padding-left:1.3em;line-height:1.85;color:#344f5d}}ol.steps li,ul.notes li{{margin:6px 0}}
.jump{{display:flex;flex-wrap:wrap;gap:10px;margin-top:18px}}.jump a{{display:inline-flex;align-items:center;height:36px;padding:0 12px;border:1px solid #cbd9df;border-radius:7px;background:white;color:#153440;font-size:14px}}
@media(max-width:900px){{header>div{{gap:18px}}.source{{display:none}}.metrics{{grid-template-columns:repeat(2,1fr)}}}}
@media(max-width:690px){{header>div{{display:block;height:auto;padding-top:15px}}.brand{{font-size:18px}}.brand i{{width:26px;height:26px}}nav{{height:52px;justify-content:flex-start;gap:16px}}nav a{{font-size:14px}}main{{padding-top:22px}}h1{{font-size:24px}}.pad{{padding:16px}}.metrics b{{font-size:21px}}.metrics>div{{padding:12px}}.box{{margin-top:14px}}.swipe{{display:block}}th,td{{padding:10px 12px}}}}
</style>
</head>
<body>
<header>
  <div>
    <a class="brand" href="./#/daily-picks"><i></i>A股因子雷达</a>
    <nav aria-label="主导航">
      <a href="./#/daily-picks">股票推荐</a>
      <a href="./#/backtest">策略回测</a>
      <a href="./#/winrate">胜率观察</a>
      <a href="./#/strategy">策略管理</a>
      <a href="./#/data">行情数据</a>
      <a href="rise-factors.html" aria-current="page">上涨因素</a>
    </nav>
    <a class="source" href="./#/data">国信 iQuant · 本地</a>
  </div>
</header>
<main>
  <div class="row">
    <div>
      <h1>上涨因素研究</h1>
      <p class="sub">沪深主板 · 信号日 {e(coverage["end"])} · 三日收盘方向 · 股票推荐使用同一流程输出</p>
    </div>
  </div>
  <div class="risk" id="risk-banner">
    <strong>风险说明（请先阅读）</strong>
    个股历史胜率明显高于因子层胜率，不能当作预测。若推荐股出现异常波动公告或信号日大幅涨跌，即使风控标记为通过，也不可视为低风险。价格未复权。非流动性所用成交额按收盘价乘成交量近似。本研究不构成投资建议。
  </div>
  <div class="jump">
    <a href="#method">1. 如何找到因素</a>
    <a href="#factors">2. 存活因子</a>
    <a href="#theme">3. 行业层</a>
    <a href="#signals">4. 当日信号</a>
    <a href="#risk">5. 风险说明</a>
  </div>

  <section class="box pad" id="method">
    <h2>1. 如何找到这些因素</h2>
    <div class="metrics" style="margin-top:16px">
      <div><small>主板股票</small><b>{nfmt(coverage["codes"])}</b><small>与驾驶舱主板集合一致</small></div>
      <div><small>日线区间</small><b style="font-size:20px">{e(coverage["start"])}<br>至 {e(coverage["end"])}</b><small>新浪日线，未复权</small></div>
      <div><small>交易日 / 行数</small><b>{nfmt(coverage["dates"])}</b><small>{nfmt(coverage["rows"])} 行</small></div>
      <div><small>信号日</small><b style="font-size:22px">{e(coverage["end"])}</b><small>面板最新已完成交易日</small></div>
    </div>
    <ol class="steps">
      <li>样本覆盖沪深主板全市场，共 {nfmt(coverage["codes"])} 只股票。</li>
      <li>行情来自新浪日线，区间 {e(coverage["start"])} 至 {e(coverage["end"])}，复权方式为未复权。</li>
      <li>结果定义为信号日后第 3 个交易日收盘价相对信号日收盘价；上涨计为一次胜利。</li>
      <li>时间切分：2023-01-01 至 2024-06-30 只决定分位方向；2024-07-01 至 2024-12-31 用于筛选；2025-01-01 起至信号日前第 3 个交易日作为样本外判定。最近 3 个交易日没有完整三日结局。</li>
      <li>存活条件：方向选择期、筛选期、样本外相对当日全样本基准的胜率边均大于 0。</li>
      <li>本页信号日为 {e(coverage["end"])}。</li>
    </ol>
    <p class="note">三日窗口互相重叠，独立样本少于信号次数。主板长历史约 4.5 年。数据来源：{e(coverage["source"])}。</p>
  </section>

  <section class="box pad" id="factors">
    <h2>2. 三期均存活的因子</h2>
    <p class="note">下表数字取自 factor_split_mainboard.csv 的样本外字段。超跌反弹仍是最强的个股层优势，样本外边为 {pp(oversold_edge["oos_edge"])}。</p>
    {survivor_table}
    <h3 style="margin-top:22px">非超跌存活因子（单独列出）</h3>
    <p class="note">非超跌存活因子中，最强的是高 Amihud 非流动性，样本外边 {pp(amihud["oos_edge"])}，但实盘冲击成本高，需要谨慎。其后是低 10 日波动、低 60 日动量，以及优势更弱的波动调整动量、10 日偏度和成交额加速度。</p>
    {non_oversold_table}
    <h3 style="margin-top:22px">未存活的趋势回踩与题材加强组合</h3>
    <p class="note">趋势回踩、题材加强且个股滞后、题材候选、相对强且非深跌等组合，没有在筛选期与样本外同时保持正边，因此不能宣称有效。</p>
    {failed_table}
  </section>

  <section class="box pad" id="theme">
    <h2>3. 行业 / 主题层</h2>
    <p class="note">全市场概念成分未能取得，因此主题用证监会行业（CSRC）近似，不是游资题材热度。主题单元要求同日同业至少 2 只信号。下表完整来自 theme_oos.csv。</p>
    <p class="note">超跌反弹在行业层的样本外边为 {pp(theme_bounce["oos_theme_edge"])}，主题胜率 {pct(theme_bounce["oos_theme_win"])}，主题基准 {pct(theme_bounce["oos_theme_win_base"])}。个股层优势没有在行业层得到同样的正边。</p>
    {theme_table}
  </section>

  <section class="box pad" id="signals">
    <h2>4. {e(signal_date)} 当日仍在触发的股票</h2>
    <p class="note">名单取自 final_list_risk_checked.csv，按该股自身样本外 3 日胜率从高到低排列，并给出样本数。分位因子每日大约命中截面 20%，这里只展示当前触发且经过风控核对的名单。风控结论：通过 {pass_n} 只，谨慎 {caution_n} 只，排除 {exclude_n} 只。</p>
    <p class="note">ST 股票不进入推荐展示。历史信号少于 8 次的样本标为不稳定，并放入谨慎名单。</p>
    {signal_table}
    <h3 style="margin-top:22px">当日超跌反弹触发（均不稳定）</h3>
    {oversold_table}
  </section>

  <section class="box pad" id="risk">
    <h2>5. 风险说明</h2>
    <ul class="notes">
      <li>个股层历史胜率明显高于因子层胜率。例如因子层最强的超跌反弹样本外胜率为 {pct(oversold_edge["oos_win"])}，而部分个股历史胜率超过 80%。这些个股数字是该股在对应因子上的历史频率，不是对未来三日的预测。</li>
      <li>若某只通过风控的股票在信号日大幅涨跌，或近期公告含异常波动，页面仍不把它展示为低风险。</li>
      <li>本轮日线价格未复权。短窗 3 日结果受除权干扰较小，长动量仍可能含噪声。</li>
      <li>Amihud 非流动性所用成交额按收盘价乘成交量近似，不是交易所原始成交额。</li>
      <li>新闻和公告接口可能返回不完整结果；Amihud、低波动等因子的胜率优势也不等于扣除交易成本后的收益。</li>
      <li>本研究仅供观察，不构成投资建议。</li>
    </ul>
  </section>
</main>
</body>
</html>
"""


def main() -> None:
    OUT.write_text(build(), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
