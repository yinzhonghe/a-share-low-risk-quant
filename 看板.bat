@echo off
chcp 65001 >nul
cd /d "%~dp0"
python scripts\build_dashboard.py
if errorlevel 1 pause
start "" "看板.html"
