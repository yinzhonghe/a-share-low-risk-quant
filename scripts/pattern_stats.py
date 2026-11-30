# -*- coding: utf-8 -*-
"""
把历史快照汇总成“进出次数统计”
输出 data/pattern/stats.json：每只票 20 日内 进入买区次数 / 停留天数 / 最长连续停留 / 退出次数
"""
import json, os, glob

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST = os.path.join(BASE, "data/pattern/history")
files = sorted(glob.glob(os.path.join(HIST, "*.json")))[-20:]
snaps = []
for f in files:
    try:
        snaps.append(json.load(open(f, encoding="utf-8")))
    except Exception:
        pass
snaps.sort(key=lambda s: s["date"])
cur = json.load(open(os.path.join(BASE, "data/pattern/pattern.json"), encoding="utf-8"))
arch = {s["code"]: s["arch"] for s in cur["stocks"]}

rows = []
codes = set()
for s in snaps:
    codes |= set(s["stocks"].keys())

for c in codes:
    sig = []
    name = ""
    pos = None
    for s in snaps:
        v = s["stocks"].get(c)
        if v is None:
            sig.append(None)
            continue
        if not name:
            name = v.get("name", "")
        sig.append(v.get("signal"))
        if v.get("pos") is not None:
            pos = v["pos"]
    n_enter = sum(1 for i in range(1, len(sig)) if sig[i] == "买入区" and sig[i-1] != "买入区")
    if sig and sig[0] == "买入区":
        n_enter += 1
    days_buy = sum(1 for x in sig if x == "买入区")
    n_exit = sum(1 for i in range(1, len(sig)) if sig[i-1] == "买入区" and sig[i] != "买入区")
    # 最长连续停留
    best = run = 0
    for x in sig:
        if x == "买入区":
            run += 1; best = max(best, run)
        else:
            run = 0
    if n_enter or days_buy:
        rows.append(dict(code=c, name=name, arch=arch.get(c, "—"),
                         n_enter=n_enter, days_buy=days_buy, max_stay=best, n_exit=n_exit,
                         pos=round(pos, 3) if pos is not None else None))

rows.sort(key=lambda r: (-r["n_enter"], -r["days_buy"], -r["max_stay"]))
freq = [r for r in rows if r["n_enter"] >= 2]
out = dict(
    window=len(snaps), date_from=snaps[0]["date"] if snaps else None,
    date_to=snaps[-1]["date"] if snaps else None,
    summary=dict(stocks_with_entry=len(rows), freq_2plus=len(freq),
                 avg_days=round(sum(r["days_buy"] for r in rows) / len(rows), 1) if rows else 0,
                 max_days=max([r["days_buy"] for r in rows], default=0)),
    rows=rows[:60],
)
json.dump(out, open(os.path.join(BASE, "data/pattern/stats.json"), "w", encoding="utf-8"), ensure_ascii=False)

print("窗口", out["date_from"], "~", out["date_to"], out["window"], "天")
print("有进场的票", out["summary"]["stocks_with_entry"],
      "反复≥2 次", out["summary"]["freq_2plus"],
      "平均停留", out["summary"]["avg_days"], "天")
print("耐磨榜前 10:")
for r in rows[:10]:
    print("  %-6s %-8s 进%d次 停留%d天 最长%d天 现位置%s" %
          (r["code"], r["name"], r["n_enter"], r["days_buy"], r["max_stay"],
           "—" if r["pos"] is None else "%.0f%%" % (r["pos"] * 100)))
