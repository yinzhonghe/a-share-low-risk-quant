@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 量化看板 实时服务
python scripts\dashboard_server.py
echo.
echo 服务已退出，按任意键关闭窗口...
pause >nul
