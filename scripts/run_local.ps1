<#
  Локальный запуск CRM «ЧистоДом» на этом компьютере (Windows).

    .\scripts\run_local.ps1                 — запустить CRM (http://127.0.0.1:5000) и worker
    .\scripts\run_local.ps1 -Seed           — пересоздать базу с демо-данными и запустить
    .\scripts\run_local.ps1 -Bulk 10000     — добавить 10 000 старых заявок (проверка скорости)
    .\scripts\run_local.ps1 -Seed -NoServer — только демо-данные, без запуска
    .\scripts\run_local.ps1 -Telegram       — с живым ботом (сначала остановить воркер на сервере!)

  Пароли берутся из хранилища Накоши (F:\Claude\secrets\vault.ps1):
    chistodom_demo_password — пароль демо-пользователей (создаётся сам при первом -Seed)
    chistodom_bot_token     — токен Telegram-бота, только с ключом -Telegram (бот работает на сервере)
#>
param([switch]$Seed, [int]$Bulk = 0, [switch]$NoServer, [int]$Port = 5000, [switch]$Telegram)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'
$vault = if ($env:CHISTODOM_VAULT) { $env:CHISTODOM_VAULT } else { 'F:\Claude\secrets\vault.ps1' }

function Get-VaultValue([string]$name) {
  if (-not (Test-Path $vault)) { return $null }
  $prev = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'   # «записи нет» — не ошибка скрипта
  try { $value = & powershell -NoProfile -ExecutionPolicy Bypass -File $vault get $name 2>$null }
  finally { $ErrorActionPreference = $prev }
  if ($LASTEXITCODE -ne 0) { return $null }
  return ($value | Out-String).Trim()
}

if ($Seed -or $Bulk) {
  $env:CHISTODOM_DEMO_PASSWORD = Get-VaultValue 'chistodom_demo_password'
  if (-not $env:CHISTODOM_DEMO_PASSWORD) {
    $bytes = New-Object byte[] 12
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $generated = [Convert]::ToBase64String($bytes) -replace '[+/=]', 'x'
    & powershell -NoProfile -ExecutionPolicy Bypass -File $vault set chistodom_demo_password -Value $generated `
      -Note 'CRM ChistoDom: пароль демо-пользователей (локально)' | Out-Null
    $env:CHISTODOM_DEMO_PASSWORD = $generated
    Remove-Variable generated
  }
  $seedArgs = @('scripts\seed_demo.py')
  if ($Seed) { $seedArgs += '--reset' }
  if ($Bulk) { $seedArgs += @('--bulk', "$Bulk") }
  & $py @seedArgs
  Remove-Item Env:CHISTODOM_DEMO_PASSWORD
  if ($LASTEXITCODE -ne 0) { throw 'Демо-данные не созданы' }
}
if ($NoServer) { return }

# Бот работает на сервере. Локально его подключаем только с ключом -Telegram, иначе два воркера
# будут забирать сообщения одного бота и уведомления задвоятся.
$token = if ($Telegram) { Get-VaultValue 'chistodom_bot_token' } else { $null }
if ($token) { $env:TELEGRAM_BOT_TOKEN = $token }
else { Write-Host 'Telegram выключен (бот работает на сервере): уведомления пишутся в data\logs\telegram.log' }
Remove-Variable token

$worker = Start-Process $py -ArgumentList 'worker.py' -WorkingDirectory $root -PassThru -WindowStyle Minimized
Write-Host "CRM: http://127.0.0.1:$Port   (остановить: Ctrl+C)"
try {
  & $py -m flask --app wsgi run --host 127.0.0.1 --port $Port
}
finally {
  if (-not $worker.HasExited) { Stop-Process -Id $worker.Id }
  Remove-Item Env:TELEGRAM_BOT_TOKEN -ErrorAction SilentlyContinue
}
