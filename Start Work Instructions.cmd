@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment is missing. Run Setup Work Instructions.cmd first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -B -m work_instruction.standalone
if errorlevel 1 pause
