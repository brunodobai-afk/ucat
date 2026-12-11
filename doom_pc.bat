@echo off
cd /d "%~dp0"
python doom_pc.py --verbose %*
if errorlevel 1 pause
