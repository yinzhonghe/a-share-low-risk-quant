# -*- coding: utf-8 -*-
"""导出箱体型清单 CSV，供人工浏览"""
import json, csv, os
BASE = os.environ.get("QUANT_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
p = os.path.join(BASE, "data/pattern/pattern.json")
D = json.load(open(p, encoding="utf-8"))
rows = [s for s in D["stocks"] if s["arch"] == "箱体型"]
order = {"买入区": 0, "偏下沿·可小仓": 1, "区间中部·等": 2, "偏上沿·减仓": 3, "卖出区": 4}
rows.sort(key=lambda s: (order.get(s["signal"], 9), s["box"]["pos"] if s.get("box") else 1))
out = os.path.join(BASE, "reports/箱体清单.csv")
with open(out, "w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f)
    w.writerow(["代码", "名称", "现价", "区间下沿", "区间上沿", "区间宽度%", "当前位置%",
                "触及下沿次数", "触及上沿次数", "判定", "理由"])
    for s in rows:
        b = s.get("box") or {}
        w.writerow([s["code"], s["name"], s["last"], b.get("lo"), b.get("hi"),
                    round((b.get("width") or 0) * 100, 0), round((b.get("pos") or 0) * 100, 0),
                    b.get("touch_lo"), b.get("touch_hi"), s["signal"], s["why"]])
print("导出", len(rows), "只 ->", out)
