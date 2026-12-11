@echo off
if "%~1"=="" (
    echo Usage: check_ucat.bat ^<file.ucat^> [--strict] [--asm] [--json]
    exit /b 1
)
python "%~dp0ucat_studio.py" --verify %*
