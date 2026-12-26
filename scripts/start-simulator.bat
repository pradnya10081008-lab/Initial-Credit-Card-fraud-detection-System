@echo off
REM Runs the demonstration transaction feed. It keeps running until you close the window or press Ctrl+C.
REM Use the Start / Pause / Stop buttons on the Fraud Intelligence page, or the commands in the README.
setlocal
cd /d "%~dp0\.."
if not exist ".env" ( echo No .env file. Run scripts\setup.bat first. & exit /b 1 )
if not exist ".venv\Scripts\python.exe" ( echo Run scripts\setup.bat first. & exit /b 1 )
echo Simulator started. Watch the dashboard. Press Ctrl+C to stop this window.
".venv\Scripts\python.exe" -m pipeline.simulator --start
endlocal
