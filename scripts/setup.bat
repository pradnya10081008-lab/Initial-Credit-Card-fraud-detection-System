@echo off
REM ============================================================================
REM  One-time setup: creates the Python environment, installs the packages,
REM  and creates .env from .env.example if it does not exist yet.
REM  Run this once from the project folder:   scripts\setup.bat
REM ============================================================================
setlocal
cd /d "%~dp0\.."

echo.
echo [1/4] Checking Python...
set "PY312=py -3.12"
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY312=%LocalAppData%\Programs\Python\Python312\python.exe"
%PY312% --version >nul 2>&1
if errorlevel 1 ( echo Python 3.12 was not found. Install it from https://www.python.org/downloads/ & exit /b 1 )

echo [2/4] Creating the virtual environment in .venv ...
if not exist ".venv\Scripts\python.exe" (
  %PY312% -m venv .venv || (echo Could not create the Python 3.12 virtual environment. & exit /b 1)
)
".venv\Scripts\python.exe" -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" || (echo The existing .venv is not Python 3.12. Remove .venv and run setup again. & exit /b 1)

echo [3/4] Installing the packages (this can take a few minutes)...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt -r requirements-cloud.txt -r requirements-local.txt pytest httpx || (echo Package installation failed. & exit /b 1)

echo [4/4] Preparing your settings file...
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo Created .env from .env.example.
  echo .env contains blank API tokens and uses the embedded local database by default.
  echo Set your own API tokens only if you need authenticated API routes.
) else (
  echo .env already exists. It was left unchanged.
)

echo.
echo Setup finished. Next steps are in the README, section "Start the application on Windows".
endlocal
