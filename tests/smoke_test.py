# -*- coding: utf-8 -*-
"""
smoke_test.py — 端到端冒烟测试

链路:
  合成债池 -> 双低选券 -> 回测引擎 -> 收益序列落盘 -> 过关判定 -> 风控监控
  真实客户端 .day -> 完整性校验 + 与导出 CSV 比对（可选）
  合成期限结构 -> carry 选腿
全部跑通即 PIPELINE OK。
"""
import datetime
import json
import os
import random
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from quant.loader import read_day, read_header, load_csv_bars
from quant.backtest_engine import Backtester
from quant import gate_report, risk_monitor
from quant.config import REPORT_DIR, CLIENT
from quant.strategies import cb_double_low, futures_carry

FAILS = []


def check(name, cond, detail=""):
    print("  [%s] %s %s" % ("PASS" if cond else "FAIL", name, detail))
    if not cond:
        FAILS.append(name)


def business_days(start, n):
    d = start
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(int(d.strftime("%Y%m%d")))
        d += datetime.timedelta(days=1)
    return out


def synth_cb_pool(rng, dates, n_bonds=24):
    """生成债池快照 + 收盘价序列"""
    codes = ["11%04d" % (3000 + i) for i in range(n_bonds)]
    base = {c: rng.uniform(95, 135) for c in codes}
    premium = {c: rng.uniform(-5, 35) for c in codes}
    snapshots, prices = {}, {c: {} for c in codes}
    for i, d in enumerate(dates):
        pool = []
        for c in codes:
            # 带 alpha 的随机游走：越便宜 + 溢价越低 -> 漂移越强（模拟双低 alpha）
            z = (110 - base[c]) / 15.0 - (premium[c] - 15) / 25.0
            z = max(-1.5, min(2.0, z))
            ret = 0.0022 * z + rng.gauss(0, 0.009)
            base[c] = max(70, base[c] * (1 + ret))
            premium[c] += rng.gauss(0, 0.6)
            prices[c][d] = base[c]
            pool.append({
                "code": c, "price": round(base[c], 2),
                "premium_pct": premium[c],
                "outstanding_yi": rng.choice([1.5, 3, 5, 8, 12]),
                "rating_rank": rng.choice([1, 2, 3, 3, 4]),
                "listed_days": 30 + i,
                "redeem_announced": rng.random() < 0.05,
                "stock_st": rng.random() < 0.03,
            })
        snapshots[d] = pool
    return snapshots, prices


def main():
    rng = random.Random(20261127)
    print("=" * 66)
    print("端到端冒烟测试")
    print("=" * 66)

    # ---------- 1. 双低选券 + 回测 ----------
    dates = business_days(datetime.date(2024, 1, 2), 520)
    snapshots, prices = synth_cb_pool(rng, dates)
    rebal = dates[::10]                     # 双周调仓
    signals = cb_double_low.build_signals(snapshots, rebal)
    check("双低选券产出信号", len(signals) > 0, "%d 次调仓" % len(signals))

    returns = {}
    for i in range(1, len(dates)):
        d0, d1 = dates[i - 1], dates[i]
        returns[d1] = {c: prices[c][d1] / prices[c][d0] - 1 for c in prices}

    bt = Backtester(capital=200000)
    res = bt.run(dates, returns, signals)
    m = bt.metrics(res)
    check("回测跑通", len(res["equity"]) == len(dates), "净值 %d 点" % len(res["equity"]))
    print("        年化 %.2f%% | Sharpe %.2f | 回撤 %.2f%% | 月胜率 %.1f%% | 成本 %.0f 元"
          % (m["annual_return"] * 100, m["sharpe"], m["max_drawdown"] * 100,
             m["monthly_win"] * 100, m["cost_total"]))

    # ---------- 2. 收益序列落盘 + 过关判定 ----------
    os.makedirs(REPORT_DIR, exist_ok=True)
    ret_csv = os.path.join(REPORT_DIR, "smoke_cb_returns.csv")
    with open(ret_csv, "w", encoding="utf-8") as f:
        f.write("date,ret\n")
        for d, r in zip(res["dates"][1:], res["returns"]):
            f.write("%d,%.8f\n" % (d, r))
    check("收益序列落盘", os.path.exists(ret_csv) and os.path.getsize(ret_csv) > 100)

    dates2, rets2 = gate_report.load_returns(ret_csv)
    m2 = gate_report.metrics_from_returns(dates2, rets2, 200000)
    checks = gate_report.evaluate(m2, capacity_multiple=6.0, cost_ratio=0.18)
    print(gate_report.render("冒烟样本（随机合成，预期被拒绝）", m2, checks))
    check("过关判定能拒绝无 alpha 样本", not all(c["pass"] for c in checks),
          "%d/%d 项达标" % (sum(1 for c in checks if c["pass"]), len(checks)))

    # 植入确定 alpha 的收益序列，验证判定能放行
    planted = os.path.join(REPORT_DIR, "smoke_planted_returns.csv")
    with open(planted, "w", encoding="utf-8") as f:
        f.write("date,ret\n")
        for d in dates[1:]:
            f.write("%d,%.8f\n" % (d, 0.0016 + rng.gauss(0, 0.006)))
    d3, r3 = gate_report.load_returns(planted)
    m3 = gate_report.metrics_from_returns(d3, r3, 200000)
    c3 = gate_report.evaluate(m3, capacity_multiple=8.0, cost_ratio=0.12)
    print(gate_report.render("植入 alpha 样本（预期放行）", m3, c3))
    check("过关判定能放行达标样本", all(c["pass"] for c in c3),
          "%d/%d 项达标" % (sum(1 for c in c3 if c["pass"]), len(c3)))

    # ---------- 3. 风控监控 ----------
    positions = {}
    for c, w in (signals[rebal[-1]] or {}).items():
        positions[c] = {"weight": w, "adv_ratio": 0.05}
    pf_path = os.path.join(REPORT_DIR, "portfolio.json")
    with open(pf_path, "w", encoding="utf-8") as f:
        json.dump({"equity": res["equity"], "positions": positions,
                   "strategies": {"cb": res["returns"][-120:]}, "leverage": 1.0},
                  f, ensure_ascii=False)
    check("组合快照落盘", os.path.exists(pf_path))
    rr = risk_monitor.evaluate(res["equity"], positions,
                               {"cb": res["returns"][-120:]}, leverage=1.0)
    print(risk_monitor.render("冒烟组合", rr))
    check("风控监控产出告警结构", "alerts" in rr and rr["level"] in ("OK", "L2", "L3", "L4", "L5"))

    # 强制触发：构造 -35% 净值
    bad_eq = [1.0] * 10 + [0.9] * 5 + [0.66]
    rr2 = risk_monitor.evaluate(bad_eq, {"X": {"weight": 0.2, "adv_ratio": 0.2}}, leverage=1.8)
    check("风控能抓到强回撤/超配/杠杆", rr2["level"] == "L5" and len(rr2["alerts"]) >= 3,
          "级别 %s / %d 条" % (rr2["level"], len(rr2["alerts"])))

    # ---------- 4. 真实客户端数据 ----------
    day_dir = CLIENT["day_dir"]
    if os.path.isdir(day_dir):
        files = sorted(f for f in os.listdir(day_dir) if f.endswith(".day"))[:30]
        ok_cnt = 0
        for fn in files:
            p = os.path.join(day_dir, fn)
            meta = read_header(p)
            bars = read_day(p)
            if bars and 10 <= meta["nfields"] <= 80:
                ok_cnt += 1
        check("客户端 .day 可解析", ok_cnt >= max(1, int(len(files) * 0.8)),
              "%d/%d 文件" % (ok_cnt, len(files)))
        b = read_day(os.path.join(day_dir, "600000.day"))
        check("600000 末根结构合法", b and b[-1].low <= b[-1].close <= b[-1].high,
              "末根 %s C=%.2f" % (b[-1].date, b[-1].close) if b else "无数据")
    else:
        print("  [SKIP] 客户端目录不存在: %s" % day_dir)

    csv_path = os.environ.get("SAMPLE_DAY_CSV", "")
    if csv_path and os.path.exists(csv_path):
        bars = load_csv_bars(csv_path)
        check("导出 CSV 可读", len(bars) > 1000, "%d 行" % len(bars))
    else:
        print("  [SKIP] 导出 CSV 不在")

    # ---------- 5. 期货期限结构 ----------
    rows = [
        {"symbol": "RB", "near": 3300, "far": 3520, "days": 120, "margin": 0.13, "vol": 0.22},
        {"symbol": "I", "near": 780, "far": 745, "days": 120, "margin": 0.15, "vol": 0.30},
        {"symbol": "CU", "near": 71000, "far": 71600, "days": 120, "margin": 0.12, "vol": 0.18},
        {"symbol": "TA", "near": 5200, "far": 5050, "days": 120, "margin": 0.10, "vol": 0.25},
    ]
    sig = futures_carry.select(rows)
    check("期限结构选腿", len(sig) >= 2, str({k: round(v, 2) for k, v in sig.items()}))

    # ---------- 6. 成本模型 ----------
    from quant.cost_model import round_trip_cost, breakeven_bp
    pct, amt = round_trip_cost(15000, adv=5e7, sigma_daily=0.02)
    check("成本模型可用", 0.0005 < pct < 0.02,
          "往返 %.1f bp / 1.5 万约 %.0f 元" % (pct * 10000, amt))

    print("=" * 66)
    if FAILS:
        print("FAILED: %s" % ", ".join(FAILS))
        return 1
    print("PIPELINE OK — 4 个脚本闭环全部跑通")
    return 0


if __name__ == "__main__":
    sys.exit(main())
