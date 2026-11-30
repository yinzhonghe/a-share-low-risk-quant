# -*- coding: utf-8 -*-
"""
import_cb_data.py — 拉取可转债 P0 数据（条款快照 + 全历史日线）

用法:
  python scripts/import_cb_data.py                 # 全量 1068 只
  python scripts/import_cb_data.py --limit 20      # 先试跑 20 只
  python scripts/import_cb_data.py --no-daily      # 只拉条款，不拉日线

输出:
  data/cb/cb_list.csv   条款快照（评级/规模/强赎/转股价/正股/到期日）
  data/cb/cb.db         sqlite：cb_info + cb_day 两张表
"""
import argparse
import csv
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
DATA = os.path.join(BASE, "data", "cb")
os.makedirs(DATA, exist_ok=True)
DB = os.path.join(DATA, "cb.db")
LIST_CSV = os.path.join(DATA, "cb_list.csv")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
LOCK = threading.Lock()

LIST_COLS = ["SECURITY_CODE", "SECURITY_NAME_ABBR", "TRADE_MARKET", "RATING",
             "ACTUAL_ISSUE_SCALE", "REDEEM_TYPE", "NOTICE_DATE_HS", "NOTICE_DATE_SH",
             "INITIAL_TRANSFER_PRICE", "TRANSFER_PRICE", "CONVERT_STOCK_CODE",
             "SECURITY_SHORT_NAME", "LISTING_DATE", "BOND_START_DATE", "DELIST_DATE",
             "EXPIRE_DATE", "EXECUTE_PRICE_SH", "EXECUTE_PRICE_HS", "IS_REDEEM",
             "PUBLIC_START_DATE", "PAR_VALUE"]


def http_json(url, timeout=40, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:
            last = e
            time.sleep(0.5 + i)
    raise last


def fetch_list():
    hosts = ("datacenter-web.eastmoney.com", "datacenter.eastmoney.com")
    base = None
    first = None
    for host in hosts:
        base = "https://%s/api/data/v1/get?" % host + urllib.parse.urlencode({
            "reportName": "RPT_BOND_CB_LIST", "columns": "ALL",
            "pageNumber": 1, "pageSize": 500,
            "sortColumns": "PUBLIC_START_DATE", "sortTypes": -1,
            "source": "WEB", "client": "WEB"})
        try:
            first = http_json(base)
            break
        except Exception:
            continue
    if not first:
        raise RuntimeError("CB list 所有通道均失败")
    pages = (first.get("result") or {}).get("pages", 1)
    rows = list((first.get("result") or {}).get("data") or [])
    for p in range(2, pages + 1):
        u = base.replace("pageNumber=1", "pageNumber=%d" % p)
        try:
            d = http_json(u)
        except Exception:
            # 当前域名翻页失败时切到备用域名
            alt = hosts[1] if "datacenter-web" in base else hosts[0]
            u = ("https://%s/api/data/v1/get?" % alt) + urllib.parse.urlencode({
                "reportName": "RPT_BOND_CB_LIST", "columns": "ALL",
                "pageNumber": p, "pageSize": 500,
                "sortColumns": "PUBLIC_START_DATE", "sortTypes": -1,
                "source": "WEB", "client": "WEB"})
            d = http_json(u)
        rows += list((d.get("result") or {}).get("data") or [])
    return rows


def secid(code, market):
    return ("1." if market == "CNSESH" else "0.") + code


def sina_history(code, market, datalen=3000):
    """东财无历史（退市债）时回退新浪日线"""
    sym = ("sh" if market == "CNSESH" else "sz") + code
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, datalen))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                               "Referer": "https://finance.sina.com.cn"})
    raw = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "ignore")
    data = json.loads(raw) if raw.strip().startswith("[") else []
    rows = []
    for b in data:
        try:
            d = int(str(b["day"]).replace("-", ""))
            rows.append((code, d, float(b["open"]), float(b["high"]),
                         float(b["low"]), float(b["close"]),
                         float(b.get("volume") or 0), 0.0, "sina"))
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def fetch_kline(code, market):
    url = "https://push2his.eastmoney.com/api/qt/stock/kline/get?" + urllib.parse.urlencode({
        "secid": secid(code, market),
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f61",
        "klt": 101, "fqt": 0, "beg": "19900101", "end": "20500101", "lmt": 1000000})
    try:
        d = http_json(url, timeout=45, retries=2)
        data = d.get("data") or {}
        name = data.get("name")
        rows = []
        for line in data.get("klines") or []:
            p = line.split(",")
            if len(p) < 7:
                continue
            try:
                rows.append((code, int(p[0].replace("-", "")), float(p[1]), float(p[3]),
                             float(p[4]), float(p[2]),
                             float(p[5]) if p[5] else 0.0,
                             float(p[6]) if p[6] else 0.0, "em"))
            except ValueError:
                continue
    except Exception:
        name, rows = None, []
    if not rows:
        try:
            rows = sina_history(code, market)
            name = name or ""
        except Exception:
            rows = []
    return code, name, rows


def init_db(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS cb_info(
        code TEXT PRIMARY KEY, name TEXT, market TEXT, rating TEXT,
        scale REAL, redeem_type TEXT, notice_date TEXT, transfer_price REAL,
        convert_code TEXT, stock_name TEXT, list_date TEXT, delist_date TEXT,
        expire_date TEXT, start_date TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cb_day(
        code TEXT, date INTEGER, open REAL, high REAL, low REAL, close REAL,
        volume REAL, amount REAL, source TEXT, PRIMARY KEY(code, date))""")
    try:
        conn.execute("ALTER TABLE cb_day ADD COLUMN source TEXT")
    except sqlite3.OperationalError:
        pass
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cb_day_date ON cb_day(date)")
    conn.commit()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-daily", action="store_true")
    ap.add_argument("--fill-missing", action="store_true", help="只补日线不足 30 根的标的")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args(argv)

    t0 = time.time()
    print("[1/4] 拉取可转债条款列表 ...")
    rows = fetch_list()
    print("      共 %d 只" % len(rows))
    if args.limit:
        rows = rows[:args.limit]

    with open(LIST_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称", "市场", "评级", "发行规模(亿)", "强赎类型",
                    "强赎公告日", "当前转股价", "正股代码", "正股名称",
                    "上市日", "退市日", "到期日", "发行日"])
        for r in rows:
            tp = r.get("TRANSFER_PRICE") or r.get("INITIAL_TRANSFER_PRICE")
            nd = r.get("NOTICE_DATE_SH") or r.get("NOTICE_DATE_HS") or ""
            w.writerow([r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"),
                        r.get("TRADE_MARKET"), r.get("RATING"),
                        r.get("ACTUAL_ISSUE_SCALE"), r.get("REDEEM_TYPE"),
                        str(nd)[:10], tp, r.get("CONVERT_STOCK_CODE"),
                        r.get("SECURITY_SHORT_NAME"),
                        str(r.get("LISTING_DATE") or "")[:10],
                        str(r.get("DELIST_DATE") or "")[:10],
                        str(r.get("EXPIRE_DATE") or "")[:10],
                        str(r.get("PUBLIC_START_DATE") or "")[:10]])
    print("      条款快照 -> %s" % LIST_CSV)

    conn = sqlite3.connect(DB)
    init_db(conn)
    conn.executemany("INSERT OR REPLACE INTO cb_info VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(r.get("SECURITY_CODE"), r.get("SECURITY_NAME_ABBR"),
                       r.get("TRADE_MARKET"), r.get("RATING"), r.get("ACTUAL_ISSUE_SCALE"),
                       r.get("REDEEM_TYPE"),
                       str(r.get("NOTICE_DATE_SH") or r.get("NOTICE_DATE_HS") or "")[:10],
                       r.get("TRANSFER_PRICE") or r.get("INITIAL_TRANSFER_PRICE"),
                       r.get("CONVERT_STOCK_CODE"), r.get("SECURITY_SHORT_NAME"),
                       str(r.get("LISTING_DATE") or "")[:10],
                       str(r.get("DELIST_DATE") or "")[:10],
                       str(r.get("EXPIRE_DATE") or "")[:10],
                       str(r.get("PUBLIC_START_DATE") or "")[:10]) for r in rows])
    conn.commit()
    print("      cb_info -> %s" % DB)

    if args.no_daily:
        print("跳过日线抓取。")
        return 0

    if args.fill_missing:
        have = {c for c, n in conn.execute(
            "SELECT code, COUNT(*) FROM cb_day GROUP BY code HAVING COUNT(*)>=30")}
        rows = [r for r in rows if r.get("SECURITY_CODE") not in have]
        conn.execute("UPDATE cb_day SET source='em' WHERE source IS NULL")
        conn.commit()
        print("[补缺] 需要补 %d 只" % len(rows))

    print("[2/4] 抓取日线（%d 只，%d 并发）..." % (len(rows), args.workers))
    ok, fail, total = 0, [], 0
    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(fetch_kline, r.get("SECURITY_CODE"), r.get("TRADE_MARKET")): r
                for r in rows}
        for fut in as_completed(futs):
            done += 1
            try:
                code, name, krows = fut.result()
            except Exception as e:
                fail.append((futs[fut].get("SECURITY_CODE"), str(e)[:60]))
                continue
            if not krows:
                fail.append((code, "空数据"))
                continue
            with LOCK:
                conn.executemany("INSERT OR REPLACE INTO cb_day VALUES (?,?,?,?,?,?,?,?,?)", krows)
                conn.commit()
            ok += 1
            total += len(krows)
            if done % 100 == 0:
                print("      进度 %d/%d | 成功 %d | 行 %d | %.0fs"
                      % (done, len(rows), ok, total, time.time() - t0))

    print("[3/4] 汇总")
    cnt = conn.execute("SELECT COUNT(*), COUNT(DISTINCT code), MIN(date), MAX(date) FROM cb_day").fetchone()
    print("      日线：%d 行 / %d 只 / %s ~ %s" % cnt)
    print("      成功 %d 只，失败 %d 只" % (ok, len(fail)))
    for f in fail[:10]:
        print("      [fail] %s %s" % f)
    with open(os.path.join(DATA, "import_log.json"), "w", encoding="utf-8") as f:
        json.dump({"bonds": len(rows), "ok": ok, "fail": fail, "rows": cnt[0],
                   "start": cnt[2], "end": cnt[3], "seconds": round(time.time() - t0, 1)},
                  f, ensure_ascii=False, indent=2)
    conn.close()
    print("[4/4] 完成，用时 %.0f 秒" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
