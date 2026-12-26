@echo off
REM Starts the Streamlit dashboard. Start scripts\start-api.bat separately for the API.
setlocal
cd /d "%~dp0\.."
if not exist ".env" ( echo No .env file. Run scripts\setup.bat first. & exit /b 1 )
if not exist ".venv\Scripts\python.exe" ( echo Run scripts\setup.bat first. & exit /b 1 )
echo Dashboard: http://localhost:8501    (close this window to stop it)
".venv\Scripts\python.exe" -m streamlit run app/main.py --server.port 8501 --server.address 127.0.0.1
endlocal
