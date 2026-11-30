# -*- coding: utf-8 -*-
"""
稀有窗口扫描（不常有、容量小、赔率结构硬）
A. 回售触发：正股价 < 转股价×70% 的 30 日计数（标准回售条款：最后两年、连续 30 日中 ≥15 日）
B. 到期赎回：剩余 ≤18 个月，按“面值 100”保守算到期年化（真实赎回价=100+最后一年利息，更高）
C. 强赎折价：正股 ≥ 转股价×130%，且转债相对转股价值折价（只有这种才有套利空间）
D. 历史检验：历史上“临近到期 + 低价”买入并持有到退市，实际收益如何
输出 data/opportunity/rare.json
"""
import sqlite3, json, os, time
from datetime import date

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CB = os.path.join(BASE, "data/cb/cb.db")
ST = os.path.join(BASE, "data/stock/stock.db")
TODAY = date.today()

con_cb = sqlite3.connect(CB)
con_st = sqlite3.connect(ST)

bonds = con_cb.execute(
    "SELECT code,name,rating,scale,transfer_price,convert_code,stock_name,expire_date,delist_date,list_date "
    "FROM cb_info").fetchall()
live = [b for b in bonds if not b[8]]
print("在市", len(live), "总", len(bonds))

def days_to(d):
    if not d: return None
    y, m, x = int(d[:4]), int(d[5:7]), int(d[8:10])
    return (date(y, m, x) - TODAY).days

put_rows, mat_rows, red_rows = [], [], []
for code, name, rating, scale, tp, scode, sname, expire, delist, listd in live:
    dte = days_to(expire)
    hist = con_cb.execute("SELECT date, close FROM cb_day WHERE code=? ORDER BY date DESC LIMIT 5", (code,)).fetchall()
    if not hist: continue
    px = hist[0][1]
    sh = list(reversed(con_st.execute(
        "SELECT date, close FROM stock_day WHERE code=? ORDER BY date DESC LIMIT 40", (scode,)).fetchall()))
    if not sh or not tp: continue
    last = sh[-1][1]
    # A 回售触发（仅最后两个计息年度有意义）
    if dte is not None and 0 < dte <= 730 and px <= 130:
        thr = tp * 0.70
        hits = sum(1 for d, c in sh[-30:] if c < thr)
        put_rows.append(dict(code=code, name=name, rating=rating, scale=scale, price=round(px, 2),
                             tp=round(tp, 2), stock=sname, stock_px=round(last, 2),
                             below=round((last / tp - 1) * 100, 1), hits=hits, need=15,
                             months=round(dte / 30.4, 1),
                             premium=round((100 / tp * last - px) / px * 100, 1)))
    # B 到期赎回（按面值 100 保守）
    if dte is not None and 0 < dte <= 540 and px <= 115:
        ytm = ((100.0 / px) ** (365.0 / dte) - 1) * 100
        mat_rows.append(dict(code=code, name=name, rating=rating, scale=scale, price=round(px, 2),
                             months=round(dte / 30.4, 1), ytm=round(ytm, 1),
                             premium=round((100 / tp * last - px) / px * 100, 1)))
    # C 强赎折价
    conv = 100.0 / tp * last
    dis = (conv - px) / conv * 100
    if last >= tp * 1.30 and dis > 0.5:
        red_rows.append(dict(code=code, name=name, price=round(px, 2), conv=round(conv, 2),
                             discount=round(dis, 2), stock=sname, over=round((last / tp - 1) * 100, 1)))

put_rows.sort(key=lambda r: (-r["hits"], r["months"]))
mat_rows.sort(key=lambda r: -r["ytm"])
red_rows.sort(key=lambda r: -r["discount"])

# ---------- D 历史检验：只取“真正到期兑付”的债（退市日≈到期日），买入后持有到退市 ----------
trades, skipped, defaults = [], 0, []
for code, name, rating, scale, tp, scode, sname, expire, delist, listd in bonds:
    dte = days_to(expire)
    if dte is None: continue
    # 必须是到期退市（有退市日且与到期日相差 ≤45 天），排除强赎/回售提前退市
    if not delist:
        skipped += 1; continue
    try:
        y, m, x = int(delist[:4]), int(delist[5:7]), int(delist[8:10])
        dd = (date(int(expire[:4]), int(expire[5:7]), int(expire[8:10])) - date(y, m, x)).days
    except Exception:
        skipped += 1; continue
    if abs(dd) > 45:
        skipped += 1; continue
    rows = con_cb.execute("SELECT date, close FROM cb_day WHERE code=? ORDER BY date", (code,)).fetchall()
    if len(rows) < 60: continue
    exp_d = date(int(expire[:4]), int(expire[5:7]), int(expire[8:10]))
    entry = None
    for d, c in rows:
        y, m, x = d // 10000, (d // 100) % 100, d % 100
        left = (exp_d - date(y, m, x)).days
        if 0 < left <= 365 and c <= 105:
            entry = (d, c); break
    if not entry: continue
    exit_px = rows[-1][1]; exit_d = rows[-1][0]
    if exit_px < 90:
        defaults.append(dict(code=code, name=name, entry=entry[1], exit=exit_px, rating=rating))
        continue
    if exit_px > 140:
        skipped += 1; continue
    y, m, x = exit_d // 10000, (exit_d // 100) % 100, exit_d % 100
    held = (date(y, m, x) - date(entry[0] // 10000, (entry[0] // 100) % 100, entry[0] % 100)).days
    if held < 30: continue
    ret = exit_px / entry[1] - 1
    ann = ((1 + ret) ** (365.0 / held) - 1) * 100
    ann = max(-100, min(200, ann))
    trades.append(dict(code=code, name=name, entry=entry[1], exit=exit_px,
                       days=held, ret=round(ret * 100, 2), ann=round(ann, 1), rating=rating))

def agg(xs):
    if not xs: return {}
    v = sorted(xs); n = len(v)
    return dict(n=n, mean=round(sum(v)/n, 2), median=round(v[n//2], 2),
                win=round(sum(1 for x in v if x > 0)/n, 3),
                p10=round(v[int(n*.1)], 2), p90=round(v[int(n*.9)], 2))

study = dict(ret=agg([t["ret"] for t in trades]), ann=agg([t["ann"] for t in trades]),
             avg_days=round(sum(t["days"] for t in trades)/len(trades), 0) if trades else 0,
             n_skipped=skipped,
             defaults=dict(n=len(defaults),
                           mean=round(sum((d["exit"]/d["entry"]-1)*100 for d in defaults)/len(defaults), 1) if defaults else 0,
                           names=[d["name"] for d in defaults[:8]]))

out = dict(updated=time.strftime("%Y-%m-%d %H:%M:%S"), date=TODAY.strftime("%Y%m%d"),
           put=dict(rows=put_rows[:12], n_trigger=sum(1 for r in put_rows if r["hits"] >= 15),
                    n_near=sum(1 for r in put_rows if 5 <= r["hits"] < 15), n_all=len(put_rows),
                    n_arb=sum(1 for r in put_rows if r["hits"] >= 15 and r["price"] <= 105),
                    n_edge=sum(1 for r in put_rows if r["hits"] >= 15 and r["price"] <= 101.5),
                    arb=[r for r in put_rows if r["hits"] >= 15 and r["price"] <= 105][:6]),
           maturity=dict(rows=mat_rows[:12], n=len(mat_rows),
                         n_pos=sum(1 for r in mat_rows if r["ytm"] > 0),
                         n_8=sum(1 for r in mat_rows if r["ytm"] >= 8),
                         n_safe=sum(1 for r in mat_rows if r["ytm"] > 0 and r["rating"] in ("AAA", "AA+", "AA", "AA-"))),
           redeem_disc=dict(rows=red_rows[:8], n=len(red_rows)),
           study=study)
os.makedirs(os.path.join(BASE, "data/opportunity"), exist_ok=True)
json.dump(out, open(os.path.join(BASE, "data/opportunity/rare.json"), "w", encoding="utf-8"), ensure_ascii=False)

print("\nA 回售：候选", out["put"]["n_all"], "已触发", out["put"]["n_trigger"], "接近", out["put"]["n_near"])
for r in put_rows[:6]:
    print("   ", r["name"], r["code"], "价", r["price"], "正股/转股价", r["below"], "%", "命中", r["hits"], "/15", "剩", r["months"], "月")
print("B 到期：", out["maturity"]["n"], "只，按面值算年化>0 的", out["maturity"]["n_pos"], "，≥8% 的", out["maturity"]["n_8"])
for r in mat_rows[:6]:
    print("   ", r["name"], r["code"], "价", r["price"], "剩", r["months"], "月", "YTM", r["ytm"], "%", "评级", r["rating"])
print("C 强赎折价：", out["redeem_disc"]["n"], "只")
for r in red_rows[:5]:
    print("   ", r["name"], r["price"], "转股价值", r["conv"], "折价", r["discount"], "%")
print("D 历史检验（<=365天 & <=105 买入持有到期）：", study)
for t in sorted(trades, key=lambda x: -x["ann"])[:5]:
    print("   ", t["name"], "买", t["entry"], "卖", t["exit"], "持", t["days"], "天", "收益", t["ret"], "%", "年化", t["ann"], "%")
