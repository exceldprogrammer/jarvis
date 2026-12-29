@echo off
cd /d "%~dp0"
where py >nul 2>nul || (echo Python is missing. Install Python 3.12 from https://www.python.org/downloads/ then run this again. & pause & exit /b 1)
if not exist venv py -3 -m venv venv || (pause & exit /b 1)
venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
venv\Scripts\python -m jarvis.setup %*
pause
