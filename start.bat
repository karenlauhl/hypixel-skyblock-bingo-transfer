@echo off
setlocal
rem Serves the Bingo Transfer Planner website (docs\) locally and opens it in the browser.
cd /d "%~dp0"

set PORT=8000
if not "%~1"=="" set PORT=%~1

set PY=
where py >nul 2>&1 && set PY=py
if not defined PY where python >nul 2>&1 && set PY=python
if not defined PY (
    echo Python was not found. Install it from https://www.python.org/downloads/ and try again.
    pause
    exit /b 1
)

echo Starting server at http://localhost:%PORT%  (press Ctrl+C to stop)
start "" "http://localhost:%PORT%"
%PY% -m http.server %PORT% -d docs
pause
