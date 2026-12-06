@echo off
chcp 65001 >nul
setlocal
title Sevastopol AI - обновление
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\obnovit.ps1"

echo.
pause
