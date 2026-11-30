# -*- coding: utf-8 -*-
"""期货分合约 carry：只取流动性足够的近远月（成交量≥5万、持仓≥2万），年化截断 ±60%"""
import urllib.request, json, re, os
from datetime import date

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0 Chrome/120", "Referer": "https://finance.sina.com.cn/"}
PROD = {"CU": "铜", "AL": "铝", "RB": "螺纹钢", "I": "铁矿石", "M": "豆粕", "SR": "白糖", "TA": "PTA", "MA": "甲醇"}

def months(n=14):
    y, m = date.today().year, date.today().month
    out = []
    for _ in range(n):
        out.append("%02d%02d" % (y % 100, m))
        m += 1
        if m > 12: m = 1; y += 1
    return out

def month_dt(mm):
    return date(2000 + int(mm[:2]), int(mm[2:]), 15)

codes = ["nf_%s%s" % (p, mm) for p in PROD for mm in months()]
q = {}
for i in range(0, len(codes), 40):
    b = urllib.request.urlopen(urllib.request.Request(
        "https://hq.sinajs.cn/list=" + ",".join(codes[i:i+40]), headers=UA), timeout=15).read().decode("gbk", "ignore")
    for line in b.split(";"):
        m = re.search(r'hq_str_nf_([A-Z]+)(\d{4})="([^"]*)"', line)
        if not m: continue
        prod, mm, body = m.group(1), m.group(2), m.group(3)
        f = body.split(",")
        if len(f) < 15: continue
        try:
            last, vol, oi = float(f[8]), float(f[13] or 0), float(f[14] or 0)
        except Exception:
            continue
        if last <= 0 or vol < 50000 or oi < 20000: continue
        q.setdefault(prod, {})[mm] = {"px": last, "vol": vol, "oi": oi}

rows = []
for prod, d in q.items():
    ms = sorted(d.keys(), key=month_dt)
    for a, b2 in zip(ms, ms[1:]):
        days = (month_dt(b2) - month_dt(a)).days
        if not (25 <= days <= 100): continue
        near, far = d[a]["px"], d[b2]["px"]
        ann = (far / near - 1) * 365.0 / days * 100
        if abs(ann) > 60: continue
        rows.append({"prod": prod, "name": PROD[prod], "near": "20" + a, "far": "20" + b2,
                     "near_px": near, "far_px": far, "days": days,
                     "carry_ann": round(ann, 2), "vol": int(d[a]["vol"]), "oi": int(d[a]["oi"])})
rows.sort(key=lambda x: -abs(x["carry_ann"]))
os.makedirs(os.path.join(BASE, "data", "futures"), exist_ok=True)
json.dump(rows, open(os.path.join(BASE, "data", "futures", "carry.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("合约数", sum(len(v) for v in q.values()), "carry 对", len(rows))
for r in rows[:10]: print(r)

