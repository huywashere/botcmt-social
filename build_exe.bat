@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install --disable-pip-version-check pyinstaller || exit /b 1
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --icon "web\assets\bot-logo.ico" ^
    --add-data "web;web" ^
    --name "SocialCommentBot" ^
    --distpath "." ^
    --workpath "build\pyinstaller" ^
    main.py || exit /b 1
echo Built SocialCommentBot.exe in %~dp0

