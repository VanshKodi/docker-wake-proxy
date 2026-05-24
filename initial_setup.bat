@echo off
title Proxy Daemon Setup

echo ============================================
echo  Docker Wake-on-Request Proxy - Setup
echo ============================================
echo.

REM Check Python
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Download it from https://www.python.org/downloads/
    pause
    exit /b 1
)

REM Check Docker
docker --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Docker is not installed or not in PATH.
    echo Download it from https://www.docker.com/products/docker-desktop/
    pause
    exit /b 1
)

echo [OK] Python found
echo [OK] Docker found
echo.

REM Install Python dependencies
echo Installing dependencies...
pip install -r "%~dp0requirements.txt"
if %errorlevel% neq 0 (
    echo [ERROR] pip install failed.
    pause
    exit /b 1
)

echo.
echo ============================================
echo  Setup complete!
echo ============================================
echo.
echo  Quick start:
echo    1. Add a proxy service:
echo       proxy add
echo.
echo    2. Start the daemon:
echo       proxy start
echo.
echo    3. Check status:
echo       proxy status
echo.
echo  For Cloudflare Tunnel, add this to your tunnel config:
echo       http://host.docker.internal:LISTEN_PORT
echo.
pause
