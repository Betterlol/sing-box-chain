# 更新本地规则集（geosite-cn / geoip-cn）
#
#   .\tools\get-rulesets.ps1
#
# 为什么要落到本地：sing-box 在启动时会去下载规则集，GitHub 在国内经常不通，
# 一旦下载失败整个代理就起不来。所以改成提前下载成文件，配置里用 type: local 引用。
# 规则集会随上游更新，隔几个月跑一次即可。

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$dir = Join-Path $root 'rules'
New-Item -ItemType Directory -Force -Path $dir | Out-Null

$targets = @(
  @{
    Name = 'geosite-cn.srs'
    Urls = @(
      'https://cdn.jsdelivr.net/gh/SagerNet/sing-geosite@rule-set/geosite-cn.srs'
      'https://raw.githubusercontent.com/SagerNet/sing-geosite/rule-set/geosite-cn.srs'
      'https://ghfast.top/https://raw.githubusercontent.com/SagerNet/sing-geosite/rule-set/geosite-cn.srs'
    )
  },
  @{
    Name = 'geoip-cn.srs'
    Urls = @(
      'https://cdn.jsdelivr.net/gh/SagerNet/sing-geoip@rule-set/geoip-cn.srs'
      'https://raw.githubusercontent.com/SagerNet/sing-geoip/rule-set/geoip-cn.srs'
      'https://ghfast.top/https://raw.githubusercontent.com/SagerNet/sing-geoip/rule-set/geoip-cn.srs'
    )
  }
)

foreach ($t in $targets) {
  $dst = Join-Path $dir $t.Name
  $ok = $false
  foreach ($url in $t.Urls) {
    try {
      Write-Host "下载 $url"
      Invoke-WebRequest -Uri $url -OutFile $dst -TimeoutSec 90 -UseBasicParsing
      $len = (Get-Item $dst).Length
      if ($len -lt 1KB) { Write-Host '  文件过小，换下一个源'; continue }

      # 校验 magic：sing-box rule-set 二进制以 "SRS" 开头
      $magic = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($dst)[0..2])
      if ($magic -ne 'SRS') { Write-Host "  不是 srs 格式（$magic），换下一个源"; continue }

      Write-Host ("  OK  {0:N1} KB" -f ($len / 1KB)) -ForegroundColor Green
      $ok = $true
      break
    } catch {
      Write-Host "  失败：$($_.Exception.Message)"
    }
  }
  if (-not $ok) { throw "$($t.Name) 所有下载源都失败了" }
}

Write-Host ''
Write-Host '规则集已更新。执行 .\build.ps1 -Restart 让它生效。' -ForegroundColor Green
