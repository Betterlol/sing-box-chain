# sing-box-chain

[![CI](https://github.com/Betterlol/sing-box-chain/actions/workflows/ci.yml/badge.svg)](https://github.com/Betterlol/sing-box-chain/actions/workflows/ci.yml)

基于 sing-box 的多入口链式代理：把多个订阅的节点作为入口池，自动选择可用入口，再经由可插拔的出口代理（SOCKS5 / HTTP）访问目标。支持 Windows TUN、系统代理、三档分流、本机控制页和 MetaCubeXD 运行时面板。

> 项目只负责生成与运行配置，不提供任何节点或出口代理账号。请自备合法可用的订阅与出口代理。

## 特性

- 多订阅入口池：每个订阅生成一个 urltest 组，另有一个跨订阅的 `front-all`
- 可插拔出口渠道：SOCKS5 / HTTP，支持认证、多节点、渠道级 `detour` 和按延迟自动择优
- 链式代理：出口节点的拨号可指定为入口策略组，目标只能看到出口 IP
- 分流规则：直连名单、私网 IP 直连、国内域名/国内 IP 直连、只走入口、只走出口和默认路径均可独立开关
- DNS 分离：节点域名用本机解析器，国内与海外目的域名分别解析，避免污染和循环依赖
- 运行方式：TUN 全局接管，或系统代理 + 本地 `2080` 端口
- 运维：本机控制页面（编辑配置、启停、查看状态）和运行时面板；策略组选择持久化
- 本地规则集，启动时不需要联网下载规则
- 测试与 CI：Python 单元测试、PowerShell 冒烟测试、配置校验

## 链路

```text
TCP:  客户端 ──▶ front（入口节点池，自动择优）──▶ exit（出口代理）──▶ 目标
UDP:  客户端 ──▶ 入口或 udp-exit 指定的策略组
DNS:  节点服务器域名 ──▶ 本机系统 DNS
      国内目的域名   ──▶ 国内 DNS
      其它目的域名   ──▶ 经入口代理的远端 DNS
```

## 快速开始

要求：Windows 10/11、PowerShell 7、Python 3.9+；TUN 模式需要管理员权限。

```powershell
git clone https://github.com/Betterlol/sing-box-chain.git
cd sing-box-chain

# 1. 下载 sing-box 内核到 bin\sing-box\
.\tools\get-sing-box.ps1

# 2. 下载 MetaCubeXD 面板（可选，但推荐）
$zip = "$env:TEMP\metacubexd.zip"
$dir = "$env:TEMP\metacubexd"
Invoke-WebRequest 'https://github.com/MetaCubeX/metacubexd/archive/gh-pages.zip' -OutFile $zip
Expand-Archive $zip $dir -Force
New-Item -ItemType Directory -Force .\sing-box\ui | Out-Null
Copy-Item "$dir\metacubexd-gh-pages\*" .\sing-box\ui\ -Recurse -Force

# 3. 填写唯一输入文件
Copy-Item .\config\sources.example.json .\config\sources.json
notepad .\config\sources.json

# 4. 生成配置并启动
.\build.ps1 -Refresh
.\sing-box\start.ps1          # 默认 TUN；临时用系统代理可加 -NoTun
```

`config\sources.json` 需要填写：订阅链接（支持 base64 节点列表或 sing-box JSON）和出口代理（SOCKS5 / HTTP）地址与账号。所有字段说明见[配置参考](docs/configuration.md)。

## 推荐机场

如果还没有订阅来源，可以使用下面两个机场（推荐链接含邀请码，请自行评估稳定性与合规性）：

- [飞鸟云](https://feiniaoyun.xyz/#/register?code=7S7CWiPZ)
- [魔戒](https://43.129.78.33:8000/register?aff=h1zB8HNP)

本项目与上述机场没有隶属关系，也不保证节点长期可用。

## 文档

- [配置参考](docs/configuration.md)：`sources.json` 全部字段、出口渠道、路由与 DNS 配置
- [工作原理](docs/architecture.md)：入口/出口策略组、链式拨号、UDP、分流与 DNS 设计
- [日常使用](docs/usage.md)：启停、TUN、系统代理、切换节点、更新订阅、验证链路
- [Web 面板](docs/panel.md)：MetaCubeXD 用法、策略组选择与持久化、面板的显示盲区
- [故障排查](docs/troubleshooting.md)：常见报错、DNS/缓存/权限问题、日志位置
- [开发与 CI](docs/development.md)：文件清单、从零重建、测试与 GitHub Actions

## 安全说明

以下文件包含凭据或运行产物，已在 `.gitignore` 中排除，**不要提交**：

- `config/sources.json`：订阅 token、出口代理账号密码
- `sing-box/config.chain.json`：由构建脚本生成，内含明文凭据
- `build/`：订阅快照、缓存、日志
- `bin/`、`sing-box/ui/`：可重新下载的二进制和前端

请只使用合法来源的订阅和出口代理，并遵守你所在地区适用的法律法规。
