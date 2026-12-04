@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo 找不到 .venv。請在這台開發用電腦先建立虛擬環境。
  exit /b 1
)
".venv\Scripts\python.exe" "%~dp0build_portable.py"
exit /b %ERRORLEVEL%
