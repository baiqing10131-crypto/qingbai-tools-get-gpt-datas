@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0runtime\pythonw.exe" (
  start "" /D "%~dp0" "%~dp0runtime\pythonw.exe" -B "%~dp0portable_start.py"
  exit /b 0
)
echo Private runtime is missing. Please extract the full portable ZIP.
echo Developer fallback: Python 3.14 is required.
py -3.14 portable_start.py
if errorlevel 1 pause
