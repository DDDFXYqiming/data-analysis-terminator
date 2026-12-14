@echo off
setlocal
cd /d "%~dp0"
set "DAT_PYTHON=python"
if exist ".venv_win\Scripts\python.exe" set "DAT_PYTHON=.venv_win\Scripts\python.exe"
if exist ".venv\Scripts\python.exe" set "DAT_PYTHON=.venv\Scripts\python.exe"
"%DAT_PYTHON%" -m terminator %*
exit /b %ERRORLEVEL%
