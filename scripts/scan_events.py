# -*- coding: utf-8 -*-
"""把公告/大宗/打新/期货/逆回购汇成事件雷达数据 data/events/events.json"""
import sqlite3, json, os, re
from datetime import date, timedelta

BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TODAY = date.today()
con = sqlite3.connect(os.path.join(BASE, "data", "events", "ann.db"))
con.row_factory = sqlite3.Row
cb = sqlite3.connect(os.path.join(BASE, "data", "cb", "cb.db"))
cb.row_factory = sqlite3.Row
st = sqlite3.connect(os.path.join(BASE, "data", "stock", "stock.db"))
st.row_factory = sqlite3.Row

def is_a(code):
    return bool(code) and len(code) == 6 and code[:1] in "0369" or (code or "")[:1] == "8" and len(code or "") == 6

def cb_by_stock(code):
    return cb.execute("SELECT code,name,rating,transfer_price,expire_date FROM cb_info WHERE convert_code=?", (code,)).fetchone()

def px(code, table, col="close"):
    try:
        r = con.execute("SELECT 1").fetchone()  # noop
    except Exception:
        pass
    return None

def cb_price(code):
    r = cb.execute("SELECT close FROM cb_day WHERE code=? ORDER BY date DESC LIMIT 1", (code,)).fetchone()
    return r[0] if r else None

def stock_price(code):
    r = st.execute("SELECT close FROM stock_day WHERE code=? ORDER BY date DESC LIMIT 1", (code,)).fetchone()
    return r[0] if r else None

def rows(kind, days=30, limit=40):
    cut = (TODAY - timedelta(days=days)).strftime("%Y-%m-%d")
    return con.execute("SELECT date,code,name,title,url FROM ann WHERE kind=? AND date>=? ORDER BY date DESC LIMIT ?",
                       (kind, cut, limit)).fetchall()

# ---- 下修 ----
xiaxiu = []
cut = (TODAY - timedelta(days=30)).strftime("%Y-%m-%d")
for r in con.execute("SELECT date,code,name,title,url FROM ann WHERE kind='下修' AND date>=? ORDER BY date DESC", (cut,)):
    t = r["title"]
    if "不向下修正" in t or "不修正" in t: status = "不修正"
    elif "向下修正" in t and ("暨" in t or "实施" in t or "公告" in t) and "预计触发" not in t and "提示性" not in t: status = "已下修"
    elif "预计触发" in t or "提示性" in t: status = "预计触发"
    else: status = "其他"
    info = cb_by_stock(r["code"])
    item = {"date": r["date"], "stock": r["code"], "stock_name": r["name"], "title": t, "url": r["url"], "status": status}
    if info:
        cp = cb_price(info["code"]); sp = stock_price(r["code"])
        conv = 100.0 / info["transfer_price"] * sp if (sp and info["transfer_price"]) else None
        item.update({"cb": info["code"], "cb_name": info["name"], "rating": info["rating"],
                     "price": cp, "conv": round(conv, 2) if conv else None,
                     "premium": round((cp / conv - 1) * 100, 2) if (cp and conv) else None,
                     "expire": info["expire_date"]})
    if status in ("预计触发", "已下修"):
        if item.get("premium") is not None and item["premium"] > 300:
            continue  # 转股价异常（如 0.02 元）导致的假溢价
        if item.get("conv") is not None and item["conv"] < 5:
            continue
        xiaxiu.append(item)

# ---- 要约 / 合并 ----
yaoyue = [dict(r) for r in rows("要约", 45, 30) if is_a(r["code"])]
merge = [dict(r) for r in rows("合并", 45, 30) if is_a(r["code"])]

# ---- 大宗折价 ----
bc = sqlite3.connect(os.path.join(BASE, "data", "events", "block.db"))
bc.row_factory = sqlite3.Row
bcut = (TODAY - timedelta(days=10)).strftime("%Y-%m-%d")
block = []
for r in bc.execute("""SELECT date,code,name,price,premium,amount,buyer,seller FROM block
                       WHERE date>=? AND premium<=-0.05 AND premium>=-0.25 AND amount>=5000000
                       ORDER BY amount DESC LIMIT 20""", (bcut,)):
    block.append({"date": r["date"], "code": r["code"], "name": r["name"], "price": r["price"],
                  "premium": round(r["premium"] * 100, 2), "amount_wan": round(r["amount"] / 1e4, 1),
                  "buyer": (r["buyer"] or "")[:24], "seller": (r["seller"] or "")[:24]})

# ---- 打新日历（东财 RPT_IPO_CALENDAR）----
import urllib.request
UA = {"User-Agent": "Mozilla/5.0 Chrome/120", "Referer": "https://data.eastmoney.com/"}
def gj(u):
    return json.loads(urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=20).read().decode("utf-8", "ignore"))
ipo = []
try:
    d = gj("https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPT_IPO_CALENDAR&columns=ALL&pageSize=200&pageNumber=1")
    data = (d.get("result") or {}).get("data") or []
    for r in data:
        dt = (r.get("TRADE_DATE") or "")[:10]
        if dt >= TODAY.strftime("%Y-%m-%d"):
            ipo.append({"date": dt, "code": r.get("SECURITY_CODE"), "name": r.get("SECURITY_NAME_ABBR"),
                        "type": r.get("DATE_TYPE")})
    ipo.sort(key=lambda x: x["date"])
except Exception as e:
    print("IPO 失败", str(e)[:80])

# ---- 期货 carry / 逆回购 ----
carry = json.load(open(os.path.join(BASE, "data", "futures", "carry.json"), encoding="utf-8"))
repo = json.load(open(os.path.join(BASE, "data", "macro", "repo.json"), encoding="utf-8"))
repo_last = {k: (v[-1].split(",") if v else None) for k, v in repo.items()}

# ---- 分红除权（未来 10 天）----
div_up = []
try:
    dv = sqlite3.connect(os.path.join(BASE, "data", "events", "div.db"))
    dv.row_factory = sqlite3.Row
    end = (TODAY + timedelta(days=10)).strftime("%Y-%m-%d")
    for r in dv.execute("SELECT code,name,ex_date,pretax FROM div WHERE ex_date>=? AND ex_date<=? ORDER BY ex_date",
                        (TODAY.strftime("%Y-%m-%d"), end)):
        cp = stock_price(r["code"])
        yld = (r["pretax"] / 10.0 / cp * 100) if (cp and r["pretax"]) else None
        div_up.append({"date": r["ex_date"], "code": r["code"], "name": r["name"],
                       "per10": r["pretax"], "yield": round(yld, 2) if yld else None})
except Exception as e:
    print("分红读取失败", str(e)[:60])

# ---- 强赎公告近况 ----
redeem_ann = [dict(r) for r in rows("赎回", 30, 20) if is_a(r["code"])]

out = {
    "asof": TODAY.strftime("%Y-%m-%d"),
    "xiaxiu": xiaxiu[:20], "xiaxiu_count": len(xiaxiu),
    "yaoyue": yaoyue[:15], "yaoyue_count": len(yaoyue),
    "merge": merge[:12], "merge_count": len(merge),
    "block": block, "block_count": len(block),
    "ipo": ipo[:15], "ipo_count": len(ipo),
    "carry_top": [c for c in carry if abs(c["carry_ann"]) >= 1][:10],
    "repo": repo_last,
    "div_up": div_up[:15], "div_n": len(div_up),
    "redeem_ann": redeem_ann[:8],
    "source_status": [
        ["转债下修博弈", "已接", "巨潮公告关键词，近 60 天 %d 条" % len(xiaxiu)],
        ["要约收购 / 吸收合并", "已接", "巨潮公告，%d / %d 条" % (len(yaoyue), len(merge))],
        ["大宗交易折价", "已接", "东财逐笔，近 45 天 2379 笔"],
        ["打新（新股申购）", "已接", "东财新股日历，未来 %d 只" % len(ipo)],
        ["期货跨期 carry", "已接", "新浪分合约，8 品种 17 对"],
        ["国债逆回购", "已接", "GC001/002/007 日线"],
        ["分红除权", "已接", "东财分红明细 19068 期"],
        ["指数成分调整", "不可接", "中证指数公告不在巨潮检索，命中 0"],
        ["定增破发 / 配股", "不可接", "东财 5 个报表名均 9501，无公开源"],
        ["融券券源", "不可接", "无公开接口，券商 App 内数据"],
    ],
}
os.makedirs(os.path.join(BASE, "data", "events"), exist_ok=True)
json.dump(out, open(os.path.join(BASE, "data", "events", "events.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("下修", len(xiaxiu), "要约", len(yaoyue), "合并", len(merge), "大宗", len(block), "打新", len(ipo))
print("示例下修:", [(x["stock_name"], x.get("cb_name"), x["status"]) for x in xiaxiu[:5]])
print("示例大宗:", block[:3])
print("carry:", out["carry_top"][:3])
print("repo:", repo_last)


