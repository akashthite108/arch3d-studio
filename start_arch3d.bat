@echo off
title Arch3D Exact Studio v2.1
cd /d "%~dp0"
call .venv\Scripts\activate.bat
echo.
echo  Arch3D Exact Studio
echo  On this computer : http://127.0.0.1:8000
echo  On your phone    : http://YOUR-PC-IP:8000  (same Wi-Fi; the studio sidebar shows the exact address)
echo  If the phone cannot connect, allow Python through Windows Firewall (Private networks).
echo.
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
