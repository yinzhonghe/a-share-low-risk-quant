# -*- coding: utf-8 -*-
"""导入近 60 天分红除权明细"""
import urllib.request, json, sqlite3, os
from datetime import date, timedelta
BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0 Chrome/120", "Referer": "https://data.eastmoney.com/"}
START = (date.today() - timedelta(days=60)).isoformat()
def gj(u):
    return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=20).read().decode("utf-8", "ignore"))
rows = []
for p in range(1, 8):
    u = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_SHAREBONUS_DET"
         "&columns=ALL&pageSize=500&pageNumber=%d&filter=(EX_DIVIDEND_DATE%%3E%%3D%%27%s%%27)" % (p, START))
    try:
        d = gj(u)
    except Exception as e:
        print("fail", p, str(e)[:80]); break
    r = (d.get("result") or {}).get("data") or []
    if not r: break
    rows += r
    if len(r) < 500: break
print("分红行数", len(rows))
os.makedirs(os.path.join(BASE, "data", "events"), exist_ok=True)
db = sqlite3.connect(os.path.join(BASE, "data", "events", "div.db"))
db.execute("CREATE TABLE IF NOT EXISTS div(code TEXT,name TEXT,ex_date TEXT,record_date TEXT,pretax REAL,ratio REAL,plan_date TEXT,PRIMARY KEY(code,ex_date))")
for r in rows:
    try:
        db.execute("INSERT OR IGNORE INTO div VALUES(?,?,?,?,?,?,?)",
                   (r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"), (r.get("EX_DIVIDEND_DATE") or "")[:10],
                    (r.get("EQUITY_RECORD_DATE") or "")[:10], r.get("PRETAX_BONUS_RMB"),
                    r.get("BONUS_IT_RATIO"), (r.get("PLAN_NOTICE_DATE") or "")[:10]))
    except Exception:
        pass
db.commit()
print("入库", db.execute("SELECT COUNT(*) FROM div").fetchone()[0],
      db.execute("SELECT MIN(ex_date),MAX(ex_date) FROM div").fetchone())

