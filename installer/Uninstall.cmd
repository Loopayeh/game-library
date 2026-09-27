@echo off
rem Game Library uninstaller.
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
set "DST=%ProgramFiles%\Loopayeh\GameLibrary"
taskkill /f /im GameLibrary.exe >nul 2>&1
del /f /q "%ProgramData%\Microsoft\Windows\Start Menu\Programs\Game Library.lnk" 2>nul
del /f /q "%PUBLIC%\Desktop\Game Library.lnk" 2>nul
reg delete "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GameLibrary" /f >nul 2>&1
if /i not "%~dp0"=="%DST%\" (
  rmdir /s /q "%DST%" 2>nul
  echo Game Library uninstalled.
) else (
  echo Close this window, then delete %DST% manually.
)
pause
