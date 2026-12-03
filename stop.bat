@echo off
setlocal
cd /d "%~dp0"
if not exist "data\server.pid" (
  echo No running server found ^(data\server.pid is missing^).
  exit /b 0
)
set /p PID=<data\server.pid
taskkill /PID %PID% /T /F >nul 2>nul && echo Server stopped. || echo The server was not running.
del "data\server.pid" >nul 2>nul
