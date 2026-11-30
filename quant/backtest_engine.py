# -*- coding: utf-8 -*-
"""backtest_engine.py — 组合级日频回测骨架（纯标准库，可直接跑）

用法:
    bt = Backtester(capital=200000)
    result = bt.run(dates, returns, weight_signals, adv=None, sigma=0.02)
    metrics = bt.metrics(result)
"""
import math
import statistics

from .config import COST
from .cost_model import round_trip_cost


# ---------------- 基础指标 ----------------
def max_drawdown(equity):
    peak, mdd, mdd_at = -1e18, 0.0, None
    for i, v in enumerate(equity):
        peak = max(peak, v)
        if peak > 0:
            dd = 1 - v / peak
            if dd > mdd:
                mdd, mdd_at = dd, i
    return mdd, mdd_at


def daily_returns(equity):
    out = []
    for i in range(1, len(equity)):
        prev = equity[i - 1]
        out.append((equity[i] / prev - 1.0) if prev else 0.0)
    return out


def annualized_return(equity, n_days):
    if n_days <= 0 or equity[0] <= 0:
        return 0.0
    years = n_days / 252.0
    if years <= 0:
        return 0.0
    total = equity[-1] / equity[0]
    if total <= 0:
        return -1.0
    return total ** (1.0 / years) - 1.0


def sharpe_ratio(rets, rf=0.0):
    if len(rets) < 2:
        return 0.0
    mu = statistics.mean(rets)
    sd = statistics.pstdev(rets)
    if sd == 0:
        return 0.0
    return (mu - rf / 252.0) / sd * math.sqrt(252)


def sortino_ratio(rets, rf=0.0):
    if len(rets) < 2:
        return 0.0
    mu = statistics.mean(rets)
    downside = [r for r in rets if r < 0]
    if not downside:
        return float("inf")
    dd = math.sqrt(sum(r * r for r in downside) / len(downside))
    if dd == 0:
        return 0.0
    return (mu - rf / 252.0) / dd * math.sqrt(252)


def calmar_ratio(annual, mdd):
    return annual / mdd if mdd > 0 else float("inf")


def monthly_table(dates, rets):
    """按年月聚合月收益 -> [(yyyymm, ret)]"""
    buckets = {}
    order = []
    for d, r in zip(dates[1:], rets):
        k = d // 100
        if k not in buckets:
            buckets[k] = []
            order.append(k)
        buckets[k].append(r)
    out = []
    for k in order:
        acc = 1.0
        for r in buckets[k]:
            acc *= (1 + r)
        out.append((k, acc - 1))
    return out


class Backtester(object):
    def __init__(self, capital=200000, cost=None, sigma=0.02, adv=1e8):
        self.capital = float(capital)
        self.cost = cost or COST
        self.sigma = sigma
        self.adv = adv

    def run(self, dates, returns, weight_signals, adv_map=None, sigma=0.02):
        """
        dates: 升序交易日 [20260105, ...]
        returns: {date: {code: daily_return}}
        weight_signals: {date: {code: weight}}，只在该日调仓
        adv_map: {code: 日均成交额}，缺省用 self.adv
        """
        equity = [self.capital]
        w_old = {}
        gross_profit = 0.0
        total_cost = 0.0
        cost_days = []

        for i in range(1, len(dates)):
            d = dates[i]
            if d in weight_signals:
                # 调仓：只算换手部分
                w_new = weight_signals[d]
                codes = set(w_old) | set(w_new)
                turnover = 0.5 * sum(abs(w_new.get(c, 0.0) - w_old.get(c, 0.0)) for c in codes)
                notional = turnover * equity[-1] * 2  # 双边成交额
                adv = self.adv
                if adv_map:
                    vals = [adv_map[c] for c in codes if c in adv_map]
                    adv = statistics.mean(vals) if vals else self.adv
                pct, _ = round_trip_cost(max(notional, 1.0), adv, sigma, self.cost)
                c = pct * notional
                total_cost += c
                cost_days.append((d, c, turnover))
                gross_profit += c          # 成本视作毛收益扣减，用于成本占比
                w_old = dict(w_new)
                equity[-1] = equity[-1] - c

            r = returns.get(d, {})
            pnl = sum(w_old.get(code, 0.0) * r.get(code, 0.0) for code in w_old)
            equity.append(equity[-1] * (1 + pnl))

        rets = daily_returns(equity)
        return {
            "dates": dates,
            "equity": equity,
            "returns": rets,
            "cost_total": total_cost,
            "cost_days": cost_days,
            "turnover_events": len(cost_days),
        }

    def metrics(self, result, rf=0.0):
        equity = result["equity"]
        rets = result["returns"]
        n = len(equity) - 1
        ann = annualized_return(equity, n)
        mdd, mdd_idx = max_drawdown(equity)
        sharpe = sharpe_ratio(rets, rf)
        sortino = sortino_ratio(rets, rf)
        mtab = monthly_table(result["dates"], rets)
        win = (sum(1 for _, r in mtab if r > 0) / len(mtab)) if mtab else 0.0
        total_ret = equity[-1] / equity[0] - 1
        cost_total = result["cost_total"]
        gross_profit = max(equity[-1] - equity[0], 0.0) + cost_total
        cost_ratio = (cost_total / gross_profit) if gross_profit > 0 else (1.0 if cost_total else 0.0)
        return {
            "total_return": total_ret,
            "annual_return": ann,
            "sharpe": sharpe,
            "sortino": sortino,
            "max_drawdown": mdd,
            "mdd_index": mdd_idx,
            "calmar": calmar_ratio(ann, mdd),
            "monthly_win": win,
            "months": len(mtab),
            "days": n,
            "cost_total": cost_total,
            "cost_ratio": cost_ratio,
            "final_equity": equity[-1],
        }
