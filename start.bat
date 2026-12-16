@echo off
setlocal EnableExtensions

cd /d "%~dp0"

echo [FeatherFoley] Checking prerequisites...
where uv >nul 2>nul
if errorlevel 1 (
    echo [ERROR] 'uv' was not found on PATH. Install it from https://docs.astral.sh/uv/
    pause
    exit /b 1
)

where npm >nul 2>nul
if errorlevel 1 (
    echo [ERROR] 'npm' was not found on PATH. Install Node.js 20+ from https://nodejs.org/
    pause
    exit /b 1
)

if not exist "config.toml" (
    if exist "config.example.toml" (
        echo [FeatherFoley] Creating config.toml from config.example.toml...
        copy /Y "config.example.toml" "config.toml" >nul
    )
)

echo [FeatherFoley] Syncing Python environment via uv...
call uv sync --locked
if errorlevel 1 (
    echo [ERROR] 'uv sync --locked' failed. If uv.lock is out of date, run 'uv lock' first.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\ensure-path.ps1" -Dir "%~dp0.venv\Scripts"

echo [FeatherFoley] Installing and building Web UI...
pushd web
call npm install --no-audit --no-fund
if errorlevel 1 (
    popd
    echo [ERROR] 'npm install' failed.
    pause
    exit /b 1
)
call npm run build
if errorlevel 1 (
    popd
    echo [ERROR] 'npm run build' failed.
    pause
    exit /b 1
)
popd

echo [FeatherFoley] Starting server at http://127.0.0.1:8765 ...
call uv run featherfoley serve --open %*
