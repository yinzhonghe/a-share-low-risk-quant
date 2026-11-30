# -*- coding: utf-8 -*-
"""
import_factor_data.py — P1-4 复权因子（后复权 / 不复权）

对可转债正股池（cb_info.convert_code 去重），用东财 fqt=2（后复权）日线作分子，
分母优先复用当日已入库的 stock.db 不复权收盘（缺数据时才回退东财 fqt=0），
两条日线对齐相除得到逐日复权因子，只保留"因子发生变化"的日子（除权除息事件）；
同时抽样与客户端 .day 的不复权收盘逐条比对。

双通道设计：分母走本地库，东财请求量直接减半；东财自身仍是
push2his → push2 双域名轮换，任一域名取不到才判失败。

输出:
  data/factor/factor.db        factor_event(code,date,factor) / factor_meta
  data/factor/factor_summary.csv
  reports/factor_check.json

用法:
  python scripts/import_factor_data.py
  python scripts/import_factor_data.py --limit 30 --workers 4
"""
import argparse
import csv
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
sys.path.insert(0, BASE)
from quant.loader import read_day          # noqa: E402

CB_DB = os.path.join(BASE, "data", "cb", "cb.db")
STOCK_DB = os.path.join(BASE, "data", "stock", "stock.db")
OUT_DIR = os.path.join(BASE, "data", "factor")
DB = os.path.join(OUT_DIR, "factor.db")
CSV_OUT = os.path.join(OUT_DIR, "factor_summary.csv")
REPORT = os.path.join(BASE, "reports", "factor_check.json")
DAY_DIR = os.environ.get("QMT_DAY_DIR", r"D:\htzqzyb3\history\shase\day")
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
LOCK = threading.Lock()
CFG = {"beg": "20150102"}   # 复权因子覆盖起点（可 --beg 改）；只取 date,close 两字段，单请求从 30s 降到 2-3s


def secid(code):
    return ("1." if code.startswith(("6", "9")) else "0.") + code


def kline(code, fqt, retries=2):
    """返回 [(yyyymmdd, close)]，按日期升序；东财双通道轮换。"""
    last = None
    for host in ("push2his.eastmoney.com", "push2.eastmoney.com"):
        url = "https://%s/api/qt/stock/kline/get?" % host + urllib.parse.urlencode({
            "secid": secid(code), "fields1": "f1",
            "fields2": "f51,f53", "klt": 101, "fqt": fqt,
            "beg": CFG["beg"], "end": "20500101", "lmt": 0})
        for i in range(retries):
            try:
                req = urllib.request.Request(url, headers=UA)
                d = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8", "ignore"))
                rows = []
                for line in ((d.get("data") or {}).get("klines") or []):
                    p = line.split(",")
                    rows.append((int(p[0].replace("-", ""), 10), float(p[1])))
                if rows:
                    return rows
            except Exception as e:
                last = e
                time.sleep(0.5 * (i + 1))
    return []


def raw_from_stock_db(code):
    """复权因子的分母（不复权收盘）直接复用当日刚入库的正股日线，省掉一半东财请求。"""
    if not os.path.exists(STOCK_DB):
        return []
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % STOCK_DB.replace("\\", "/"), uri=True)
        rows = conn.execute(
            "SELECT date, close FROM stock_day WHERE code=? AND close>0 ORDER BY date", (code,)
        ).fetchall()
        conn.close()
        return [(int(d), float(c)) for d, c in rows]
    except Exception:
        return []


def one_stock(code, name):
    raw = raw_from_stock_db(code)
    raw_src = "stock_db"
    if len(raw) < 30:                  # 停牌/新股/当日抓取失败时，仍回退东财不复权
        raw = kline(code, 0)
        raw_src = "eastmoney"
    hfq = kline(code, 2)
    if not raw or not hfq:
        return None
    hmap = dict(hfq)
    ratios = []
    for d, c in raw:
        h = hmap.get(d)
        if h is None or c <= 0:
            continue
        ratios.append((d, h / c))
    if len(ratios) < 30:
        return None

    # 后复权价只有 2 位小数，逐日比值有 ±0.3% 舍入噪声，
    # 因此只在"比值跳变 >1%"的日子认定除权事件，并用跳变前后 5 日比值中位数估算跳变幅度。
    import statistics
    def med(sl):
        return statistics.median([x[1] for x in sl]) if sl else None

    cum = 1.0
    events = [(ratios[0][0], round(cum, 4))]
    prev = ratios[0][1]
    for i in range(1, len(ratios)):
        d, r = ratios[i]
        if abs(r / prev - 1) > 0.01:
            before = med(ratios[max(0, i - 5):i]) or prev
            after = med(ratios[i:i + 5]) or r
            jump = after / before
            if 0.3 < jump < 3.0:          # 排除脏数据
                cum *= jump
                events.append((d, round(cum, 4)))
        prev = r

    return {"code": code, "name": name, "raw_bars": len(raw), "hfq_bars": len(hfq),
            "raw_source": raw_src,
            "first": ratios[0][0], "last": ratios[-1][0], "events": events,
            "latest": round(cum, 4)}


def load_pool(limit=None):
    conn = sqlite3.connect(CB_DB)
    rows = conn.execute(
        "SELECT DISTINCT convert_code, stock_name FROM cb_info "
        "WHERE convert_code IS NOT NULL AND length(convert_code)=6 ORDER BY convert_code").fetchall()
    conn.close()
    pool = [(c, n or "") for c, n in rows if c and c.isdigit()]
    return pool[:limit] if limit else pool


def check_day_sample(results, n=20):
    """抽样：上交所正股的 .day 末日收盘 vs 东财不复权同日收盘"""
    sample = [r for r in results if r["code"].startswith("6")][:n]
    checked = diff = missing = 0
    details = []
    for r in sample:
        p = os.path.join(DAY_DIR, r["code"] + ".day")
        if not os.path.exists(p):
            missing += 1
            continue
        try:
            bars = read_day(p)
            if not bars:
                continue
            b = bars[-1]
            api = dict(kline(r["code"], 0, retries=1)).get(b.date)
            checked += 1
            if api is None or abs(api - b.close) > 0.003:
                diff += 1
                details.append({"code": r["code"], "day": b.date,
                                "day_close": b.close, "api_close": api})
        except Exception as e:
            details.append({"code": r["code"], "error": str(e)})
    return {"checked": checked, "diff": diff, "missing": missing, "details": details[:10]}


def existing_stats():
    """读取现有 factor.db 的覆盖情况；用于上游限流时保留旧数据。"""
    if not os.path.exists(DB):
        return None
    try:
        conn = sqlite3.connect(DB)
        n = conn.execute("SELECT COUNT(*) FROM factor_meta").fetchone()[0]
        with_events = conn.execute("SELECT COUNT(*) FROM factor_meta WHERE events>0").fetchone()[0]
        total_events = conn.execute("SELECT COALESCE(SUM(events),0) FROM factor_meta").fetchone()[0]
        latest = conn.execute("SELECT COALESCE(MAX(last_date),0) FROM factor_meta").fetchone()[0]
        conn.close()
        return {"ok": n, "with_events": with_events, "total_events": total_events, "latest": latest}
    except Exception:
        return None


def write_report(rep):
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--no-check", action="store_true")
    ap.add_argument("--beg", default="20150102", help="因子覆盖起点，默认 20150102")
    args = ap.parse_args()
    CFG["beg"] = args.beg

    pool = load_pool(args.limit or None)
    print("=" * 62)
    print("P1-4 复权因子  正股池 %d 只  并发 %d  %s"
          % (len(pool), args.workers, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")))
    print("-" * 62)

    results, fails, done = [], [], 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        fut = {ex.submit(one_stock, c, n): (c, n) for c, n in pool}
        for f in as_completed(fut):
            c, n = fut[f]
            done += 1
            try:
                r = f.result()
            except Exception as e:
                r = None
                fails.append({"code": c, "name": n, "err": str(e)})
            if not r:
                fails.append({"code": c, "name": n, "err": "空数据"})
            else:
                results.append(r)
            if done % 100 == 0:
                print("  ... %d/%d  成功 %d  失败 %d" % (done, len(pool), len(results), len(fails)))

    keep = existing_stats() if len(results) < int(len(pool) * 0.8) else None
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    if keep and keep["ok"]:
        print("-" * 62)
        print("本次仅成功 %d/%d，低于 80%%，保留现有 factor.db（%d 只，最新 %s）"
              % (len(results), len(pool), keep["ok"], keep["latest"]))
        write_report({
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "pool": len(pool), "ok": keep["ok"], "fail": max(0, len(pool) - keep["ok"]),
            "attempt_fail": len(fails),
            "with_events": keep["with_events"], "total_events": keep["total_events"],
            "latest_date": keep["latest"], "fails": fails[:20],
            "day_check": {"checked": 0, "diff": 0, "missing": 0, "details": []},
            "level": "warn", "stale": True, "check_mode": "api_only",
        })
        print("  -> 已保留旧数据，报告标记 stale=true")
        return
    conn = sqlite3.connect(DB)
    conn.executescript("""
      DROP TABLE IF EXISTS factor_event;
      DROP TABLE IF EXISTS factor_meta;
      CREATE TABLE factor_event(code TEXT, date INTEGER, factor REAL);
      CREATE INDEX idx_fev ON factor_event(code, date);
      CREATE TABLE factor_meta(code TEXT PRIMARY KEY, name TEXT, first_date INTEGER, last_date INTEGER,
                               latest_factor REAL, raw_bars INTEGER, events INTEGER);
    """)
    ev_rows, meta_rows = [], []
    for r in results:
        for d, f in r["events"]:
            ev_rows.append((r["code"], d, f))
        meta_rows.append((r["code"], r["name"], r["first"], r["last"], r["latest"],
                          r["raw_bars"], max(0, len(r["events"]) - 1)))
    conn.executemany("INSERT INTO factor_event VALUES (?,?,?)", ev_rows)
    conn.executemany("INSERT OR REPLACE INTO factor_meta VALUES (?,?,?,?,?,?,?)", meta_rows)
    conn.commit()
    conn.close()

    with_events = sum(1 for r in results if len(r["events"]) > 1)
    total_events = sum(max(0, len(r["events"]) - 1) for r in results)
    raw_db = sum(1 for r in results if r["raw_source"] == "stock_db")
    latest = max((r["last"] or 0) for r in results) if results else 0

    with open(CSV_OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["代码", "名称", "首日", "末日", "最新因子", "不复权K线数", "除权事件数"])
        for r in sorted(results, key=lambda x: x["code"]):
            w.writerow([r["code"], r["name"], r["first"], r["last"], r["latest"],
                        r["raw_bars"], max(0, len(r["events"]) - 1)])

    print("-" * 62)
    print("正股覆盖 %d 只（失败 %d）| 有除权事件 %d 只 | 事件合计 %d 条 | 最新日期 %s"
          % (len(results), len(fails), with_events, total_events, latest))
    print("  不复权分母来源：本地 stock.db %d 只 / 东财兜底 %d 只"
          % (raw_db, len(results) - raw_db))
    print("  -> %s" % DB)
    print("  -> %s" % CSV_OUT)

    chk = {"checked": 0, "diff": 0, "missing": 0, "details": []}
    if not args.no_check:
        chk = check_day_sample(results)
        print("  与客户端 .day 抽样比对：%d 只，不一致 %d，缺文件 %d"
              % (chk["checked"], chk["diff"], chk["missing"]))

    if args.no_check:
        level = "ok" if len(fails) == 0 else "warn"
    else:
        level = "ok" if (len(fails) == 0 and chk["diff"] == 0 and chk["checked"] > 0) else "warn"
    rep = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "pool": len(pool), "ok": len(results), "fail": len(fails),
           "with_events": with_events, "total_events": total_events,
           "latest_date": latest, "fails": fails[:20], "day_check": chk,
           "raw_source": {"stock_db": raw_db, "eastmoney": len(results) - raw_db},
           "check_mode": "api_only" if args.no_check else "qmt_sample",
           "level": level}
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("  -> %s" % REPORT)
    print("=" * 62)
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
