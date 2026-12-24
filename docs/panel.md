# Web 面板

MetaCubeXD 是**运行时选择面板**；配置编辑请使用[本机控制页面](usage.md#本机控制页面)或直接编辑 `config/sources.json` 后重新构建。

## 能做与不能做

能做（都是“选哪个”，立即生效）：

- 默认路径 `proxy`：链式 / 只走入口 / 直连
- 入口组 `front`：`front-all` 或任意 `<prefix>-auto`
- 出口组 `exit`：各渠道的 selector / 自动组 / 全渠道自动组
- UDP 走向 `udp-exit`
- 点节点名测延迟、查看实时连接

不能做：

- 增加订阅、增加或删除节点
- 修改路由规则、端口、出口渠道或 `detour` 链式结构
- 编辑配置文件

原因：节点和策略组在 sing-box 启动时就编译进配置，运行时不可增删。面板改的是“选哪个”，不是“有哪些”。要新增订阅、出口或路由，请修改 `config/sources.json` 并运行 `build.ps1 -Restart`。

## 默认路径 `proxy`

`proxy` 决定未被前面路由规则匹配的流量走向：

- `exit`：链式（默认；入口 → 出口）
- `front`：只走入口节点
- `direct`：直连

启用的 `front_only_domains` / `exit_only_domains`、UDP 和 DNS 不由这个卡片统一控制。切换后立即生效，不需要重启。确认当前选择可以用 `.\sing-box\ctl.ps1 status` 或 `.\tools\trace.ps1`。

## 切换出口

1. 打开 `http://127.0.0.1:19090/ui/#/proxies`
2. 找到 `exit` 卡片，进入渠道选择：
   `exit-<渠道 id>`、各渠道自动组、`exit-auto`
3. 进入具体渠道后，节点名通常带有地区后缀，选择需要的出口节点
4. 选中后生效；卡片会显示当前节点与最近一次探测延迟

需要固定落地 IP 时选择具体节点；需要自动择优选 `exit-auto` 或渠道自动组。自动组的出口 IP 会随延迟变化，需要固定 IP 的账号/服务不要使用自动组。

## 切换入口

点 `front` 卡片，选择：

| 选项 | 含义 |
| --- | --- |
| `front-all` | 所有入口节点一起择优，跨订阅自动 fallback |
| `<prefix>-auto` | 只使用某个订阅的节点择优 |

想强制某一个具体入口节点：在当前 urltest 组里点节点名即可。注意 urltest 组由自动测速更新，下一次测速仍可能重新选择。

## 添加订阅或出口

请参考[配置参考](configuration.md)。简要步骤：

1. 编辑 `config\sources.json`，在 `sources` 或 `exits` 中添加配置
2. `.\build.ps1 -Restart`
3. 面板里会出现新的 `<prefix>-auto` / `exit-<id>` 组

新增订阅的节点会自动进入 `front-all`；重复节点会被去重。删除来源时反向编辑配置并重建即可。

## 选择持久化

面板和 `ctl.ps1` 的策略组选择保存在 `build/cache.db`，重启或重建配置后会恢复；该文件不提交到 Git。首次启动没有缓存时使用配置里的默认值。缓存不可写时 sing-box 可能无法启动。

缓存优先于配置默认值；如果之前选中的节点或组已经不存在，会使用有效的默认选项。遇到策略组卡在旧节点时，可以停止 sing-box 后删除 `build/cache.db`，再启动（会丢失已保存的组选择）。

## 面板只显示“半条链”

MetaCubeXD 的“连接”页 `chains` 字段和“网络拓扑”只显示**路由链**，不包含 `detour` 那一跳（sing-box 的 Clash API 没有这个概念）。看到类似：

```text
exit → 出口节点 → final
```

没有显示入口节点，不代表配置错误。真实链路需要用 trace 工具或日志确认：

```powershell
.\tools\trace.ps1           # 只看链路
.\tools\trace.ps1 -Test     # 顺便发真实请求，对比落地 IP
```

`trace.ps1` 读取 `config.chain.json` 的 `detour` 关系和 Clash API 的当前选择，把入口和出口两段拼起来，也支持 `exit-auto` 等嵌套组。

日志中每次连接通常会记录两跳：

```text
outbound/<入口协议>[入口节点]: outbound connection to ...
outbound/<出口协议>[出口节点]: outbound connection to ...
```

如果只想确认“出口 IP 是哪个”，看面板或直接请求回显服务即可；要确认“走的是哪个入口节点”，使用 `trace.ps1` 或根目录 `build\sing-box.err.log`。
