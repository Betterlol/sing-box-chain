# 重新生成 sing-box 配置
#
#   .\build.ps1              用缓存构建（缓存超过 TTL 才重新拉订阅）
#   .\build.ps1 -Restart     构建完成后自动重启 sing-box 让新配置生效（推荐）
#   .\build.ps1 -Refresh     强制重新拉订阅
#   .\build.ps1 -NoCheck     跳过 sing-box check
#   .\build.ps1 -DryRun      只打印摘要，不写文件
#   .\build.ps1 -AllowPartial  某路订阅拉不到时仍继续

param(
  [switch]$Refresh,
  [switch]$Restart,
  [switch]$NoCheck,
  [switch]$DryRun,
  [switch]$NoControlPage,
  [switch]$AllowPartial
)

$ErrorActionPreference = 'Stop'
# 控制页/重定向输出统一使用 UTF-8，避免中文在不同代码页下乱码
$utf8 = [System.Text.UTF8Encoding]::new($false)
try { [Console]::OutputEncoding = $utf8 } catch { }
$OutputEncoding = $utf8
$root = $PSCommandPath | Split-Path -Parent

# ---- 找 python ----
$candidates = @(
  $env:PYTHON,
  (Get-Command python  -ErrorAction SilentlyContinue).Source,
  (Get-Command python3 -ErrorAction SilentlyContinue).Source
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }

if (-not $candidates) {
  throw '找不到 python。请安装 Python 3.9+，或把 python.exe 路径写进环境变量 PYTHON。'
}
$py = $candidates[0]

$argv = @((Join-Path $root 'tools\build_config.py'))
if ($Refresh)      { $argv += '--refresh' }
if ($NoCheck)      { $argv += '--no-check' }
if ($DryRun)       { $argv += '--dry-run' }
if ($AllowPartial) { $argv += '--allow-partial' }

Write-Host "python: $py" -ForegroundColor DarkGray
& $py @argv

if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# ---- 重启让新配置生效 ----
# sing-box 不支持热加载配置，必须重启进程。
if ($Restart -and -not $DryRun) {
  $restartScript = Join-Path $root 'tools\restart_singbox.ps1'
  Write-Host ''
  Write-Host '重启 sing-box 以加载新配置…' -ForegroundColor Cyan
  & $restartScript -NoControlPage:$NoControlPage
  exit $LASTEXITCODE
}

if (-not $DryRun) {
  Write-Host ''
  Write-Host '配置已更新，但 sing-box 还在用旧配置。' -ForegroundColor Yellow
  Write-Host '  .\sing-box\stop.ps1; .\sing-box\start.ps1     # 手动重载' -ForegroundColor DarkGray
  Write-Host '  或者下次直接加 -Restart                      # 自动重载' -ForegroundColor DarkGray
}

exit 0
