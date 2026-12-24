# 故障排查

## 先看日志

```powershell
Get-Content .\build\sing-box.err.log -Tail 80
Get-Content .\build\sing-box.out.log -Tail 80
```

配置生成和节点清单：

- `build\last-build.md`
- `sing-box\config.chain.json`（含凭据，不要外发）

## 常见问题

| 现象 | 可能原因 / 处理 |
| --- | --- |
| `detour to an empty direct outbound makes no sense` | `detour` 不能指向 `direct`，只能指向真正的出站或策略组 |
| 出口返回 `incorrect user name or password` / HTTP 407 | 出口认证信息错误。先用 `python tools\check_exits.py` 绕开链路检查凭证 |
| 出口或入口一直超时、EOF | 先确认入口节点本身可用；某个出口渠道只接受特定入口 IP 时，检查该渠道的 `detour` 配置 |
| 订阅请求出现 `SSL: UNEXPECTED_EOF_WHILE_READING` 或超时 | 订阅面板限流或暂时不可用。构建器会重试并退回旧缓存，查看 `build\last-build.md` 的缓存年龄 |
| 订阅返回 403 或无有效节点 | 默认会尝试多个 User-Agent；可在来源配置里用 `ua` 指定优先值。全部失败时保留旧缓存 |
| 配置报 `unknown field` | 检查字段层级；例如 `clash_api` 位于 `experimental` 下，不在顶层 |
| 配置报 `legacy DNS server formats ... removed` | sing-box 1.12+ 使用新的 DNS server 对象格式；本项目生成器已使用新格式，不要手动混入旧格式 |
| `cache file: Access is denied` | `build/cache.db` 或其目录不可写；运行 sing-box 的用户需要读写权限 |
| 本地端口被占用 | 可能有残留实例：`Get-Process sing-box` 查找，必要时 `Stop-Process -Force`，或先运行 `.\sing-box\stop.ps1` |
| `-c .\sing-box\config.json` 找不到文件 | 相对路径按当前工作目录解析；使用仓库脚本时通常是绝对路径；先确认是否已运行 `build.ps1` |
| 系统代理开着但 sing-box 没运行 | 依赖系统代理的程序全部断网。运行 `.\tools\proxy.ps1 status`，用 `off` 关闭 |
| 某个程序报 `tcp connect error 10061` / `tunnel error`，其它程序正常 | 注册表里残留了旧的 `ProxyServer` 值（例如之前客户端留下的端口）。`.\tools\proxy.ps1 off` 会清理；`status` 会提示 |
| TUN 异常退出后无法上网 | 先运行 `.\sing-box\stop.ps1` 清理虚拟网卡和路由；仍异常时检查系统代理、网卡和路由，必要时重启网络适配器或系统 |
| 某些程序在 TUN 下异常或局域网共享失效 | `strict_route` 打开会加强限制并可能影响局域网；默认已关闭。其它自带默认路由的虚拟网卡也可能影响路由 |

## 节点域名解析失败 / 策略组卡在旧节点

典型日志：

```text
lookup <节点服务器域名>: (exchange4: context deadline exceeded | exchange6: context deadline exceeded)
outbound/urltest[...]: context deadline exceeded
```

处理思路：

1. 确认生成配置里存在 `dns-node`（`type: local`），节点 outbound 的 `domain_resolver` 和 `route.default_domain_resolver` 指向它。
2. 确认节点服务器域名在本机可以直接解析、入口服务器的端口可达。
3. 节点域名不要全部指向一个外部公共 DNS 单点；大量节点并发启动时容易超时，导致 urltest 测速失败。
4. urltest 只在测速成功后更新选择。如果缓存里保存的旧节点或组已不存在，停止 sing-box 后删除 `build/cache.db` 再启动（会丢失已保存的选择）。
5. 有多个默认路由/网卡时，默认接口变化可能让正在进行的 DNS 查询被取消；确认没有同时启用不需要的虚拟网卡或第二个网络接口。

重启后如果日志里持续出现节点 DNS 超时，优先检查本机 DNS 和网络连通性，而不是反复重建配置。

## 修改配置后不生效

- 只改 `config\sources.json` 不会自动生效，需要 `.\build.ps1 -Restart`。
- 在 MetaCubeXD 中只能切换已有策略组，不能新增订阅、节点或路由。
- 修改路由名单后，`proxy` 的当前选择不会覆盖名单命中的规则；检查 `proxy`、名单开关和 `udp-exit` 的组合。

## 验证出口

```powershell
curl.exe -x socks5h://127.0.0.1:2080 http://ipinfo.io/ip
```

返回入口节点 IP 而不是出口 IP 时，说明出口节点没有正确 `detour` 到入口，或当前 `proxy` 不在链式路径。用 `.\tools\trace.ps1 -Test` 查看完整拨号链。
