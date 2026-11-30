# data/ 目录说明

本目录**不随仓库分发**。所有数据库都需要用 `scripts/` 下的导入脚本自行生成。

## 子目录与表结构

| 目录 | 文件 | 主要表 / 字段 | 生成脚本 |
|---|---|---|---|
| `cb/` | `cb.db` | `cb_info`（代码、名称、评级、规模、强赎价、转股价、正股、到期日）；`cb_day`（code, date, open/high/low/close, volume, amount） | `import_cb_data.py` |
| `cb/` | `cb_list.csv` | 条款快照，供快速查看 | `import_cb_data.py` |
| `cb/` | `adv.json` | 20 日成交额，用于容量判断 | `import_p1_data.py` |
| `stock/` | `stock.db` | `stock_day`（code, date, close）；`stock_meta` | `import_stock_daily.py` |
| `factor/` | `factor.db` | `factor_event`（code, date, factor）；`factor_meta` | `import_factor_data.py` |
| `etf/` | `etf.json` | 重点 ETF/LOF 价格、净值近似、折溢价 | `import_p1_data.py` |
| `index/` | `index.json` | 上证/沪深300/中证500/中证1000/创业板日线 | `import_p1_data.py` |
| `pattern/` | `pattern.json` | 个股箱体/趋势/事件型分类与证据 | `detect_pattern.py` |
| `opportunity/` | `opportunity.json` / `rare.json` | 机会扫描与稀有窗口结果 | `opportunity_scan.py`、`rare_window_scan.py` |
| `events/` | `ann.db` / `block.db` / `events.json` | 公告、大宗、打新、逆回购、分红、期货 carry | `import_market_events.py`、`import_dividend.py`、`compute_carry.py`、`scan_events.py` |
| `futures/` | `carry.json` | 分合约期限结构与年化 carry | `compute_carry.py` |
| `macro/` | `macro.json` | 宏观/资金面辅助数据 | 视数据源自行扩展 |

## 注意事项

- 数据库是 SQLite，可直接用 DB Browser for SQLite 打开；
- 时间字段统一用 `YYYYMMDD` 整数或 `YYYY-MM-DD` 字符串，具体见各脚本；
- 第三方接口有频率限制，批量拉取时加 `--limit` 先试跑；
- 行情数据版权归原数据源，**不要**把 `data/` 下的文件再分发到公开仓库。
