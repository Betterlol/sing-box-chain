# 打印完整链路：客户端 -> 入口节点 -> 出口节点 -> 目标
#
# 面板（MetaCubeXD）的"连接"页和"网络拓扑"只显示路由链（exit -> 出口节点），
# 看不到 detour 那一跳。因为 sing-box 的 Clash API 的 chains 字段不含 detour。
# 这个脚本直接读 config.chain.json 的 detour 关系 + Clash API 的当前选择，
# 把整条链拼出来。
#
#   .\tools\trace.ps1                 只看当前链路
#   .\tools\trace.ps1 -Test           顺便发一个真实请求，验证落地 IP
#   .\tools\trace.ps1 -Domain https://ipinfo.io/ip   -Test   指定测试目标

param(
  [switch]$Test,
  [string]$Domain = 'http://ipinfo.io/ip'
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$cfgPath = Join-Path $root 'sing-box\config.chain.json'

if (-not (Test-Path -LiteralPath $cfgPath)) { throw "找不到配置：$cfgPath（先跑 .\build.ps1）" }

$cfg = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json
$api = 'http://' + $cfg.experimental.clash_api.external_controller

$byTag = @{}
foreach ($ob in $cfg.outbounds) { $byTag[$ob.tag] = $ob }

function Get-Proxy($tag) {
  Invoke-RestMethod "$api/proxies/$([uri]::EscapeDataString($tag))" -TimeoutSec 8
}

try { $null = Get-Proxy 'exit' } catch { throw "连不上 Clash API（$api）——sing-box 没在跑？先 .\sing-box\start.ps1" }

$inbound = $cfg.inbounds[0]
$finalTag = $cfg.route.final

# ---------- 沿 detour / 组的 now 走完整条链 ----------
$hops = New-Object System.Collections.Generic.List[object]
$cur = $finalTag
$guard = 0

while ($cur -and $guard -lt 20) {
  $guard++
  $ob = $byTag[$cur]
  if (-not $ob) { break }

  $now = $null
  $delay = $null
  if ($ob.type -in 'selector', 'urltest') {
    $p = Get-Proxy $cur
    $now = $p.now
    if ($p.history -and $p.history.Count -gt 0) { $delay = $p.history[-1].delay }
    $hops.Add([pscustomobject]@{
      Role = if ($ob.tag -eq 'proxy') { '默认路径' } elseif ($ob.tag -eq 'exit') { '出口策略' } elseif ($ob.tag -eq 'front') { '入口策略' } else { '分组' }
      Tag = $cur; Kind = $ob.type; Detail = "当前选 $now"; Server = ''; Delay = $delay
    })
    $cur = $now
    continue
  }

  # 具体出站：拿它的历史延迟，记录服务器地址
  $p = Get-Proxy $cur
  if ($p.history -and $p.history.Count -gt 0) { $delay = $p.history[-1].delay }
  $server = if ($ob.server) { "$($ob.server):$($ob.server_port)" } else { '' }
  $role = switch ($ob.type) {
    'socks'  { '出口节点' }
    'direct' { '直连' }
    default  { '入口节点' }
  }
  $hops.Add([pscustomobject]@{
    Role = $role; Tag = $cur; Kind = $ob.type
    Detail = if ($ob.detour) { "detour -> $($ob.detour)" } else { '' }
    Server = $server; Delay = $delay
  })

  if ($ob.detour) { $cur = $ob.detour; continue }
  break
}

# ---------- 输出 ----------
Write-Host ''
Write-Host '  客户端' -ForegroundColor White
Write-Host ("    │  127.0.0.1  ->  mixed  {0}:{1}" -f $inbound.listen, $inbound.listen_port) -ForegroundColor DarkGray
Write-Host ("    │  route.final = {0}" -f $finalTag) -ForegroundColor DarkGray
Write-Host '    ▼' -ForegroundColor DarkGray

$n = $hops.Count
for ($i = 0; $i -lt $n; $i++) {
  $h = $hops[$i]
  $color = switch ($h.Role) {
    '默认路径'   { 'Magenta' }
    '出口策略' { 'Cyan' }
    '出口节点' { 'Cyan' }
    '入口策略' { 'Green' }
    '入口节点' { 'Green' }
    '直连'     { 'Yellow' }
    default    { 'White' }
  }
  $delayText = if ($null -ne $h.Delay) { "  $($h.Delay) ms" } else { '' }
  $line = "  [{0}] {1,-22} {2,-9} {3}{4}" -f $h.Role, $h.Tag, $h.Kind, $h.Detail, $delayText
  Write-Host $line -ForegroundColor $color
  if ($h.Server) { Write-Host ("        └─ 连到 {0}" -f $h.Server) -ForegroundColor DarkGray }
  if ($i -lt $n - 1) { Write-Host '        ▼' -ForegroundColor DarkGray }
}

Write-Host '    ▼' -ForegroundColor DarkGray
Write-Host ("  目标  {0}" -f $Domain) -ForegroundColor White
Write-Host ''

# ---------- 可选：真实请求 ----------
if ($Test) {
  $mixedIn = $cfg.inbounds | Where-Object { $_.type -eq 'mixed' } | Select-Object -First 1
  $inListen = if ($mixedIn -and $mixedIn.listen) { $mixedIn.listen } else { '127.0.0.1' }
  $inPort = if ($mixedIn -and $mixedIn.listen_port) { $mixedIn.listen_port } else { 2080 }
  Write-Host '  实际测试：' -ForegroundColor DarkGray
  $out = & curl.exe -sS -m 45 -x "socks5h://${inListen}:${inPort}" $Domain 2>&1
  if ($LASTEXITCODE -eq 0) {
    Write-Host ("    落地 -> {0}" -f (($out | Out-String).Trim())) -ForegroundColor Green
  } else {
    Write-Host ("    失败 -> {0}" -f (($out | Out-String).Trim())) -ForegroundColor Red
  }
  $direct = & curl.exe -sS -m 20 $Domain 2>&1
  if ($LASTEXITCODE -eq 0) {
    Write-Host ("    直连 -> {0}" -f (($direct | Out-String).Trim())) -ForegroundColor DarkGray
  }
  Write-Host ''
}
