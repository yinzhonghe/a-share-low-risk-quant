# -*- coding: utf-8 -*-
"""接入 公告 / 大宗 / 打新 / 期货carry / 逆回购（公开接口）"""
import urllib.request, urllib.parse, json, sqlite3, os, time, re
from datetime import date, datetime, timedelta

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"}

def post(url, data, headers=None, timeout=20):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={**UA, "Content-Type": "application/x-www-form-urlencoded", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")

def get(url, headers=None, timeout=15):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")

def clean(t):
    return re.sub(r"<[^>]+>", "", t or "")

def em_report(name, page=1, size=500, sort=None):
    u = ("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=%s&columns=ALL&pageSize=%d&pageNumber=%d"
         % (name, size, page))
    if sort:
        u += "&sortColumns=%s&sortTypes=-1" % sort
    return json.loads(get(u, {"Referer": "https://data.eastmoney.com/"}))

# ---------- 1. 巨潮公告 ----------
os.makedirs(os.path.join(BASE, "data/events"), exist_ok=True)
ANN = os.path.join(BASE, "data/events/ann.db")
con = sqlite3.connect(ANN)
con.execute("CREATE TABLE IF NOT EXISTS ann(code TEXT,name TEXT,date TEXT,title TEXT,kind TEXT,url TEXT,PRIMARY KEY(code,date,title))")
con.execute("CREATE INDEX IF NOT EXISTS idx_ann_kind ON ann(kind,date)")
KW = [("下修", "转股价格向下修正"), ("下修", "向下修正转股价格"), ("要约", "要约收购"),
      ("合并", "吸收合并"), ("重组", "重大资产重组"), ("赎回", "提前赎回"),
      ("调样", "指数样本"), ("回购", "回购股份")]
sdate = (datetime.today() - timedelta(days=60)).strftime("%Y-%m-%d")
edate = datetime.today().strftime("%Y-%m-%d")
added = 0
for kind, key in KW:
    page, total = 1, None
    while True:
        try:
            d = json.loads(post("http://www.cninfo.com.cn/new/fulltextSearch/full",
                                {"searchkey": key, "sdate": sdate, "edate": edate, "isfulltext": "true",
                                 "sortName": "pubdate", "sortType": "desc", "pageNum": page, "pageSize": 30},
                                {"Referer": "http://www.cninfo.com.cn/"}))
        except Exception as e:
            print("  公告失败", kind, key, str(e)[:80]); break
        total = d.get("totalRecordNum") or 0
        rows = d.get("announcements") or []
        if not rows: break
        for r in rows:
            try:
                t = clean(r.get("announcementTitle"))
                dt = datetime.fromtimestamp(r["announcementTime"] / 1000).strftime("%Y-%m-%d")
                url = "http://static.cninfo.com.cn/" + (r.get("adjunctUrl") or "")
                cur = con.execute("INSERT OR IGNORE INTO ann VALUES(?,?,?,?,?,?)",
                                  (r.get("secCode"), r.get("secName"), dt, t, kind, url))
                added += cur.rowcount if cur.rowcount > 0 else 0
            except Exception:
                pass
        page += 1
        if page > 6 or page * 30 >= total: break
        time.sleep(0.3)
    print("  公告 %s/%s 命中 %s" % (kind, key, total))
con.commit()
print("公告库累计", con.execute("SELECT COUNT(*) FROM ann").fetchone()[0], "本次新增", added)

# ---------- 2. 大宗交易 ----------
BLK = os.path.join(BASE, "data/events/block.db")
bc = sqlite3.connect(BLK)
bc.execute("""CREATE TABLE IF NOT EXISTS block(date TEXT,code TEXT,name TEXT,price REAL,premium REAL,
             volume REAL,amount REAL,buyer TEXT,seller TEXT,PRIMARY KEY(date,code,price,amount))""")
bc.execute("CREATE INDEX IF NOT EXISTS idx_block_date ON block(date)")
cut = (date.today() - timedelta(days=45)).strftime("%Y-%m-%d")
pages = 0
for p in range(1, 40):
    try:
        d = em_report("RPT_DATA_BLOCKTRADE", p, 500, "TRADE_DATE")
    except Exception as e:
        print("  大宗失败", str(e)[:80]); break
    res = d.get("result") or {}
    rows = res.get("data") or []
    if not rows: break
    stop = False
    for r in rows:
        dt = (r.get("TRADE_DATE") or "")[:10]
        if dt < cut:
            stop = True; continue
        try:
            bc.execute("INSERT OR IGNORE INTO block VALUES(?,?,?,?,?,?,?,?,?)",
                       (dt, r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"), r.get("DEAL_PRICE"),
                        r.get("PREMIUM_RATIO"), r.get("DEAL_VOLUME"), r.get("DEAL_AMT"),
                        r.get("BUYER_NAME"), r.get("SELLER_NAME")))
        except Exception:
            pass
    pages += 1
    if stop: break
    time.sleep(0.2)
bc.commit()
print("大宗入库", bc.execute("SELECT COUNT(*) FROM block").fetchone()[0], "页", pages,
      "区间", bc.execute("SELECT MIN(date),MAX(date) FROM block").fetchone())

# ---------- 3. 新股日历 ----------
ipo = []
try:
    d = em_report("RPT_IPO_CALENDAR", 1, 100, "APPLY_DATE")
    ipo = (d.get("result") or {}).get("data") or []
    print("新股日历字段:", list(ipo[0].keys())[:20] if ipo else "空")
except Exception as e:
    print("新股失败", str(e)[:80])
json.dump(ipo, open(os.path.join(BASE, "data/events/ipo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---------- 4. 期货分合约 carry ----------
PROD = {"CU": "铜", "AL": "铝", "RB": "螺纹钢", "I": "铁矿石", "M": "豆粕", "SR": "白糖", "TA": "PTA", "MA": "甲醇"}
def months(n=14):
    t = date.today()
    y, m = t.year, t.month
    out = []
    for _ in range(n):
        out.append("%02d%02d" % (y % 100, m))
        m += 1
        if m > 12: m = 1; y += 1
    return out
codes = ["nf_%s%s" % (p, mm) for p in PROD for mm in months()]
quotes = {}
for i in range(0, len(codes), 40):
    batch = codes[i:i+40]
    try:
        b = get("https://hq.sinajs.cn/list=" + ",".join(batch), {"Referer": "https://finance.sina.com.cn/"})
    except Exception as e:
        print("  期货批次失败", str(e)[:60]); continue
    for line in b.split(";"):
        m = re.search(r'hq_str_nf_([A-Z]+)(\d{4})="([^"]*)"', line)
        if not m: continue
        prod, mm, body = m.group(1), m.group(2), m.group(3)
        f = body.split(",")
        if len(f) < 9 or not f[8] or float(f[8] or 0) <= 0: continue
        try:
            quotes.setdefault(prod, {})[mm] = float(f[8])
        except Exception:
            pass
    time.sleep(0.2)

def month_dt(mm):
    return date(2000 + int(mm[:2]), int(mm[2:]), 15)

carry = []
for prod, q in quotes.items():
    ms = sorted(q.keys(), key=month_dt)
    for a, b2 in zip(ms, ms[1:]):
        days = (month_dt(b2) - month_dt(a)).days
        if days <= 0: continue
        near, far = q[a], q[b2]
        ann = (far / near - 1) * 365.0 / days
        carry.append({"prod": prod, "name": PROD[prod], "near": "20" + a, "far": "20" + b2,
                      "near_px": near, "far_px": far, "days": days, "carry_ann": round(ann * 100, 2)})
carry.sort(key=lambda x: -abs(x["carry_ann"]))
os.makedirs(os.path.join(BASE, "data/futures"), exist_ok=True)
json.dump(carry, open(os.path.join(BASE, "data/futures/carry.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("期货 carry", len(carry), "条，品种", sorted(quotes.keys()))

# ---------- 5. 国债逆回购 ----------
repo = {}
for code, nm in [("204001", "GC001"), ("204002", "GC002"), ("204007", "GC007")]:
    try:
        beg = (date.today() - timedelta(days=60)).strftime("%Y%m%d")
        b = json.loads(get("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.%s&fields1=f1&fields2=f51,f53&klt=101&fqt=0&beg=%s&end=20500101&lmt=0" % (code, beg)))
        kl = ((b.get("data") or {}).get("klines") or [])
        repo[nm] = kl
    except Exception as e:
        print("  逆回购失败", nm, str(e)[:60])
os.makedirs(os.path.join(BASE, "data/macro"), exist_ok=True)
json.dump(repo, open(os.path.join(BASE, "data/macro/repo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("逆回购", {k: (v[-3:] if v else []) for k, v in repo.items()})
