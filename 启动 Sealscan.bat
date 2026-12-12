@echo off
rem 启动 Sealscan：直接运行源码（Python 3.8），永远是最新版本。
rem 优先使用 SEALSCAN_PYTHONW 指定的解释器，其次查找项目旁的 Python38e，
rem 最后使用 PATH 中的 pythonw。独立发布版见 使用说明.txt。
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
