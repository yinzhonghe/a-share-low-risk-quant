# -*- coding: utf-8 -*-
"""
gen_cb_signal.py — 生成当日可转债双低信号（S1 用）

用法:
  python scripts/gen_cb_signal.py

逻辑:
  1. 取每只债最新收盘价（cb_day）
  2. 取正股最新价（东财批量行情），算转股价值与溢价率
  3. 双低值 = 转债价格 + 转股溢价率(%)
  4. 过滤：强赎公告 / 已退市 / 规模<1亿 / 评级低于AA- / 价格>150
  5. 取双低最小的 10 只，等权；与上一版信号比对算换手

输出:
  data/cb/signal_latest.json
  reports/signal_history.csv（每次追加一行摘要）
"""
import datetime
import json
import os
import sqlite3
import sys
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(BASE, "data", "cb", "cb.db")
OUT = os.path.join(BASE, "data", "cb", "signal_latest.json")
HIST = os.path.join(BASE, "reports", "signal_history.csv")
UA = {"User-Agent": "Mozilla/5.0"}

RATING_OK = {"AAA", "AA+", "AA", "AA-"}
TOPN = 10
MIN_SCALE = 1.0
MAX_PRICE = 150.0


def stock_secid(code):
    if code.startswith(("6", "9")):
        return "1." + code
    return "0." + code


def fetch_quotes(codes):
    out = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        url = "https://push2.eastmoney.com/api/qt/ulist.np/get?" + urllib.parse.urlencode({
            "fltt": 2, "invt": 2, "fields": "f2,f12,f14",
            "secids": ",".join(stock_secid(c) for c in batch)})
        try:
            d = json.loads(urllib.request.urlopen(
                urllib.request.Request(url, headers=UA), timeout=30).read().decode())
            for r in (d.get("data") or {}).get("diff") or []:
                if isinstance(r.get("f2"), (int, float)):
                    out[str(r["f12"])] = float(r["f2"])
        except Exception as e:
            print("[warn] 行情批次失败: %s" % e)
    return out


def main():
    conn = sqlite3.connect(DB)
    last = conn.execute("SELECT MAX(date) FROM cb_day").fetchone()[0]
    rows = conn.execute(
        "SELECT code, MAX(date) FROM cb_day GROUP BY code").fetchall()
    close = {}
    for code, d in rows:
        if d >= last - 10:                       # 近两周内有交易即视为在市
            c = conn.execute("SELECT close FROM cb_day WHERE code=? AND date=?",
                             (code, d)).fetchone()
            if c:
                close[code] = float(c[0])
    info = conn.execute("""SELECT code, name, rating, scale, notice_date, transfer_price,
                           convert_code, stock_name, list_date, delist_date
                           FROM cb_info""").fetchall()
    conn.close()

    need_stock = [r[6] for r in info if r[0] in close and r[6]]
    quotes = fetch_quotes(list({str(c) for c in need_stock}))

    excluded = {"强赎公告": 0, "规模不足": 0, "评级过低": 0, "价格过高": 0, "缺正股价": 0}
    pool = []
    for code, name, rating, scale, notice, tp, stock, sname, ldate, ddate in info:
        if code not in close:
            continue
        if notice:
            excluded["强赎公告"] += 1
            continue
        if ddate:
            continue
        if (scale or 0) < MIN_SCALE:
            excluded["规模不足"] += 1
            continue
        if (rating or "") not in RATING_OK:
            excluded["评级过低"] += 1
            continue
        price = close[code]
        if price > MAX_PRICE:
            excluded["价格过高"] += 1
            continue
        sp = quotes.get(str(stock)) if stock else None
        if not sp or not tp:
            excluded["缺正股价"] += 1
            continue
        conv_value = 100.0 / float(tp) * sp
        premium = price / conv_value - 1.0
        pool.append({"code": code, "name": name, "price": round(price, 3),
                     "premium": round(premium * 100, 2),
                     "double_low": round(price + premium * 100, 2),
                     "rating": rating, "scale": scale,
                     "stock": stock, "stock_name": sname})

    pool.sort(key=lambda x: x["double_low"])
    picks = pool[:TOPN]
    prev = None
    if os.path.exists(OUT):
        try:
            prev = json.loads(open(OUT, encoding="utf-8").read())
        except Exception:
            prev = None

    def turnover(cur, old):
        if not old:
            return None
        a = {p["code"] for p in cur}
        b = {p["code"] for p in (old.get("picks") or [])}
        return round(len(a - b) / max(len(a), 1), 2)

    res = {"date": int(last), "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
           "universe": len(close), "eligible": len(pool), "excluded": excluded,
           "picks": picks,
           "turnover_vs_prev": turnover(picks, prev),
           "weights": {p["code"]: round(1.0 / len(picks), 4) for p in picks} if picks else {}}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    os.makedirs(os.path.dirname(HIST), exist_ok=True)
    head = not os.path.exists(HIST)
    with open(HIST, "a", encoding="utf-8-sig", newline="") as f:
        if head:
            f.write("日期,候选数,可买数,入选,换手率,强赎剔除,规模剔除,评级剔除,价格剔除,缺正股\n")
        f.write("%d,%d,%d,%d,%s,%d,%d,%d,%d,%d\n" % (
            last, res["universe"], len(pool), len(picks), res["turnover_vs_prev"],
            excluded["强赎公告"], excluded["规模不足"], excluded["评级过低"],
            excluded["价格过高"], excluded["缺正股价"]))

    print("=" * 58)
    print("可转债双低信号  %d" % last)
    print("-" * 58)
    print("在市 %d 只 | 过滤后可买 %d 只 | 入选 %d 只 | 较上次换手 %s"
          % (len(close), len(pool), len(picks), res["turnover_vs_prev"]))
    print("剔除: 强赎 %d | 规模 %d | 评级 %d | 价格 %d | 缺正股价 %d"
          % (excluded["强赎公告"], excluded["规模不足"], excluded["评级过低"],
             excluded["价格过高"], excluded["缺正股价"]))
    for i, p in enumerate(picks, 1):
        print("  %2d. %s %-6s 价 %7.2f  溢价 %6.2f%%  双低 %7.2f  %s"
              % (i, p["code"], p["name"], p["price"], p["premium"],
                 p["double_low"], p["rating"]))
    print("=" * 58)
    print("输出 %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
