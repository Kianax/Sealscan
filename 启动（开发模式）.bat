@echo off
rem 开发模式启动：用 Python 3.8 直接运行源码（改代码后重新双击即可生效）。
rem 查找顺序：SEALSCAN_PYTHONW -> 项目旁 Python38e -> 项目内 python38 -> PATH。
setlocal
cd /d "%~dp0"

set "PYW="
if defined SEALSCAN_PYTHONW if exist "%SEALSCAN_PYTHONW%" set "PYW=%SEALSCAN_PYTHONW%"
if not defined PYW if exist "%~dp0..\Python38e\pythonw.exe" set "PYW=%~dp0..\Python38e\pythonw.exe"
if not defined PYW if exist "%~dp0python38\pythonw.exe" set "PYW=%~dp0python38\pythonw.exe"
if not defined PYW for %%P in (pythonw.exe) do if not defined PYW set "PYW=%%~$PATH:P"

if not defined PYW (
    echo 找不到 Python 3.8 的 pythonw.exe。
    echo 请安装 Python 3.8，或把便携 Python 放到项目旁的 Python38e 目录，
    echo 或设置 SEALSCAN_PYTHONW 指向 pythonw.exe。
    pause
    exit /b 1
)

start "" "%PYW%" "%~dp0main.py"
