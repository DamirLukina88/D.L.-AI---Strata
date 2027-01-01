@echo off
rem Installs the demo on Windows: double-click this file. The work is done by install.ps1, which also explains the options.
rem Windows does not run PowerShell scripts by default. "Bypass" allows it for this one start and changes no setting.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set RESULT=%ERRORLEVEL%
rem Keeps the window open after a double-click, so that the last lines can be read.
if not defined VOICE_NO_PAUSE pause
exit /b %RESULT%
