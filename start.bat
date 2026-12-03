@echo off
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
  call setup.bat || (pause & exit /b 1)
)
if not exist "backend\credentials.json" (
  echo.
  echo [NOTICE] backend\credentials.json not found. The app will start, but you cannot connect Gmail
  echo          until you add your Google OAuth file. See README.md - "Google Cloud setup".
  echo.
)
cd backend
echo Starting... the browser opens automatically at http://127.0.0.1:8000
".venv\Scripts\python.exe" -m app.run
echo.
echo The server has stopped.
pause
