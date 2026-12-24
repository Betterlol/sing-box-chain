# 日常使用

所有命令默认在仓库根目录的 PowerShell 7 中执行。

## 启动与停止

```powershell
.\sing-box\start.ps1              # 默认 TUN 全局接管，会请求管理员权限
.\sing-box\start.ps1 -NoTun       # 系统代理 + 本地 2080 端口，不需要管理员
.\sing-box\stop.ps1               # 停止并关闭系统代理
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `-NoTun` | 不启用 TUN，退回系统代理模式 |
| `-Foreground` | 前台运行并实时看到日志 |
| `-NoProxy` | 不修改系统代理设置 |
| `-NoControlPage` | 不启动本机控制页面 |
| `-NoPause` | 出错退出时不等待回车（适合自动化） |

`start.ps1` 是幂等的：已经在以相同模式运行时只提示；模式不同时会先停止旧实例。TUN 模式默认关闭系统代理，避免双重代理。

停止脚本：

```powershell
.\sing-box\stop.ps1              # 停进程并关闭系统代理
.\sing-box\stop.ps1 -Restore     # 还原首次启动前保存的系统代理设置
.\sing-box\stop.ps1 -KeepProxy   # 只停进程，不动系统代理
```

日志与 PID：

- `build\sing-box.err.log`
- `build\sing-box.out.log`
- `build\sing-box.pid`

## TUN 模式

默认配置启用 TUN：

- 虚拟网卡名称：`singbox-tun`
- 地址：`172.19.0.1/30`
- 默认 `stack: mixed`、`auto_route: true`
- `strict_route` 默认关闭，避免打断局域网共享或与其它虚拟网卡冲突

TUN 会接管全部流量，并关闭系统代理。如果 sing-box 异常崩溃而不是正常退出，虚拟网卡或路由可能残留：

```powershell
.\sing-box\stop.ps1
```

如果仍然无法上网，检查系统代理、虚拟网卡和路由，必要时重启网络适配器或系统。

## 本机控制页面

启动 `start.ps1` 时会尝试启动本机控制页面：

**http://127.0.0.1:19100/**

页面可以：

- 查看内核、系统代理和运行状态
- 开启/关闭系统代理
- 启动或停止 TUN / 非 TUN 模式
- 编辑订阅来源、出口渠道和路由名单

“保存”只更新 `config\sources.json`；“应用并重启”会重建配置并重启 sing-box，期间连接会短暂中断。TUN 启停仍由 Windows 权限机制确认，控制页不会安装系统服务。

手动打开控制页：

```powershell
.\sing-box\ctl.ps1 control
```

## 运行时面板

MetaCubeXD 连接 sing-box 自带的 Clash API：

**http://127.0.0.1:19090/ui/**

```powershell
.\sing-box\ctl.ps1 ui
```

如果首次打开显示“未检测到后端”的登录页：后端地址填 `http://127.0.0.1:19090`，密钥留空，点击连接；之后按 `Ctrl+F5` 硬刷新。详细用法见 [Web 面板](panel.md)。

## 系统代理开关

```powershell
.\tools\proxy.ps1 on        # 打开：系统代理 → 127.0.0.1:2080
.\tools\proxy.ps1 off       # 关闭，并清理残留的代理服务器字段
.\tools\proxy.ps1 status    # 查看状态并检查端口是否在监听
.\tools\proxy.ps1 restore   # 还原首次开启前的设置
```

脚本只改当前用户的代理设置，不需要管理员权限。第一次 `on` 会自动备份原设置到 `build\proxy-backup.json`。

> sing-box 停止而系统代理仍开启时，依赖系统代理的程序会断网。先运行 `proxy.ps1 status` 确认。

## 切换入口与出口

```powershell
.\sing-box\ctl.ps1 status                 # 查看策略组当前选择和探测延迟
.\sing-box\ctl.ps1 proxy exit             # 默认路径：链式（入口 -> 出口）
.\sing-box\ctl.ps1 proxy front            # 默认路径：只走入口
.\sing-box\ctl.ps1 proxy direct           # 默认路径：直连；不覆盖名单例外
.\sing-box\ctl.ps1 front front-all        # 入口在全部节点中择优
.\sing-box\ctl.ps1 front a-auto           # 入口只使用某个订阅的节点
.\sing-box\ctl.ps1 exit exit-auto         # 出口按延迟择优
.\sing-box\ctl.ps1 exit EX03              # 直接指定出口节点（按短名匹配）
.\sing-box\ctl.ps1 udp front              # UDP 走入口
.\sing-box\ctl.ps1 set exit EX01          # 通用写法：set <组名> <目标名>
```

实际可用组名取决于 `config\sources.json` 中的 `prefix` 和出口渠道 `id`。

## 更新订阅并重建

```powershell
.\build.ps1                # 使用缓存；超过 TTL 才重新拉取
.\build.ps1 -Refresh       # 强制重新拉取订阅
.\build.ps1 -Restart       # 重建后自动重启 sing-box
```

修改 `config\sources.json` 后需要重建并重启才能生效。`build.ps1 -Restart` 会短暂中断连接。

生成后的配置在 `sing-box\config.chain.json`，最近一次构建摘要和节点清单在 `build\last-build.md`。

## 验证链路

通过本地混合端口请求一个回显 IP 的服务：

```powershell
curl.exe -x socks5h://127.0.0.1:2080 http://ipinfo.io/ip
```

返回值应与当前出口节点的 IP 一致。如果返回的是入口节点 IP，说明 `detour` 没有生效，检查出口渠道配置。

也可以：

```powershell
.\tools\trace.ps1           # 打印完整链路（入口 + 出口）
.\tools\trace.ps1 -Test     # 发真实请求，对比出口 IP 和直连 IP
```

## 配置编辑窗口

route 名单也可以用独立的 Windows 配置窗口编辑（需要 PowerShell 7）：

```powershell
pwsh -NoProfile -File .\config-gui.ps1
```

“保存配置”只更新 `config\sources.json`，不会重建或重启；确认修改后需要 `build.ps1 -Restart` 才生效。

## 更新本地规则集

规则集文件在 `rules\geosite-cn.srs` 和 `rules\geoip-cn.srs`，启动时不联网下载。需要更新时：

```powershell
.\tools\get-rulesets.ps1
```

之后重建并重启 sing-box。
