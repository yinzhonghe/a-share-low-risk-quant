# -*- coding: utf-8 -*-
"""回补最近 20 个交易日的规律快照（只用本地已有数据，不联网）"""
import sqlite3, subprocess, sys, os

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
con = sqlite3.connect(os.path.join(BASE, "data/stock/stock.db"))
maxd = con.execute("SELECT MAX(date) FROM stock_day").fetchone()[0]
dates = [r[0] for r in con.execute(
    "SELECT DISTINCT date FROM stock_day WHERE date<=? ORDER BY date DESC LIMIT 20", (maxd,)).fetchall()]
con.close()
dates.sort()
print("回补日期", dates[0], "~", dates[-1], len(dates), "天")

env = dict(os.environ, PYTHONIOENCODING="utf-8")
for d in dates:
    f = os.path.join(BASE, "data/pattern/history", f"{d}.json")
    if os.path.exists(f):
        print("  已有", d)
        continue
    r = subprocess.run([sys.executable, os.path.join(BASE, "scripts", "detect_pattern.py"),
                        "--asof", str(d)], cwd=BASE, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    print("  ", d, "ok" if r.returncode == 0 else r.stderr.decode("utf-8", "ignore")[:200])

# 恢复今日真实快照
r = subprocess.run([sys.executable, os.path.join(BASE, "scripts", "detect_pattern.py")],
                   cwd=BASE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
print("今日快照恢复", "ok" if r.returncode == 0 else r.stderr.decode("utf-8", "ignore")[:200])
histdir = os.path.join(BASE, "data/pattern/history")
print("history 文件数", len(os.listdir(histdir)))
