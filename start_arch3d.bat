@echo off
title Arch3D Exact Studio v2.1
cd /d "%~dp0"
call .venv\Scripts\activate.bat
uvicorn main:app --reload
