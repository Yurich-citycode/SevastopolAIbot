# Разводит проект на два чистых репозитория без старой истории коммитов (Windows PowerShell):
#   1) полный рабочий код (бот + карта + база + деплой) → в твой новый ПРИВАТНЫЙ GitHub
#   2) публичная витрина (README + suggest.html + alive-maps.html) → в ПУБЛИЧНЫЙ GitHub

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)

Write-Host "Sevastopol AI — разделение на приватный и публичный GitHub" -ForegroundColor Green
Write-Host ""

$PrivateUrl = Read-Host "1. Ссылка на твой НОВЫЙ ПРИВАТНЫЙ репозиторий (Enter — пропустить)"
$PublicUrl  = Read-Host "2. Ссылка на ПУБЛИЧНЫЙ репозиторий [Enter = https://github.com/Yurich-citycode/SevastopolAIbot.git, '-' = пропустить]"
if ([string]::IsNullOrWhiteSpace($PublicUrl)) { $PublicUrl = "https://github.com/Yurich-citycode/SevastopolAIbot.git" }

if ([string]::IsNullOrWhiteSpace($PrivateUrl) -and $PublicUrl -eq "-") { throw "Оба шага пропущены — нечего заливать" }
if (-not [string]::IsNullOrWhiteSpace($PrivateUrl) -and $PrivateUrl -eq $PublicUrl) { throw "Ссылки на приватный и публичный репозиторий должны быть разными" }

$GitName = (git config user.name)
if ([string]::IsNullOrWhiteSpace($GitName)) { $GitName = "Yurich-citycode" }
$GitEmail = (git config user.email)
if ([string]::IsNullOrWhiteSpace($GitEmail)) {
    $GitEmail = Read-Host "3. Твой email от GitHub (для подписи коммита)"
    if ([string]::IsNullOrWhiteSpace($GitEmail)) { $GitEmail = "Yurich-citycode@users.noreply.github.com" }
}

$Work = Join-Path ([System.IO.Path]::GetTempPath()) ("sevastopol-split-" + [guid]::NewGuid().ToString("N"))
$PrivDir = Join-Path $Work "private"
$PubDir  = Join-Path $Work "public"
New-Item -ItemType Directory -Path $PrivDir, $PubDir | Out-Null

try {
    if (-not [string]::IsNullOrWhiteSpace($PrivateUrl)) {
        Write-Host "`n▸ Собираю приватную рабочую версию..." -ForegroundColor Cyan
        $Exclude = @(".git", ".venv", "venv", "__pycache__", ".env", "bot_state.json", "backups", "public-version", "SPLIT_REPOS.bat", "MAKE_SERVER_ZIP.bat")
        Get-ChildItem -Path $Root -Force | Where-Object { $Exclude -notcontains $_.Name } | ForEach-Object {
            Copy-Item -Path $_.FullName -Destination $PrivDir -Recurse -Force
        }
        Remove-Item -Path (Join-Path $PrivDir "tools\publish_repos.sh"), (Join-Path $PrivDir "tools\publish_repos.ps1") -Force -ErrorAction SilentlyContinue

        Push-Location $PrivDir
        git init -q -b main
        git config user.name $GitName
        git config user.email $GitEmail
        git add .
        git commit -q -m "Sevastopol AI Bot & Alive Maps"
        git remote add origin $PrivateUrl
        git push -u --force origin main
        Pop-Location
        Write-Host "  ✓ Приватный репозиторий залит: $PrivateUrl" -ForegroundColor Green
    }

    if ($PublicUrl -ne "-") {
        Write-Host "`n▸ Собираю публичную витрину..." -ForegroundColor Cyan
        Copy-Item -Path (Join-Path $Root "public-version\*") -Destination $PubDir -Recurse -Force
        Copy-Item -Path (Join-Path $Root "public-version\.gitignore"), (Join-Path $Root "public-version\.nojekyll") -Destination $PubDir -Force

        Push-Location $PubDir
        git init -q -b main
        git config user.name $GitName
        git config user.email $GitEmail
        git add .
        git commit -q -m "Sevastopol AI — веб-витрина и прототип Alive Maps"
        git remote add origin $PublicUrl
        git push -u --force origin main
        Pop-Location
        Write-Host "  ✓ Публичный репозиторий обновлён: $PublicUrl" -ForegroundColor Green
    }

    Write-Host "`nГотово! На GitHub публичного репо зайди во вкладку Branches и удали старые ветки, кроме main." -ForegroundColor Green
}
finally {
    Remove-Item -Path $Work -Recurse -Force -ErrorAction SilentlyContinue
}
