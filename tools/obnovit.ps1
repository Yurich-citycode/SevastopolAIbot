# Скачивает свежую версию бота и собирает архив для сервера.
# Запускается из ОБНОВИТЬ.bat, но можно и вручную:
#   powershell -ExecutionPolicy Bypass -File tools\obnovit.ps1

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "Sevastopol AI - обновление" -ForegroundColor Green
Write-Host ""

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Out  = Join-Path (Split-Path -Parent $Root) "SevastopolAI-server.zip"
$Tmp  = Join-Path $env:TEMP ("sev-" + [guid]::NewGuid().ToString("N"))
$Zip  = Join-Path $env:TEMP "sev-bot.tar.gz"

try {
    Write-Host "1/3 Скачиваю свежую версию..." -ForegroundColor Cyan
    $Url = "https://codeload.github.com/Yurich-citycode/SevastopolAIbot/tar.gz/refs/heads/bot"
    Invoke-WebRequest -Uri $Url -OutFile $Zip -UseBasicParsing

    Write-Host "2/3 Распаковываю..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Path $Tmp | Out-Null
    tar -xzf $Zip -C $Tmp

    $Src = Get-ChildItem $Tmp -Directory | Select-Object -First 1
    if (-not $Src) { throw "Архив пустой - не удалось распаковать" }

    $Main = Join-Path $Src.FullName "sevastopolaibot.py"
    if (-not (Test-Path $Main)) { throw "В архиве нет sevastopolaibot.py - что-то не так со скачиванием" }

    Write-Host "3/3 Собираю архив для сервера..." -ForegroundColor Cyan
    $TmpCopy = Join-Path $Tmp "pack"
    New-Item -ItemType Directory -Path $TmpCopy | Out-Null

    $Skip = @(".git", "public-version", "__pycache__", ".venv", "venv")
    Get-ChildItem $Src.FullName -Force | Where-Object { $Skip -notcontains $_.Name } | ForEach-Object {
        Copy-Item $_.FullName -Destination $TmpCopy -Recurse -Force
    }

    if (Test-Path $Out) { Remove-Item $Out -Force }
    Compress-Archive -Path (Join-Path $TmpCopy "*") -DestinationPath $Out

    Write-Host ""
    Write-Host "Готово." -ForegroundColor Green
    Write-Host ""
    Write-Host "Файл: $Out" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Дальше:" -ForegroundColor Cyan
    Write-Host "  1. Закинь этот zip на сервер (как обычно)."
    Write-Host "  2. На сервере:  unzip SevastopolAI-server.zip -d /tmp/sev"
    Write-Host "  3. Затем:       cd /tmp/sev && sudo bash install.sh"
    Write-Host ""
}
catch {
    Write-Host ""
    Write-Host "Не получилось: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Проверь интернет и попробуй ещё раз." -ForegroundColor Yellow
    exit 1
}
finally {
    if (Test-Path $Tmp) { Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path $Zip) { Remove-Item $Zip -Force -ErrorAction SilentlyContinue }
}
