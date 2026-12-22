@echo off
setlocal
cd /d "%~dp0" || goto :folder_error
where.exe python >nul 2>&1 || goto :python_error
python -B overlay_app.py --capture
set "rc=%errorlevel%"
if "%rc%"=="0" exit /b 0
echo Overlay exited with code %rc%.
pause
exit /b %rc%

:python_error
echo ERROR: Python was not found. Check your PATH.
pause
exit /b 1

:folder_error
echo ERROR: Cannot open the overlay folder.
pause
exit /b 1
