@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment .venv...
    python -m venv .venv || exit /b 1
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || exit /b 1
)

".venv\Scripts\python.exe" -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller...
    ".venv\Scripts\python.exe" -m pip install pyinstaller || exit /b 1
)

echo Generating snowflake.ico...
".venv\Scripts\python.exe" packaging\generate_icon.py || exit /b 1

echo Building onefile DesktopSnow.exe...
".venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm --distpath dist --workpath build packaging\DesktopSnow.spec || exit /b 1

echo Building onedir DesktopSnow_dir\DesktopSnow.exe...
".venv\Scripts\python.exe" -m PyInstaller --clean --noconfirm --distpath dist --workpath build packaging\DesktopSnow_onedir.spec || exit /b 1

echo.
echo Build complete:
echo   Onefile: dist\DesktopSnow.exe
echo   Onedir : dist\DesktopSnow_dir\DesktopSnow.exe
endlocal
