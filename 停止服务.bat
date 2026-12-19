@echo off
chcp 65001 >nul
echo 正在结束本机 8890 端口上的时光对望服务...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr :8890 ^| findstr LISTENING') do (
  taskkill /PID %%a /F >nul 2>&1
)
echo 完成。
pause
