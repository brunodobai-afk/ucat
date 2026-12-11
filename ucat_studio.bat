@echo off
cd /d "%~dp0"
python "%~dp0ucat_studio.py" %*
if errorlevel 1 pause
