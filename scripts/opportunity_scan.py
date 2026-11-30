# -*- coding: utf-8 -*-
"""
低风险机会扫描（只算有数据支撑的 4 类）
1) 转债强赎触发进度：正股价 ≥ 转股价×130%，30 个交易日内累计 ≥15 日即满足
2) 转股折价：转债价 < 转股价值 → 折价率（T+1 与正股卖出约束下的套利窗口）
3) 临近到期（≤12 个月）：到期/回售博弈
4) ETF 折溢价、指数异动、双低：沿用已有 json
输出 data/opportunity/opportunity.json + opportunity.csv
"""
import sqlite3, json, os, time
from datetime import date, datetime

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = int(date.today().strftime("%Y%m%d"))

con_cb = sqlite3.connect(os.path.join(BASE, "data/cb/cb.db"))
con_st = sqlite3.connect(os.path.join(BASE, "data/stock/stock.db"))

bonds = con_cb.execute(
    "SELECT code,name,rating,scale,transfer_price,convert_code,stock_name,expire_date,delist_date,redeem_type FROM cb_info"
).fetchall()
live = [b for b in bonds if not b[8]]

rows_red, rows_dis, rows_exp = [], [], []
for code, name, rating, scale, tp, scode, sname, expire, delist, redeem in live:
    if not tp or not scode: continue
    hist = con_cb.execute("SELECT date, close FROM cb_day WHERE code=? ORDER BY date DESC LIMIT 200", (code,)).fetchall()
    if not hist: continue
    cb_close = hist[0][1]; cb_date = hist[0][0]
    sh = con_st.execute("SELECT date, close FROM stock_day WHERE code=? ORDER BY date DESC LIMIT 40", (scode,)).fetchall()
    if not sh: continue
    sh = list(reversed(sh))
    # 强赎进度：最近 30 个正股交易日
    thr = tp * 1.30
    last30 = sh[-30:]
    hits = sum(1 for d, c in last30 if c >= thr)
    spark = sh[-1][1] / tp - 1
    conv = 100.0 / tp * sh[-1][1]
    dis = (conv - cb_close) / conv if conv > 0 else None
    rows_red.append(dict(code=code, name=name, rating=rating, scale=scale, tp=round(tp, 2),
                         stock=sname, stock_code=scode, stock_px=round(sh[-1][1], 2),
                         over=round(spark * 100, 1), hits=hits, need=15,
                         progress=round(hits / 15, 2), redeem_type=redeem or ""))
    if dis is not None:
        rows_dis.append(dict(code=code, name=name, price=round(cb_close, 2),
                             conv_value=round(conv, 2), discount_pct=round(dis * 100, 2),
                             stock=sname, rating=rating))
    # 到期
    if expire:
        y, m, d = int(expire[:4]), int(expire[5:7]), int(expire[8:10])
        today = date.today()
        months = (y - today.year) * 12 + (m - today.month) + (d - today.day) / 30
        if 0 < months <= 12:
            rows_exp.append(dict(code=code, name=name, expire=expire,
                                 months=round(months, 1), price=round(cb_close, 2),
                                 premium=round((conv - cb_close) / cb_close * 100, 1) if cb_close else None))

rows_red.sort(key=lambda x: (-x["progress"], -x["over"]))
rows_dis.sort(key=lambda x: -x["discount_pct"])
rows_exp.sort(key=lambda x: x["months"])

etf_p = os.path.join(BASE, "data/etf/etf.json")
idx_p = os.path.join(BASE, "data/index/index.json")
sig_p = os.path.join(BASE, "data/cb/signal_latest.json")
etf = json.load(open(etf_p, encoding="utf-8")) if os.path.exists(etf_p) else {}
idx = json.load(open(idx_p, encoding="utf-8")) if os.path.exists(idx_p) else {}
sig = json.load(open(sig_p, encoding="utf-8")) if os.path.exists(sig_p) else {}

etf_rows = []
for e in (etf.get("rows") or etf.get("items") or etf.get("etfs") or []):
    etf_rows.append(e)

out = dict(
    updated=time.strftime("%Y-%m-%d %H:%M:%S"), date=TODAY, live_bonds=len(live),
    redeem=dict(high=[r for r in rows_red if r["progress"] >= 0.66][:12],
                mid=[r for r in rows_red if 0.33 <= r["progress"] < 0.66][:12],
                n_high=sum(1 for r in rows_red if r["progress"] >= 0.66),
                n_mid=sum(1 for r in rows_red if 0.33 <= r["progress"] < 0.66),
                n_done=sum(1 for r in rows_red if r["hits"] >= 15)),
    discount=dict(top=rows_dis[:12], n_pos=sum(1 for r in rows_dis if r["discount_pct"] > 1.0),
                  n_all=len(rows_dis)),
    expire=dict(rows=rows_exp[:12], n=len(rows_exp)),
)
os.makedirs(os.path.join(BASE, "data/opportunity"), exist_ok=True)

# ---- 每日快照 + 变化（强赎达标 / 折价）----
HIST = os.path.join(BASE, "data/opportunity/history")
os.makedirs(HIST, exist_ok=True)
done = {r["code"]: r["name"] for r in rows_red if r["hits"] >= 15}
disc = {r["code"]: r["name"] for r in rows_dis if r["discount_pct"] > 1.0}
snap = {"date": str(TODAY), "done": done, "discount": disc}
prev = None
files = sorted(f for f in os.listdir(HIST) if f.endswith(".json") and f[:8] != TODAY)
for f in reversed(files):
    try:
        prev = json.load(open(os.path.join(HIST, f), encoding="utf-8")); break
    except Exception:
        continue
ch = {"baseline": prev is None, "prev_date": (prev or {}).get("date")}
if prev:
    ch["redeem_new"] = [{"code": c, "name": done[c]} for c in sorted(set(done) - set(prev.get("done", {})))]
    ch["redeem_left"] = [{"code": c, "name": prev["done"][c]} for c in sorted(set(prev.get("done", {})) - set(done))]
    ch["discount_new"] = [{"code": c, "name": disc[c]} for c in sorted(set(disc) - set(prev.get("discount", {})))]
out["changes"] = ch
json.dump(snap, open(os.path.join(HIST, str(TODAY) + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
print("机会快照", TODAY, "新达标强赎", len(ch.get("redeem_new", [])), "新折价", len(ch.get("discount_new", [])))

with open(os.path.join(BASE, "data/opportunity/opportunity.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False)

# 供人看的 csv
import csv
with open(os.path.join(BASE, "data/opportunity/opportunity.csv"), "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow(["类型", "代码", "名称", "现价", "关键指标", "进度/幅度", "说明"])
    for r in rows_red[:30]:
        w.writerow(["强赎进度", r["code"], r["name"], r["stock_px"], f"正股/转股价 {r['over']}%",
                    f"{r['hits']}/15", f"评级{r['rating']} 规模{r['scale']}亿"])
    for r in rows_dis[:30]:
        w.writerow(["转股折价", r["code"], r["name"], r["price"], f"转股价值 {r['conv_value']}",
                    f"{r['discount_pct']}%", f"评级{r['rating']}"])
    for r in rows_exp[:20]:
        w.writerow(["临近到期", r["code"], r["name"], r["price"], f"剩余 {r['months']} 月",
                    f"溢价 {r['premium']}%", r["expire"]])

print("在市转债", len(live))
print("强赎 已满足", out["redeem"]["n_done"], "进度≥2/3", out["redeem"]["n_high"], "1/3~2/3", out["redeem"]["n_mid"])
print("折价>1%", out["discount"]["n_pos"], "/", out["discount"]["n_all"])
print("临近到期", out["expire"]["n"])
print("强赎前排", [(r["name"], r["hits"], r["over"]) for r in rows_red[:5]])
print("折价前排", [(r["name"], r["discount_pct"]) for r in rows_dis[:5]])
print("到期前排", [(r["name"], r["months"]) for r in rows_exp[:5]])
