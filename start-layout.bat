@echo off
setlocal
set "PATH=%SystemRoot%\System32;%PATH%"
cd /d "%~dp0"

rem Layout workbench local services: backend FastAPI (127.0.0.1:8000) + frontend Vite (127.0.0.1:5173)
rem Usage: run start-layout.bat from the repo root; stop with stop-layout.bat
rem Optional: set LAYOUT_WORKSPACES_DIR / LAYOUT_DB_PATH before running to isolate workspaces and DB (default: output/)
rem Note: keep this file ASCII-only and avoid chcp, non-ASCII text can break cmd parsing.

set "PYTHON=%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe"
if not exist "%PYTHON%" (
  echo [layout] Python 3.12 not found: %PYTHON%
  echo [layout] Edit the PYTHON variable in this script if Python lives elsewhere.
  exit /b 1
)
if not exist "web\ui\package.json" (
  echo [layout] web\ui\package.json not found. Run this script from the repo root.
  exit /b 1
)

netstat -ano | findstr /R /C:":8000 .*LISTENING" >nul && (
  echo [layout] Port 8000 is already in use. Run stop-layout.bat first.
  exit /b 1
)
netstat -ano | findstr /R /C:":5173 .*LISTENING" >nul && (
  echo [layout] Port 5173 is already in use. Run stop-layout.bat first.
  exit /b 1
)

set "PYTHONPATH=%~dp0"
start "Layout backend 8000" "%PYTHON%" -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000
start "Layout frontend 5173" cmd /c npm --prefix web\ui run dev -- --host 127.0.0.1 --port 5173 --strictPort

echo [layout] Waiting for the backend to become ready (up to 30 seconds)...
set "READY="
where curl >nul 2>&1 && set "HAVE_CURL=1"
if defined HAVE_CURL (
  for /l %%i in (1,1,30) do (
    if not defined READY (
      curl -s -o nul -f http://127.0.0.1:8000/api/health
      if not errorlevel 1 set "READY=1"
      if not defined READY ping -n 2 127.0.0.1 >nul
    )
  )
)

if defined READY (
  echo [layout] Backend ready: http://127.0.0.1:8000/api/health
) else (
  echo [layout] Backend not ready within 30 seconds. Check the "Layout backend 8000" window.
)
echo [layout] Frontend: http://127.0.0.1:5173
echo [layout] Stop services: stop-layout.bat
endlocal
