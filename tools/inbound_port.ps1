# 读取当前生效的本地混合代理入站地址与端口：
# 优先 sing-box\config.chain.json -> 回退 config\sources.json -> 默认 127.0.0.1:2080

function Get-ConfiguredInbound {
  param(
    [Parameter(Mandatory = $true)]
    [string]$Root
  )

  $listen = '127.0.0.1'
  $port = 2080

  $chainPath = Join-Path $Root 'sing-box\config.chain.json'
  if (Test-Path -LiteralPath $chainPath) {
    try {
      $cfg = Get-Content -LiteralPath $chainPath -Raw -Encoding UTF8 | ConvertFrom-Json
      $mixed = $cfg.inbounds | Where-Object { $_.type -eq 'mixed' } | Select-Object -First 1
      if ($mixed) {
        if ($mixed.listen) { $listen = [string]$mixed.listen }
        if ($mixed.listen_port) { $port = [int]$mixed.listen_port }
        return [pscustomobject]@{
          Listen   = $listen
          Port     = $port
          Endpoint = "${listen}:${port}"
        }
      }
    } catch { }
  }

  $srcPath = Join-Path $Root 'config\sources.json'
  if (Test-Path -LiteralPath $srcPath) {
    try {
      $src = Get-Content -LiteralPath $srcPath -Raw -Encoding UTF8 | ConvertFrom-Json
      if ($src.inbound) {
        if ($src.inbound.listen) { $listen = [string]$src.inbound.listen }
        if ($src.inbound.port) { $port = [int]$src.inbound.port }
      }
    } catch { }
  }

  return [pscustomobject]@{
    Listen   = $listen
    Port     = $port
    Endpoint = "${listen}:${port}"
  }
}
