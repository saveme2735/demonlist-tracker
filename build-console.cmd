@echo off
setlocal
where.exe cmake.exe >nul 2>nul
if errorlevel 1 (
    echo Install CMake and the Visual Studio Desktop development with C++ workload.
    exit /b 1
)
cmake.exe -S "%~dp0." -B "%~dp0build" -A x64
if errorlevel 1 exit /b 1
cmake.exe --build "%~dp0build" --config Release --parallel
exit /b %ERRORLEVEL%
