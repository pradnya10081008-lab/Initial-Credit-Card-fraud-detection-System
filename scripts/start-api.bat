@echo off
REM Starts the local API on this computer only. Protected routes require your own API tokens in .env.
setlocal
cd /d "%~dp0\.."
if not exist ".venv\Scripts\python.exe" ( echo Run scripts\setup.bat first. & exit /b 1 )
if not exist ".env" ( echo No .env file. Run scripts\setup.bat first. & exit /b 1 )
echo API: http://127.0.0.1:8000
echo Local API documentation: http://127.0.0.1:8000/docs
".venv\Scripts\python.exe" -m uvicorn pipeline.api:app --host 127.0.0.1 --port 8000
endlocal
