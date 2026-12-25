@echo off
setlocal
set "PATH=%SystemRoot%\System32;%PATH%"

rem Layout workbench local services stop script: kill the listeners on 8000 (backend) and 5173 (frontend) with their child processes
rem Note: it kills by port, so any other program holding these ports will be terminated too.
rem Note: keep this file ASCII-only and avoid chcp, non-ASCII text can break cmd parsing.

set "KILLED=0"
for /f "tokens=4,5" %%a in ('netstat -ano ^| findstr /R /C:":8000 .*LISTENING" /C:":5173 .*LISTENING"') do (
  echo [layout] Killing PID %%b ^(%%a^)
  taskkill /PID %%b /T /F >nul 2>&1
  set /a KILLED+=1
)

if "%KILLED%"=="0" (
  echo [layout] No service listening on 8000 / 5173
) else (
  echo [layout] Terminated %KILLED% listener process^(es^)
)
endlocal
