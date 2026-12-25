@echo off
setlocal
chcp 65001 >nul
if not exist "%~dp0build\demonlist-console.exe" (
    call "%~dp0build-console.cmd"
    if errorlevel 1 goto finish
)
"%~dp0build\demonlist-console.exe" %*
:finish
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" (
    echo Press any key to close...
    pause >nul
)
exit /b %RESULT%
