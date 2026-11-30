# A 股低风险量化工具箱

> 一个面向小资金（示例账户 20 万）的 A 股低风险机会研究与监控工程：可转债双低、条款博弈、稀有窗口、事件雷达，以及一个"能看懂、能验证"的看板。
>
> **定位：研究工具，不是投资建议，更不是稳赚策略。** 仓库里所有回测都按真实成本算过，不达标的结论也原样保留。
>
> **在线看板：** <https://yinzhonghe.github.io/a-share-low-risk-quant/>

---

## 这个项目解决什么问题

低风险的钱大多不是"看图"赚的，而是"规则"赚的：强赎、下修、回售、折价、要约、合并、打新、大宗。它们的共同点是——

- **不常有**：窗口短，平时没机会；
- **容量小**：资金一大就做不进去；
- **必须盯公告**：错过一天，赔率就变了。

所以这个工程的重点不是"预测涨跌"，而是：

1. 把散的规则变成**可量化、可回测**的信号；
2. 把"不常有"的机会做成**每日扫描 + 告警**；
3. 用一套**过关门槛**（年化、夏普、回撤、容量、成本占比）挡住自欺欺人的策略；
4. 把结果放进一个**白底、带小白读法**的看板，减少误读。

---

## 已实现的能力

| 模块 | 脚本 | 说明 |
|---|---|---|
| 可转债数据 | `scripts/import_cb_data.py` | 条款快照 + 全历史日线（东财公开接口） |
| 正股日线 | `scripts/import_stock_daily.py` | 转债正股不复权收盘价 |
| 复权因子 | `scripts/import_factor_data.py` | 不复权/后复权对齐，提取除权事件 |
| P1 环境数据 | `scripts/import_p1_data.py` | 转债 ADV、ETF/LOF 折溢价、宽基指数 |
| 双低信号 | `scripts/gen_cb_signal.py` | 价格 + 溢价率，过滤强赎/评级/规模 |
| 真实回测 | `scripts/backtest_cb_real.py` | 用真实日线、真实成本回测双低轮动 |
| 机会扫描 | `scripts/opportunity_scan.py` | 强赎进度、转股折价、临期、ETF 折溢价 |
| 稀有窗口 | `scripts/rare_window_scan.py` | 强赎折价、到期赎回、回售触发、条款博弈 |
| 规律识别 | `scripts/detect_pattern.py` | 箱体/趋势/事件型分类 + 事件研究 |
| 事件雷达 | `scripts/import_market_events.py`、`scripts/scan_events.py` | 公告、大宗、打新、逆回购、分红、期货 carry |
| 看板 | `scripts/build_dashboard.py`、`scripts/dashboard_server.py` | 静态单文件 + 5 秒轮询实时版 |

### 看板有什么

- **小白先看这一页**：把"今天该不该出手"放在第一屏；
- **P1 环境体检**：ADV、ETF 折溢价、指数、复权因子；
- **数据与信号**：完整性、覆盖率、双低名单；
- **回测**：收益、回撤、成本、过关判定；
- **规律 / 机会 / 稀有 / 事件**：每个面板都有"小白读法 + 举例"。

静态版：先运行 `python scripts\build_dashboard.py` 生成 `看板.html`，再双击打开；实时版运行 `看板_实时.bat` 或 `python scripts\dashboard_server.py`（默认 `127.0.0.1:8765`，端口占用会自动 +1）。

### 看板预览（白底版）

<p align="center">
  <img src="https://raw.githubusercontent.com/yinzhonghe/a-share-low-risk-quant/main/docs/dashboard.jpg" alt="A 股低风险量化看板（白底版）" width="760">
</p>

> 截图来自本机真实数据；仓库不包含数据库，按“快速开始”取数后可复现同样的面板。

---

## 快速开始

环境：Windows / macOS / Linux + Python 3.10+（完整 QMT `.day` 校验仍只支持本机 Windows 客户端）。

```powershell
git clone https://github.com/yinzhonghe/a-share-low-risk-quant.git
cd a-share-low-risk-quant
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# 可选：项目不在当前目录时，指定仓库根目录
$env:QUANT_HOME = (Get-Location).Path

# 端到端自检（不需要真实行情数据）
python tests\smoke_test.py
# 看到 PIPELINE OK 即通过

# 生成静态看板并打开
python scripts\build_dashboard.py --open
```

> 没有数据时，看板会显示"数据未接入"而不是报错；这是刻意设计，避免用假数据填满面板。

---

## 自动更新（GitHub Actions）

`.github/workflows/daily-dashboard.yml` 已接入：

- **每个交易日 18:30（北京时间）** 自动拉取公开数据、重算信号/机会/事件，并重建 `docs/index.html`；
- 也可在仓库 **Actions → daily-dashboard → Run workflow** 手动触发；
- 提交 `docs/index.html`、`docs/.nojekyll`，以及仓库内已跟踪的小体积数据快照（因子库/ETF/指数）；大数据库和原始报告留在 runner，仓库只保留小体积 seed 用于接口失败时兜底；
- 云端没有本机 QMT `.day` 文件，数据校验改用转债库校验 + 正股导入报告兜底；完整 QMT 校验仍只在本机跑。

### 数据通道与容错

东财是主通道，但不是唯一通道：

- 转债列表：`datacenter-web.eastmoney.com` → `datacenter.eastmoney.com` 双域名；转债 K 线东财失败自动回退新浪；
- 正股日线：`push2his.eastmoney.com` → `push2.eastmoney.com` 双域名，仍失败回退新浪不复权日线；
- 指数：东财双域名，失败回退新浪指数日线；
- 因子：不复权分母直接复用当日已入库的 `data/stock/stock.db`，东财请求量减半；后复权分子仍走东财双域名轮换。东财整体失败且现有 `factor.db` 覆盖足够时保留旧库并标 `stale`；仓库 seed + Actions cache 作为最后兜底；
- ETF/ADV：东财为主，失败时保留仓库 seed / 上次结果，页面标注数据日期。

> GitHub Actions 的定时任务可能延迟几分钟到十几分钟；它不是实时行情系统。需要 5 秒刷新时，仍用本机 `dashboard_server.py`。

---

## 数据为什么不随仓库分发

`data/` 下的 SQLite 数据库（可转债全历史、正股日线、公告、大宗等）**没有上传**，原因有三：

1. **体积**：单库 80–110MB，超过 GitHub 单文件 100MB 限制；
2. **合规**：行情/公告来自东财、巨潮、新浪等公开接口，批量再分发不符合对方条款；
3. **可复现性**：数据每天都在变，仓库应该存"怎么取"，而不是"某一天的快照"。

自己跑数据链路的顺序：

```powershell
python scripts\import_cb_data.py
python scripts\import_stock_daily.py
python scripts\import_factor_data.py
python scripts\import_p1_data.py
python scripts\detect_pattern.py
python scripts\opportunity_scan.py
python scripts\rare_window_scan.py
python scripts\import_market_events.py
python scripts\import_dividend.py
python scripts\compute_carry.py
python scripts\scan_events.py
python scripts\gen_cb_signal.py
python scripts\build_dashboard.py --open
```

数据表结构见 `data/README.md`。接口可能变动，脚本里的 URL/字段需要按当时页面调整。

---

## 目录结构

```
a-share-low-risk-quant/
├─ scripts/                 数据接入、信号、回测、扫描、看板
├─ quant/                   策略与回测核心（配置、成本、关卡、风控）
│  ├─ config.py             账户约束 / 关卡 / 成本 / 路径
│  ├─ loader.py             .day/.min/.mn5 解析 + CSV
│  ├─ backtest_engine.py    收益、回撤、夏普
│  ├─ cost_model.py         佣金/印花税/过户费/滑点/冲击
│  ├─ gate_report.py        单策略过关判定
│  └─ risk_monitor.py       组合回撤与停机线
├─ tests/smoke_test.py      端到端冒烟测试
├─ 看板.html                静态看板（由 build_dashboard.py 生成）
├─ 看板.bat / 看板_实时.bat  Windows 启动脚本
├─ 路线图.md                工程路线与阶段关卡
├─ 低风险机会地图.md         15 类机会 + 稀有窗口 + 事件雷达口径
├─ requirements.txt
└─ LICENSE (MIT)
```

---

## 设计原则（也是这个仓库最值的部分）

1. **先算成本，再谈收益**：佣金、印花税、过户费、滑点、冲击成本全部进回测。
2. **先设死线，再谈进攻**：单策略回撤 15%、组合 12%、累计 30% 全部停手。
3. **过关制**：年化 25%、夏普 1.2、回撤 15%、容量 ≥ 目标资金 5 倍、成本 ≤ 毛收益 30%，缺一项就不上线。
4. **允许坏消息**：双低真实回测年化 9.87%，不达 25% 目标，文档里明确写"已证不达"，而不是藏起来。
5. **不拿信用风险当低风险**：CC/BBB- 的 37% YTM 是信用债，不是低风险；违约一次吃掉十次利润。

---

## 已知限制

- 双低策略容量有限，资金上到百万级后冲击成本会明显上升；
- ETF/LOF 折溢价用的是近似净值，没有真实 IOPV；
- 公告类事件依赖关键词命中，存在漏检和滞后；
- 回测是日线级，不含盘中滑点与停牌细节；
- 本项目主要面向 A 股/可转债，港股、美股、期货只有少量实验脚本。

---

## 免责声明

本项目仅用于学习、研究与策略验证，**不构成任何投资建议**。历史回测不代表未来收益，可转债存在信用风险、强赎风险、流动性风险，任何实盘决策请自行承担后果。使用本项目所依赖的第三方数据接口时，请遵守对应网站的服务条款。

---

## 联系与贡献

有问题、改进建议、数据源线索，欢迎联系：

- 邮箱：**363528462@qq.com**
- 也可以在 GitHub 提 Issue / Pull Request。

提交代码前请先跑 `python tests\smoke_test.py`，并确保不把 `data/`、`reports/*.png`、本地账户信息提交进仓库。

---

## License

MIT © 2026 yinzhonghe
