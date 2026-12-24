param(
  [string]$ConfigPath = (Join-Path $PSScriptRoot 'config\sources.json'),
  [switch]$SelfTest
)

$ErrorActionPreference = 'Stop'
if ($SelfTest -and (-not $PSBoundParameters.ContainsKey('ConfigPath') -or
    [IO.Path]::GetFullPath($ConfigPath) -eq [IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'config\sources.json')))) {
  throw '自检必须指定独立的测试配置文件，不能使用本地正式配置。'
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$script:original = $null
$script:loading = $false
$script:dirty = $false
$script:selfTestError = $null
$fields = @(
  @{ Key = 'direct'; Title = '直连名单'; Detail = '命中后直连；与内置直连开关相互独立。' },
  @{ Key = 'front_only'; Title = '仅入口名单'; Detail = 'TCP 命中后走入口，不经过出口。' },
  @{ Key = 'exit_only'; Title = '仅出口名单'; Detail = 'TCP 命中后走出口，不受 proxy 选择影响。' }
)
$builtinFields = @(
  @{ Key = 'private_direct_enabled'; Title = '私网 IP 直连'; Detail = '关闭后私网地址不再自动直连。' },
  @{ Key = 'geosite_cn_direct_enabled'; Title = 'geosite-cn 国内域名'; Detail = '关闭后国内域名不再因规则集直连。' },
  @{ Key = 'geoip_cn_direct_enabled'; Title = 'geoip-cn 国内 IP'; Detail = '关闭后国内 IP 不再因规则集直连。' }
)

function Read-Config {
  $text = [IO.File]::ReadAllText($ConfigPath, [Text.Encoding]::UTF8)
  $cfg = ConvertFrom-Json -InputObject $text -AsHashtable -Depth 100
  if ($cfg -isnot [System.Collections.IDictionary]) { throw '配置文件必须是 JSON 对象。' }
  if (-not $cfg.Contains('route')) { $cfg['route'] = @{} }
  if ($cfg.route -isnot [System.Collections.IDictionary]) { throw 'route 必须是 JSON 对象。' }
  if ($cfg.route.Contains('exit_mode') -or $cfg.route.Contains('exit_filter_domains')) {
    throw '发现旧字段 exit_mode 或 exit_filter_domains，请先按 README 迁移配置。'
  }
  foreach ($field in $fields) {
    $key = $field.Key
    $list = "${key}_domains"
    $enabled = "${key}_enabled"
    if ($cfg.route.Contains($list)) {
      if ($cfg.route[$list] -isnot [array] -or @($cfg.route[$list] | Where-Object { $_ -isnot [string] }).Count -gt 0) {
        throw "$list 必须是字符串数组。"
      }
    } else { $cfg.route[$list] = @() }
    if ($cfg.route.Contains($enabled)) {
      if ($cfg.route[$enabled] -isnot [bool]) { throw "$enabled 必须是 true 或 false。" }
    } elseif ($key -eq 'direct') {
      $cfg.route[$enabled] = $true
    } elseif ($cfg.route[$list].Count -gt 0) {
      throw "非空名单 $list 缺少 $enabled，请先明确设置。"
    } else { $cfg.route[$enabled] = $false }
  }
  foreach ($field in $builtinFields) {
    $key = $field.Key
    if ($cfg.route.Contains($key)) {
      if ($cfg.route[$key] -isnot [bool]) { throw "$key 必须是 true 或 false。" }
    } else { $cfg.route[$key] = $true }
  }
  return @{ Config = $cfg; Text = $text }
}

function Set-Dirty {
  if (-not $script:loading) {
    $script:dirty = $true
    $status.Text = '有未保存修改。保存后仍需重建并重启才能生效。'
  }
}

function Load-Form {
  $loaded = Read-Config
  $script:loading = $true
  try {
    foreach ($field in $fields) {
      $key = $field.Key
      $checks[$key].Checked = $loaded.Config.route["${key}_enabled"]
      $boxes[$key].Text = @($loaded.Config.route["${key}_domains"]) -join "`r`n"
    }
    foreach ($field in $builtinFields) {
      $builtinChecks[$field.Key].Checked = [bool]$loaded.Config.route[$field.Key]
    }
    $script:original = $loaded.Text
    $script:dirty = $false
    $status.Text = '显示已保存配置，不代表运行中的规则。'
  } finally { $script:loading = $false }
}

function Save-Form {
  $current = Read-Config
  if ($current.Text -cne $script:original) {
    throw '配置文件已被其他程序修改。请保留当前编辑内容，重新载入后再合并。'
  }
  foreach ($field in $fields) {
    $key = $field.Key
    $current.Config.route["${key}_enabled"] = [bool]$checks[$key].Checked
    $current.Config.route["${key}_domains"] = @($boxes[$key].Text -split '\r?\n' | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' })
  }
  foreach ($field in $builtinFields) {
    $current.Config.route[$field.Key] = [bool]$builtinChecks[$field.Key].Checked
  }
  $json = ConvertTo-Json -InputObject $current.Config -Depth 100
  $dir = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($ConfigPath))
  $temp = Join-Path $dir ('.route-config-' + [guid]::NewGuid().ToString('N') + '.tmp')
  try {
    [IO.File]::WriteAllText($temp, $json + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
    if ([IO.File]::ReadAllText($ConfigPath, [Text.Encoding]::UTF8) -cne $script:original) {
      throw '配置文件已被其他程序修改，请重新载入后再合并。'
    }
    [IO.File]::Move($temp, $ConfigPath, $true)
    $script:original = [IO.File]::ReadAllText($ConfigPath, [Text.Encoding]::UTF8)
    $script:dirty = $false
    $status.Text = '已保存源配置；运行中的代理尚未改变。'
  } finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
  }
}

function Confirm-Discard {
  if (-not $script:dirty) { return $true }
  return [System.Windows.Forms.MessageBox]::Show(
    '有未保存的修改，确定放弃吗？', '未保存的修改', 'YesNo', 'Warning') -eq 'Yes'
}

$form = [System.Windows.Forms.Form]::new()
$form.Text = '代理名单配置'
$form.StartPosition = 'CenterScreen'
$form.Size = [Drawing.Size]::new(1200, 560)
$form.MinimumSize = [Drawing.Size]::new(900, 470)
$form.Font = [Drawing.Font]::new('Microsoft YaHei UI', 9)
$form.AutoScaleMode = 'Dpi'

$layout = [System.Windows.Forms.TableLayoutPanel]::new()
$layout.Dock = 'Fill'
$layout.Padding = [System.Windows.Forms.Padding]::new(16)
$layout.ColumnCount = 1
$layout.RowCount = 4
[void]$layout.RowStyles.Add([System.Windows.Forms.RowStyle]::new('AutoSize'))
[void]$layout.RowStyles.Add([System.Windows.Forms.RowStyle]::new('Percent', 100))
[void]$layout.RowStyles.Add([System.Windows.Forms.RowStyle]::new('AutoSize'))
[void]$layout.RowStyles.Add([System.Windows.Forms.RowStyle]::new('AutoSize'))
$form.Controls.Add($layout)

$intro = [System.Windows.Forms.Label]::new()
$intro.Text = '每行一个域名，按后缀匹配（包含子域名）。优先级：直连名单 > 仅入口名单 > 仅出口名单；内置直连开关独立生效。'
$intro.AutoSize = $true
$intro.Dock = 'Fill'
$intro.Padding = [System.Windows.Forms.Padding]::new(0, 0, 0, 12)
$layout.Controls.Add($intro, 0, 0)

$columns = [System.Windows.Forms.TableLayoutPanel]::new()
$columns.ColumnCount = 4
$columns.RowCount = 1
$columns.Dock = 'Fill'
for ($i = 0; $i -lt 4; $i++) { [void]$columns.ColumnStyles.Add([System.Windows.Forms.ColumnStyle]::new('Percent', 25)) }
$layout.Controls.Add($columns, 0, 1)
$checks = @{}
$boxes = @{}
$builtinChecks = @{}
for ($i = 0; $i -lt $fields.Count; $i++) {
  $field = $fields[$i]
  $group = [System.Windows.Forms.GroupBox]::new()
  $group.Text = $field.Title
  $group.Dock = 'Fill'
  $group.Padding = [System.Windows.Forms.Padding]::new(10)
  $columns.Controls.Add($group, $i, 0)
  $content = [System.Windows.Forms.TableLayoutPanel]::new()
  $content.Dock = 'Fill'
  $content.ColumnCount = 1
  $content.RowCount = 3
  [void]$content.RowStyles.Add([System.Windows.Forms.RowStyle]::new('AutoSize'))
  [void]$content.RowStyles.Add([System.Windows.Forms.RowStyle]::new('AutoSize'))
  [void]$content.RowStyles.Add([System.Windows.Forms.RowStyle]::new('Percent', 100))
  $group.Controls.Add($content)
  $check = [System.Windows.Forms.CheckBox]::new()
  $check.Text = '启用'
  $check.AutoSize = $true
  $check.add_CheckedChanged({ Set-Dirty })
  $content.Controls.Add($check, 0, 0)
  $detail = [System.Windows.Forms.Label]::new()
  $detail.Text = $field.Detail
  $detail.Dock = 'Fill'
  $detail.AutoSize = $true
  $detail.Padding = [System.Windows.Forms.Padding]::new(0, 4, 0, 8)
  $content.Controls.Add($detail, 0, 1)
  $box = [System.Windows.Forms.TextBox]::new()
  $box.Multiline = $true
  $box.ScrollBars = 'Vertical'
  $box.AcceptsReturn = $true
  $box.Dock = 'Fill'
  $box.AccessibleName = $field.Title + '域名列表'
  $box.add_TextChanged({ Set-Dirty })
  $content.Controls.Add($box, 0, 2)
  $checks[$field.Key] = $check
  $boxes[$field.Key] = $box
}

$builtinGroup = [System.Windows.Forms.GroupBox]::new()
$builtinGroup.Text = '内置直连'
$builtinGroup.Dock = 'Fill'
$builtinGroup.Padding = [System.Windows.Forms.Padding]::new(10)
$columns.Controls.Add($builtinGroup, 3, 0)
$builtinPanel = [System.Windows.Forms.TableLayoutPanel]::new()
$builtinPanel.Dock = 'Fill'
$builtinPanel.ColumnCount = 1
$builtinPanel.RowCount = $builtinFields.Count * 2
$builtinGroup.Controls.Add($builtinPanel)
for ($i = 0; $i -lt $builtinFields.Count; $i++) {
  $field = $builtinFields[$i]
  $check = [System.Windows.Forms.CheckBox]::new()
  $check.Text = $field.Title
  $check.AutoSize = $true
  $check.add_CheckedChanged({ Set-Dirty })
  $builtinPanel.Controls.Add($check, 0, $i * 2)
  $detail = [System.Windows.Forms.Label]::new()
  $detail.Text = $field.Detail
  $detail.Dock = 'Fill'
  $detail.AutoSize = $true
  $detail.ForeColor = [Drawing.Color]::DimGray
  $detail.Padding = [System.Windows.Forms.Padding]::new(20, 0, 0, 8)
  $builtinPanel.Controls.Add($detail, 0, $i * 2 + 1)
  $builtinChecks[$field.Key] = $check
}

$status = [System.Windows.Forms.Label]::new()
$status.AutoSize = $true
$status.Dock = 'Fill'
$status.Padding = [System.Windows.Forms.Padding]::new(0, 10, 0, 6)
$layout.Controls.Add($status, 0, 2)
$buttons = [System.Windows.Forms.FlowLayoutPanel]::new()
$buttons.AutoSize = $true
$buttons.Dock = 'Fill'
$buttons.FlowDirection = 'RightToLeft'
$layout.Controls.Add($buttons, 0, 3)
$close = [System.Windows.Forms.Button]::new()
$close.Text = '关闭'
$close.AutoSize = $true
$close.add_Click({ $form.Close() })
$buttons.Controls.Add($close)
$save = [System.Windows.Forms.Button]::new()
$save.Text = '保存配置'
$save.AutoSize = $true
$save.add_Click({
  try { Save-Form } catch {
    $status.Text = '保存失败；源配置未更新。'
    if ($SelfTest) { $script:selfTestError = $_.Exception.Message } else {
      [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '保存失败', 'OK', 'Error')
    }
  }
})
$buttons.Controls.Add($save)
$reload = [System.Windows.Forms.Button]::new()
$reload.Text = '重新载入'
$reload.AutoSize = $true
$reload.add_Click({
  if (Confirm-Discard) {
    try { Load-Form } catch { [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '载入失败', 'OK', 'Error') }
  }
})
$buttons.Controls.Add($reload)
$form.add_FormClosing({ param($sender, $eventArgs) if (-not (Confirm-Discard)) { $eventArgs.Cancel = $true } })

try {
  Load-Form
  if ($SelfTest) {
    $form.add_Shown({
      try {
        if ($checks.Count -ne 3 -or $boxes.Count -ne 3 -or $builtinChecks.Count -ne 3) { throw '名单控件数量错误。' }
        $checks['direct'].Checked = -not $checks['direct'].Checked
        $boxes['front_only'].Text = "first.example`r`nsecond.example"
        $builtinChecks['private_direct_enabled'].Checked = -not $builtinChecks['private_direct_enabled'].Checked
        $expectedPrivate = [bool]$builtinChecks['private_direct_enabled'].Checked
        $save.PerformClick()
        if ($script:selfTestError) { throw $script:selfTestError }
        $after = Read-Config
        if ($after.Config.route.front_only_domains.Count -ne 2) { throw '名单保存失败。' }
        if ($after.Config.route.private_direct_enabled -ne $expectedPrivate) { throw '内置直连开关保存失败。' }
        [IO.File]::AppendAllText($ConfigPath, ' ')
        $boxes['exit_only'].Text = 'changed.example'
        $conflict = $false
        try { Save-Form } catch { $conflict = $_.Exception.Message -like '*其他程序修改*' }
        if (-not $conflict) { throw '未检测到外部配置修改。' }
      } catch { $script:selfTestError = $_.Exception.Message } finally {
        $script:dirty = $false
        $form.Close()
      }
    })
    [void]$form.ShowDialog()
    if ($script:selfTestError) { throw $script:selfTestError }
    Write-Output '配置窗口自检通过'
  } else {
    [void]$form.ShowDialog()
  }
} finally { $form.Dispose() }
