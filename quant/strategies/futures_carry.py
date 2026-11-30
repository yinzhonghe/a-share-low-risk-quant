# -*- coding: utf-8 -*-
"""
futures_carry.py — 期货期限结构展期（骨架）

逻辑:
  对每个品种计算近月/远月价差与年化 carry:
     annual_carry = (F_far / F_near - 1) * 365 / days_between
  做多 carry 最高（深度 back 结构）、做空 carry 最低（contango 极端）的品种
  仓位: 风险平价（按各品种保证金与波动率归一），总杠杆 <= 1.5
  换月: 近月进入交割月前 10 天强制展期
输入: {date: [{"symbol":..., "near":..., "far":..., "days":..., "margin":..., "vol":...}]}
输出: {date: {symbol: weight}}  (权重为名义敞口/权益)
"""
import math

DEFAULTS = {
    "top_k": 2,
    "min_abs_carry": 0.03,     # 年化 3% 以下不做
    "max_leg_weight": 0.60,    # 单腿名义敞口/权益
    "total_leverage": 1.5,
}


def annual_carry(near, far, days):
    if near <= 0 or days <= 0:
        return 0.0
    return (far / near - 1.0) * 365.0 / days


def rank_contracts(rows, cfg=None):
    c = dict(DEFAULTS, **(cfg or {}))
    out = []
    for r in rows:
        r["carry"] = annual_carry(r["near"], r["far"], r["days"])
        out.append(r)
    out.sort(key=lambda x: x["carry"], reverse=True)
    return [r for r in out if abs(r["carry"]) >= c["min_abs_carry"]]


def select(rows, cfg=None):
    c = dict(DEFAULTS, **(cfg or {}))
    ranked = rank_contracts(rows, c)
    k = min(c["top_k"], len(ranked) // 2)
    if k < 1:
        return {}
    longs = ranked[:k]
    shorts = ranked[-k:]

    def inv_vol(rs):
        tot = sum(1.0 / max(r.get("vol", 0.2), 0.01) for r in rs)
        return [(1.0 / max(r.get("vol", 0.2), 0.01)) / tot for r in rs]

    sig = {}
    for w, r in zip(inv_vol(longs), longs):
        sig[r["symbol"]] = sig.get(r["symbol"], 0.0) + w * c["total_leverage"] / 2
    for w, r in zip(inv_vol(shorts), shorts):
        sig[r["symbol"]] = sig.get(r["symbol"], 0.0) - w * c["total_leverage"] / 2
    # 单腿上限裁剪
    cap = c["max_leg_weight"]
    sig = {k: max(-cap, min(cap, v)) for k, v in sig.items()}
    return sig


if __name__ == "__main__":
    demo = [
        {"symbol": "RB", "near": 3300, "far": 3520, "days": 120, "margin": 0.13, "vol": 0.22},
        {"symbol": "I",  "near": 780,  "far": 745,  "days": 120, "margin": 0.15, "vol": 0.30},
        {"symbol": "CU", "near": 71000, "far": 71600, "days": 120, "margin": 0.12, "vol": 0.18},
        {"symbol": "TA", "near": 5200, "far": 5050, "days": 120, "margin": 0.10, "vol": 0.25},
    ]
    print(select(demo))
