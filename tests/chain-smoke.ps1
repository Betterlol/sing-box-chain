# 链式代理冒烟测试
# 用两台本地 sing-box 实例模拟：入口 -> 出口 -> 目标
# 不依赖任何真实账号，验证的是 detour / urltest / selector / UDP 路由。
#
# 拓扑：
#   curl / UDP 客户端
#     -> B: mixed 127.0.0.1:12080
#          exit  selector -> EX-01 (socks 127.0.0.1:11081, detour=front-auto)
#                            front-auto (urltest) -> FRONT (socks 127.0.0.1:11080)
#     -> A: socks 11080(模拟入口) / 11081(模拟出口) -> direct -> 真实网络

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$exe  = Join-Path $root 'bin\sing-box\sing-box.exe'
$work = Join-Path $env:TEMP 'sb-chain-smoke'
$results = New-Object System.Collections.Generic.List[string]

function Note($ok, $text) {
  $tag = if ($ok) { 'PASS' } else { 'FAIL' }
  $line = "[$tag] $text"
  $results.Add($line) | Out-Null
  Write-Host $line
}

function New-Cfg($name, $content) {
  $p = Join-Path $work $name
  [IO.File]::WriteAllText($p, $content, (New-Object Text.UTF8Encoding($false)))
  return $p
}

function Start-Sb($cfg, $tag) {
  $p = Start-Process -FilePath $exe -ArgumentList @('run', '-c', $cfg) -WorkingDirectory $work -PassThru `
        -RedirectStandardOutput (Join-Path $work "$tag.out") -RedirectStandardError (Join-Path $work "$tag.err")
  return $p
}

function Wait-Port($port, $timeoutMs = 10000) {
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.ElapsedMilliseconds -lt $timeoutMs) {
    $c = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($c) { return $true }
    Start-Sleep -Milliseconds 200
  }
  return $false
}

function Stop-Sb($p) {
  if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Milliseconds 400
}

function Http-Code($proxy, $url) {
  $out = & curl.exe -sS -m 20 -x $proxy -o NUL -w '%{http_code}' $url 2>$null
  if (-not $out) { return '000' }
  return ([string]$out).Trim()
}

if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Force -Path $work | Out-Null

# ---------- 三份被测配置都在 tests/configs/ 下，单独成文件，可直接阅读和复用 ----------
$cfgDir = Join-Path (Split-Path -Parent $PSCommandPath) 'configs'
$a1   = Join-Path $cfgDir 'a1-airport.json'
$a2   = Join-Path $cfgDir 'a2-airport-exit.json'
$bCfg = Join-Path $cfgDir 'b-client-chain.json'

foreach ($f in $a1, $a2, $bCfg) {
  if (-not (Test-Path -LiteralPath $f)) { throw "缺少配置 $f" }
}

$proxy = 'socks5h://127.0.0.1:12080'
$a = $null; $b = $null

try {
  # ===== 阶段 1：只启动机场跳，出口跳不存在 -> 必须失败 =====
  $a = Start-Sb $a1 'a1'
  Note (Wait-Port 11080) 'A 实例启动，"机场"跳监听 11080'
  $b = Start-Sb $bCfg 'b'
  Note (Wait-Port 12080) 'B 实例启动，mixed 监听 12080'
  Note (Wait-Port 19093) 'B 实例 Clash API 监听 19093'

  $code1 = Http-Code $proxy 'http://www.baidu.com'
  Note ($code1 -ne '200') "出口跳缺失时请求失败（code=$code1）—— 证明流量确实要经过出口那一跳"

  # ===== 阶段 2：补上出口跳 -> 必须成功 =====
  Stop-Sb $a
  $a = Start-Sb $a2 'a2'
  Note (Wait-Port 11080) 'A 实例重启'
  Note (Wait-Port 11081) ' 出口跳监听 11081，链路补齐'

  $code2 = Http-Code $proxy 'http://www.baidu.com'
  Note ($code2 -eq '200') "链路 客户端->入口->出口->目标 打通（http code=$code2）"

  $code3 = Http-Code $proxy 'https://www.baidu.com'
  Note ($code3 -eq '200') "同一链路跑 HTTPS 也通（https code=$code3）"

  # ===== 阶段 3：Clash API 运行时切换出口 =====
  $r = Invoke-RestMethod 'http://127.0.0.1:19093/proxies/exit' -TimeoutSec 5
  Note ($r.type -eq 'Selector') "clash_api 读出口组类型 = $($r.type)"
  Invoke-RestMethod 'http://127.0.0.1:19093/proxies/exit' -Method Put -ContentType 'application/json' -Body '{"name":"exit-auto"}' -TimeoutSec 5 | Out-Null
  $r2 = Invoke-RestMethod 'http://127.0.0.1:19093/proxies/exit' -TimeoutSec 5
  Note ($r2.now -eq 'exit-auto') "运行时把出口切到 exit-auto（择优组），now=$($r2.now)"
  $code4 = Http-Code $proxy 'http://www.baidu.com'
  Note ($code4 -eq '200') "切到择优组后链路仍通（code=$code4）"

  # ===== 阶段 4：UDP 经代理转发 =====
  $echoEp = [Net.IPEndPoint]::new([Net.IPAddress]::Loopback, 15353)
  $echo = New-Object Net.Sockets.UdpClient
  $echo.Client.Bind($echoEp)
  $echo.Client.ReceiveTimeout = 8000

  # SOCKS5 + UDP ASSOCIATE
  $tcp = New-Object Net.Sockets.TcpClient
  $tcp.Connect('127.0.0.1', 12080)
  $st = $tcp.GetStream()
  $st.Write([byte[]]@(5, 1, 0), 0, 3)
  $gr = New-Object byte[] 2
  $null = $st.Read($gr, 0, 2)
  $st.Write([byte[]]@(5, 3, 0, 1, 0, 0, 0, 0, 0, 0), 0, 10)
  $ar = New-Object byte[] 10
  $null = $st.Read($ar, 0, 10)
  $assocOk = ($ar[0] -eq 5 -and $ar[1] -eq 0)
  Note $assocOk ("UDP ASSOCIATE 协商成功（REP=$($ar[1])）")

  if ($assocOk) {
    $bndPort = ([int]$ar[8] -shl 8) -bor [int]$ar[9]
    $bndIp = if ($ar[4] -eq 0 -and $ar[5] -eq 0 -and $ar[6] -eq 0 -and $ar[7] -eq 0) { '127.0.0.1' } else { "$($ar[4]).$($ar[5]).$($ar[6]).$($ar[7])" }
    $udp = New-Object Net.Sockets.UdpClient
    $udp.Client.ReceiveTimeout = 8000

    $payload = [Text.Encoding]::ASCII.GetBytes('PING-THROUGH-CHAIN')
    $pkt = New-Object System.Collections.Generic.List[byte]
    # 目标 127.0.0.1:15353，端口按大端拆成两个字节：15353 = 0x3BF9
    $pkt.AddRange([byte[]]@(0, 0, 0, 1, 127, 0, 0, 1, 0x3B, 0xF9))
    $pkt.AddRange($payload)
    $udp.Send($pkt.ToArray(), $pkt.Count, $bndIp, $bndPort) | Out-Null

    # 服务端：收回显并回一份
    $from = [Net.IPEndPoint]::new([Net.IPAddress]::Any, 0)
    $got = $echo.Receive([ref]$from)
    $echo.Send($got, $got.Length, $from) | Out-Null

    $udpFrom = [Net.IPEndPoint]::new([Net.IPAddress]::Any, 0)
    $resp = $udp.Receive([ref]$udpFrom)
    # 去掉 SOCKS5 UDP 头：RSV(2) FRAG(1) ATYP(1) ADDR(4) PORT(2)
    $body = [Text.Encoding]::ASCII.GetString($resp, 10, $resp.Length - 10)
    Note ($body -eq 'PING-THROUGH-CHAIN') "UDP 数据经入口跳往返成功（回显=$body）"
  }

  $echo.Close()
} catch {
  Note $false "测试异常：$($_.Exception.Message)"
} finally {
  Stop-Sb $b
  Stop-Sb $a
  foreach ($t in 'a1', 'a2', 'b') {
    $e = Join-Path $work "$t.err"
    if ((Test-Path $e) -and (Get-Item $e).Length -gt 0) {
      Write-Host "--- $t stderr ---"
      Get-Content $e -Tail 8 | ForEach-Object { Write-Host "   $_" }
    }
  }
}

Write-Host ''
Write-Host '================ 结果 ================'
$results | ForEach-Object { Write-Host $_ }
$failed = ($results | Where-Object { $_ -like '`[FAIL`]*' }).Count
Write-Host "通过 $($results.Count - $failed) / $($results.Count)"
if ($failed -gt 0) { exit 1 }