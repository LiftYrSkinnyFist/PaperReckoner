@echo off
cd /d "%~dp0"
start "PaperReckoner" python engine\web_app.py
timeout /t 3 /nobreak >nul
start "" http://127.0.0.1:8702
