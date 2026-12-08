@echo off
title Arch3D Exact Studio v2.0
cd /d D:\projects\arch3d-studio
call .venv\Scripts\activate.bat
uvicorn main:app --reload
