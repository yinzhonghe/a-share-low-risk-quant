# -*- coding: utf-8 -*-
"""
risk_monitor.py — 盘中/盘后风控监控

用法:
  python -m quant.risk_monitor --portfolio reports/portfolio.json
  python -m quant.risk_monitor --equity reports/equity.csv --name 组合

portfolio.json 结构:
  {"equity": [1.0, 1.01, ...],
   "positions": {"113001": {"weight": 0.12, "adv_ratio": 0.03}},
   "strategies": {"cb": [0.01, -0.002, ...], "futures": [...]},
   "leverage": 1.2}

触发项（阈值见 config.ACCOUNT）:
  L1 单日亏损 >= 3%             -> 当日停机
  L2 回撤 >= 8%                 -> 黄灯，仓位减半预警
  L3 回撤 >= 12%                -> 组合减半
  L4 回撤 >= 15%（单策略）       -> 策略暂停
  L5 回撤 >= 30%                -> 全部停手，回炉重做
  L6 单券权重 > 15%             -> 超配
  L7 仓位占 ADV > 10%           -> 容量不足
  L8 杠杆 > 1.5                 -> 超杠杆
  L9 策略间相关系数 > 0.3        -> 分散失效
"""
import argparse
import csv
import json
import os
import statistics
import sys

from .config import ACCOUNT, REPORT_DIR


def max_dd(equity):
    peak, mdd = -1e18, 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, 1 - v / peak)
    return mdd


def corr(a, b):
    n = min(len(a), len(b))
    if n < 20:
        return 0.0
    a, b = a[-n:], b[-n:]
    try:
        return statistics.correlation(a, b)
    except Exception:
        return 0.0


SEVERITY = {"OK": 0, "L9": 1, "L8": 2, "L7": 3, "L6": 4, "L2": 5,
            "L1": 6, "L3": 7, "L4": 8, "L5": 9}


def evaluate(equity, positions=None, strategies=None, leverage=1.0, acct=None):
    cfg = dict(ACCOUNT, **(acct or {}))
    alerts = []

    def add(level, code, msg):
        alerts.append({"level": level, "code": code, "msg": msg})

    # 单日
    if len(equity) >= 2:
        dr = equity[-1] / equity[-2] - 1
        if dr <= -cfg["daily_loss_stop"]:
            add("L1", "DAILY_STOP", "单日 %.2f%% 触及 %.0f%% 停机线" % (dr * 100, cfg["daily_loss_stop"] * 100))

    # 回撤阶梯
    dd = max_dd(equity)
    if dd >= cfg["death_line"]:
        add("L5", "KILL", "回撤 %.2f%% >= 30%%，全部停手" % (dd * 100))
    elif dd >= cfg["max_drawdown"]:
        add("L4", "PAUSE", "回撤 %.2f%% >= 15%%，单策略暂停" % (dd * 100))
    elif dd >= cfg["combo_max_drawdown"]:
        add("L3", "HALF", "回撤 %.2f%% >= 12%%，组合减半" % (dd * 100))
    elif dd >= 0.08:
        add("L2", "WARN", "回撤 %.2f%% >= 8%%，黄灯" % (dd * 100))

    # 持仓集中度 / 容量
    for code, p in (positions or {}).items():
        w = p.get("weight", 0.0)
        if w > 0.15:
            add("L6", code, "单券权重 %.1f%% > 15%%" % (w * 100))
        ar = p.get("adv_ratio", 0.0)
        if ar > 0.10:
            add("L7", code, "占 ADV %.1f%% > 10%%，容量不足" % (ar * 100))

    if leverage > cfg["max_leverage"]:
        add("L8", "LEVERAGE", "杠杆 %.2f > %.1f" % (leverage, cfg["max_leverage"]))

    # 策略相关性
    names = list((strategies or {}).keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            c = corr(strategies[names[i]], strategies[names[j]])
            if c > 0.30:
                add("L9", "%s~%s" % (names[i], names[j]),
                    "相关系数 %.2f > 0.30，分散失效" % c)

    level = "OK"
    for a in alerts:
        if SEVERITY.get(a["level"], 0) > SEVERITY.get(level, 0):
            level = a["level"]
    return {"drawdown": dd, "alerts": alerts, "level": level}


def render(name, res):
    lines = ["=" * 58, "风控监控: %s" % name, "-" * 58,
             "当前回撤 %.2f%% | 最高级别 %s" % (res["drawdown"] * 100, res["level"])]
    if not res["alerts"]:
        lines.append("无告警，运行正常")
    for a in res["alerts"]:
        lines.append("  [%s] %-14s %s" % (a["level"], a["code"], a["msg"]))
    lines.append("=" * 58)
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--portfolio", default=None)
    ap.add_argument("--equity", default=None, help="CSV: date,equity")
    ap.add_argument("--name", default="组合")
    ap.add_argument("--json", default=None)
    args = ap.parse_args(argv)

    equity, positions, strategies, lev = [], {}, {}, 1.0
    if args.portfolio:
        with open(args.portfolio, "r", encoding="utf-8") as f:
            pf = json.load(f)
        equity = [float(x) for x in pf.get("equity", [])]
        positions = pf.get("positions", {})
        strategies = pf.get("strategies", {})
        lev = float(pf.get("leverage", 1.0))
    elif args.equity:
        with open(args.equity, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    equity.append(float(row["equity"]))
                except (KeyError, ValueError):
                    continue
    else:
        print("[error] 需要 --portfolio 或 --equity")
        return 2

    if not equity:
        print("[error] 无净值序列")
        return 2

    res = evaluate(equity, positions, strategies, lev)
    print(render(args.name, res))
    out = args.json or os.path.join(REPORT_DIR, "risk_%s.json" % args.name)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print("明细已写入 %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
