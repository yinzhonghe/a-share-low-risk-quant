# -*- coding: utf-8 -*-
"""
import_stock_daily.py — 正股不复权日线（供转债溢价率与对冲用）

正股池 = cb_info.convert_code 去重；东财 push2his，fqt=0，只取 date,close。

输出:
  data/stock/stock.db      stock_day(code, date, close) / stock_meta
  reports/stock_check.json

用法:
  python scripts/import_stock_daily.py --workers 8
  python scripts/import_stock_daily.py --workers 4 --beg 20150102
"""
import argparse
import datetime
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CB_DB = os.path.join(BASE, "data", "cb", "cb.db")
OUT_DIR = os.path.join(BASE, "data", "stock")
DB = os.path.join(OUT_DIR, "stock.db")
REPORT = os.path.join(BASE, "reports", "stock_check.json")
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
CFG = {"beg": "20150102"}
_EM_STATE = {"fails": 0, "down_until": 0.0}
_EM_LOCK = threading.Lock()


def secid(code):
    return ("1." if code.startswith(("6", "9")) else "0.") + code


def kline(code, retries=2):
    """东财日线，两个域名轮换；连续失败后熔断，直接交给新浪。"""
    now = time.time()
    with _EM_LOCK:
        if now < _EM_STATE["down_until"]:
            return []
    for host in ("push2his.eastmoney.com", "push2.eastmoney.com"):
        url = "https://%s/api/qt/stock/kline/get?" % host + urllib.parse.urlencode({
            "secid": secid(code), "fields1": "f1", "fields2": "f51,f53",
            "klt": 101, "fqt": 0, "beg": CFG["beg"], "end": "20500101", "lmt": 0})
        for i in range(retries):
            try:
                req = urllib.request.Request(url, headers=UA)
                d = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore"))
                rows = []
                for line in ((d.get("data") or {}).get("klines") or []):
                    p = line.split(",")
                    rows.append((int(p[0].replace("-", ""), 10), float(p[1])))
                if rows:
                    with _EM_LOCK:
                        _EM_STATE["fails"] = 0
                    return rows
            except Exception:
                time.sleep(0.5 * (i + 1))
    with _EM_LOCK:
        _EM_STATE["fails"] += 1
        if _EM_STATE["fails"] >= 8:
            _EM_STATE["down_until"] = time.time() + 600
            _EM_STATE["fails"] = 0
    return []


def sina_kline(code, datalen=3000, retries=1):
    """东财限流/空数据时的日线兜底；新浪返回不复权收盘。"""
    sym = ("sh" if code.startswith(("6", "9")) else "sz") + code
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, datalen))
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://finance.sina.com.cn",
    })
    for i in range(retries):
        try:
            raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
            data = json.loads(raw) if raw.strip().startswith("[") else []
            rows = []
            for b in data:
                try:
                    rows.append((int(str(b["day"]).replace("-", ""), 10), float(b["close"])))
                except (KeyError, TypeError, ValueError):
                    continue
            return rows
        except Exception:
            time.sleep(0.8 * (i + 1))
    return []


def one(code, name):
    ks = kline(code)
    if len(ks) < 30:
        ks = sina_kline(code)
    if len(ks) < 30:
        return None
    return {"code": code, "name": name, "first": ks[0][0], "last": ks[-1][0],
            "close": ks[-1][1], "bars": len(ks), "rows": ks}


def pool():
    conn = sqlite3.connect(CB_DB)
    rows = conn.execute(
        "SELECT DISTINCT convert_code, stock_name FROM cb_info "
        "WHERE convert_code IS NOT NULL AND length(convert_code)=6").fetchall()
    conn.close()
    return [(c, n or "") for c, n in rows if c and c.isdigit()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--beg", default="20150102")
    args = ap.parse_args()
    CFG["beg"] = args.beg

    ps = pool()
    print("=" * 60)
    print("正股日线  池 %d 只  并发 %d  %s"
          % (len(ps), args.workers, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    print("-" * 60)
    res, fails, done = [], [], 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        fut = {ex.submit(one, c, n): (c, n) for c, n in ps}
        for f in as_completed(fut):
            c, n = fut[f]
            done += 1
            try:
                r = f.result()
            except Exception as e:
                r = None
                fails.append({"code": c, "err": str(e)})
            if r:
                res.append(r)
            else:
                fails.append({"code": c, "err": "空数据"})
            if done % 100 == 0:
                print("  ... %d/%d 成功 %d 失败 %d" % (done, len(ps), len(res), len(fails)))

    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.executescript("""
      DROP TABLE IF EXISTS stock_day;
      DROP TABLE IF EXISTS stock_meta;
      CREATE TABLE stock_day(code TEXT, date INTEGER, close REAL);
      CREATE INDEX idx_sd ON stock_day(code, date);
      CREATE TABLE stock_meta(code TEXT PRIMARY KEY, name TEXT, first_date INTEGER,
                              last_date INTEGER, last_close REAL, bars INTEGER);
    """)
    conn.executemany("INSERT INTO stock_day VALUES (?,?,?)",
                     [(r["code"], d, c) for r in res for d, c in r["rows"]])
    conn.executemany("INSERT OR REPLACE INTO stock_meta VALUES (?,?,?,?,?,?)",
                     [(r["code"], r["name"], r["first"], r["last"], r["close"], r["bars"])
                      for r in res])
    conn.commit()
    conn.close()

    total = sum(r["bars"] for r in res)
    latest = max(r["last"] for r in res) if res else 0
    print("-" * 60)
    print("覆盖 %d 只（失败 %d）| 行数 %d | 最新 %s | 库 %.1f MB"
          % (len(res), len(fails), total, latest, os.path.getsize(DB) / 1024 / 1024))
    rep = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "pool": len(ps), "ok": len(res), "fail": len(fails), "rows": total,
           "latest_date": latest, "level": "ok" if not fails else "warn",
           "fails": fails[:20]}
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("  -> %s" % DB)
    print("  -> %s" % REPORT)
    return 0 if res else 1


if __name__ == "__main__":
    sys.exit(main())
