# 一键启动：启动 sing-box（默认 TUN 全局接管）+ 处理系统代理
#
#   .\sing-box\start.ps1              默认：TUN 模式（需要管理员，会自动请求提权）
#   .\sing-box\start.ps1 -NoTun       不开 TUN，退回「系统代理 + 本地端口」模式
#   .\sing-box\start.ps1 -Foreground  前台运行（实时看日志）
#   .\sing-box\start.ps1 -NoProxy     不动系统代理
#   .\sing-box\stop.ps1               停止并善后
#
# 行为：
#   - 已经在跑且模式相同 -> 只提示，不重复启动
#   - 已经在跑但模式不同 -> 自动停掉旧的再按新模式启动
#   - TUN 模式会在管理员窗口里运行；出错时窗口会停住等回车，不会一闪就没

param(
  [switch]$Foreground,
  [switch]$NoProxy,
  [switch]$NoTun,
  [switch]$NoControlPage,
  [switch]$NoPause,
  # 内部使用：标记自己是被提权拉起来的，出错时暂停窗口
  [switch]$Elevated
)

$ErrorActionPreference = 'Stop'
# 控制页/重定向输出统一使用 UTF-8，避免中文在不同代码页下乱码
$utf8 = [System.Text.UTF8Encoding]::new($false)
try { [Console]::OutputEncoding = $utf8 } catch { }
$OutputEncoding = $utf8

$here        = Split-Path -Parent $PSCommandPath
$root        = Split-Path -Parent $here
$exe         = Join-Path $root 'bin\sing-box\sing-box.exe'
$cfg         = Join-Path $here 'config.chain.json'
$pidFile     = Join-Path $root 'build\sing-box.pid'
$proxyScript = Join-Path $root 'tools\proxy.ps1'
$stopScript   = Join-Path $here 'stop.ps1'
$controlPageScript = Join-Path $root 'tools\control_page.ps1'
. (Join-Path $root 'tools\inbound_port.ps1')
$inbound     = Get-ConfiguredInbound -Root $root
$Port        = $inbound.Port
$TunName     = 'singbox-tun'

# 出错时别让窗口一闪而过（只在提权窗口里暂停，避免卡住自动化调用）
trap {
  Write-Host ''
  Write-Host '出错了：' -ForegroundColor Red
  Write-Host "  $($_.Exception.Message)" -ForegroundColor Red
  if ($_.ScriptStackTrace) { Write-Host $_.ScriptStackTrace -ForegroundColor DarkGray }
  if ($Elevated -and -not $NoPause) { Read-Host '按回车关闭窗口' }
  exit 1
}

function Test-Listening {
  [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Test-Admin {
  ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
}

# 当前在跑的是什么模式：none / tun / mixed
function Get-RunningMode {
  $proc = Get-Process sing-box -ErrorAction SilentlyContinue
  if (-not $proc) { return 'none' }
  $tunAdapter = Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq $TunName }
  if ($tunAdapter) { return 'tun' }
  return 'mixed'
}

if (-not (Test-Path -LiteralPath $exe)) { throw "找不到 sing-box.exe：$exe（先跑 .\tools\get-sing-box.ps1）" }
if (-not (Test-Path -LiteralPath $cfg)) { throw "找不到配置：$cfg（先跑 .\build.ps1）" }
if (-not $NoControlPage) {
  try { & $controlPageScript } catch { Write-Warning "控制页面未能启动：$($_.Exception.Message)" }
}

# ---------- 面板默认后端：指向托管它的进程自己 ----------
# （ui\ 是 gitignore 的，重新下载前端后会丢，所以每次启动自愈一次）
$uiCfg = Join-Path $here 'ui\config.js'
if (Test-Path -LiteralPath $uiCfg) {
  $cur = Get-Content -LiteralPath $uiCfg -Raw
  if ($cur -notmatch 'window\.location\.origin') {
    @'
window.__METACUBEXD_CONFIG__ = {
  defaultBackendURL: window.location.origin,
  githubToken: '',
}
'@ | Set-Content -LiteralPath $uiCfg -Encoding utf8
    Write-Host '已修正面板默认后端地址（config.js）' -ForegroundColor DarkGray
  }
}

# ---------- 决定用哪份配置 ----------
$cfgObj = Get-Content -LiteralPath $cfg -Raw | ConvertFrom-Json
$hasTun = [bool]($cfgObj.inbounds | Where-Object { $_.type -eq 'tun' })
$useCfg = $cfg

if ($NoTun -and $hasTun) {
  $stripped = $cfgObj
  $stripped.inbounds = @($cfgObj.inbounds | Where-Object { $_.type -ne 'tun' })
  $useCfg = Join-Path $root 'build\config.no-tun.json'
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $useCfg) | Out-Null
  $stripped | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $useCfg -Encoding utf8
  $hasTun = $false
  Write-Host '已切到无 TUN 模式（生成 build\config.no-tun.json）' -ForegroundColor DarkGray
}
$wantMode = if ($hasTun) { 'tun' } else { 'mixed' }

# ---------- TUN 需要管理员，自动提权 ----------
if ($hasTun -and -not (Test-Admin)) {
  Write-Host 'TUN 模式需要管理员权限，正在请求提权…' -ForegroundColor Yellow
  Write-Host '（会弹出 UAC 窗口，请点「是」）' -ForegroundColor Yellow
  $argList = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated', '-NoControlPage')
  if ($NoPause) { $argList += '-NoPause' }
  if ($Foreground) { $argList += '-Foreground' }
  if ($NoProxy)    { $argList += '-NoProxy' }
  try {
    # Hidden 避免提权后的控制台窗口被鼠标选中进入 QuickEdit 选择模式，从而暂停整个脚本
    Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $argList -Verb RunAs -WindowStyle Hidden | Out-Null
  } catch {
    Write-Host "提权被拒绝：$($_.Exception.Message)" -ForegroundColor Red
    Write-Host '可以改用无 TUN 模式：.\sing-box\start.ps1 -NoTun' -ForegroundColor Yellow
  }
  exit 0
}

# ---------- 已在运行：同模式就跳过，不同模式自动切换 ----------
$running = Get-RunningMode
if ($running -ne 'none') {
  if ($running -eq $wantMode) {
    Write-Host "sing-box 已经在以 $running 模式运行，不重复启动。" -ForegroundColor Yellow
    if (-not $NoProxy -and $wantMode -eq 'mixed') { & $proxyScript on }
    Write-Host "  面板：http://127.0.0.1:19090/ui/" -ForegroundColor Green
    Write-Host '  停止：.\sing-box\stop.ps1' -ForegroundColor DarkGray
    if ($Elevated -and -not $NoPause) { Read-Host '按回车关闭窗口' }
    exit 0
  }
  Write-Host "检测到正在以 $running 模式运行，切换前先停掉它…" -ForegroundColor Yellow
  if ($NoPause) { & $stopScript -NoPause | Out-Null }
  else { & $stopScript | Out-Null }
  Start-Sleep -Seconds 2
  if (Get-Process sing-box -ErrorAction SilentlyContinue) {
    throw "旧实例没能停掉（可能是提权进程，需要管理员）。先手动跑 .\sing-box\stop.ps1"
  }
}

# ---------- 校验 ----------
& $exe check -c $useCfg
if ($LASTEXITCODE -ne 0) { throw '配置校验失败，已中止' }

# ---------- 系统代理 ----------
# TUN：启动前先关掉系统代理（避免双重代理）
# 非 TUN：等 sing-box 起来之后再开（否则 proxy.ps1 会警告端口没人监听）
$wantProxy = (-not $NoProxy) -and (-not $hasTun)
if ($hasTun -and -not $NoProxy) {
  $k = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
  if ($k.ProxyEnable -eq 1 -and $k.ProxyServer -eq "127.0.0.1:$Port") {
    & $proxyScript off
    Write-Host 'TUN 会接管全部流量，系统代理已先关闭' -ForegroundColor DarkGray
  }
}

# ---------- 前台模式 ----------
if ($Foreground) {
  Write-Host ''
  $modeText = if ($hasTun) { 'TUN 全局接管' } else { '系统代理' }
  Write-Host "运行中（$modeText），Ctrl+C 停止。" -ForegroundColor Yellow
  Write-Host '停止后跑 .\sing-box\stop.ps1 做善后。' -ForegroundColor Yellow
  Write-Host ''
  if ($wantProxy) { & $proxyScript on }
  & $exe run -c $useCfg
  exit 0
}

# ---------- 后台模式 ----------
$buildDir = Join-Path $root 'build'
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
$outLog = Join-Path $buildDir 'sing-box.out.log'
$errLog = Join-Path $buildDir 'sing-box.err.log'

$proc = Start-Process -FilePath $exe -ArgumentList @('run', '-c', $useCfg) -WorkingDirectory $here -PassThru `
          -RedirectStandardOutput $outLog -RedirectStandardError $errLog
$proc.Id | Set-Content -LiteralPath $pidFile -Encoding ascii

$sw = [Diagnostics.Stopwatch]::StartNew()
while ($sw.ElapsedMilliseconds -lt 25000) {
  if ($proc.HasExited) { break }
  if (Test-Listening) { break }
  Start-Sleep -Milliseconds 300
}

if ($proc.HasExited -or -not (Test-Listening)) {
  Write-Host '启动失败。日志：' -ForegroundColor Red
  Write-Host "  $errLog" -ForegroundColor Red
  Get-Content $errLog -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { "  $_" }
  if ($Elevated -and -not $NoPause) { Read-Host '按回车关闭窗口' }
  exit 1
}

if ($wantProxy) { & $proxyScript on }

$modeText = if ($hasTun) { "TUN 全局接管 + $Port 端口" } else { "系统代理 + $Port 端口" }
Write-Host ''
Write-Host "sing-box 已启动   PID=$($proc.Id)   模式=$modeText" -ForegroundColor Green
Write-Host "  Web 面板 : http://127.0.0.1:19090/ui/" -ForegroundColor Green
Write-Host "  日志     : $errLog" -ForegroundColor DarkGray
Write-Host "  停止     : .\sing-box\stop.ps1" -ForegroundColor DarkGray
if ($Elevated) { Start-Sleep -Seconds 2 }
exit 0
