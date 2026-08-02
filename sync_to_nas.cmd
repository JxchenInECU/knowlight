@echo off
chcp 936 >nul
REM ============================================================
REM  sync_to_nas.cmd - knowlight 同步到 NAS（带菜单 + 进度面板）
REM
REM  双击运行：显示菜单选择模式，调用 python 进度面板执行同步。
REM  前置条件：MSYS2 (C:\msys64) + Windows Python 3 已装。
REM  本文件已加入 .gitignore，不提交 GitHub。
REM ============================================================

setlocal enabledelayedexpansion

REM --- 定位脚本所在目录 ---
set "SCRIPT_DIR=%~dp0"
set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

REM --- 定位 Windows Python ---
set "PY="
where python >nul 2>nul && (
  for /f "delims=" %%I in ('where python') do (
    if "!PY!"=="" set "PY=%%I"
  )
)
if "!PY!"=="" (
  where py >nul 2>nul && set "PY=py -3"
)
if "!PY!"=="" (
  echo [ERROR] 未找到 Python。请安装 Python 3 并加入 PATH。
  pause
  exit /b 1
)

REM --- 定位 MSYS2（进度面板最终会调用它跑 rsync）---
if not exist "C:\msys64\usr\bin\bash.exe" (
  echo [ERROR] 未找到 MSYS2。请安装到 C:\msys64 并 pacman -S rsync openssh
  pause
  exit /b 1
)

:MENU
echo.
echo   ============================================================
echo                    knowlight 同步到 NAS
echo   ============================================================
echo.
echo     [1]  正常增量同步（推荐）
echo     [2]  预演 dry-run（只看不传）
echo     [3]  同步但不删除（保留 NAS 多余文件）
echo     [Q]  退出
echo.
set "CHOICE="
set /p "CHOICE=请选择 [1/2/3/Q]: "

if /i "!CHOICE!"=="1" set "MODE=" & goto RUN
if /i "!CHOICE!"=="2" set "MODE=--dry-run" & goto RUN
if /i "!CHOICE!"=="3" set "MODE=--no-delete" & goto RUN
if /i "!CHOICE!"=="Q" exit /b 0
echo.
echo   无效选择，请重新输入。
goto MENU

:RUN
echo.
echo   启动同步...
echo   ------------------------------------------------------------
"!PY!" "%SCRIPT_DIR%\sync_to_nas.py" %MODE%
set "RC=%ERRORLEVEL%"
echo.
if "!RC!"=="0" (
  echo   ------------------------------------------------------------
  echo   完成。按任意键关闭窗口。
) else (
  echo   ------------------------------------------------------------
  echo   [FAILED] 退出码 !RC!
)
pause >nul
exit /b %RC%
