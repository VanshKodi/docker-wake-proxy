@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

:: Check if already in PATH
echo %PATH% | findstr /i /c:"%SCRIPT_DIR%" >nul
if not errorlevel 1 (
    echo Already in PATH: %SCRIPT_DIR%
    goto done
)

:: Add to user PATH permanently
for /f "tokens=2*" %%A in ('reg query "HKCU\Environment" /v PATH 2^>nul') do set "CURRENT_PATH=%%B"

if defined CURRENT_PATH (
    setx PATH "%CURRENT_PATH%;%SCRIPT_DIR%"
) else (
    setx PATH "%SCRIPT_DIR%"
)

echo Added to PATH: %SCRIPT_DIR%
echo.
echo Open a NEW terminal window and you can now run:
echo   proxy start
echo   proxy list
echo   proxy status
echo   proxy add
echo   proxy remove ^<container_id^>

:done
endlocal
pause