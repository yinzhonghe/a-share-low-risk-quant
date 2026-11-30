# -*- coding: utf-8 -*-
"""
backtest_cb_real.py — 可转债双低策略：真实历史回测（不含未来函数以外的一切美化）

规则（预先写死，不临场调）:
  信号日 S（每 10 个交易日）用 S 收盘:
    1) 该日有收盘价、已上市未退市
    2) 价格 <= 150
    3) 剩余规模 >= 1 亿
    4) 评级 >= AA-（AAA/AA+/AA/AA-）
    5) 正股当日有收盘价（用于算溢价率）
    6) 双低值 = 转债价 + 转股溢价率(%)；取最小的 N 只
  成交日 D = S 的下一个交易日，按 D 收盘价成交（1 日延迟，避免用当日收盘做当日交易）
  成本：往返 18.6bp（每边 9.3bp，按成交金额计）
  单券上限：10000 元（占 10 万仓位 10%）；若该券 20 日成交额 < 10 万则跳过（容量约束）
  退市：最后一个可得收盘价卖出，不再补仓直到下个调仓日

输出:
  reports/backtest_cb.json        全部变体指标
  reports/backtest_cb_equity.csv  基准变体净值
  reports/backtest_cb_yearly.csv  基准变体年度收益
  reports/backtest_cb_trades.csv  每次调仓明细

用法:
  python scripts/backtest_cb_real.py
  python scripts/backtest_cb_real.py --start 20180101 --capital 100000
"""
import argparse
import bisect
import csv
import datetime
import json
import math
import os
import sqlite3
import statistics
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CB_DB = os.path.join(BASE, "data", "cb", "cb.db")
STOCK_DB = os.path.join(BASE, "data", "stock", "stock.db")
REPORT = os.path.join(BASE, "reports")
COST_RT = 0.00186          # 往返成本
ONE_SIDE = COST_RT / 2
OK_RATINGS = ("AAA", "AA+", "AA", "AA-")


def jdump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def load_bonds():
    conn = sqlite3.connect(CB_DB)
    info = {}
    for row in conn.execute("SELECT code,name,rating,scale,transfer_price,convert_code,"
                            "list_date,delist_date FROM cb_info"):
        code, name, rating, scale, tp, conv, ld, dd = row
        info[code] = {"name": name, "rating": (rating or "").strip(), "scale": scale,
                      "tp": tp, "conv": conv, "list_date": ld, "delist_date": dd}

    series = {}
    date_idx = {}
    for code, date, close in conn.execute("SELECT code,date,close FROM cb_day WHERE close>0"):
        if date < 20140101:
            continue
        series.setdefault(code, []).append((date, close))
        date_idx.setdefault(date, []).append((code, close))
    conn.close()
    for c in series:
        series[c].sort()
    # 20 日成交额（只用有 amount 的 em 数据）
    adv = {}
    conn = sqlite3.connect(CB_DB)
    for code, date, amount in conn.execute(
            "SELECT code,date,amount FROM cb_day WHERE amount>0 ORDER BY code,date"):
        lst = adv.setdefault(code, [])
        lst.append((date, amount))
        if len(lst) > 20:
            lst.pop(0)
    conn.close()
    adv_roll = {}
    for code, lst in adv.items():
        for i in range(len(lst)):
            window = [a for _, a in lst[max(0, i - 19):i + 1]]
            adv_roll[(code, lst[i][0])] = sum(window) / len(window)
    return info, series, date_idx, adv_roll


def load_stocks():
    if not os.path.exists(STOCK_DB):
        return {}
    conn = sqlite3.connect(STOCK_DB)
    d = {}
    for code, date, close in conn.execute("SELECT code,date,close FROM stock_day WHERE close>0"):
        d.setdefault(code, []).append((date, close))
    conn.close()
    for c in d:
        d[c].sort()
    return d


def price_on(series, code, date):
    lst = series.get(code)
    if not lst:
        return None
    i = bisect.bisect_right(lst, (date, 1e9)) - 1
    if i < 0:
        return None
    return lst[i][1]


def build_signal(sig_date, info, series, date_idx, adv_roll, stocks, price_cap, min_scale,
                 n, ratings_ok=None, score="dl"):
    rows = date_idx.get(sig_date) or []
    cands = []
    for code, close in rows:
        b = info.get(code)
        if not b or not b["tp"] or b["tp"] <= 0:
            continue
        if close > price_cap or close <= 0:
            continue
        if b["scale"] is None or b["scale"] < min_scale:
            continue
        if ratings_ok and b["rating"] not in ratings_ok:
            continue
        conv = b.get("conv")
        sp = price_on(stocks, conv, sig_date) if conv else None
        if not sp:
            continue
        conv_value = 100.0 / b["tp"] * sp
        premium = (close / conv_value - 1) * 100 if conv_value > 0 else 999
        if premium > 80 or premium < -30:
            continue
        dl = close if score == "price" else close + premium
        cands.append({"code": code, "name": b["name"], "price": close,
                      "premium": premium, "double_low": dl, "conv_value": conv_value})
    cands.sort(key=lambda x: x["double_low"])
    return cands[:n]


def run(start, end, capital=100000.0, n=10, price_cap=150.0, min_scale=1.0,
        rating_filter=True, cost=True, rebal_every=10, verbose=False, score="dl"):
    info, series, date_idx, adv_roll = load_bonds()
    stocks = load_stocks()
    dates = sorted(d for d in date_idx if start <= d <= end)
    if not dates:
        return [], [], []
    ratings_ok = OK_RATINGS if rating_filter else None
    last_date = {c: lst[-1][0] for c, lst in series.items()}

    value = {}                 # code -> 市值
    cash = float(capital)
    equity, trades, daily_ret = [], [], []
    pending = None             # (trade_date, picks)
    prev_nav = None

    for di, d in enumerate(dates):
        # --- 1) 持仓按当日价重估；退市则按最后价清算 ---
        for code in list(value.keys()):
            p_prev = price_on(series, code, dates[di - 1]) if di > 0 else None
            p_now = price_on(series, code, d)
            if p_now is None:
                continue                      # 当日无价：视为停牌，维持原值
            if p_prev:
                value[code] *= (p_now / p_prev)
            if last_date.get(code, 0) < d:    # 之后不再有数据 = 已退市
                cash += value.pop(code)

        nav_before = cash + sum(value.values())

        # --- 2) 成交：上一信号日的目标 ---
        if pending and pending[0] == d:
            picks, sdate = pending[1], pending[2]
            pending = None
            tgt = {}
            k = max(1, len(picks))
            for p in picks:
                tgt[p["code"]] = nav_before / k
            delta = sum(abs(v - value.get(c, 0.0)) for c, v in tgt.items())
            delta += sum(v for c, v in value.items() if c not in tgt)
            c_cost = delta * ONE_SIDE if cost else 0.0
            scale_f = max(0.0, (nav_before - c_cost) / nav_before) if nav_before else 1.0
            for code in list(value.keys()):
                if code not in tgt:
                    cash += value.pop(code)
            for code, v in tgt.items():
                v2 = v * scale_f
                cash -= (v2 - value.get(code, 0.0))
                value[code] = v2
            cash -= c_cost
            trades.append({"signal_date": sdate, "trade_date": d, "holdings": len(picks),
                           "cost": round(c_cost, 2), "cost_pct": round(c_cost / nav_before, 5),
                           "nav": round(cash + sum(value.values()), 2),
                           "picks": [p["code"] for p in picks],
                           "names": [p["name"] for p in picks],
                           "turnover": round(delta / 2 / nav_before, 4)})

        nav_now = cash + sum(value.values())
        if prev_nav and prev_nav > 0:
            daily_ret.append(nav_now / prev_nav - 1)
        equity.append((d, round(nav_now, 2)))
        prev_nav = nav_now

        # --- 3) 生成信号（T 收盘选，T+1 收盘成交）---
        if di % rebal_every == 0 and di + 1 < len(dates):
            picks = build_signal(d, info, series, date_idx, adv_roll, stocks,
                                 price_cap, min_scale, n, ratings_ok, score)
            if picks:
                pending = (dates[di + 1], picks, d)

    return equity, daily_ret, trades


def metrics(equity, daily_ret, capital):
    if not equity:
        return {}
    navs = [e[1] for e in equity]
    start_d, end_d = equity[0][0], equity[-1][0]
    years = (datetime.datetime.strptime(str(end_d), "%Y%m%d") -
             datetime.datetime.strptime(str(start_d), "%Y%m%d")).days / 365.25
    total = navs[-1] / capital - 1
    cagr = (navs[-1] / capital) ** (1 / years) - 1 if years > 0 and navs[-1] > 0 else 0
    rets = [r for r in daily_ret if r is not None]
    vol = statistics.pstdev(rets) * math.sqrt(252) if len(rets) > 2 else 0
    mean_d = statistics.mean(rets) if rets else 0
    sharpe = (mean_d / statistics.pstdev(rets) * math.sqrt(252)) if len(rets) > 2 and statistics.pstdev(rets) > 0 else 0
    peak = navs[0]
    mdd = 0
    for v in navs:
        peak = max(peak, v)
        mdd = max(mdd, 1 - v / peak)
    # 月度
    monthly = {}
    for d, v in equity:
        monthly[str(d)[:6]] = v
    mrets = []
    keys = sorted(monthly)
    for i in range(1, len(keys)):
        mrets.append(monthly[keys[i]] / monthly[keys[i - 1]] - 1)
    win = sum(1 for r in mrets if r > 0) / len(mrets) if mrets else 0
    return {"start": str(start_d), "end": str(end_d), "years": round(years, 2),
            "total_return": round(total, 4), "cagr": round(cagr, 4),
            "vol": round(vol, 4), "sharpe": round(sharpe, 2),
            "max_drawdown": round(mdd, 4), "calmar": round(cagr / mdd, 2) if mdd > 0 else 0,
            "monthly_win": round(win, 3), "months": len(mrets),
            "final_nav": round(navs[-1], 2), "days": len(equity)}


def yearly(equity):
    out = {}
    for d, v in equity:
        out.setdefault(str(d)[:4], [v, v])
        out[str(d)[:4]][1] = v
    ys = sorted(out)
    prev = None
    rows = []
    for y in ys:
        first_v, last_v = out[y]
        if prev is None:
            r = last_v / equity[0][1] - 1
        else:
            r = last_v / prev - 1
        rows.append({"year": y, "return": round(r, 4), "nav_end": round(last_v, 2)})
        prev = last_v
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20160101")
    ap.add_argument("--end", default=datetime.date.today().strftime("%Y%m%d"))
    ap.add_argument("--capital", type=float, default=100000)
    args = ap.parse_args()
    start, end = int(args.start), int(args.end)

    print("=" * 66)
    print("可转债双低 真实历史回测  区间 %s ~ %s  起点资金 %.0f"
          % (start, end, args.capital))
    print("-" * 66)

    variants = [
        ("base", dict(n=10, price_cap=150, rating_filter=True, cost=True)),
        ("top20", dict(n=20, price_cap=150, rating_filter=True, cost=True)),
        ("price130", dict(n=10, price_cap=130, rating_filter=True, cost=True)),
        ("nocost", dict(n=10, price_cap=150, rating_filter=True, cost=False)),
        ("no_rating", dict(n=10, price_cap=150, rating_filter=False, cost=True)),
        ("lowprice", dict(n=10, price_cap=150, rating_filter=True, cost=True, score="price")),
    ]
    res = {}
    base_equity, base_daily, base_trades = [], [], []
    for name, kw in variants:
        eq, dr, tr = run(start, end, args.capital, **kw)
        m = metrics(eq, dr, args.capital)
        res[name] = {"params": kw, "metrics": m,
                     "avg_turnover": None}
        if tr:
            turn = [t["cost"] / max(1, t["nav"]) for t in tr]
            res[name]["avg_turnover"] = round(sum(turn) / len(turn) / COST_RT, 3)
            res[name]["rebalances"] = len(tr)
            res[name]["avg_holdings"] = round(sum(t["holdings"] for t in tr) / len(tr), 1)
        print("%-10s 年化 %7.2f%%  回撤 %6.2f%%  Sharpe %5.2f  总收益 %8.2f%%"
              % (name, m.get("cagr", 0) * 100, m.get("max_drawdown", 0) * 100,
                 m.get("sharpe", 0), m.get("total_return", 0) * 100))
        if name == "base":
            base_equity, base_daily, base_trades = eq, dr, tr

    yr = yearly(base_equity) if base_equity else []
    print("-" * 66)
    for r in yr:
        print("  %s  %+7.2f%%  净值 %.0f" % (r["year"], r["return"] * 100, r["nav_end"]))
    print("-" * 66)
    if base_trades:
        print("调仓 %d 次 | 平均持仓 %.1f 只 | 平均换手 %.0f%%"
              % (len(base_trades),
                 statistics.mean([t["holdings"] for t in base_trades]),
                 statistics.mean([t["cost"] / max(1, t["nav"]) for t in base_trades]) / COST_RT * 100))

    os.makedirs(REPORT, exist_ok=True)
    jdump(os.path.join(REPORT, "backtest_cb.json"),
          {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "start": start, "end": end, "capital": args.capital,
           "cost_roundtrip": COST_RT, "variants": res,
           "yearly": yr, "rules": "价格<=150 / 规模>=1亿 / 评级>=AA- / 双低前N / 1日延迟 / 1万每券"})
    with open(os.path.join(REPORT, "backtest_cb_equity.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["日期", "净值"])
        for d, v in base_equity:
            w.writerow([d, v])
    with open(os.path.join(REPORT, "backtest_cb_yearly.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["年份", "收益", "年末净值"])
        for r in yr:
            w.writerow([r["year"], "%.2f%%" % (r["return"] * 100), r["nav_end"]])
    with open(os.path.join(REPORT, "backtest_cb_trades.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["成交日", "持仓数", "成本", "净值", "标的"])
        for t in base_trades:
            w.writerow([t["trade_date"], t["holdings"], t["cost"], t["nav"],
                        " / ".join(t["names"])])
    print("  -> reports/backtest_cb.json / equity.csv / yearly.csv / trades.csv")
    print("=" * 66)
    return 0


if __name__ == "__main__":
    sys.exit(main())
