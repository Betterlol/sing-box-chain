# 下载并安装 sing-box 到 bin\sing-box\
#
#   .\tools\get-sing-box.ps1                 装默认版本
#   .\tools\get-sing-box.ps1 -Version 1.14.7 指定版本
#
# 为什么单独做成脚本：sing-box.exe 有 80MB，不适合放进 git 仓库。
# 克隆仓库后跑一次这个脚本即可，其余文件都已在版本控制里。

param(
  [string]$Version = '1.14.7'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
$dest = Join-Path $root 'bin\sing-box'
$arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'amd64' }
$file = "sing-box-$Version-windows-$arch.zip"

$gh     = "https://github.com/SagerNet/sing-box/releases/download/v$Version/$file"
$mirrors = @($gh, "https://ghfast.top/$gh", "https://gh-proxy.com/$gh", "https://ghproxy.net/$gh")

New-Item -ItemType Directory -Force -Path $dest | Out-Null
$zip = Join-Path $env:TEMP $file

$ok = $false
foreach ($url in $mirrors) {
  try {
    Write-Host "下载 $url"
    Invoke-WebRequest -Uri $url -OutFile $zip -TimeoutSec 300 -UseBasicParsing
    if ((Get-Item $zip).Length -gt 5MB) { $ok = $true; break }
    Write-Host '  文件过小，换下一个源'
  } catch {
    Write-Host "  失败：$($_.Exception.Message)"
  }
}
if (-not $ok) { throw '所有下载源都失败了。请检查网络，或手动下载后解压到 bin\sing-box\' }

Write-Host "SHA256 = $((Get-FileHash $zip -Algorithm SHA256).Hash)"

# 解压后把 sing-box.exe 和 libcronet.dll 摊平到 bin\sing-box\ 同一层
Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
Get-ChildItem -LiteralPath $dest -Recurse -File | ForEach-Object {
  $target = Join-Path $dest $_.Name
  if ($_.FullName -ne $target) { Move-Item -LiteralPath $_.FullName -Destination $target -Force }
}
Get-ChildItem -LiteralPath $dest -Directory | ForEach-Object {
  if (-not (Get-ChildItem -LiteralPath $_.FullName -Recurse -File)) { Remove-Item -LiteralPath $_.FullName -Force }
}

$exe = Join-Path $dest 'sing-box.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw "解压后找不到 sing-box.exe，检查 $dest" }

Write-Host ''
& $exe version
Write-Host ''
Write-Host "已安装到 $dest" -ForegroundColor Green
