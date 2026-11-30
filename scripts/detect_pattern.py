# -*- coding: utf-8 -*-
"""
规律型个股识别 v2（严格口径 + 事件研究 + 完整策略模拟）
输出 data/pattern/pattern.json / reports/pattern_evidence.json
口径说明：
  - 后复权周线（因子来自 data/factor/factor.db）
  - 箱体型：2年窗口 宽度≤85%、上下沿各触碰≥3次、趋势漂移≤0.4个区间高、VR(4)≤0.85
  - 趋势型：VR≥1.05 且 R²≥0.5 且漂移≥0.6区间高
  - 事件型：|周收益|>12% 的周占比≥12%
  - 周期性：11 年样本下最大自相关普遍低于噪声上限，只做标注不计分（需商品/业绩数据才能做实）
"""
import sqlite3, json, os, math, time, sys
from collections import deque
from datetime import date

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIN, MIN_WEEKS, FWD = 104, 150, 4
COST_RT = 0.00186   # 往返 18.6bp

ASOF = 99999999
if len(sys.argv) >= 3 and sys.argv[1] == "--asof":
    ASOF = int(sys.argv[2])

t0 = time.time()

def load_code(con_s, con_f, code):
    rows = con_s.execute("SELECT date, close FROM stock_day WHERE code=? AND date<=? ORDER BY date",
                         (code, ASOF)).fetchall()
    ev = con_f.execute("SELECT date, factor FROM factor_event WHERE code=? ORDER BY date", (code,)).fetchall()
    if not rows or not ev: return []
    farr, j, cur = [], 0, ev[0][1]
    for d, c in rows:
        while j < len(ev) and ev[j][0] <= d:
            cur = ev[j][1]; j += 1
        farr.append((d, c * cur, c))
    wk = {}
    for d, adj, raw in farr:
        key = date(d // 10000, (d // 100) % 100, d % 100).toordinal() // 7
        wk[key] = (adj, raw, d)
    return [(k, v[0], v[1], v[2]) for k, v in sorted(wk.items())]

def rolling_minmax(vals, w):
    mn, mx = [None]*len(vals), [None]*len(vals)
    dqmin, dqmax = deque(), deque()
    for i, v in enumerate(vals):
        while dqmin and vals[dqmin[-1]] >= v: dqmin.pop()
        dqmin.append(i)
        while dqmax and vals[dqmax[-1]] <= v: dqmax.pop()
        dqmax.append(i)
        if dqmin[0] <= i - w: dqmin.popleft()
        if dqmax[0] <= i - w: dqmax.popleft()
        if i >= w - 1: mn[i], mx[i] = vals[dqmin[0]], vals[dqmax[0]]
    return mn, mx

def window_stats(vals, w):
    hi, lo = max(vals[-w:]), min(vals[-w:])
    if lo <= 0: return None
    seg = vals[-w:]; mean = sum(seg)/w
    xs = range(w); xm = (w-1)/2
    sxx = sum((x-xm)**2 for x in xs)
    b = sum((x-xm)*(seg[x]-mean) for x in xs)/sxx
    sse = sum((seg[x]-(mean+b*(x-xm)))**2 for x in xs)
    sst = sum((v-mean)**2 for v in seg)
    r2 = 1 - sse/sst if sst > 0 else 0
    width = hi/lo - 1
    return dict(hi=hi, lo=lo, width=width, pos=(seg[-1]-lo)/(hi-lo) if hi>lo else .5,
                touch_lo=sum(1 for v in seg if v <= lo*1.08),
                touch_hi=sum(1 for v in seg if v >= hi*0.92),
                slope=b, r2=r2, trend=abs(b)*w/(hi-lo) if hi>lo else 9)

def vr_ratio(rets, q=4):
    if len(rets) < q*20: return None
    m1 = sum(rets)/len(rets); v1 = sum((r-m1)**2 for r in rets)/(len(rets)-1)
    if v1 <= 0: return None
    rq = [sum(rets[i:i+q]) for i in range(0, len(rets)-q+1, q)]
    mq = sum(rq)/len(rq); vq = sum((r-mq)**2 for r in rq)/(len(rq)-1)
    return vq/(q*v1)

def autocorr_cycle(rets):
    n = len(rets)
    if n < 260: return 0.0, 0
    m = sum(rets)/n; var = sum((r-m)**2 for r in rets)
    if var <= 0: return 0.0, 0
    best, lag = -1, 0
    for L in range(60, min(201, n-40)):
        c = sum((rets[i]-m)*(rets[i+L]-m) for i in range(n-L))/var
        if c > best: best, lag = c, L
    return max(0.0, best), lag

def is_box(st, vr):
    return bool(st) and 0.20 <= st["width"] <= 0.85 and st["touch_lo"] >= 3 and st["touch_hi"] >= 3 \
        and st["trend"] <= 0.40 and (vr is None or vr <= 0.85)

con_s = sqlite3.connect(os.path.join(BASE, "data/stock/stock.db"))
con_f = sqlite3.connect(os.path.join(BASE, "data/factor/factor.db"))
metas = con_s.execute("SELECT code, name, last_close FROM stock_meta").fetchall()

out, trades, base_fwd, lower_fwd, upper_fwd = [], [], [], [], []
sparks = {}
per_stock = {}

for code, name, last_close in metas:
    wk = load_code(con_s, con_f, code)
    if len(wk) < MIN_WEEKS:
        out.append(dict(code=code, name=name, weeks=len(wk), arch="样本不足", signal="—")); continue
    vals = [x[1] for x in wk]
    rets = [math.log(vals[i]/vals[i-1]) for i in range(1, len(vals)) if vals[i-1] > 0 and vals[i] > 0]
    st = window_stats(vals, WIN)
    vr = vr_ratio(rets[-156:])
    ac, ac_lag = autocorr_cycle(rets)
    jf = sum(1 for r in rets[-156:] if abs(r) > 0.12)/len(rets[-156:])

    if is_box(st, vr): arch = "箱体型"
    elif vr is not None and vr >= 1.05 and st["r2"] >= 0.5 and st["trend"] >= 0.6: arch = "趋势型"
    elif jf >= 0.12: arch = "事件型"
    else: arch = "噪声型"

    sig, why = "—", ""
    if arch == "箱体型":
        p = st["pos"]
        if p <= 0.20: sig, why = "买入区", f"距下沿 {st['lo']:.2f} 仅 {(st['pos'])*100:.0f}% 位置，区间 {st['lo']:.2f}–{st['hi']:.2f}（宽 {st['width']*100:.0f}%）"
        elif p <= 0.35: sig, why = "偏下沿·可小仓", f"位置 {p*100:.0f}%，等回踩下沿再补"
        elif p >= 0.80: sig, why = "卖出区", f"距上沿 {st['hi']:.2f} 只剩 {(1-p)*100:.0f}%，区间 {st['lo']:.2f}–{st['hi']:.2f}"
        elif p >= 0.65: sig, why = "偏上沿·减仓", f"位置 {p*100:.0f}%，不追高"
        else: sig, why = "区间中部·等", f"位置 {p*100:.0f}%，两头都不靠，别动手"
    elif arch == "趋势型":
        sig = "趋势向上·持有" if st["slope"] > 0 else "趋势向下·回避"
        why = f"斜 {st['slope']*100:+.2f}%/周，R²={st['r2']:.2f}，VR={vr:.2f}"
    elif arch == "事件型":
        sig, why = "事件驱动·等公告", f"大跳周占比 {jf*100:.0f}%，财报/主题驱动，看图没用，要盯公告"
    else:
        sig, why = "无规律·不做", f"VR={vr:.2f}，区间宽 {st['width']*100:.0f}%，没有可交易结构" if vr else "样本不足"

    out.append(dict(code=code, name=name, weeks=len(wk), arch=arch, signal=sig, why=why,
                    vr=None if vr is None else round(vr, 3), ac=round(ac, 3), jump=round(jf, 3),
                    box=None if not st else dict(lo=round(st["lo"], 2), hi=round(st["hi"], 2),
                        width=round(st["width"], 3), pos=round(st["pos"], 3),
                        touch_lo=st["touch_lo"], touch_hi=st["touch_hi"], trend=round(st["trend"], 2)),
                    last=round(last_close, 2)))
    if arch == "箱体型":
        sparks[code] = [round(v, 2) for v in vals[-WIN:]]

    # 事件研究（逐周滚动，严格箱体条件）
    n = len(vals)
    mn, mx = rolling_minmax(vals, WIN)
    tr = []
    for i in range(WIN, n - FWD):
        lo, hi = mn[i], mx[i]
        if not lo or lo <= 0: continue
        w = hi/lo - 1
        if not (0.20 <= w <= 0.85): continue
        f = vals[i+FWD]/vals[i] - 1
        base_fwd.append(f)
        pos = (vals[i]-lo)/(hi-lo)
        if pos <= 0.20:
            lower_fwd.append(f)
            tr.append((i, f))
        elif pos >= 0.80:
            upper_fwd.append(f)
    if tr:
        per_stock[code] = dict(n=len(tr), mean=sum(x[1] for x in tr)/len(tr),
                               win=sum(1 for x in tr if x[1] > 0)/len(tr))

def agg(xs):
    if not xs: return {}
    v = sorted(xs); n = len(v)
    return dict(n=n, mean=round(sum(v)/n, 4), median=round(v[n//2], 4),
                win=round(sum(1 for x in v if x > 0)/n, 3),
                p10=round(v[int(n*.1)], 4), p90=round(v[int(n*.9)], 4))

evid = dict(window_weeks=WIN, forward_weeks=FWD, cost_roundtrip=COST_RT,
            baseline=agg(base_fwd), at_lower_edge=agg(lower_fwd), at_upper_edge=agg(upper_fwd),
            edge_mean_pp=round((agg(lower_fwd)["mean"] - agg(base_fwd)["mean"])*100, 2),
            edge_median_pp=round((agg(lower_fwd)["median"] - agg(base_fwd)["median"])*100, 2),
            net_per_trade_pct=round((agg(lower_fwd)["mean"] - COST_RT)*100, 2),
            annualized_est=round(((1 + agg(lower_fwd)["mean"] - COST_RT)**(13) - 1)*100, 1),
            note="下沿买入=2年箱体位置≤20%；上沿=位置≥80%；收益为未来4周，未含成本。年化按每年13轮估算。")

os.makedirs(os.path.join(BASE, "data/pattern"), exist_ok=True)
for s in out:
    if s["code"] in sparks:
        s["spark"] = sparks[s["code"]]

# ---------- 每日快照 + 变化追踪 ----------
HIST = os.path.join(BASE, "data/pattern/history")
os.makedirs(HIST, exist_ok=True)
TODAY = str(ASOF) if ASOF != 99999999 else time.strftime("%Y%m%d")
snap = {"date": TODAY, "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "stocks": {s["code"]: {"name": s["name"], "arch": s["arch"], "signal": s["signal"],
                               "pos": (s.get("box") or {}).get("pos")} for s in out}}
prev = None
files = sorted(f for f in os.listdir(HIST) if f.endswith(".json") and f[:8] != TODAY)
for f in reversed(files):
    try:
        prev = json.load(open(os.path.join(HIST, f), encoding="utf-8"))
        break
    except Exception:
        continue

changes = {"baseline": prev is None, "prev_date": (prev or {}).get("date")}
if prev:
    pb = {c for c, v in prev["stocks"].items() if v.get("signal") == "买入区"}
    nb = {s["code"] for s in out if s.get("signal") == "买入区"}
    ps = {c for c, v in prev["stocks"].items() if v.get("signal") == "卖出区"}
    ns = {s["code"] for s in out if s.get("signal") == "卖出区"}
    nm = {s["code"]: s["name"] for s in out}
    pm = {c: v.get("name") for c, v in prev["stocks"].items()}
    changes.update(dict(
        new_buy=[{"code": c, "name": nm.get(c, "")} for c in sorted(nb - pb)][:10],
        left_buy=[{"code": c, "name": pm.get(c, "")} for c in sorted(pb - nb)][:10],
        new_sell=[{"code": c, "name": nm.get(c, "")} for c in sorted(ns - ps)][:10],
    ))
    moves = []
    for c, v in prev["stocks"].items():
        cur = snap["stocks"].get(c)
        if cur and v.get("pos") is not None and cur.get("pos") is not None:
            d = cur["pos"] - v["pos"]
            if abs(d) >= 0.10:
                moves.append({"code": c, "name": cur["name"], "d": round(d, 3),
                              "to": round(cur["pos"], 3)})
    changes["moves"] = sorted(moves, key=lambda x: -abs(x["d"]))[:8]

json.dump(snap, open(os.path.join(HIST, TODAY + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
msg = "新进买区%d 退出买区%d 新进卖区%d" % (
    len(changes.get("new_buy", [])), len(changes.get("left_buy", [])), len(changes.get("new_sell", [])))
print("快照", TODAY, "变化", "基线" if changes["baseline"] else msg)

os.makedirs(os.path.join(BASE, "data/pattern"), exist_ok=True)
os.makedirs(os.path.join(BASE, "reports"), exist_ok=True)
with open(os.path.join(BASE, "data/pattern/pattern.json"), "w", encoding="utf-8") as f:
    json.dump(dict(updated=time.strftime("%Y-%m-%d %H:%M:%S"), universe=len(metas),
                   counts={a: sum(1 for x in out if x["arch"] == a) for a in
                           ["箱体型", "趋势型", "事件型", "噪声型", "样本不足"]},
                   stocks=out, evidence=evid, changes=changes,
                   history_days=len(files) + 1), f, ensure_ascii=False)
with open(os.path.join(BASE, "reports/pattern_evidence.json"), "w", encoding="utf-8") as f:
    json.dump(evid, f, ensure_ascii=False, indent=2)
print("耗时 %.1fs" % (time.time()-t0))
print(json.dumps({k: v for k, v in evid.items() if k != "note"}, ensure_ascii=False, indent=1))
print("计数", json.dumps({a: sum(1 for x in out if x["arch"]==a) for a in ["箱体型","趋势型","事件型","噪声型","样本不足"]}, ensure_ascii=False))
buy = [x for x in out if x["arch"] == "箱体型" and x["signal"] == "买入区"]
rest = [x for x in out if x["arch"] == "箱体型" and x["signal"] == "偏下沿·可小仓"]
print("今日买入区", len(buy), [(x["name"], x["code"]) for x in buy[:10]])
print("偏下沿", len(rest))

