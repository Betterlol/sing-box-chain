param(
  [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$server = Join-Path $PSScriptRoot 'control_server.py'
$url = 'http://127.0.0.1:19100/'
$health = 'http://127.0.0.1:19100/health'

function Test-ControlServer {
  try {
    $r = Invoke-RestMethod -Uri $health -TimeoutSec 1
    return $r.app -eq 'working-vpn-control'
  } catch { return $false }
}

if (-not (Test-ControlServer)) {
  $listener = Get-NetTCPConnection -State Listen -LocalPort 19100 -ErrorAction SilentlyContinue
  if ($listener) { throw '127.0.0.1:19100 已被其他程序占用，未启动控制页面。' }

  $candidates = @(
    $env:PYTHON,
    (Get-Command python -ErrorAction SilentlyContinue).Source,
    (Get-Command python3 -ErrorAction SilentlyContinue).Source
  ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
  if (-not $candidates) { throw '找不到 Python；控制页面需要 Python 3.9+。' }

  $build = Join-Path $root 'build'
  New-Item -ItemType Directory -Force -Path $build | Out-Null
  $outLog = Join-Path $build 'control-ui.out.log'
  $errLog = Join-Path $build 'control-ui.err.log'
  $args = @('-I', ('"{0}"' -f $server))
  $proc = Start-Process -FilePath $candidates[0] -ArgumentList $args -WorkingDirectory $root -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput $outLog -RedirectStandardError $errLog
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.ElapsedMilliseconds -lt 10000) {
    if ($proc.HasExited) { break }
    if (Test-ControlServer) { break }
    Start-Sleep -Milliseconds 200
  }
  if (-not (Test-ControlServer)) {
    $details = Get-Content -LiteralPath $errLog -Tail 12 -ErrorAction SilentlyContinue
    throw ('控制页面未能启动。' + $(if ($details) { ' ' + ($details -join ' ') } else { '' }))
  }
}

if (-not $NoBrowser) { Start-Process $url }
Write-Host "控制页面：http://127.0.0.1:19100/" -ForegroundColor Green
