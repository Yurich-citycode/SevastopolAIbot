@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo Собираю чистый архив для сервера (без .git, витрины и лишнего)...
powershell -ExecutionPolicy Bypass -Command "$Out = Join-Path (Get-Location) '..\SevastopolAI-server.zip'; $Tmp = Join-Path $env:TEMP ('sev-srv-' + [guid]::NewGuid().ToString('N')); New-Item -ItemType Directory -Path $Tmp | Out-Null; $Ex = @('.git','.venv','venv','__pycache__','.env','bot_state.json','backups','public-version','SPLIT_REPOS.bat','MAKE_SERVER_ZIP.bat'); Get-ChildItem -Force | Where-Object { $Ex -notcontains $_.Name } | ForEach-Object { Copy-Item $_.FullName -Destination $Tmp -Recurse -Force }; Remove-Item (Join-Path $Tmp 'tools\publish_repos.*') -Force -ErrorAction SilentlyContinue; if (Test-Path $Out) { Remove-Item $Out -Force }; Compress-Archive -Path (Join-Path $Tmp '*') -DestinationPath $Out; Remove-Item $Tmp -Recurse -Force; Write-Host ('Готово: ' + (Resolve-Path $Out)) -ForegroundColor Green"
pause
