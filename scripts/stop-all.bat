@echo off
REM Stops the database container. Data is kept. Close the dashboard and simulator windows yourself (Ctrl+C).
setlocal
cd /d "%~dp0\.."
docker compose --env-file .env stop
echo Database stopped. Your data is kept. To erase it completely: docker compose down -v
endlocal
