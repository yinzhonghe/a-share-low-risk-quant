# -*- coding: utf-8 -*-
"""
dashboard_state.py — 汇总看板所需的全部状态（静态生成与服务端共用）

collect() -> dict  前端直接渲染；服务端每 5 秒重算
"""
import csv
import datetime
import json
import os
import sqlite3
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT = os.path.join(BASE, "reports")
CB_DB = os.path.join(BASE, "data", "cb", "cb.db")
CB_LIST = os.path.join(BASE, "data", "cb", "cb_list.csv")
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "scripts"))
from quant.config import ACCOUNT, GATE, ALLOCATION        # noqa: E402

TIMELINE = [
    {"t": "08:45", "e": "09:15", "k": "盘前", "tag": "info",
     "title": "盘前扫描：公告 / 强赎 / 外盘",
     "detail": "扫一遍持仓与候选债的公告：强赎、下修、停牌、评级下调；记录隔夜外盘。",
     "cond": "有任何强赎公告 → 当日开盘必须剔除"},
    {"t": "09:15", "e": "09:25", "k": "竞价", "tag": "trade",
     "title": "集合竞价：只看不做",
     "detail": "观察转债是否异常跳空（>3%）；竞价阶段不下单，避免被流动性钓鱼。",
     "cond": "跳空 >3% → 标记，等 09:35 再决策"},
    {"t": "09:25", "e": "09:35", "k": "开盘", "tag": "risk",
     "title": "开盘价核对：止损线检查",
     "detail": "用开盘价重算组合净值；确认距 L1（单日 -3%）、L3（回撤 -12%）还有多少空间。",
     "cond": "触及 L1 → 当日停机；触及 L3 → 仓位减半"},
    {"t": "09:35", "e": "10:30", "k": "调仓", "tag": "trade",
     "title": "调仓窗口 1（仅调仓日）",
     "detail": "按信号表执行：单券 ≤1.5 万，分 2-3 笔；换手目标 ≤50%，排名变动 <3 位不动。",
     "cond": "非调仓日 → 跳过；滑点 >8bp → 停止后续下单并记录"},
    {"t": "11:30", "e": "13:00", "k": "午间", "tag": "info",
     "title": "午间核对：成交均价 vs 信号价",
     "detail": "统计上午成交均价与信号价的偏离，偏差 >0.3% 记入滑点台账。",
     "cond": "偏离 >0.5% → 下午改用限价单"},
    {"t": "13:00", "e": "14:50", "k": "盘中", "tag": "risk",
     "title": "盘中监控：三条硬线",
     "detail": "实时盯：单日亏损、组合回撤、单券权重、占 ADV 比例。不预测，只执行。",
     "cond": "L1/L3/L4 任一触发 → 按风控表执行，不商量"},
    {"t": "14:50", "e": "15:00", "k": "尾盘", "tag": "trade",
     "title": "调仓窗口 2：补单 / 对冲",
     "detail": "补上午未成交的单；期货腿在 14:50 后确认保证金占用，避免隔夜超杠杆。",
     "cond": "保证金 >2.4 万 → 减仓到合规"},
    {"t": "15:00", "e": "15:30", "k": "收盘", "tag": "data",
     "title": "收盘记账 + 数据校验",
     "detail": "记录成交与净值；跑 check_data_integrity（客户端 + 转债库），更新看板。",
     "cond": "校验出现 FAIL → 次日不交易，先修数据"},
    {"t": "15:30", "e": "16:30", "k": "数据", "tag": "data",
     "title": "条款快照更新 + 强赎扫描",
     "detail": "更新转债条款（评级/规模/强赎/下修）；把新公告写进 watchlist。",
     "cond": "新增强赎公告 → 次日开盘剔除"},
    {"t": "20:00", "e": "21:00", "k": "信号", "tag": "signal",
     "title": "生成明日信号表",
     "detail": "跑双低排序 + 期货 carry 排名，输出明日候选与换手预估。",
     "cond": "信号数 <5 只 → 检查数据是否缺失，不要硬凑"},
    {"t": "21:00", "e": "21:30", "k": "复盘", "tag": "info",
     "title": "15 分钟复盘",
     "detail": "今天做对/做错各一条；滑点、情绪、是否违反纪律。写下来，不写在脑子里。",
     "cond": "违反纪律 → 次日仓位打 8 折"},
]

WEEKLY = [
    ("周一 09:00", "资金与仓位计划", "核对可用资金、保证金、本周调仓日"),
    ("周三 20:00", "研究中检", "因子检验进度、样本外结果"),
    ("周五 15:30", "周度归因", "逐笔对账、滑点统计、周收益归因"),
    ("周日 20:00", "下周计划", "信号预演、数据补齐、风险预算"),
]

TASKS = [
    ("跑 smoke_test 确认环境", True),
    ("拉取 P0 转债日线 + 条款快照", True),
    ("跑 check_data_integrity 建第一条校验记录", True),
    ("接入 P1：ADV / ETF 折溢价 / 指数", True),
    ("跑 3 个月纸面双低信号（不下单）", False),
    ("20 万按 10/4/3/3 分账户", False),
]


def jload(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def latest_by_prefix(prefix, exclude=("冒烟",)):
    if not os.path.isdir(REPORT):
        return None
    files = [f for f in os.listdir(REPORT) if f.startswith(prefix) and f.endswith(".json")
             and not any(x in f for x in exclude)]
    if not files:
        return None
    files.sort(key=lambda f: os.path.getmtime(os.path.join(REPORT, f)), reverse=True)
    return jload(os.path.join(REPORT, files[0]))


def file_date(path):
    if not os.path.exists(path):
        return None
    return datetime.date.fromtimestamp(os.path.getmtime(path)).strftime("%Y%m%d")


def report_date(*names):
    """取多个报告中最新的一份日期；云端没有 integrity.json 时用 stock_check.json 兜底。"""
    dates = [file_date(os.path.join(REPORT, n)) for n in names]
    dates = [d for d in dates if d]
    return max(dates) if dates else None


def cb_stats():
    st = {"bonds": 0, "rows": 0, "codes": 0, "last": "—", "first": "—",
          "redeem": 0, "delisted": 0, "ok": False}
    if os.path.exists(CB_LIST):
        with open(CB_LIST, "r", encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        st["bonds"] = len(rows)
        st["redeem"] = sum(1 for r in rows if (r.get("强赎公告日") or "").strip())
        st["delisted"] = sum(1 for r in rows if (r.get("退市日") or "").strip())
    if os.path.exists(CB_DB):
        try:
            conn = sqlite3.connect(CB_DB)
            cnt, codes, dmin, dmax = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT code), MIN(date), MAX(date) FROM cb_day").fetchone()
            conn.close()
            st.update({"rows": cnt or 0, "codes": codes or 0, "ok": True})
            if dmin:
                st["first"] = str(dmin)
                st["last"] = str(dmax)
        except Exception:
            pass
    return st


def trading_context(now):
    wd = now.weekday()
    is_trading = wd < 5
    next_day = now
    if not is_trading or now.hour >= 15:
        nxt = now + datetime.timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += datetime.timedelta(days=1)
        next_day = nxt
    fri = now + datetime.timedelta(days=(4 - wd) % 7)
    if fri == now and now.hour >= 15:
        fri += datetime.timedelta(days=7)
    return is_trading, next_day, fri


_CROSS_BORDER = ("纳指", "纳斯达克", "标普", "恒生", "中概", "日经", "德国", "法国",
                 "亚太", "海外", "全球", "美国", "港股", "香港", "东南亚", "印度", "越南")


def prev_trade_day(today):
    """上一个交易日（跳过周末）。today 为 'YYYY-MM-DD'，返回同格式字符串。"""
    import datetime as _dt
    d = _dt.date.fromisoformat(today)
    d -= _dt.timedelta(days=1)
    while d.weekday() >= 5:          # 5=周六 6=周日
        d -= _dt.timedelta(days=1)
    return d.isoformat()


def etf_verdict(r, today):
    """对一只折价 ETF 给出「今天买不买」的结论，口径与 action_guide 的 etf_disc 手册一致。

    净值口径说明：ETF 的当日净值要收盘后当晚才公布，盘中拿不到「今天的净值」。
    所以判定用「上一交易日」为界：
      nav_date == 今天         → 盘后拿到的最新净值，可用于复盘
      nav_date == 上一交易日   → 正常，但下单前必须用券商 App 的 IOPV 复核
      更旧                     → 数据过期，折价率不可信，不买

    返回 dict：ok / tag / reason / shares / stale(bool)
    """
    name = str(r.get("name") or "")
    price = r.get("price") or 0
    p = r.get("premium")
    amount = r.get("amount") or 0
    navd = str(r.get("nav_date") or "")[:10]
    prev = prev_trade_day(today)
    if navd and navd < prev:
        return {"ok": False, "tag": "不买", "stale": True,
                "reason": "净值日停在 %s，已经过期（应该是 %s）——用旧净值算的折价是假的，等数据刷新" % (navd, prev),
                "shares": 0}
    if p is not None and abs(p) > 4:
        return {"ok": False, "tag": "不买",
                "reason": "折价 %.2f%% 超过 4%%，默认是净值没更新，直接跳过" % abs(p), "shares": 0}
    if any(k in name for k in _CROSS_BORDER):
        return {"ok": False, "tag": "不买",
                "reason": "跨境/QDII 常年折价 1-2%，这是汇率和时差，不是机会", "shares": 0}
    if amount < 10_000_000:
        return {"ok": False, "tag": "不买",
                "reason": "日成交只有 %.0f 万，买得进卖不出" % (amount / 1e4), "shares": 0}
    shares = int(10000 // price // 100 * 100) if price else 0
    if shares < 100:
        return {"ok": False, "tag": "不买",
                "reason": "1 万买不到 1 手（100 份），单价太高", "shares": 0}
    tip = "；下单前用券商 App 的 IOPV 复核一次" if navd == prev else ""
    return {"ok": True, "tag": "可以买",
            "reason": "折价 %.2f%%（净值日 %s），买 %d 份约 %.0f 元%s"
                      % (abs(p), navd or "—", shares, shares * price, tip),
            "shares": shares}


def build_alerts(now, integ, cb_integ, risk, sig, etf, index_rows):
    """生成操作告警：level=bad/warn/info"""
    out = []
    hhmm = now.strftime("%H:%M")

    if integ and integ.get("fail") and integ.get("mode") != "stock_db":
        out.append({"id": "data_fail", "level": "bad",
                    "text": "客户端日线校验 %d 个文件失败" % integ["fail"],
                    "action": "先修数据，今日不交易"})
    if cb_integ and cb_integ.get("level") == "fail":
        out.append({"id": "cb_fail", "level": "bad",
                    "text": "可转债库校验失败：%s" % "；".join(cb_integ.get("issues") or []),
                    "action": "重跑导入或修库"})

    lvl = (risk or {}).get("level", "OK")
    if lvl in ("L3", "L4", "L5"):
        out.append({"id": "risk_" + lvl, "level": "bad",
                    "text": "风控触发 %s，当前回撤 %.2f%%" % (lvl, (risk or {}).get("drawdown", 0) * 100),
                    "action": {"L3": "组合减半", "L4": "单策略暂停", "L5": "全部停手"}[lvl]})
    elif lvl in ("L1", "L2", "L6", "L7", "L8", "L9"):
        out.append({"id": "risk_" + lvl, "level": "warn",
                    "text": "风控预警 %s" % lvl,
                    "action": "按风控表执行"})

    # 调仓窗口
    is_fri = now.weekday() == 4
    if is_fri and ("09:35" <= hhmm <= "10:30" or "14:50" <= hhmm <= "15:00") and now.weekday() < 5:
        out.append({"id": "rebalance", "level": "warn",
                    "text": "双周调仓窗口开启（%s）" % hhmm,
                    "action": "按信号表执行，单券 ≤1.5 万，换手 ≤50%，滑点>8bp 停止"})

    # 高换手
    to = (sig or {}).get("turnover_vs_prev")
    if to is not None and to >= 0.5:
        out.append({"id": "turnover", "level": "warn",
                    "text": "双低信号换手 %.0f%%，高于 50%% 上限" % (to * 100),
                    "action": "只换排名变动 >=3 位的，其余不动"})

    # ETF 折价机会
    for r in (etf or {}).get("discount", [])[:1]:
        p = r.get("premium")
        if p is not None and p <= -1.5:
            flag = "（净值口径待核）" if abs(p) > 4 else ""
            vd = etf_verdict(r, now.strftime("%Y-%m-%d"))
            out.append({"id": "etf_disc", "level": "info",
                        "text": "%s 折价 %.2f%%%s，净值日 %s" % (r["name"], p, flag, r.get("nav_date") or "—"),
                        "action": "折价 >1.5% 才开仓，单笔 ≤1 万，先核对 IOPV",
                        "params": {"code": r.get("code"), "name": r.get("name"),
                                   "price": r.get("price"), "nav": r.get("nav"),
                                   "nav_date": r.get("nav_date"), "premium": p,
                                   "amount": r.get("amount"),
                                   "verdict": vd}})

    # 大盘异动
    for r in (index_rows or []):
        if abs(r.get("chg1", 0)) >= 3:
            out.append({"id": "index_move", "level": "info",
                        "text": "%s 单日 %+.2f%%" % (r["name"], r["chg1"]),
                        "action": "异动日不追高，按原计划执行"})
            break

    # 收盘后是否跑校验 / 信号
    if now.weekday() < 5 and hhmm >= "15:30":
        id_date = report_date("integrity.json", "stock_check.json")
        if id_date != now.strftime("%Y%m%d"):
            out.append({"id": "no_check", "level": "warn",
                        "text": "今日尚未跑数据校验（最后 %s）" % (id_date or "无"),
                        "action": "跑 check_data_integrity.py"})
    if now.weekday() < 5 and hhmm >= "20:00":
        sd = (sig or {}).get("generated", "")[:10].replace("-", "")
        if sd != now.strftime("%Y%m%d"):
            out.append({"id": "no_signal", "level": "warn",
                        "text": "今日信号未生成（最后 %s）" % (sd or "无"),
                        "action": "跑 gen_cb_signal.py"})
    return out


def collect(now=None):
    now = now or datetime.datetime.now()
    is_trading, next_day, next_fri = trading_context(now)

    integ = jload(os.path.join(REPORT, "integrity.json")) or {}
    if not integ.get("checked"):
        # GitHub Actions / 无 QMT 的机器：用正股导入报告作为“云端数据校验”兜底。
        stock = jload(os.path.join(REPORT, "stock_check.json")) or {}
        if stock.get("ok") or stock.get("rows"):
            integ = {
                "dir": "data/stock/stock.db",
                "checked": int(stock.get("ok") or 0),
                "fail": int(stock.get("fail") or 0),
                "warn": 0,
                "records": int(stock.get("rows") or 0),
                "coverage": [[stock.get("latest_date"), int(stock.get("ok") or 0)]],
                "details": [{"file": "stock.db", "records": int(stock.get("rows") or 0)}],
                "mode": "stock_db",
                "generated": stock.get("generated"),
            }
    cb_integ = jload(os.path.join(REPORT, "cb_integrity.json")) or {}
    gate = latest_by_prefix("gate_") or {}
    risk = latest_by_prefix("risk_") or {}
    cb = cb_stats()
    sig = jload(os.path.join(BASE, "data", "cb", "signal_latest.json")) or {}
    adv = jload(os.path.join(BASE, "data", "cb", "adv.json")) or {}
    etf = jload(os.path.join(BASE, "data", "etf", "etf.json")) or {}
    index = jload(os.path.join(BASE, "data", "index", "index.json")) or {}
    factor = jload(os.path.join(REPORT, "factor_check.json")) or {}
    bt = jload(os.path.join(REPORT, "backtest_cb.json")) or {}
    pat = jload(os.path.join(BASE, "data", "pattern", "pattern.json")) or {}
    pstat = jload(os.path.join(BASE, "data", "pattern", "stats.json")) or {}
    rare = jload(os.path.join(BASE, "data", "opportunity", "rare.json")) or {}
    opp = jload(os.path.join(BASE, "data", "opportunity", "opportunity.json")) or {}
    ev = jload(os.path.join(BASE, "data", "events", "events.json")) or {}

    if integ.get("mode") == "stock_db":
        # 云端正股库：允许 2% 以内的个别停牌/退市/接口空数据，避免把 99% 覆盖误判成黄灯
        ok_n = int(integ.get("checked") or 0)
        fail_n = int(integ.get("fail") or 0)
        day_state = "ok" if ok_n and fail_n <= max(1, int(ok_n * 0.02)) else "warn"
    else:
        day_state = "ok" if integ.get("fail", 1) == 0 and integ.get("checked") else "warn"
    cb_state = cb_integ.get("level", "warn") if cb_integ else ("ok" if cb["ok"] else "warn")
    lvl = (risk or {}).get("level", "OK")
    risk_state = "ok" if lvl == "OK" else ("warn" if lvl in ("L1", "L2", "L6", "L7", "L8", "L9") else "bad")
    alerts = build_alerts(now, integ, cb_integ, risk, sig, etf, index.get("rows") or [])
    if factor and factor.get("ok") == 0:
        alerts.append({"id": "factor_fail", "level": "bad",
                       "text": "复权因子抓取失败（成功 0 只）",
                       "action": "重跑 import_factor_data.py"})
    elif factor and (factor.get("day_check") or {}).get("diff"):
        alerts.append({"id": "factor_diff", "level": "warn",
                       "text": "复权因子与客户端 .day 不一致 %d 只"
                               % factor["day_check"]["diff"],
                       "action": "核对 secid 与不复权口径"})

    bm = ((bt or {}).get("variants") or {}).get("base", {}).get("metrics") or {}
    bt_pass = bool(bm) and bm.get("cagr", 0) >= GATE["annual_return"] \
        and bm.get("max_drawdown", 0) <= GATE["max_drawdown"]
    bt_miss = bool(bm) and not bt_pass
    if bt_miss:
        alerts.append({"id": "bt_miss", "level": "warn",
                       "text": "双低回测未达标：年化 %.2f%% / 回撤 %.2f%%（目标 ≥%.0f%% / ≤%.0f%%）"
                               % (bm["cagr"] * 100, bm["max_drawdown"] * 100,
                                  GATE["annual_return"] * 100, GATE["max_drawdown"] * 100),
                       "action": "不得直接上真钱；先改规则或降低预期，纸面验证"})

    n_done = ((opp or {}).get("redeem") or {}).get("n_done", 0)
    if n_done:
        alerts.append({"id": "redeem_done", "level": "warn",
                       "text": "%d 只转债已满足强赎条件（15/30 日 ≥130%%）" % n_done,
                       "action": "持仓逐一核对强赎公告；已达标的不要新买，公告前换股或卖出"})
    n_pos = ((opp or {}).get("discount") or {}).get("n_pos", 0)
    if n_pos:
        alerts.append({"id": "disc", "level": "info",
                       "text": "转股折价 >1%% 的 %d 只" % n_pos,
                       "action": "折价 >1.5% 才做，注意 T+1 与正股跌价"})
    buys = [s for s in (pat.get("stocks") or []) if s.get("signal") == "买入区"]
    if len(buys) >= 3:
        alerts.append({"id": "pat_buy", "level": "info",
                       "text": "%d 只箱体型个股贴近区间下沿（仅观察）" % len(buys),
                       "action": "回测显示下沿买入无超额收益，只作观察池，不照单下单"})
    n_xx = sum(1 for x in (ev.get("xiaxiu") or []) if x.get("status") == "预计触发")
    if n_xx:
        alerts.append({"id": "xiaxiu", "level": "info",
                       "text": "%d 只转债预计触发下修（公告驱动）" % n_xx,
                       "action": "下修=转股价值抬升，重点看价格 <115 且溢价 >30% 的品种；大股东是否愿意稀释是唯一变量"})
    if len(ev.get("block") or []) >= 3:
        alerts.append({"id": "block", "level": "info",
                       "text": "近 10 日 %d 笔大宗折价 ≥5%%（金额 ≥500 万）" % len(ev["block"]),
                       "action": "大宗折价常是减持通道，不构成买点；只在“折价 + 后续无继续抛售”时观察"})
    near_ipo = [x for x in (ev.get("ipo") or []) if x.get("date", "") <= (now + datetime.timedelta(days=3)).strftime("%Y-%m-%d")]
    if near_ipo:
        alerts.append({"id": "ipo", "level": "info",
                       "text": "3 日内 %d 只新股申购" % len(near_ipo),
                       "action": "打新是纯容量型收益，按账户资格参与，不占用主线资金"})

    return {
        "generated": now.strftime("%Y-%m-%d %H:%M:%S"),
        "today": now.strftime("%Y-%m-%d"),
        "weekday": "周" + "一二三四五六日"[now.weekday()],
        "is_trading": is_trading,
        "next_day": next_day.strftime("%m-%d"),
        "next_rebalance": next_fri.strftime("%m-%d"),
        "stage": "S1 双低纸面 + S0 收尾",
        "capital": ACCOUNT["capital"],
        "data": {
            "day_files": integ.get("checked", 0),
            "day_fail": integ.get("fail", 0),
            "day_warn": integ.get("warn", 0),
            "day_records": sum(d.get("records", 0) for d in integ.get("details", [])),
            "day_last": (integ.get("coverage") or [["—"]])[0][0] if integ.get("coverage") else "—",
            "cb_bonds": cb["bonds"], "cb_rows": cb["rows"], "cb_codes": cb["codes"],
            "cb_first": cb["first"], "cb_last": cb["last"], "cb_redeem": cb["redeem"],
            "cb_delisted": cb["delisted"],
            "day_state": day_state, "cb_state": cb_state,
            "csv_match": (integ.get("csv_compare") or {}).get("matched"),
            "csv_total": (integ.get("csv_compare") or {}).get("total"),
            "csv_diff": (integ.get("csv_compare") or {}).get("diff"),
        },
        "signals": {
            "cb": {"state": "已生成" if sig.get("picks") else "待生成",
                   "picks": len(sig.get("picks") or []),
                   "date": sig.get("date"), "universe": sig.get("universe"),
                   "eligible": sig.get("eligible"), "turnover": sig.get("turnover_vs_prev"),
                   "excluded": sig.get("excluded") or {},
                   "top": (sig.get("picks") or [])[:5],
                   "note": "每日 20:00 更新；双周调仓"},
        },
        "gate": {"passed": gate.get("passed"), "metrics": gate.get("metrics", {}),
                 "checks": gate.get("checks", [])},
        "backtest": {
            "generated": (bt or {}).get("generated"),
            "start": (bt or {}).get("start"), "end": (bt or {}).get("end"),
            "cost": (bt or {}).get("cost_roundtrip"),
            "base": bm,
            "variants": {k: {"metrics": v.get("metrics"), "avg_turnover": v.get("avg_turnover"),
                             "holdings": v.get("avg_holdings"), "rebalances": v.get("rebalances")}
                         for k, v in ((bt or {}).get("variants") or {}).items()},
            "yearly": (bt or {}).get("yearly") or [],
            "pass": bt_pass,
            "target": {"cagr": GATE["annual_return"], "dd": GATE["max_drawdown"]},
        },
        "risk": {"level": lvl, "drawdown": (risk or {}).get("drawdown", 0.0),
                 "alerts": (risk or {}).get("alerts", []), "state": risk_state},
        "gates": [
            {"name": "S0 基建", "desc": "数据 + 回测器 + 风控",
             "pct": 95 if cb["ok"] and adv.get("count") else (85 if cb["ok"] else 45),
             "note": "数据校验 0 失败即过关"},
            {"name": "S1 转债双低", "desc": "回测过硬 + 纸面 3 个月",
             "pct": (100 if bt_pass else (35 if bm else 8)) if sig.get("picks") else 0,
             "note": ("回测 %.1f%% / 回撤 %.1f%%" % (bm.get("cagr", 0) * 100, bm.get("max_drawdown", 0) * 100)
                      if bm else "尚未回测") + " · 门槛 年化≥25% 且回撤≤15%"},
            {"name": "S2 期货 carry", "desc": "第二腿，相关性 ≤0.3", "pct": 0,
             "note": "单策略年化 ≥15%"},
            {"name": "S3 规模容量", "desc": "20 万→35 万+", "pct": 0,
             "note": "放大 2 倍衰减 ≤20%"},
            {"name": "S4 复利稳定", "desc": "年化 25-40%", "pct": 0, "note": "连续 12 个月达标"},
            {"name": "S5 千万路径", "desc": "100→300→1000 万", "pct": 0, "note": "300 万后转型"},
        ],
        "p1": {
            "adv": {k: adv.get(k) for k in ("date", "count", "median", "p10",
                                          "under_5m", "under_10m", "max_single")},
            "etf": {"count": etf.get("count"), "with_nav": etf.get("with_nav"),
                    "discount": (etf.get("discount") or [])[:3],
                    "premium": (etf.get("premium") or [])[:3]},
            "index": index.get("rows") or [],
            "factor": {"ok": factor.get("ok"), "pool": factor.get("pool"),
                       "with_events": factor.get("with_events"),
                       "events": factor.get("total_events"),
                       "latest": factor.get("latest_date"),
                       "level": factor.get("level", "warn"),
                       "checked": (factor.get("day_check") or {}).get("checked"),
                       "diff": (factor.get("day_check") or {}).get("diff")},
        },
        "rare": {
            "updated": rare.get("updated"),
            "put": rare.get("put") or {},
            "maturity": rare.get("maturity") or {},
            "redeem_disc": rare.get("redeem_disc") or {},
            "study": rare.get("study") or {},
        },
        "alerts": alerts,
        "pattern": {
            "updated": pat.get("updated"), "universe": pat.get("universe"),
            "counts": pat.get("counts") or {},
            "changes": pat.get("changes") or {},
            "history_days": pat.get("history_days"),
            "evidence": pat.get("evidence") or {},
            "buy": [s for s in (pat.get("stocks") or []) if s.get("signal") == "买入区"][:12],
            "buy_n": sum(1 for s in (pat.get("stocks") or []) if s.get("signal") == "买入区"),
            "sell_n": sum(1 for s in (pat.get("stocks") or []) if s.get("signal") in ("卖出区", "偏上沿·减仓")),
            "near_buy": [s for s in (pat.get("stocks") or []) if s.get("signal") == "偏下沿·可小仓"][:8],
            "sell": [s for s in (pat.get("stocks") or []) if s.get("signal") in ("卖出区", "偏上沿·减仓")][:10],
            "trend": [s for s in (pat.get("stocks") or []) if s.get("signal") == "趋势向上·持有"][:8],
            "stats": {"window": pstat.get("window"), "from": pstat.get("date_from"),
                      "to": pstat.get("date_to"), "summary": pstat.get("summary") or {},
                      "rows": (pstat.get("rows") or [])[:10]},
        },
        "opportunity": {
            "updated": opp.get("updated"),
            "changes": opp.get("changes") or {},
            "live_bonds": opp.get("live_bonds"),
            "redeem": opp.get("redeem") or {},
            "discount": opp.get("discount") or {},
            "expire": opp.get("expire") or {},
            "pending": [
                ("转债下修博弈", "董事会提议→股东大会通过期间的正股/转债", "缺公告日序列"),
                ("转债发行/上市申购", "新券发行公告到上市首日", "缺发行日历"),
                ("要约收购/吸收合并", "要约价与现价价差异常", "缺公告与要约价"),
                ("指数成分调整", "调样公告到生效日的调入调出", "缺调样名单"),
                ("大宗交易折价", "折价率 >8% 且金额 >500 万", "缺逐笔数据"),
                ("定增破发/配股", "发行价 vs 现价倒挂", "缺发行价"),
                ("打新（网下/北交所）", "中签率 × 首日涨幅", "缺发行日历与资格"),
                ("期货跨期/展期 carry", "近远月价差与仓单", "缺分合约行情"),
                ("国债逆回购季末", "季末/年末资金价格跳升", "缺回购利率"),
                ("分红除权+融券对冲", "股息率 > 融券成本", "缺分红表与券源"),
            ],
            "sources": ev.get("source_status") or [],
        },
        "events": {
            "asof": ev.get("asof"),
            "xiaxiu": (ev.get("xiaxiu") or [])[:8], "xiaxiu_n": ev.get("xiaxiu_count"),
            "yaoyue": (ev.get("yaoyue") or [])[:8], "yaoyue_n": ev.get("yaoyue_count"),
            "merge": (ev.get("merge") or [])[:8], "merge_n": ev.get("merge_count"),
            "block": (ev.get("block") or [])[:8], "block_n": ev.get("block_count"),
            "ipo": (ev.get("ipo") or [])[:8], "ipo_n": ev.get("ipo_count"),
            "carry": (ev.get("carry_top") or [])[:6],
            "repo": ev.get("repo") or {},
            "div_up": (ev.get("div_up") or [])[:8], "div_n": ev.get("div_n"),
            "sources": ev.get("source_status") or [],
        },
        "timeline": TIMELINE,
        "weekly": WEEKLY,
        "tasks": TASKS,
        "alloc": ALLOCATION,
        "gate_cfg": GATE,
    }
