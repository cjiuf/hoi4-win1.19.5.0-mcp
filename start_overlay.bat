@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "PY_CMD="
call :try_py python
if not defined PY_CMD call :try_py "py -3"
if not defined PY_CMD call :try_py python3

if not defined PY_CMD goto :no_py

echo [SiliconOKW] Starting in-game transparent HUD overlay...
echo [SiliconOKW] Python : %PY_CMD%
echo [SiliconOKW] Hotkeys: F9 Show/Hide ^| F10 Click-Through Lock
echo [SiliconOKW] Sources: Auto-detect Arena (18420) / MCP (18421)
echo.

%PY_CMD% "%~dp0clausewitz.py" overlay --standalone %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" goto :failed
exit /b 0

:no_py
echo [SiliconOKW] ERROR: Python 3 with tkinter not found in PATH.
echo.
pause
exit /b 1

:failed
echo.
echo [SiliconOKW] Overlay exited with error code %RC%. See output above.
pause
exit /b %RC%

:try_py
%~1 -c "import tkinter" >nul 2>nul
if not errorlevel 1 set "PY_CMD=%~1"
exit /b 0
