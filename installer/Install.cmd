@echo off
rem Game Library installer - copies files, creates shortcuts, registers Uninstall.
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
set "DST=%ProgramFiles%\Loopayeh\GameLibrary"
mkdir "%DST%" 2>nul
copy /y "%~dp0GameLibrary.exe" "%DST%\GameLibrary.exe" >nul
copy /y "%~dp0logo.ico" "%DST%\logo.ico" >nul 2>&1
copy /y "%~dp0Uninstall.cmd" "%DST%\Uninstall.cmd" >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$w=New-Object -ComObject WScript.Shell; $s=$w.CreateShortcut('%ProgramData%\Microsoft\Windows\Start Menu\Programs\Game Library.lnk'); $s.TargetPath='%DST%\GameLibrary.exe'; $s.WorkingDirectory='%DST%'; $s.IconLocation='%DST%\logo.ico'; $s.Save(); $d=$w.CreateShortcut('%PUBLIC%\Desktop\Game Library.lnk'); $d.TargetPath='%DST%\GameLibrary.exe'; $d.WorkingDirectory='%DST%'; $d.IconLocation='%DST%\logo.ico'; $d.Save()"
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GameLibrary" /v DisplayName /d "Game Library" /f >nul
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GameLibrary" /v DisplayVersion /d "v1.3.1" /f >nul
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GameLibrary" /v Publisher /d "Loopayeh" /f >nul
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GameLibrary" /v InstallLocation /d "%DST%" /f >nul
reg add "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\GameLibrary" /v UninstallString /d "%DST%\Uninstall.cmd" /f >nul
echo Game Library installed to %DST%
pause
start "" "%DST%\GameLibrary.exe"
