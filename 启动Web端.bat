@echo off
setlocal
cd /d "%~dp0"

set "PORT=8000"
set "PYTHONPATH=%CD%"

where uv >nul 2>nul
if errorlevel 1 (
    echo [ERROR] uv is not installed or not in PATH.
    echo Please install uv first: https://docs.astral.sh/uv/
    pause
    exit /b 1
)

if not exist ".env" (
    echo [INFO] .env not found. Defaults will be used. Copy .env.example to .env for full features.
)

uv run --python 3.12 --with-requirements requirements.txt python scripts/start_web.py --port %PORT%
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if not "%EXIT_CODE%"=="0" (
    echo [ERROR] Web server exited with code %EXIT_CODE%.
) else (
    echo [INFO] Web server stopped.
)
pause
endlocal
