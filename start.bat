@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
title StickerGift bot

python python.py
if errorlevel 1 (
    echo.
    echo [Ошибка] Бот завершился с ошибкой. Прочитай сообщение выше.
    pause
)
