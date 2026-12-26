@echo off
REM Starts PostgreSQL in Docker Desktop, applies the database migrations, and waits until it is ready.
setlocal
cd /d "%~dp0\.."

if not exist ".env" (
  echo No .env file found. Run scripts\setup.bat first and fill in .env.
  exit /b 1
)
docker version >nul 2>&1
if errorlevel 1 (
  echo Docker is not running. Start Docker Desktop, wait until it says "Engine running", then try again.
  exit /b 1
)

echo Starting PostgreSQL...
docker compose --env-file .env up -d
if errorlevel 1 ( echo Could not start PostgreSQL. See the message above. & exit /b 1 )

echo Waiting for the database to accept connections...
set /a tries=0
:wait
docker compose --env-file .env exec -T postgres pg_isready -U postgres -d fraud >nul 2>&1
if errorlevel 1 (
  set /a tries+=1
  if %tries% GEQ 30 ( echo The database did not become ready in time. Run: docker compose logs postgres & exit /b 1 )
  timeout /t 2 /nobreak >nul
  goto wait
)

echo Applying database migrations...
".venv\Scripts\python.exe" -m pipeline.migrate
if errorlevel 1 ( echo Migrations failed. The error is shown above. & exit /b 1 )

echo.
echo PostgreSQL is ready and migrated. Next: scripts\start-dashboard.bat
endlocal
