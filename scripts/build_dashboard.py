# -*- coding: utf-8 -*-
"""
build_dashboard.py — 生成静态单文件看板 看板.html（离线可双击打开）

用法:
  python scripts/build_dashboard.py          # 生成 看板.html
  python scripts/build_dashboard.py --open   # 生成后自动用浏览器打开

状态汇总全部在 scripts/dashboard_state.py 的 collect()，
实时版（5 秒轮询）由 scripts/dashboard_server.py 提供。
"""
import argparse
import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(BASE, "scripts")
OUT = os.path.join(BASE, "看板.html")
TPL = os.path.join(SCRIPTS, "dashboard_template.html")

sys.path.insert(0, BASE)
sys.path.insert(0, SCRIPTS)
from dashboard_state import collect        # noqa: E402
from action_guide import GUIDES, DAILY_PLAN  # noqa: E402


def render(data, live=False):
    with open(TPL, "r", encoding="utf-8") as f:
        html = f.read()
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = html.replace("/*__DATA__*/", payload)
    # 操作手册 + 每日清单：静态页与实时页共用同一份知识库，避免文案写两遍走样
    html = html.replace("/*__GUIDES__*/",
                        json.dumps(GUIDES, ensure_ascii=False, separators=(",", ":")))
    html = html.replace("/*__PLAN__*/",
                        json.dumps(DAILY_PLAN, ensure_ascii=False, separators=(",", ":")))
    html = html.replace("/*__LIVE__*/", "true" if live else "false")
    return html

def build():
    data = collect()
    html = render(data, live=False)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html)
    print("看板已生成: %s (%.1f KB)  数据时间 %s  告警 %d 条"
          % (OUT, os.path.getsize(OUT) / 1024, data["generated"], len(data["alerts"])))
    for a in data["alerts"]:
        print("   [%s] %s -> %s" % (a["level"], a["text"], a["action"]))
    return OUT


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    args = ap.parse_args()
    path = build()
    if args.open:
        subprocess.Popen(["cmd", "/c", "start", "", path], shell=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
