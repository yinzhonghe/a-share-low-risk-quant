# -*- coding: utf-8 -*-
"""
gate_report.py — 过关判定（关卡是否放行）

用法:
  python -m quant.gate_report --returns reports/cb_returns.csv --name 可转债双低
  python -m quant.gate_report --returns ... --json reports/gate.json

判定项（config.GATE）:
  费后年化 >= 25% | Sharpe >= 1.2 | 最大回撤 <= 15% | 月度胜率 >= 55%
  成本占比 <= 30% | 样本 >= 2 年 | 容量 >= 目标资金 x5
"""
import argparse
import csv
import json
import os
import sys

from .config import GATE, REPORT_DIR, ACCOUNT
from .backtest_engine import (annualized_return, max_drawdown, sharpe_ratio,
                              sortino_ratio, monthly_table, daily_returns, calmar_ratio)


def load_returns(path):
    dates, rets = [], []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                dates.append(int(row["date"]))
                rets.append(float(row["ret"]))
            except (KeyError, ValueError):
                continue
    return dates, rets


def metrics_from_returns(dates, rets, start_capital=1.0):
    equity = [start_capital]
    for r in rets:
        equity.append(equity[-1] * (1 + r))
    n = len(rets)
    ann = annualized_return(equity, n)
    mdd, mdd_i = max_drawdown(equity)
    sharpe = sharpe_ratio(rets)
    mtab = monthly_table([dates[0]] + list(dates), rets) if dates else []
    win = (sum(1 for _, r in mtab if r > 0) / len(mtab)) if mtab else 0.0
    return {
        "days": n,
        "years": n / 252.0,
        "total_return": equity[-1] / equity[0] - 1,
        "annual_return": ann,
        "sharpe": sharpe,
        "sortino": sortino_ratio(rets),
        "max_drawdown": mdd,
        "calmar": calmar_ratio(ann, mdd),
        "monthly_win": win,
        "months": len(mtab),
    }


def evaluate(m, gate=None, capital=None, capacity_multiple=None, cost_ratio=None):
    """逐项判定，返回 [(项目, 实际, 门槛, 是否通过)]"""
    g = gate or GATE
    cap = capital or ACCOUNT["capital"]
    checks = []

    def add(name, actual, threshold, ok, fmt="%.4f"):
        checks.append({"item": name, "actual": actual, "threshold": threshold,
                       "pass": bool(ok), "fmt": fmt})

    add("费后年化", m["annual_return"], g["annual_return"],
        m["annual_return"] >= g["annual_return"])
    add("Sharpe", m["sharpe"], g["sharpe"], m["sharpe"] >= g["sharpe"], "%.2f")
    add("最大回撤", m["max_drawdown"], g["max_drawdown"],
        m["max_drawdown"] <= g["max_drawdown"])
    add("月度胜率", m["monthly_win"], g["monthly_win"],
        m["monthly_win"] >= g["monthly_win"], "%.1f%%")
    add("样本年限", m["years"], g["min_years"], m["years"] >= g["min_years"], "%.1f 年")
    if cost_ratio is not None:
        add("成本占比", cost_ratio, g["cost_ratio"], cost_ratio <= g["cost_ratio"], "%.1f%%")
    if capacity_multiple is not None:
        add("容量倍数", capacity_multiple, g["capacity_multiple"],
            capacity_multiple >= g["capacity_multiple"], "%.1f x")
    return checks


def render(name, m, checks):
    lines = []
    lines.append("=" * 62)
    lines.append("过关判定: %s" % name)
    lines.append("-" * 62)
    lines.append("交易日 %d 天 / %.2f 年 | 累计 %.2f%% | 年化 %.2f%%"
                 % (m["days"], m["years"], m["total_return"] * 100, m["annual_return"] * 100))
    lines.append("Sharpe %.2f | Sortino %.2f | 回撤 %.2f%% | Calmar %.2f | 月胜率 %.1f%%"
                 % (m["sharpe"], m["sortino"], m["max_drawdown"] * 100,
                    m["calmar"], m["monthly_win"] * 100))
    lines.append("-" * 62)
    for c in checks:
        mark = "PASS" if c["pass"] else "FAIL"
        if c["fmt"] == "%.1f%%":
            a, t = c["actual"] * 100, c["threshold"] * 100
        elif c["fmt"] == "%.1f 年":
            a, t = c["actual"], c["threshold"]
        elif c["fmt"] == "%.1f x":
            a, t = c["actual"], c["threshold"]
        elif c["fmt"] == "%.2f":
            a, t = c["actual"], c["threshold"]
        else:
            a, t = c["actual"] * 100, c["threshold"] * 100
        unit = "%" if c["fmt"].endswith("%%") else ("" if c["fmt"] in ("%.2f", "%.1f 年", "%.1f x") else "%")
        lines.append("  [%s] %-8s 实际 %8.2f%s  门槛 %8.2f%s"
                     % (mark, c["item"], a, unit, t, unit))
    passed = sum(1 for c in checks if c["pass"])
    lines.append("-" * 62)
    lines.append("结论: %d/%d 项达标 -> %s"
                 % (passed, len(checks), "放行，可加仓" if passed == len(checks) else "不放行"))
    lines.append("=" * 62)
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--returns", required=True, help="日收益 CSV: date,ret")
    ap.add_argument("--name", default="策略")
    ap.add_argument("--capital", type=float, default=ACCOUNT["capital"])
    ap.add_argument("--capacity", type=float, default=None, help="容量倍数")
    ap.add_argument("--cost-ratio", type=float, default=None)
    ap.add_argument("--json", default=None, help="输出 JSON 路径")
    args = ap.parse_args(argv)

    if not os.path.exists(args.returns):
        print("[error] 找不到 %s" % args.returns)
        return 2
    dates, rets = load_returns(args.returns)
    if len(rets) < 20:
        print("[error] 样本不足 20 天")
        return 2

    m = metrics_from_returns(dates, rets, args.capital)
    checks = evaluate(m, capital=args.capital, capacity_multiple=args.capacity,
                      cost_ratio=args.cost_ratio)
    text = render(args.name, m, checks)
    print(text)

    out = args.json or os.path.join(REPORT_DIR, "gate_%s.json" % args.name)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"name": args.name, "metrics": m, "checks": checks,
                   "passed": all(c["pass"] for c in checks)}, f,
                  ensure_ascii=False, indent=2)
    print("明细已写入 %s" % out)
    return 0 if all(c["pass"] for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
