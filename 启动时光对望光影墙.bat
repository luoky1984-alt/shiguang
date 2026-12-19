@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "APP_DIR=%cd%"
set "U2NET_HOME=%APP_DIR%\resources"
set "LIGHTWALL_SOURCE_PKG_DIR=%APP_DIR%\resources\source-pkg"
set "LIGHTWALL_REMBG_PYTHON=%APP_DIR%\runtime\python\python.exe"
set "LIGHTWALL_HOST=127.0.0.1"
set "LIGHTWALL_PORT=8890"
set "PYTHONPATH=%APP_DIR%"
set "PYTHONUTF8=1"
if not exist "%LIGHTWALL_REMBG_PYTHON%" (
  echo 未找到内置 Python：%LIGHTWALL_REMBG_PYTHON%
  pause
  exit /b 1
)
echo 正在启动时光对望光影墙本机服务...
start "时光对望光影墙" /min "%LIGHTWALL_REMBG_PYTHON%" "%APP_DIR%\scripts\launch_env.py"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:8890/"
echo 已打开浏览器。关闭本窗口不会立即停止服务；可用「停止服务.bat」。
pause
