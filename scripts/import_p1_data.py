# -*- coding: utf-8 -*-
"""
import_p1_data.py — P1 数据接入（第 1-3 项）

  P1-1 转债 ADV（20 日成交额）      -> data/cb/adv.json
  P1-2 重点 ETF/LOF 折溢价           -> data/etf/etf.json
  P1-3 指数日线（上证/沪深300/中证500/中证1000/创业板） -> data/index/index.json

用法:
  python scripts/import_p1_data.py
"""
import datetime
import json
import os
import sqlite3
import statistics
import sys
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CB_DB = os.path.join(BASE, "data", "cb", "cb.db")
OUT_DIR = os.path.join(BASE, "data")
UA = {"User-Agent": "Mozilla/5.0"}

ETF_LIST = [
    ("510050", "上证50ETF", "1"), ("510300", "沪深300ETF", "1"),
    ("510500", "中证500ETF", "1"), ("512100", "中证1000ETF", "1"),
    ("588000", "科创50ETF", "1"), ("159915", "创业板ETF", "0"),
    ("159949", "创业板50ETF", "0"), ("512880", "证券ETF", "1"),
    ("512690", "酒ETF", "1"), ("512660", "军工ETF", "1"),
    ("512480", "半导体ETF", "1"), ("513050", "中概互联ETF", "1"),
    ("513100", "纳指ETF", "1"), ("513500", "标普500ETF", "1"),
    ("518880", "黄金ETF", "1"), ("161725", "白酒LOF", "0"),
    ("160632", "酒LOF", "0"), ("501018", "南方原油LOF", "1"),
    ("162411", "华宝油气LOF", "0"),
]

INDEX_LIST = [
    ("1.000001", "上证指数"), ("1.000300", "沪深300"),
    ("1.000905", "中证500"), ("1.000852", "中证1000"),
    ("0.399006", "创业板指"),
]


def get_json(url, headers=None, timeout=30, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers or UA)
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception as e:
            last = e
            import time
            time.sleep(0.8 * (i + 1))
    raise last


def kline(secid, lmt=30):
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + urllib.parse.urlencode({
        "secid": secid, "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57", "klt": 101, "fqt": 0,
        "beg": "19900101", "end": "20500101", "lmt": lmt})
    d = get_json(url)
    rows = []
    for line in ((d.get("data") or {}).get("klines") or []):
        p = line.split(",")
        rows.append({"date": int(p[0].replace("-", "")), "open": float(p[1]),
                     "close": float(p[2]), "high": float(p[3]), "low": float(p[4]),
                     "volume": float(p[5] or 0), "amount": float(p[6] or 0)})
    return rows


SINA_INDEX = {
    "1.000001": "sh000001", "1.000300": "sh000300",
    "1.000905": "sh000905", "1.000852": "sh000852",
    "0.399006": "sz399006",
}


def sina_index_kline(secid, lmt=30):
    """东财指数接口失败时的第二通道：新浪指数日线。"""
    sym = SINA_INDEX.get(secid)
    if not sym:
        return []
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, lmt))
    try:
        data = get_json(url, headers={**UA, "Referer": "https://finance.sina.com.cn/"},
                        timeout=20, retries=2)
    except Exception:
        return []
    rows = []
    for b in data if isinstance(data, list) else []:
        try:
            close = float(b["close"])
            open_ = float(b.get("open") or close)
            high = float(b.get("high") or max(open_, close))
            low = float(b.get("low") or min(open_, close))
            rows.append({"date": int(str(b["day"]).replace("-", "")),
                         "open": open_, "close": close, "high": high, "low": low,
                         "volume": float(b.get("volume") or 0), "amount": 0.0})
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def quotes(codes_with_market):
    out = {}
    secids = []
    for code, mk in codes_with_market:
        secids.append(("%s.%s" % (mk, code), code))
    for i in range(0, len(secids), 40):
        batch = secids[i:i + 40]
        url = "https://push2.eastmoney.com/api/qt/ulist.np/get?" + urllib.parse.urlencode({
            "fltt": 2, "invt": 2, "fields": "f2,f12,f14,f5,f6",
            "secids": ",".join(s for s, _ in batch)})
        d = get_json(url)
        for r in (d.get("data") or {}).get("diff") or []:
            out[str(r["f12"])] = r
    return out


def fund_nav(code):
    url = ("https://api.fund.eastmoney.com/f10/lsjz?fundCode=%s&pageIndex=1&pageSize=3"
           "&startDate=&endDate=" % code)
    try:
        d = get_json(url, headers={**UA, "Referer": "https://fundf10.eastmoney.com/"})
        rows = (d.get("Data") or {}).get("LSJZList") or []
        if rows:
            return float(rows[0]["DWJZ"]), rows[0]["FSRQ"]
    except Exception:
        pass
    return None, None


def build_adv():
    conn = sqlite3.connect(CB_DB)
    last = conn.execute("SELECT MAX(date) FROM cb_day").fetchone()[0]
    names = dict(conn.execute("SELECT code, name FROM cb_info").fetchall())
    codes = conn.execute("SELECT DISTINCT code FROM cb_day WHERE date>? AND source='em'",
                         (last - 45,)).fetchall()
    out = []
    for (code,) in codes:
        rows = conn.execute(
            "SELECT date, amount FROM cb_day WHERE code=? AND amount>0 ORDER BY date DESC LIMIT 20",
            (code,)).fetchall()
        if len(rows) < 5:
            continue
        adv = statistics.mean([r[1] for r in rows])
        out.append({"code": code, "name": names.get(code, ""), "adv20": round(adv, 0),
                    "bars": len(rows), "date": rows[0][0]})
    conn.close()
    out.sort(key=lambda x: x["adv20"], reverse=True)
    advs = [x["adv20"] for x in out]
    res = {"date": int(last), "count": len(out),
           "median": round(statistics.median(advs), 0) if advs else 0,
           "p10": round(sorted(advs)[int(len(advs) * 0.1)], 0) if advs else 0,
           "under_5m": sum(1 for a in advs if a < 5e6),
           "under_10m": sum(1 for a in advs if a < 1e7),
           "max_single": round(advs[0], 0) if advs else 0,
           "rows": out}
    path = os.path.join(OUT_DIR, "cb", "adv.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("ADV: %d 只 | 中位 %.0f 万 | 低于 500 万 %d 只 | 最大 %.0f 万  -> %s"
          % (len(out), res["median"] / 1e4, res["under_5m"], res["max_single"] / 1e4, path))
    return res


def build_etf():
    q = quotes([(c, m) for c, n, m in ETF_LIST])
    rows = []
    for code, name, mk in ETF_LIST:
        r = q.get(code) or {}
        price = r.get("f2")
        if not isinstance(price, (int, float)):
            continue
        nav, nav_date = fund_nav(code)
        premium = (price / nav - 1) * 100 if nav else None
        rows.append({"code": code, "name": r.get("f14") or name,
                     "market": mk, "price": price, "nav": nav, "nav_date": nav_date,
                     "premium": round(premium, 2) if premium is not None else None,
                     "amount": r.get("f6")})
    valid = [r for r in rows if r["premium"] is not None]
    valid.sort(key=lambda x: x["premium"])
    res = {"date": datetime.date.today().strftime("%Y%m%d"),
           "count": len(rows), "with_nav": len(valid),
           "discount": valid[:5], "premium": valid[-5:][::-1],
           "rows": rows}
    path = os.path.join(OUT_DIR, "etf", "etf.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("ETF: %d 只（有净值 %d 只）" % (len(rows), len(valid)))
    for r in valid[:3]:
        print("     折价 %-12s %7.3f vs 净值 %7.4f  %+.2f%%" % (r["name"], r["price"], r["nav"], r["premium"]))
    for r in valid[-3:][::-1]:
        print("     溢价 %-12s %7.3f vs 净值 %7.4f  %+.2f%%" % (r["name"], r["price"], r["nav"], r["premium"]))
    print("     -> %s" % path)
    return res


def build_index():
    rows = []
    for secid, name in INDEX_LIST:
        try:
            ks = kline(secid, 30)
        except Exception:
            ks = []
        if not ks:
            ks = sina_index_kline(secid, 30)
        if not ks:
            continue
        last = ks[-1]
        prev = ks[-2] if len(ks) > 1 else last
        chg1 = (last["close"] / prev["close"] - 1) * 100 if prev["close"] else 0
        chg20 = (last["close"] / ks[-21]["close"] - 1) * 100 if len(ks) > 20 else None
        ma20 = statistics.mean([k["close"] for k in ks[-20:]]) if len(ks) >= 20 else None
        rows.append({"code": secid, "name": name, "date": last["date"],
                     "close": last["close"], "chg1": round(chg1, 2),
                     "chg20": round(chg20, 2) if chg20 is not None else None,
                     "ma20": round(ma20, 2) if ma20 else None,
                     "above_ma20": bool(ma20 and last["close"] > ma20)})
    res = {"date": rows[0]["date"] if rows else None, "rows": rows}
    path = os.path.join(OUT_DIR, "index", "index.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("指数: %d 个" % len(rows))
    for r in rows:
        print("     %-8s %9.2f  %+.2f%%  20日 %s  MA20 %s"
              % (r["name"], r["close"], r["chg1"],
                 ("%+.2f%%" % r["chg20"]) if r["chg20"] is not None else "—",
                 "上" if r["above_ma20"] else "下"))
    print("     -> %s" % path)
    return res


def main():
    print("=" * 62)
    print("P1 数据接入  %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("-" * 62)
    build_adv()
    print("-" * 62)
    build_etf()
    print("-" * 62)
    build_index()
    print("=" * 62)
    return 0


if __name__ == "__main__":
    sys.exit(main())
