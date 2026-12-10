@echo off
setlocal
cd /d "%~dp0"

set "EXPO_PORT=8081"

where uv >nul 2>nul
if errorlevel 1 (
    echo [ERROR] uv is not installed or not in PATH.
    pause
    exit /b 1
)

where npx >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Node.js / npx is not installed or not in PATH.
    pause
    exit /b 1
)

if not exist "mobile\node_modules" (
    echo [1/2] Installing mobile dependencies...
    pushd mobile
    call npm install --no-audit --no-fund
    popd
)

echo [2/2] Generating Expo QR PNG and starting Metro...
echo [TIP] Make sure Web/API server is running (port 8000) for data sync.
uv run --with qrcode --with pillow python scripts/start_mobile.py --port %EXPO_PORT%
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if not "%EXIT_CODE%"=="0" (
    echo [ERROR] Mobile launcher exited with code %EXIT_CODE%.
) else (
    echo [INFO] Mobile launcher stopped.
)
pause
endlocal
