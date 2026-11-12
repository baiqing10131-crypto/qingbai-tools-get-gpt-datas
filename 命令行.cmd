@echo off
setlocal
cd /d "%~dp0"
if not exist "%~dp0runtime\python.exe" (
  echo Private runtime is missing. Extract the full portable ZIP.
  exit /b 1
)
"%~dp0runtime\python.exe" -B "%~dp0codex_data.py" %*
