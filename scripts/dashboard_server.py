# -*- coding: utf-8 -*-
"""
dashboard_server.py — 看板本地服务（实时刷新 + 信号高亮）

启动:
  python scripts/dashboard_server.py           # 默认 127.0.0.1:8765
  python scripts/dashboard_server.py --port 8770 --no-browser

路由:
  /            看板页面（每次请求都重新生成，保证首屏不是旧数据）
  /api/state   全量状态 JSON（前端每 5 秒轮询）
  /api/health  存活探测
"""
import argparse
import json
import os
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(BASE, "scripts")
TPL = os.path.join(SCRIPTS, "dashboard_template.html")
OUT = os.path.join(BASE, "看板.html")

sys.path.insert(0, BASE)
sys.path.insert(0, SCRIPTS)
from dashboard_state import collect        # noqa: E402
import build_dashboard                     # noqa: E402

LOCK = threading.Lock()
PAGE_CACHE = {"html": None, "ts": 0}


def make_page(force=False):
    with LOCK:
        now = time.time()
        if force or not PAGE_CACHE["html"] or now - PAGE_CACHE["ts"] > 60:
            data = collect()
            with open(TPL, "r", encoding="utf-8") as f:
                tpl = f.read()
            PAGE_CACHE["html"] = tpl.replace(
                "/*__DATA__*/", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
            PAGE_CACHE["ts"] = now
        return PAGE_CACHE["html"]


class Handler(BaseHTTPRequestHandler):
    server_version = "quant-dashboard/1.0"

    def log_message(self, fmt, *args):
        pass                      # 保持控制台干净

    def _send(self, code, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html", "/看板.html"):
            self._send(200, make_page(), "text/html; charset=utf-8")
        elif path == "/api/state":
            data = collect()
            self._send(200, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/health":
            self._send(200, json.dumps({"ok": True, "ts": int(time.time())}), "application/json")
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    build_dashboard.build()          # 同时产出静态版，断网也能看
    port = args.port
    for _ in range(20):
        try:
            srv = ThreadingHTTPServer((args.host, port), Handler)
            break
        except OSError:
            port += 1
    else:
        print("端口全被占用，退出")
        return 1

    url = "http://%s:%d/" % (args.host, port)
    print("=" * 58)
    print(" 量化看板实时服务已启动")
    print("   %s" % url)
    print("   每 5 秒自动刷新；有新操作信号会闪烁 + 声音 + 标题提示")
    print("   关闭窗口即停止（静态版 看板.html 仍然可用）")
    print("=" * 58)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
