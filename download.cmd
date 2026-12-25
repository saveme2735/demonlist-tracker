@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
if exist "%~dp0runtime\python.exe" (
    "%~dp0runtime\python.exe" -X utf8 -u "%~dp0demonlist.py" %*
    goto finish
)
set "PYEXE="
where.exe py.exe >nul 2>nul
if not errorlevel 1 (
    py.exe -3 "%~dp0demonlist.py" %*
    goto finish
)
for /f "usebackq delims=" %%D in (`powershell.exe -NoProfile -Command "try { (Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime*' -ErrorAction Stop | Select-Object -First 1).InstallLocation } catch {}"`) do (
    if exist "%%D\dependencies\python\python.exe" set "PYEXE=%%D\dependencies\python\python.exe"
)
if not defined PYEXE if exist "%USERPROFILE%\python\python.exe" set "PYEXE=%USERPROFILE%\python\python.exe"
if not defined PYEXE set "PYEXE=python.exe"
"%PYEXE%" "%~dp0demonlist.py" %*
:finish
set "RESULT=%ERRORLEVEL%"
if "%~1"=="" (
    echo Press any key to close...
    pause >nul
)
exit /b %RESULT%
