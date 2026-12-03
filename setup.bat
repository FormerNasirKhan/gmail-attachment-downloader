@echo off
setlocal
cd /d "%~dp0"
echo === Gmail Bulk Attachment Downloader - setup ===
where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python was not found. Install Python 3.11+ from https://www.python.org/downloads/
  echo         and tick "Add python.exe to PATH" during installation.
  exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)"
if errorlevel 1 (
  echo [ERROR] Python 3.11 or newer is required.
  python --version
  exit /b 1
)
if not exist "backend\.venv\Scripts\python.exe" (
  echo Creating virtual environment...
  python -m venv backend\.venv || (echo [ERROR] Could not create the virtual environment. & exit /b 1)
)
echo Installing dependencies...
"backend\.venv\Scripts\python.exe" -m pip install --upgrade pip >nul
"backend\.venv\Scripts\python.exe" -m pip install -r backend\requirements.txt || (echo [ERROR] Dependency installation failed. Check your internet connection. & exit /b 1)
echo Initialising database...
pushd backend
".venv\Scripts\python.exe" -c "from app import database; database.init_db(); print('Database ready.')" || (popd & exit /b 1)
popd
if not exist "backend\.env" copy "backend\.env.example" "backend\.env" >nul
echo Setup complete.
exit /b 0
