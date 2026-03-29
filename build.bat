@echo off
cd /d %~dp0
echo Building clip2remote...

uv run --with pyinstaller pyinstaller .\clip2remote.spec --clean

if %errorlevel% == 0 (
    echo.
    echo Build successful!
    echo Output: dist\clip2remote\clip2remote.exe
    echo.
) else (
    echo Build failed!
)

pause
