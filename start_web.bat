@echo off
setlocal
cd /d "%~dp0"

rem 优先用这台机器捆绑的 Python 运行时，找不到就退回系统 PATH 里的 python
set "PY=C:\Users\l1897\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"

rem 双击运行时会自动打开浏览器；VLR_NO_BROWSER=1 时跳过（便于测试）
if "%VLR_NO_BROWSER%"=="" start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8000"

echo 正在启动 VLR.gg 数据抓取界面... 关闭本窗口即可停止服务。
"%PY%" web_app.py --port 8000
