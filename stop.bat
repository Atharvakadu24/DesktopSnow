@echo off
setlocal
echo Stopping DesktopSnow...

taskkill /F /IM DesktopSnow.exe >nul 2>&1

powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*main.py*' -and $_.CommandLine -like '*DesktopSnow*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

echo Done.
endlocal
