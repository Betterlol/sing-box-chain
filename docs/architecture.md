# 工作原理

## 整体结构

```text
客户端
  │
  ├─ TCP ──▶ front（入口策略组：入口节点 urltest / selector）
  │            └─▶ exit（出口策略组：单个 SOCKS5/HTTP 出口节点）
  │                    └─▶ 目标
  │
  ├─ UDP ──▶ udp-exit（默认 front；部分出口不支持 UDP）
  │
  └─ DNS ──▶ dns-node（节点域名） / dns-cn（国内目的域名） / dns-remote（其它目的域名）
```

入口和出口是两层独立的策略组。`exit` 中的出口节点通过 `detour` 指定前置策略组，所以 sing-box 会先经入口节点建立到出口代理的连接，再把目标流量送进出口，实现两跳链式代理。

## 入口池

每个启用的订阅生成一个 `<prefix 小写>-auto` urltest 组，所有入口节点另外汇总到 `front-all`。`front` 选择器默认指向 `front-all`，可以在面板或命令行切换为任意单来源组。

- urltest 会周期性测速，失败的节点不会成为当前节点。
- 入口节点失败时，跨订阅的自动 fallback 由 `front-all` 提供。
- sing-box 没有“优先级 fallback”策略组，无法自动表达“先用 A 来源，A 全挂再用 B”；需要手动在 `front` 中切换，或使用 `front-all` 按延迟竞争。

## 出口与链式拨号

出口节点是普通的 SOCKS5/HTTP outbound，加上：

```jsonc
{
  "type": "socks",
  "tag": "EX01",
  "server": "198.51.100.10",
  "server_port": 1080,
  "username": "...",
  "password": "...",
  "network": "tcp",
  "detour": "front"
}
```

`detour: "front"` 的含义是：要连接出口代理的服务器，先通过 `front` 这个策略组拨号。因此：

- 目标站只看到出口代理的 IP；
- 本地网络只看到入口节点的 IP；
- 出口节点本身不可直连时，只要入口可用，链路仍然可以建立。

出口渠道可以有多个。每个渠道生成自己的 selector 与（节点数 ≥ 2 时的）urltest 自动组，另外还有全渠道的 `exit-auto`、`udp-exit`、`proxy` 等组。渠道可以单独设置 `detour`，用于兼容“只接受某些入口 IP”的出口服务。

出口节点 tag 在构建时通过 IP 归属查询自动追加地区名，结果缓存到 `build/geo.json`。名称只用于展示，不参与路由匹配。

## UDP

UDP 不经过出口策略组，默认由 `udp-exit` 选择：

```jsonc
{ "network": "udp", "outbound": "udp-exit" }
```

`udp-exit` 默认是 `front`。如果出口代理不支持 UDP，应该保持这个默认值；SOCKS5 出口在生成时会限制为 TCP，选中后会明确报错，而不是静默超时。

## 路由规则

规则在 `tools/build_config.py` 中生成，顺序固定：

1. 私网 IP（`private_direct_enabled`）→ `direct`
2. 开启的 `direct_domains`（`direct_enabled`）→ `direct`
3. 开启的 `front_only_domains`（TCP）→ `front`
4. 开启的 `exit_only_domains`（TCP）→ `exit`
5. `geosite-cn`（`geosite_cn_direct_enabled`）→ `direct`
6. `geoip-cn`（`geoip_cn_direct_enabled`）→ `direct`
7. 其余 UDP → `udp-exit`
8. 其余流量 → `proxy`

每个直连类别都有独立开关；关闭某类只删除对应规则，后续规则、UDP 和默认路径仍会继续匹配。`geosite-cn` 的 DNS 分流规则独立于直连开关。

`front` / `exit` / `proxy` 是“选哪个策略组”，不是总开关；名单命中、UDP、DNS 都有独立路径。规则集使用本地 `.srs` 文件，启动时不依赖网络下载。

## DNS 设计

DNS 分成三个实例，职责不同：

| 实例 | 负责 | 特点 |
| --- | --- | --- |
| `dns-node` | 节点服务器域名、outbound 的 dial 字段 | `type: local` + `prefer_go`，使用本机系统解析器，直连物理网卡 |
| `dns-cn` | `geosite-cn` 命中的目的域名 | UDP 直连，解析国内域名 |
| `dns-remote` | 其余目的域名 | 经 `front` 代理的 DoH，避免本地 DNS 污染 |

节点域名和目的域名必须分开：如果节点域名走 `dns-remote(front)`，而建立 `front` 又需要解析节点域名，就会形成循环。生成器为每个 server 是域名的 outbound 显式写入 `domain_resolver: "dns-node"`，并把 `route.default_domain_resolver` 设为 `dns-node`。

节点域名也不能全部压在一个公共 DNS 单点上：启动时可能同时解析大量节点域名，一次超时就会让 urltest 测速取不到结果，策略组会停留在 `build/cache.db` 里保存的旧节点上。使用本机解析器可以避免这个问题；本机解析器仍然只负责节点域名，不参与目的域名分流。

## 为什么不用订阅自带的规则

订阅可能提供 Clash 规则，但本项目不使用它们：

1. 规则段通常不在节点列表格式的响应中，要解析 YAML 才能拿到，成本和出错率都更高。
2. 订阅规则面向“单跳直连订阅”，最后的 `MATCH` 往往指向订阅自己的策略组，不适合“入口 → 出口”的两跳结构。
3. 本项目的规则更透明，全部在生成后的 `config.chain.json` 中可见。

## 订阅缓存与失败回退

构建器把每次成功拉取的订阅原文保存到 `build/cache/<id>.txt`。在缓存 TTL 内直接使用缓存；超期后尝试在线拉取，失败则退回旧缓存并标记“订阅未更新”。这能在订阅源暂时不可用时保持配置可构建。

只有该来源没有任何有效缓存时，构建才会彻底失败；可以用 `build.ps1 -AllowPartial` 允许构建继续，但入口池会相应缩小。
