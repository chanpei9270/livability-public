@echo off
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 server.py --open
  goto end
)
where python >nul 2>nul
if not errorlevel 1 (
  python server.py --open
  goto end
)
echo Python 3.11 or newer is required: https://www.python.org/downloads/
:end
pause
