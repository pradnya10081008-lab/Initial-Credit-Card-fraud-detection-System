@echo off
REM ==========================================================================
REM  ONE-CLICK START for Windows (no Docker needed).
REM  Double-click this file. The first run takes a few minutes (installs packages).
REM  Then open http://localhost:8501 in your browser.
REM ==========================================================================
setlocal
cd /d "%~dp0"

echo.
echo [1/4] Checking Python...
set "PY312=py -3.12"
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY312=%LocalAppData%\Programs\Python\Python312\python.exe"
%PY312% --version >nul 2>&1
if errorlevel 1 ( echo Python 3.12 was not found. Install it from https://www.python.org/downloads/. & pause & exit /b 1 )

echo [2/4] Preparing packages (first run only, a few minutes)...
if not exist ".venv\Scripts\python.exe" (
  %PY312% -m venv .venv || (echo Could not create the environment. & pause & exit /b 1)
)
".venv\Scripts\python.exe" -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" || (echo The existing .venv is not Python 3.12. Remove .venv and run RUN_ME.bat again. & pause & exit /b 1)
".venv\Scripts\python.exe" -c "import pandas, numpy, streamlit, folium, streamlit_folium, sqlalchemy, psycopg, fastapi, uvicorn, pgserver, dotenv" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt -r requirements-cloud.txt -r requirements-local.txt || (echo Package installation failed. Check your internet connection. & pause & exit /b 1)
)

echo [3/4] Starting the database and applying migrations...
if not exist ".env" copy ".env.example" ".env" >nul
".venv\Scripts\python.exe" -m pipeline.migrate || (echo Database setup failed. See the message above. & pause & exit /b 1)

echo [4/4] Starting the simulated transaction feed and the dashboard...
start "Fraud simulator (demo)" /min ".venv\Scripts\python.exe" -m pipeline.simulator --start
start "Fraud API (local)" /min ".venv\Scripts\python.exe" -m uvicorn pipeline.api:app --host 127.0.0.1 --port 8000
echo.
echo The dashboard is starting. Open  http://localhost:8501  in your browser.
echo API: http://127.0.0.1:8000/docs
echo Close this window to stop the dashboard. Close the simulator and API windows to stop them too.
".venv\Scripts\python.exe" -m streamlit run app\main.py --server.port 8501 --server.address 127.0.0.1 --browser.gatherUsageStats false
endlocal
