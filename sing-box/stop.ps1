# 一键停止：停 sing-box + 善后系统代理
#
#   .\sing-box\stop.ps1              停止并把系统代理关掉（推荐，避免断网）
#   .\sing-box\stop.ps1 -Restore     停止并还原成最初那套设置（比如 Clash Verge 的 7897）
#   .\sing-box\stop.ps1 -KeepProxy   只停进程，系统代理不动
#
# 注意：TUN 模式下的 sing-box 是管理员进程，普通权限的 PowerShell 杀不掉它。
# 这个脚本检测到这种情况会自动请求提权重跑自己（弹 UAC）。

param(
  [switch]$Restore,
  [switch]$KeepProxy,
  [switch]$NoPause,
  # 内部使用：标记自己是被提权拉起来的
  [switch]$Elevated
)

$ErrorActionPreference = 'Continue'
# 控制页/重定向输出统一使用 UTF-8，避免中文在不同代码页下乱码
$utf8 = [System.Text.UTF8Encoding]::new($false)
try { [Console]::OutputEncoding = $utf8 } catch { }
$OutputEncoding = $utf8

$here        = Split-Path -Parent $PSCommandPath
$root        = Split-Path -Parent $here
$pidFile     = Join-Path $root 'build\sing-box.pid'
$proxyScript = Join-Path $root 'tools\proxy.ps1'
. (Join-Path $root 'tools\inbound_port.ps1')
$inbound     = Get-ConfiguredInbound -Root $root
$RegPath     = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'

function Test-Admin {
  ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-RunningMode {
  $proc = Get-Process sing-box -ErrorAction SilentlyContinue
  if (-not $proc) { return 'none' }
  $tunAdapter = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq 'singbox-tun' }
  if ($tunAdapter) { return 'tun' }
  return 'mixed'
}

# ---------- 需要提权才能停的情况 ----------
# TUN 模式一定是管理员进程；管理员进程无法被普通权限 Stop-Process 干掉
if (-not $Elevated -and -not (Test-Admin)) {
  if ((Get-RunningMode) -eq 'tun') {
    Write-Host 'TUN 模式下的 sing-box 是管理员进程，需要提权才能停止…' -ForegroundColor Yellow
    Write-Host '（会弹出 UAC 窗口，请点「是」）' -ForegroundColor Yellow
    $argList = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated')
    if ($Restore)   { $argList += '-Restore' }
    if ($KeepProxy) { $argList += '-KeepProxy' }
    if ($NoPause)   { $argList += '-NoPause' }
    try {
      if ($NoPause) {
        $elevatedProc = Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $argList -Verb RunAs -WindowStyle Hidden -Wait -PassThru
        exit $elevatedProc.ExitCode
      }
      Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $argList -Verb RunAs -WindowStyle Hidden | Out-Null
    } catch {
      Write-Host "提权被拒绝：$($_.Exception.Message)" -ForegroundColor Red
      Write-Host 'TUN 网卡和路由会一直留着，机器可能上不了网。请手动以管理员身份运行本脚本。' -ForegroundColor Red
      if ($NoPause) { exit 1 }
    }
    exit 0
  }
}

# ---------- 停进程 ----------
$killed = @()

if (Test-Path -LiteralPath $pidFile) {
  $sbPid = (Get-Content -LiteralPath $pidFile -Raw).Trim()
  if ($sbPid -match '^\d+$') {
    $proc = Get-Process -Id $sbPid -ErrorAction SilentlyContinue
    if ($proc -and $proc.Name -eq 'sing-box') {
      try {
        Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        $killed += $proc.Id
      } catch {
        Write-Host "  PID $($proc.Id) 停不掉：$($_.Exception.Message)" -ForegroundColor Red
      }
    }
  }
  Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
}

# 兜底：清理没记在 pid 文件里的实例
# （进程可能刚好自己退出，这种并不算失败，别报成错误）
Get-Process sing-box -ErrorAction SilentlyContinue | ForEach-Object {
  $target = $_
  try {
    Stop-Process -Id $target.Id -Force -ErrorAction Stop
    $killed += $target.Id
  } catch { }
}

# 等进程真正退出（Stop-Process 是异步的，立刻查会误判成"没停掉"）
$sw = [Diagnostics.Stopwatch]::StartNew()
while ($sw.ElapsedMilliseconds -lt 6000) {
  if (-not (Get-Process sing-box -ErrorAction SilentlyContinue)) { break }
  Start-Sleep -Milliseconds 250
}
$remaining = @(Get-Process sing-box -ErrorAction SilentlyContinue)
$stopFailed = $remaining.Count -gt 0

if ($remaining.Count -eq 0) {
  if ($killed.Count -gt 0) {
    Write-Host "已停止 sing-box：$((($killed | Select-Object -Unique) -join ', '))" -ForegroundColor Green
  } else {
    Write-Host '没有在运行的 sing-box' -ForegroundColor DarkGray
  }
} else {
  Write-Host "仍有 $($remaining.Count) 个 sing-box 实例没停掉（PID $((($remaining | ForEach-Object Id)) -join ', ')）。" -ForegroundColor Red
  Write-Host '  多半是管理员进程，请以管理员身份运行本脚本。' -ForegroundColor Yellow
}

# ---------- 等 TUN 网卡被撤掉（正常退出 sing-box 会自己清理）----------
$sw = [Diagnostics.Stopwatch]::StartNew()
while ($sw.ElapsedMilliseconds -lt 8000) {
  $leftover = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq 'singbox-tun' }
  if (-not $leftover) { break }
  Start-Sleep -Milliseconds 400
}
$leftover = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq 'singbox-tun' }
if ($leftover) {
  Write-Host '注意：singbox-tun 网卡还在，可能进程没停掉或有路由残留。' -ForegroundColor Red
  Write-Host '  处理：以管理员身份再跑一次本脚本；还不行就禁用/删除该网卡，或重启系统。' -ForegroundColor Yellow
}

# ---------- 处理系统代理 ----------
if ($KeepProxy) {
  if ($Elevated -and -not $NoPause) { Read-Host '按回车关闭窗口' }
  if ($stopFailed) { exit 1 }
  exit 0
}

if ($Restore) {
  & $proxyScript restore
} else {
  $k = Get-ItemProperty -Path $RegPath -ErrorAction SilentlyContinue
  if ($k.ProxyServer -eq $inbound.Endpoint) {
    if ($k.ProxyEnable -eq 1) {
      & $proxyScript off
    } else {
      Write-Host '系统代理本来就处于关闭状态，无需处理。' -ForegroundColor DarkGray
    }
  } else {
    Write-Host "系统代理当前指向 $($k.ProxyServer)，不是 sing-box，未改动。" -ForegroundColor DarkGray
    Write-Host '要还原成最初那套设置：.\sing-box\stop.ps1 -Restore' -ForegroundColor DarkGray
  }
}

if ($Elevated -and -not $NoPause) { Read-Host '按回车关闭窗口' }
if ($stopFailed) { exit 1 }
exit 0
