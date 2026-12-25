# AI-sales

Static snapshot of A股因子雷达.

- 驾驶舱：`index.html`
- 上涨因素研究：`rise-factors.html`，源数据在 `research/pass2/`
- 股票推荐数据：`data/recommendation.json`

## 股票推荐流程

默认「股票推荐」展示上涨因子流程的输出，不再使用盘中快照名单。每个交易日按下面的流程生成推荐：

1. 刷新沪深主板日线（新浪，未复权）。
2. 在未来 3 个交易日结局上测试上涨因子，不限于既有 qlib / RD-Agent 因子库。
3. 用样本外仍存活的因子挑选当前信号，并按个股自身样本外 3 日胜率排序。
4. 用行情、基本面、新闻和公告做风控。
5. 写出 `data/recommendation.json`，由首页「股票推荐」读取。

本地运行：

```bash
pip install pandas numpy requests baostock
python3 scripts/rise_pipeline/run.py
```

任一步失败都会停止，不会回退到旧的快照推荐逻辑。工作日 GitHub Actions 会重复同一流程。
