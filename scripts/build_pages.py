# -*- coding: utf-8 -*-
"""
build_pages.py — 生成 GitHub Pages 用的静态看板 docs/index.html

用法:
  python scripts/build_pages.py

产物:
  docs/index.html   可直接被 GitHub Pages 从 main 分支 /docs 目录发布
  docs/.nojekyll    关闭 Jekyll，避免下划线文件被忽略
"""
import os
import shutil
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(BASE, "看板.html")
DOCS = os.path.join(BASE, "docs")
INDEX = os.path.join(DOCS, "index.html")


def main():
    subprocess.check_call(
        [sys.executable, os.path.join(BASE, "scripts", "build_dashboard.py")],
        cwd=BASE,
    )
    os.makedirs(DOCS, exist_ok=True)
    shutil.copyfile(STATIC, INDEX)
    with open(os.path.join(DOCS, ".nojekyll"), "w", encoding="utf-8"):
        pass
    print("Pages 已生成: %s (%.1f KB)" % (INDEX, os.path.getsize(INDEX) / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
