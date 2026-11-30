# -*- coding: utf-8 -*-
"""cost_model.py — 显性费用 + 滑点 + 冲击成本"""
from .config import COST


def explicit_cost(notional, side, cost=None):
    """A 股（含可转债/ETF）单边显性费用"""
    c = cost or COST
    commission = max(notional * c["commission_rate"], c["min_commission"])
    transfer = notional * c["transfer_fee"]
    stamp = notional * c["stamp_duty"] if side == "sell" else 0.0
    return commission + transfer + stamp


def impact_cost(notional, adv, sigma_daily=0.02, cost=None):
    """
    冲击近似：k * sigma * sqrt(notional / ADV) * notional
    notional: 本次成交额；adv: 该标的日均成交额
    """
    c = cost or COST
    if adv <= 0 or notional <= 0:
        return 0.0
    ratio = min(notional / adv, 1.0)
    return c["impact_k"] * sigma_daily * (ratio ** 0.5) * notional


def round_trip_cost(notional, adv, sigma_daily=0.02, cost=None):
    """一次完整买卖往返的总成本（占 notional 的比例，bp）"""
    c = cost or COST
    buy = explicit_cost(notional, "buy", c) + impact_cost(notional, adv, sigma_daily, c)
    sell = explicit_cost(notional, "sell", c) + impact_cost(notional, adv, sigma_daily, c)
    slip = notional * c["slippage_bps"] / 10000.0 * 2
    total = buy + sell + slip
    return total / notional, total


def breakeven_bp(notional, adv, sigma_daily=0.02):
    """往返成本折成 bp，用于判断策略最小信号强度"""
    pct, _ = round_trip_cost(notional, adv, sigma_daily)
    return pct * 10000
