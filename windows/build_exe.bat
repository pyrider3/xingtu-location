@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."

if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
)
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r windows\requirements.txt pyinstaller
.venv\Scripts\pyinstaller.exe --noconfirm --clean windows\星图定位.spec
copy /Y windows\星图定位.exe.config dist\星图定位\星图定位.exe.config >nul
copy /Y windows\使用说明.txt dist\星图定位\使用说明.txt >nul
echo 打包完成，输出目录：dist\星图定位\
pause
