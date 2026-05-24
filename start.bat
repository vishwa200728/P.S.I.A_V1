@echo off
:: Check for Administrator privileges
net session >nul 2>&1
if %errorLevel% == 0 (
    goto :admin_start
) else (
    echo [SYSTEM] Requesting Administrator privileges...
    echo Set UAC = CreateObject^("Shell.Application"^) > "%temp%\getadmin.vbs"
    echo UAC.ShellExecute "%~s0", "", "", "runas", 1 >> "%temp%\getadmin.vbs"
    "%temp%\getadmin.vbs"
    exit /b
)

:admin_start
title P.S.I.A. Startup Engine (Admin)
cd /d "%~dp0"
echo =======================================================
echo           P.S.I.A. (Personal Super Intelligent Agent)
echo =======================================================
echo.

:: Check if Python is installed
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not added to your system PATH.
    echo Please install Python 3.9+ and try again.
    pause
    exit /b 1
)

:: Install/Upgrade dependencies
echo [SYSTEM] Checking and installing Python dependencies...
python -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies. Check your internet connection or Python configuration.
    pause
    exit /b 1
)

echo [SYSTEM] Dependencies checked successfully.
echo.

:: Check if Ollama command is available
where ollama >nul 2>&1
if %errorlevel% neq 0 (
    echo [WARNING] 'ollama' executable was not found in your system PATH.
    echo Make sure Ollama is installed and in your environment variables.
    echo.
) else (
    echo [SYSTEM] Ollama CLI executable found in system PATH.
)

:: Startup the API/WebSocket backend and native Python UI
if not exist "agent_workspace" mkdir "agent_workspace"
if not exist "logs" mkdir "logs"

echo [SYSTEM] Launching P.S.I.A. API/WebSocket backend...
start "P.S.I.A. API" /min cmd /c "python main.py > logs\backend.log 2>&1"

echo [SYSTEM] Waiting for API health check...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ok=$false; for($i=0; $i -lt 30; $i++){ try { $r=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8000/health' -TimeoutSec 1; if($r.StatusCode -eq 200){ $ok=$true; break } } catch {}; Start-Sleep -Milliseconds 500 }; if(-not $ok){ exit 1 }"
if %errorlevel% neq 0 (
    echo [ERROR] P.S.I.A. API did not become ready. Check logs\backend.log.
    pause
    exit /b 1
)

echo [SYSTEM] Launching P.S.I.A. Native Desktop Command Center...
python test_gui.py

pause
