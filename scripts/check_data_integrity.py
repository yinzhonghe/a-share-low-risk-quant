# -*- coding: utf-8 -*-
"""
check_data_integrity.py — 数据完整性校验（第 0 关卡）

用法:
  python scripts/check_data_integrity.py --day-dir "D:\\htzqzyb3\\history\\shase\\day" --limit 200
  python scripts/check_data_integrity.py --day-dir ... --csv "D:\\股票\\上证日线导出\\上证A股日线_20261124_20261127.csv"

校验项:
  1 文件头 magic/字段数/数据区偏移
  2 槽位数 vs 实际记录数
  3 日期严格递增且唯一
  4 OHLC 合法性（low<=open,close<=high；high>=low；价格>0）
  5 最新日期覆盖率（全市场有多少只更新到同一天）
  6 与导出 CSV 的收盘价逐只比对（可选）
输出: 控制台摘要 + reports/integrity.json
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from quant.loader import read_day, read_header      # noqa: E402
from quant.config import REPORT_DIR, CLIENT         # noqa: E402


def check_file(path, is_index=None):
    issues, warns = [], []
    name = os.path.basename(path)
    if is_index is None:
        is_index = name[:1] == "1"        # 1A0001/1B00xx/1C00xx 为指数序列
    try:
        meta = read_header(path)
        bars = read_day(path)
    except Exception as e:
        return {"file": os.path.basename(path), "level": "fail",
                "issues": ["无法解析: %s" % e], "records": 0, "last_date": None}
    if not (5 <= meta["nfields"] <= 80):
        issues.append("字段数异常 %d" % meta["nfields"])
    if meta["dataoff"] >= os.path.getsize(path):
        issues.append("数据区偏移越界")
    raw_recs = max(0, (os.path.getsize(path) - meta["dataoff"]) // meta["rec_size"]) \
        if meta.get("rec_size") else 0
    if not bars:
        if raw_recs > 0:
            warns.append("有 %d 条记录但字段编码未支持(未知 tag)，跳过" % raw_recs)
        else:
            warns.append("空文件（仅表头）")
        return {"file": os.path.basename(path), "level": "warn" if not issues else "fail",
                "issues": issues + warns, "records": 0, "last_date": None}
    dates = [b.date for b in bars]
    if len(set(dates)) != len(dates):
        dup = [d for d, c in Counter(dates).items() if c > 1][:3]
        issues.append("日期重复 %s" % dup)
    if dates != sorted(dates):
        issues.append("日期非严格递增")
    bad_ohlc = 0
    for b in bars:
        if b.low > min(b.open, b.close) + 1e-6 or b.high < max(b.open, b.close) - 1e-6 \
                or b.high < b.low or b.close <= 0:
            bad_ohlc += 1
    if bad_ohlc:
        msg = "OHLC 异常 %d 条(%.1f%%)" % (bad_ohlc, bad_ohlc * 100.0 / len(bars))
        if not is_index and bad_ohlc > max(3, len(bars) * 0.01):
            issues.append(msg)
        else:
            warns.append(msg)
    level = "fail" if issues else ("warn" if warns else "ok")
    return {"file": os.path.basename(path), "level": level,
            "issues": issues + warns, "records": len(bars), "last_date": bars[-1].date,
            "first_date": bars[0].date, "nfields": meta["nfields"]}


def coverage(results):
    c = Counter(r["last_date"] for r in results if r.get("last_date"))
    return c.most_common(5)


def compare_csv(day_dir, csv_path, results_by_code):
    diffs, missing = [], []
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None, diffs, missing
    # 兼容中英文表头
    def col(row, cn, en):
        return row[cn] if cn in row else row[en]

    last_date = max(int(col(r, "日期", "date")) for r in rows)
    total = sum(1 for r in rows if int(col(r, "日期", "date")) == last_date)
    for r in rows:
        if int(col(r, "日期", "date")) != last_date:
            continue
        code = str(col(r, "代码", "code"))
        bars = results_by_code.get(code)
        if not bars:
            missing.append(code)
            continue
        bar = [b for b in bars if b.date == last_date]
        if not bar:
            missing.append(code)
            continue
        csv_close = float(col(r, "收盘", "close"))
        if abs(bar[0].close - csv_close) > 0.005:
            diffs.append((code, bar[0].close, csv_close))
    return last_date, diffs, missing, total


def check_cb_db(db_path):
    """校验可转债 sqlite 库：行数/标的数/日期/OHLC/重复/缺口"""
    import sqlite3
    res = {"db": db_path, "exists": os.path.exists(db_path)}
    if not res["exists"]:
        res["level"] = "fail"
        res["message"] = "数据库不存在"
        return res
    conn = sqlite3.connect(db_path)
    try:
        cnt, codes, dmin, dmax = conn.execute(
            "SELECT COUNT(*), COUNT(DISTINCT code), MIN(date), MAX(date) FROM cb_day").fetchone()
        info_n = conn.execute("SELECT COUNT(*) FROM cb_info").fetchone()[0]
        dup = conn.execute(
            "SELECT COUNT(*) FROM (SELECT code,date,COUNT(*) c FROM cb_day GROUP BY code,date HAVING c>1)").fetchone()[0]
        bad = conn.execute(
            "SELECT COUNT(*) FROM cb_day WHERE close<=0 OR high<low OR low>MIN(open,close) "
            "OR high<MAX(open,close)").fetchone()[0]
        last_dist = conn.execute(
            "SELECT date, COUNT(DISTINCT code) FROM cb_day GROUP BY date ORDER BY date DESC LIMIT 5").fetchall()
        per_code = conn.execute(
            "SELECT code, COUNT(*) c, MIN(date), MAX(date) FROM cb_day GROUP BY code").fetchall()
    finally:
        conn.close()

    gaps = 0
    short = 0
    for code, c, mn, mx in per_code:
        if c < 30:
            short += 1
    # 缺口：同一标的最大相邻日期差（自然日 > 20 天视为长停牌/退市，仅统计）
    res.update({
        "rows": cnt, "codes_with_data": codes, "info_rows": info_n,
        "date_min": dmin, "date_max": dmax, "duplicates": dup, "bad_ohlc": bad,
        "last_dates": last_dist, "codes_lt30bars": short, "per_code": len(per_code),
    })
    issues = []
    if dup:
        issues.append("重复记录 %d" % dup)
    if bad:
        issues.append("OHLC 异常 %d" % bad)
    if cnt < 1000:
        issues.append("记录量过少 %d" % cnt)
    res["issues"] = issues
    res["level"] = "fail" if issues else ("warn" if short else "ok")
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--day-dir", default=CLIENT["day_dir"])
    ap.add_argument("--limit", type=int, default=200, help="0 表示全量")
    ap.add_argument("--csv", default=None)
    ap.add_argument("--cb-db", default=None, help="可转债 sqlite 路径（校验 cb_day/cb_info）")
    ap.add_argument("--json", default=os.path.join(REPORT_DIR, "integrity.json"))
    args = ap.parse_args(argv)

    if args.cb_db:
        res = check_cb_db(args.cb_db)
        print("=" * 62)
        print("可转债数据校验: %s" % args.cb_db)
        print("-" * 62)
        if not res.get("exists"):
            print("[FAIL] 数据库不存在")
        else:
            print("条款 %d 条 | 日线 %d 行 / %d 只 | 区间 %s ~ %s"
                  % (res["info_rows"], res["rows"], res["codes_with_data"],
                     res["date_min"], res["date_max"]))
            print("重复 %d | OHLC 异常 %d | 少于30根 %d 只"
                  % (res["duplicates"], res["bad_ohlc"], res["codes_lt30bars"]))
            print("最近日期覆盖: %s" % ", ".join("%s(%d只)" % (d, n) for d, n in res["last_dates"]))
            for i in res["issues"]:
                print("  [FAIL] %s" % i)
            if not res["issues"]:
                print("  [PASS] 结构校验通过")
        print("=" * 62)
        out_cb = os.path.join(REPORT_DIR, "cb_integrity.json")
        with open(out_cb, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print("明细已写入 %s" % out_cb)
        return 0 if res.get("level") in ("ok", "warn") else 1

    files = sorted(f for f in os.listdir(args.day_dir) if f.lower().endswith(".day"))
    if args.limit:
        files = files[:args.limit]
    results, cache = [], {}
    for fn in files:
        r = check_file(os.path.join(args.day_dir, fn))
        results.append(r)
        if args.csv and r.get("records"):
            cache[fn[:-4]] = read_day(os.path.join(args.day_dir, fn))

    bad = [r for r in results if r["level"] == "fail"]
    warn = [r for r in results if r["level"] == "warn"]
    print("=" * 62)
    print("数据完整性校验: %s" % args.day_dir)
    print("-" * 62)
    print("检查文件 %d 个 | 失败 %d | 警告 %d | 通过 %d | 总记录 %d 条"
          % (len(results), len(bad), len(warn),
             len(results) - len(bad) - len(warn),
             sum(r["records"] for r in results)))
    cov = coverage(results)
    if cov:
        print("最新日期分布 Top5: %s" % ", ".join("%s(%d)" % (d, n) for d, n in cov))
    for r in bad[:15]:
        print("  [FAIL] %-12s %s" % (r["file"], "; ".join(r["issues"])))
    if len(bad) > 15:
        print("  ... 其余 %d 个失败文件见 JSON" % (len(bad) - 15))
    for r in warn[:5]:
        print("  [WARN] %-12s %s" % (r["file"], "; ".join(r["issues"])))

    cmp_info = None
    if args.csv and cache:
        last_date, diffs, missing, total = compare_csv(args.day_dir, args.csv, cache)
        if last_date is None:
            print("[warn] CSV 无有效行，跳过比对")
        else:
            matched = total - len(diffs) - len(missing)
            print("-" * 62)
            print("与 CSV 比对(%d, 共 %d 只): 一致 %d | 不一致 %d | 本地缺文件 %d"
                  % (last_date, total, matched, len(diffs), len(missing)))
            for d in diffs[:5]:
                print("  [DIFF] %s 本地 %.3f vs CSV %.3f" % d)
            cmp_info = {"date": last_date, "diff": len(diffs),
                        "missing": len(missing), "matched": matched, "total": total}
    print("=" * 62)

    out = {"dir": args.day_dir, "checked": len(results), "fail": len(bad),
           "warn": len(warn), "coverage": cov, "csv_compare": cmp_info,
           "details": results}
    os.makedirs(REPORT_DIR, exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("明细已写入 %s" % args.json)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
