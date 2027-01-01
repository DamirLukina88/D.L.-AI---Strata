@echo off
rem Starts the demo on Windows: double-click this file, and open the address it prints. Closing the window ends the demo.
cd /d "%~dp0"
node --disable-warning=ExperimentalWarning server/main.ts
rem We only get here when the server has stopped. The window stays open, so that the reason can be read.
if not defined VOICE_NO_PAUSE pause
