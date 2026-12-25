# Windows 系统代理开关（改的是「设置 → 网络和 Internet → 代理」那一栏）
#
#   .\tools\proxy.ps1 on         打开系统代理，指向配置中的本地端口（默认 127.0.0.1:2080）
#   .\tools\proxy.ps1 off        关闭系统代理
#   .\tools\proxy.ps1 status     看当前状态
#   .\tools\proxy.ps1 restore    恢复成第一次开之前的那套设置
#
# 说明：
#   - 只改 HKCU（当前用户），不需要管理员
#   - 第一次 on 会把原设置备份到 build\proxy-backup.json
#   - 关掉 sing-box 又想上网，记得先 off，否则会全机断网

param(
  [Parameter(Position = 0)]
  [ValidateSet('on', 'off', 'status', 'restore')]
  [string]$Action = 'status',

  [string]$Proxy = '',

  [string]$Bypass = 'localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.20.*;172.21.*;172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;172.27.*;172.28.*;172.29.*;172.30.*;172.31.*;192.168.*;<local>'
)

$ErrorActionPreference = 'Stop'
# 控制页/重定向输出统一使用 UTF-8，避免中文在不同代码页下乱码
$utf8 = [System.Text.UTF8Encoding]::new($false)
try { [Console]::OutputEncoding = $utf8 } catch { }
$OutputEncoding = $utf8

$Root     = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
. (Join-Path $Root 'tools\inbound_port.ps1')
if (-not $Proxy) {
  $Proxy = (Get-ConfiguredInbound -Root $Root).Endpoint
}
$RegPath  = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$BackupAt = Join-Path $Root 'build\proxy-backup.json'

# 让改动立刻生效，不用重开浏览器
if (-not ('Win32.WinInet' -as [type])) {
  Add-Type -Namespace Win32 -Name WinInet -MemberDefinition @'
[DllImport("wininet.dll", SetLastError = true)]
public static extern bool InternetSetOption(IntPtr hInternet, int dwOption, IntPtr lpBuffer, int dwBufferLength);
'@
}
function Update-SystemProxy {
  [void][Win32.WinInet]::InternetSetOption([IntPtr]::Zero, 39, [IntPtr]::Zero, 0)  # SETTINGS_CHANGED
  [void][Win32.WinInet]::InternetSetOption([IntPtr]::Zero, 37, [IntPtr]::Zero, 0)  # REFRESH
}

function Get-Current {
  $k = Get-ItemProperty -Path $RegPath
  [pscustomobject]@{
    Enable = [bool]$k.ProxyEnable
    Server = $k.ProxyServer
    Bypass = $k.ProxyOverride
  }
}

function Test-Listening($serverPort) {
  $parts = $serverPort -split ':'
  $port = [int]$parts[-1]
  return [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

switch ($Action) {
  'status' {
    $c = Get-Current
    $state = if ($c.Enable) { '已开启' } else { '已关闭' }
    Write-Host "系统代理：$state" -ForegroundColor Cyan
    Write-Host "  服务器：$($c.Server)"
    Write-Host "  例外  ：$($c.Bypass)"
    if ($c.Enable -and $c.Server) {
      if (Test-Listening $c.Server) {
        Write-Host "  端口 $($c.Server) 有程序在监听 ✓" -ForegroundColor Green
      } else {
        Write-Host "  端口 $($c.Server) 没人监听 —— 现在整机会断网，请 .\tools\proxy.ps1 off" -ForegroundColor Red
      }
    }
    # 死端口残留：ProxyEnable 已经是 0，但 ProxyServer 还指着一个没人监听的地址。
    # 有些程序（reqwest 系的 Rust 应用就是）会无视 ProxyEnable 照读 ProxyServer，
    # 于是报 "tunnel error / tcp connect error 10061"。
    if (-not $c.Enable -and $c.Server -and -not (Test-Listening $c.Server)) {
      Write-Host ""
      Write-Host "  ⚠ 残留死端口：代理已关闭，但 ProxyServer 还写着 $($c.Server)，而它没人监听。" -ForegroundColor Yellow
      Write-Host "    部分程序会照读这个值并连接失败（典型报错：tcp connect error 10061 / tunnel error）。" -ForegroundColor Yellow
      Write-Host "    清理：.\tools\proxy.ps1 off" -ForegroundColor Yellow
    }
  }

  'on' {
    if (-not (Test-Listening $Proxy)) {
      Write-Warning "端口 $Proxy 目前没人监听，sing-box 是不是没启动？先跑 .\sing-box\start.ps1"
    }
    if (-not (Test-Path $BackupAt)) {
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $BackupAt) | Out-Null
      Get-Current | ConvertTo-Json | Set-Content -LiteralPath $BackupAt -Encoding utf8
      Write-Host "已备份原设置 → $BackupAt" -ForegroundColor DarkGray
    }
    Set-ItemProperty -Path $RegPath -Name ProxyEnable   -Value 1        -Type DWord
    Set-ItemProperty -Path $RegPath -Name ProxyServer   -Value $Proxy   -Type String
    Set-ItemProperty -Path $RegPath -Name ProxyOverride -Value $Bypass  -Type String
    Update-SystemProxy
    Write-Host "系统代理已开启 → $Proxy" -ForegroundColor Green
  }

  'off' {
    # 必须把 ProxyServer 也清空：只把 ProxyEnable 置 0 会留下一个死地址，
    # 而有些程序无视 ProxyEnable 照读 ProxyServer，就会连到没人监听的端口。
    $old = (Get-ItemProperty -Path $RegPath -ErrorAction SilentlyContinue).ProxyServer
    Set-ItemProperty -Path $RegPath -Name ProxyEnable -Value 0 -Type DWord
    if ($old) {
      Set-ItemProperty -Path $RegPath -Name ProxyServer -Value '' -Type String
    }
    Update-SystemProxy
    Write-Host '系统代理已关闭（直连）' -ForegroundColor Green
    if ($old) { Write-Host "  已清空残留地址 $old（需要恢复就 .\tools\proxy.ps1 restore）" -ForegroundColor DarkGray }
  }

  'restore' {
    if (-not (Test-Path $BackupAt)) { throw "没有备份文件 $BackupAt" }
    $b = Get-Content $BackupAt -Raw | ConvertFrom-Json
    Set-ItemProperty -Path $RegPath -Name ProxyEnable   -Value ($(if ($b.Enable) { 1 } else { 0 })) -Type DWord
    Set-ItemProperty -Path $RegPath -Name ProxyServer   -Value $b.Server -Type String
    Set-ItemProperty -Path $RegPath -Name ProxyOverride -Value $b.Bypass -Type String
    Update-SystemProxy
    Write-Host "已恢复原设置：Enable=$($b.Enable) Server=$($b.Server)" -ForegroundColor Green
  }
}
