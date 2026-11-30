# -*- coding: utf-8 -*-
"""
cb_double_low.py — 可转债双低轮动（骨架）

逻辑:
  双低值 = 转债价格 + 转股溢价率(%)
  过滤: 强赎公告 / 剩余规模 < 1 亿 / 评级 A+ 以下 / 正股 ST / 上市不足 30 日
  排序: 双低值升序，取前 N，等权
  调仓: 每周一次（或双低值排名变动超过阈值时）
输入: 每个调仓日的债池快照 list[dict]
输出: {date: {code: weight}}
"""
import math

DEFAULTS = {
    "top_n": 10,
    "min_outstanding": 1.0,       # 亿元
    "min_rating": 2,              # 1=AAA 2=AA+ 3=AA 4=AA- 5=A+ 以下剔除
    "min_listed_days": 30,
    "max_price": 150.0,
}


def double_low(price, premium_pct):
    return price + premium_pct


def filter_bonds(pool, cfg=None):
    c = dict(DEFAULTS, **(cfg or {}))
    out = []
    for b in pool:
        if b.get("redeem_announced"):
            continue
        if b.get("outstanding_yi", 99) < c["min_outstanding"]:
            continue
        if b.get("rating_rank", 9) > c["min_rating"]:
            continue
        if b.get("stock_st"):
            continue
        if b.get("listed_days", 999) < c["min_listed_days"]:
            continue
        if b.get("price", 0) > c["max_price"]:
            continue
        b["double_low"] = double_low(b["price"], b.get("premium_pct", 0.0))
        out.append(b)
    return out


def select(pool, cfg=None):
    c = dict(DEFAULTS, **(cfg or {}))
    cand = sorted(filter_bonds(pool, c), key=lambda x: x["double_low"])
    picked = cand[:c["top_n"]]
    if not picked:
        return {}
    w = 1.0 / len(picked)
    return {b["code"]: w for b in picked}


def build_signals(snapshots, rebalance_dates, cfg=None):
    """snapshots: {date: [bond dict]} -> {date: {code: weight}}"""
    signals = {}
    for d in rebalance_dates:
        if d in snapshots:
            signals[d] = select(snapshots[d], cfg)
    return signals


if __name__ == "__main__":
    demo = [
        {"code": "113001", "price": 105.2, "premium_pct": 12.0, "outstanding_yi": 8,
         "rating_rank": 2, "listed_days": 400, "redeem_announced": False, "stock_st": False},
        {"code": "113002", "price": 128.0, "premium_pct": 5.0, "outstanding_yi": 3,
         "rating_rank": 3, "listed_days": 200, "redeem_announced": False, "stock_st": False},
        {"code": "113003", "price": 99.5, "premium_pct": 30.0, "outstanding_yi": 8,
         "rating_rank": 4, "listed_days": 500, "redeem_announced": False, "stock_st": False},
    ]
    print(select(demo))
