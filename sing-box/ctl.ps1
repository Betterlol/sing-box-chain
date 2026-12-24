# 运行时查看 / 切换链路（走 Clash API，不重启、不改文件）
#
#   .\ctl.ps1                      看所有策略组和当前选择
#   .\ctl.ps1 front <prefix>-auto  入口只用某个订阅的节点组
#   .\ctl.ps1 front front-all      入口在全部节点里择优
#   .\ctl.ps1 exit <prefix>01      出口固定到某个节点
#   .\ctl.ps1 exit exit-auto       出口按延迟择优
#   .\ctl.ps1 udp front            UDP 走入口（默认；部分出口不支持 UDP）
#   .\ctl.ps1 proxy exit          默认路径：链式（入口 -> 出口，默认）
#   .\ctl.ps1 proxy front         默认路径：只走入口
#   .\ctl.ps1 proxy direct        默认路径：直连（不覆盖名单例外）
#   .\ctl.ps1 set exit <节点名>   通用写法：set <组名> <目标名>
#   .\ctl.ps1 control             打开本机控制页面
#   .\ctl.ps1 ui                  打开 MetaCubeXD 运行时面板

param(
  [Parameter(Position = 0)]
  [ValidateSet('status', 'proxy', 'front', 'exit', 'udp', 'set', 'ui', 'control')]
  [string]$Action = 'status',

  [Parameter(Position = 1)]
  [string]$Name,

  [Parameter(Position = 2)]
  [string]$Target,

  [string]$Api = 'http://127.0.0.1:19090'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)

function Get-All { Invoke-RestMethod "$Api/proxies" -TimeoutSec 8 }

function Get-Proxy($tag) { Invoke-RestMethod "$Api/proxies/$([uri]::EscapeDataString($tag))" -TimeoutSec 8 }

function Set-Proxy($group, $target) {
  $g = Get-Proxy $group
  if ($g.type -eq 'URLTest') {
    throw "「$group」是 URLTest 组，自动择优，不能手动指定。要手动选请用 selector 组（front / exit / udp-exit）。"
  }
  if ($target -notin $g.all) {
    throw "「$group」里没有「$target」。可选：" + (($g.all | ForEach-Object { "  $_" }) -join "`n")
  }
  Invoke-RestMethod "$Api/proxies/$([uri]::EscapeDataString($group))" -Method Put `
    -ContentType 'application/json' -Body (@{ name = $target } | ConvertTo-Json -Compress) -TimeoutSec 8 | Out-Null
  Write-Host "$group -> $((Get-Proxy $group).now)" -ForegroundColor Green
}

function Show-Status {
  $all = Get-All

  # /proxies 一次就带回全部节点的 history，不需要逐个再问
  $map = @{}
  foreach ($item in $all.proxies.PSObject.Properties) { $map[$item.Name] = $item.Value }

  foreach ($item in $all.proxies.PSObject.Properties) {
    $p = $item.Value
    if ($p.type -notin 'Selector', 'URLTest') { continue }
    $now = if ($p.now) { $p.now } else { '-' }
    $color = if ($item.Name -in 'front', 'exit', 'udp-exit') { 'Cyan' } else { 'White' }
    Write-Host ("{0,-10} {1,-9} now = {2}" -f $item.Name, $p.type, $now) -ForegroundColor $color
    Write-Host ("           " + (($p.all | Select-Object -First 40 | ForEach-Object {
      $mark = if ($_ -eq $now) { '*' } else { ' ' }
      "$mark$_"
    }) -join '  ')) -ForegroundColor DarkGray
  }

  Write-Host ''
  Write-Host '--- 各跳最近一次探测延迟（按延迟升序，前 12）---' -ForegroundColor DarkGray
  foreach ($item in $all.proxies.PSObject.Properties) {
    $p = $item.Value
    if ($p.type -ne 'URLTest') { continue }
    Write-Host "[$($item.Name)]" -ForegroundColor DarkGray
    $rows = foreach ($m in $p.all) {
      $d = 999999
      $label = '-'
      $mp = $map[$m]
      if ($mp -and $mp.history -and $mp.history.Count -gt 0) {
        $d = [int]$mp.history[-1].delay
        $label = "$d ms"
      }
      [pscustomobject]@{ 延迟 = $label; _sort = $d; 节点 = $m; 当前 = $(if ($m -eq $p.now) { '<=' } else { '' }) }
    }
    $rows | Sort-Object _sort | Select-Object -First 12 |
      Select-Object 延迟, 节点, 当前 | Format-Table -AutoSize | Out-String | Write-Host
  }
}

switch ($Action) {
  'status' { Show-Status }
  'proxy' {
    if (-not $Name) { throw '用法：.\ctl.ps1 proxy <exit|front|direct>'; }
    Set-Proxy 'proxy' $Name
    Write-Host 'proxy 仅决定未命中路由规则的流量；启用的名单、UDP 和 DNS 不受此切换统一控制。' -ForegroundColor Yellow
  }
  'front' {
    if (-not $Name) { throw '用法：.\ctl.ps1 front <front-all|<prefix>-auto>'; }
    Set-Proxy 'front' $Name
  }
  'exit' {
    if (-not $Name) { throw '用法：.\ctl.ps1 exit <exit-<channel>|<node-prefix>NN|exit-auto>' }
    $g = Get-Proxy 'exit'
    if ($Name -in $g.all) {
      Set-Proxy 'exit' $Name
      return
    }
    # 也可能是具体节点（如 EX03）：找到它所属的渠道组，连组一起切过去
    # 节点 tag 可能带地区后缀（"EX03 某地区"），所以同时按短名匹配
    foreach ($opt in $g.all) {
      $sub = Get-Proxy $opt
      if ($sub.type -ne 'Selector') { continue }
      $match = $sub.all | Where-Object { $_ -eq $Name -or ($_ -split ' ')[0] -eq $Name } | Select-Object -First 1
      if ($match) {
        Set-Proxy $opt $match
        Set-Proxy 'exit' $opt
        Write-Host "出口组 = $opt ，该渠道内选 $match" -ForegroundColor DarkGray
        return
      }
    }
    throw "「exit」里没有「$Name」。可选：$($g.all -join ' / ')"
  }
  'udp' {
    if (-not $Name) { throw '用法：.\ctl.ps1 udp <front|exit|direct>' }
    Set-Proxy 'udp-exit' $Name
  }
  'set' {
    if (-not $Name -or -not $Target) { throw '用法：.\ctl.ps1 set <组名> <目标名>' }
    Set-Proxy $Name $Target
  }
  'control' { & (Join-Path $root 'tools\control_page.ps1') }
  'ui' {
    $url = "$Api/ui/"
    try { Invoke-WebRequest $url -TimeoutSec 5 -UseBasicParsing | Out-Null } catch {
      throw "面板打不开（$url）：sing-box 没在跑，或者 ui 目录缺失。"
    }
    Start-Process $url
    Write-Host "已在浏览器打开 $url" -ForegroundColor Green
  }
}
