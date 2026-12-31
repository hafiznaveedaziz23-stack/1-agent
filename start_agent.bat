@echo off
title King 24/7 AI Agent
cd /d "%~dp0"
set PYTHONDONTWRITEBYTECODE=1
:loop
echo [%date% %time%] Starting King 24/7 AI Agent on http://127.0.0.1:8000 ...
python app.py
echo [%date% %time%] Server stopped unexpectedly, restarting in 5 seconds...
timeout /t 5 /nobreak >nul
goto loop
