@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
if not exist ".venv\Scripts\python.exe" (
  echo Python 3.10 or newer is required: https://www.python.org/downloads/
  echo Tick "Add python.exe to PATH" when installing, then run this file again.
  pause
  exit /b 1
)
:install
echo Checking components, please wait...
".venv\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo Install failed. Check the internet connection and run this file again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" desktop.py
if not errorlevel 1 echo Desktop icon "AMV Maker" created. Next time, just double-click it.
start "" ".venv\Scripts\pythonw.exe" "%~dp0app.py"
timeout /t 4 >nul
