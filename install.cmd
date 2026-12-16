@echo off
rem BeatNeat's guided installer: double-click this file, or run it with the install.ps1 arguments.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "MP3C_EXIT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %MP3C_EXIT%
