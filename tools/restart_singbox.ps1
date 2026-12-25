param(
  [switch]$NoTun,
  [switch]$NoControlPage,
  [switch]$Elevated,
  [switch]$StopOnly
)

$ErrorActionPreference = 'Stop'
# 控制页/重定向输出统一使用 UTF-8，避免中文在不同代码页下乱码
$utf8 = [System.Text.UTF8Encoding]::new($false)
try { [Console]::OutputEncoding = $utf8 } catch { }
$OutputEncoding = $utf8
$root = Split-Path -Parent $PSScriptRoot
$startScript = Join-Path $root 'sing-box\start.ps1'
$stopScript = Join-Path $root 'sing-box\stop.ps1'
$configPath = Join-Path $root 'sing-box\config.chain.json'
$controlPage = Join-Path $root 'tools\control_page.ps1'

function Test-Admin {
  ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-RunningState {
  $process = Get-Process sing-box -ErrorAction SilentlyContinue
  $tun = [bool](Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq 'singbox-tun' })
  return @{ Running = [bool]$process; Tun = $tun }
}

function Invoke-Elevated($StopOnlyMode, $ForceNoTun) {
  $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated')
  if ($StopOnlyMode) { $arguments += '-StopOnly' }
  if ($ForceNoTun) { $arguments += '-NoTun' }
  $arguments += '-NoControlPage'
  try {
    # Hidden 避免提权后的控制台窗口被鼠标选中进入 QuickEdit 选择模式，从而暂停整个脚本
    $proc = Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $arguments -Verb RunAs -WindowStyle Hidden -Wait -PassThru
    return $proc.ExitCode
  } catch {
    Write-Error "管理员操作被取消或无法启动：$($_.Exception.Message)"
    return 1
  }
}

if (-not (Test-Path -LiteralPath $configPath)) { throw "找不到配置：$configPath" }
if (-not $NoControlPage) { try { & $controlPage } catch { Write-Warning $_.Exception.Message } }
$config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
$desiredTun = -not $NoTun -and [bool]($config.inbounds | Where-Object { $_.type -eq 'tun' })
$running = Get-RunningState
$isAdmin = Test-Admin

if ($StopOnly) {
  if (-not $isAdmin) { throw 'StopOnly 只能由提权子进程执行。' }
  & $stopScript -Elevated -NoPause | Out-Null
  if (Get-Process sing-box -ErrorAction SilentlyContinue) { throw 'sing-box 未能停止。' }
  exit 0
}

if ($running.Tun -and -not $desiredTun -and -not $isAdmin) {
  $code = Invoke-Elevated $true $NoTun
  if ($code -ne 0) { exit $code }
  & $startScript -NoTun -NoControlPage -NoPause
  exit $LASTEXITCODE
}

if ($desiredTun -and -not $isAdmin) {
  $code = Invoke-Elevated $false $NoTun
  exit $code
}

if ($running.Running) {
  if ($isAdmin) { & $stopScript -Elevated -NoPause | Out-Null }
  else { & $stopScript -NoPause | Out-Null }
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.ElapsedMilliseconds -lt 15000 -and (Get-Process sing-box -ErrorAction SilentlyContinue)) {
    Start-Sleep -Milliseconds 250
  }
  if (Get-Process sing-box -ErrorAction SilentlyContinue) { throw 'sing-box 仍在运行，已中止重启。' }
}

if ($desiredTun) {
  & $startScript -Elevated -NoControlPage -NoPause
} elseif ($NoTun) {
  & $startScript -NoTun -NoControlPage -NoPause
} else {
  & $startScript -NoControlPage -NoPause
}
exit $LASTEXITCODE
