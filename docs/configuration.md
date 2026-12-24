# 配置参考

唯一输入文件是 `config/sources.json`。它不会被提交到仓库；从模板开始：

```powershell
Copy-Item .\config\sources.example.json .\config\sources.json
```

其余配置由 `tools/build_config.py` 生成：

| 路径 | 说明 |
| --- | --- |
| `build/cache/<source-id>.txt` | 订阅原始内容快照 |
| `build/last-build.md` | 最近一次构建的节点清单与来源摘要 |
| `sing-box/config.chain.json` | 最终 sing-box 配置（含凭据，已忽略） |
| `build/cache.db` | sing-box 运行期的策略组选择缓存 |

## 顶层字段

```jsonc
{
  "inbound": { "listen": "127.0.0.1", "port": 2080 },
  "clash_api": "127.0.0.1:19090",
  "cache_ttl_minutes": 60,
  "sources": [],
  "filter": { "deny_name_patterns": [] },
  "exits": [],
  "route": {},
  "tun": {},
  "dns": { "cn": "223.5.5.5", "remote": "1.1.1.1" },
  "test_url": "https://www.gstatic.com/generate_204"
}
```

| 字段 | 说明 |
| --- | --- |
| `inbound.listen` / `inbound.port` | 本地混合代理入口，默认 `127.0.0.1:2080` |
| `clash_api` | sing-box Clash API 监听地址，默认 `127.0.0.1:19090` |
| `cache_ttl_minutes` | 订阅 HTTP 缓存有效期；默认 60 分钟。超期才尝试重新拉取 |
| `test_url` | 入口/出口 urltest 的测速地址 |

## 订阅来源 `sources`

```jsonc
"sources": [
  {
    "id": "a",
    "label": "入口 A",
    "prefix": "A",
    "enabled": true,
    "url": "https://sub.example.com/api/v1/client/subscribe?token=REPLACE_ME",
    "ua": "v2rayN"
  }
]
```

| 字段 | 说明 |
| --- | --- |
| `id` | 唯一标识，用于缓存文件名 `build/cache/<id>.txt` |
| `label` | 页面和日志中的显示名 |
| `prefix` | 节点 tag 前缀；全仓库内唯一 |
| `enabled` | 是否启用；省略时为 `true`。`false` 时不会拉取或生成该来源策略组 |
| `url` | 订阅地址；支持 base64 编码的节点 URI 列表，或 sing-box outbound JSON |
| `ua` | 可选，优先尝试的 User-Agent；失败后自动尝试 `v2rayN`、`sing-box`、`Mozilla/5.0` |

生成后的入口组：

| 组名 | 类型 | 说明 |
| --- | --- | --- |
| `front-all` | urltest | 所有已启用来源的入口节点 |
| `<prefix 小写>-auto` | urltest | 只测该来源的节点 |
| `front` | selector | 入口选择器，默认 `front-all`；选项是上面的 urltest 组 |

例如 `prefix: "A"` 会生成 `a-auto`。节点 tag 形如 `A01 节点名`，编号按来源内保留节点顺序生成。

**订阅抓取失败时**：如果存在旧缓存，构建器会退回旧缓存并在 `build/last-build.md` 标注；只有某路来源完全没有可用缓存时构建才可能中止。使用 `build.ps1 -AllowPartial` 可以允许某路失败后继续构建，但入口池会变小。`build.ps1 -Refresh` 强制重新拉取订阅。

## 过滤 `filter`

```jsonc
"filter": {
  "deny_name_patterns": [
    "剩余流量", "套餐到期", "到期", "流量", "官网", "电报", "订阅", "群",
    "过滤掉", "防失联",
    "Expire", "Traffic", "Official"
  ]
}
```

名称匹配不区分大小写，命中任意子串的节点会被丢弃。建议保留这些默认项，以过滤掉流量/到期提示、群链接和防失联占位节点。

## 出口渠道 `exits`

`exits` 是数组，每个渠道可以独立设置协议、账号、节点列表和入口：

```jsonc
"exits": [
  {
    "id": "x",
    "label": "出口渠道 X",
    "prefix": "EX",
    "protocol": "socks5",
    "username": "REPLACE_USER",
    "password": "REPLACE_PASS",
    "default_index": 1,
    "servers": [
      { "server": "198.51.100.10", "port": 1080 },
      { "server": "198.51.100.11", "port": 1080 }
    ]
  },
  {
    "id": "y",
    "label": "出口渠道 Y",
    "prefix": "EY",
    "protocol": "http",
    "username": "REPLACE_USER",
    "password": "REPLACE_PASS",
    "detour": "front",
    "default_index": 1,
    "servers": [
      { "server": "203.0.113.20", "port": 8080 }
    ]
  }
]
```

| 字段 | 说明 |
| --- | --- |
| `id` | 渠道标识，生成 `exit-<id>` 选择器与 `exit-<id>-auto` 自动组 |
| `label` | 显示名 |
| `prefix` | 出口节点前缀；节点 tag 形如 `EX01`，后面可能自动追加地区名 |
| `protocol` | `socks5` 或 `http` |
| `username` / `password` | 出口认证；没有认证可省略 |
| `detour` | 该渠道拨号时使用的前置策略组，默认 `front`。设置为 `front` 表示“先经入口再连出口” |
| `default_index` | 该渠道 selector 的默认节点序号，从 1 开始 |
| `servers[].server` / `servers[].port` | 出口代理地址和端口 |

生成的出口组：

| 组名 | 说明 |
| --- | --- |
| `exit-<id>` | 单渠道节点 selector |
| `exit-<id>-auto` | 该渠道节点延迟择优（节点数 ≥ 2 时生成） |
| `exit-auto` | 所有渠道节点一起择优 |
| `exit` | 出口总选择器，选项为上述渠道/自动组 |
| `udp-exit` | UDP 默认路径选择器，默认 `front`；可选 `front` / `exit` / `direct` |
| `proxy` | 未命中规则流量的默认路径选择器，默认 `exit`；可选 `exit` / `front` / `direct` |

如果某个出口渠道只接受特定入口 IP，可以给它设置 `detour`（例如另一个来源的自动组）。换新渠道后若持续超时或 EOF，优先检查入口兼容性。

**出口不支持 UDP 时**，在配置中显式保留 `"network": "tcp"`（SOCKS5 渠道会自动这样生成），避免把 UDP 误切到该出口。`udp-exit` 默认指向入口，因此 UDP 仍可工作。

## 路由 `route`

规则按顺序匹配，第一条命中后确定出站：

1. 私网 IP（`private_direct_enabled` 开启时）→ `direct`。
2. `direct_domains`（`direct_enabled` 开启时）→ `direct`。
3. `front_only_domains`（开启时，仅 TCP）→ `front`。
4. `exit_only_domains`（开启时，仅 TCP）→ `exit`。
5. `geosite-cn`（`geosite_cn_direct_enabled` 开启时）→ `direct`。
6. `geoip-cn`（`geoip_cn_direct_enabled` 开启时）→ `direct`。
7. 其余 UDP → `udp-exit`。
8. 其余流量 → `proxy`。

```jsonc
"route": {
  "direct_enabled": true,
  "direct_domains": ["example.com"],
  "private_direct_enabled": true,
  "geosite_cn_direct_enabled": true,
  "geoip_cn_direct_enabled": true,
  "front_only_enabled": true,
  "front_only_domains": ["only-entry.example.com"],
  "exit_only_enabled": true,
  "exit_only_domains": ["only-exit.example.com"]
}
```

域名使用后缀匹配，包含子域名。若名单重叠，`direct_domains` 优先于两份名单，`front_only_domains` 优先于 `exit_only_domains`。

`direct_enabled`、`private_direct_enabled`、`geosite_cn_direct_enabled`、`geoip_cn_direct_enabled` 省略时默认为 `true`。关闭对应开关会删除该条规则，流量继续交给后面的规则/UDP/默认路径处理；它们彼此独立，关闭 `direct_enabled` 不影响私网、`geosite-cn` 或 `geoip-cn`。`geosite-cn` 的 DNS 分流规则独立保留，不受 `geosite_cn_direct_enabled` 影响。

**`proxy` 只影响未命中前面规则的流量。** 启用的名单会直接选出站，不检查 `proxy` 当前值；UDP 走 `udp-exit`，DNS 有独立分流。因此 `proxy=direct` 不等于全局直连。

迁移旧配置时：把 `exit_filter_domains` 改名为 `front_only_domains` 并显式设置 `front_only_enabled`；删除 `exit_mode`，为已有 `exit_only_domains` 显式设置 `exit_only_enabled`。旧字段未迁移或非空名单缺少开关时构建会中止。

规则集使用本地 `rules/geosite-cn.srs` 和 `rules/geoip-cn.srs`，启动时不联网下载；更新命令见[日常使用](usage.md)。

## TUN

```jsonc
"tun": {
  "enabled": true,
  "interface_name": "singbox-tun",
  "address": ["172.19.0.1/30"],
  "mtu": 9000,
  "stack": "mixed",
  "auto_route": true,
  "strict_route": false
}
```

- `enabled`：为 `true` 时生成 TUN 入站，`start.ps1` 会请求管理员权限。
- `interface_name` / `address` / `mtu` / `stack` / `auto_route`：透传给 sing-box TUN 入站。
- `strict_route`：默认关闭。开启后会加更严格的路由/防火墙限制，可能影响局域网共享，并可能和自带默认路由的虚拟网卡（如其它 VPN）冲突。

TUN 模式下会关闭系统代理并接管全部 DNS；异常退出时路由可能残留，详见[故障排查](troubleshooting.md)。

## DNS

```jsonc
"dns": {
  "cn": "223.5.5.5",
  "remote": "1.1.1.1"
}
```

生成后的 DNS 结构：

| 服务器 | 用途 |
| --- | --- |
| `dns-node`（`type: local`，`prefer_go: true`） | 节点服务器域名和 dial 字段的解析；使用本机系统 DNS |
| `dns-cn`（`type: udp`，地址来自 `dns.cn`） | `geosite-cn` 命中的目的域名，直连解析 |
| `dns-remote`（`type: https`，地址来自 `dns.remote`，`detour: front`） | 其余目的域名，经入口代理解析 |

每个 `server` 为域名的 outbound 都会显式写入 `"domain_resolver": "dns-node"`，`route.default_domain_resolver` 也指向 `dns-node`。不要把节点域名解析指向 `dns-remote`，否则会出现“解析要走代理，代理又要解析节点域名”的循环。节点域名解析也不应只压在一个公共 DNS 单点上，否则启动时大量并发解析超时会让 urltest 测速失败并卡在旧缓存选择上。

`dns.cn` / `dns.remote` 只影响目的域名分流；节点域名解析固定由本机系统解析器处理。

## 构建选项

```powershell
.\build.ps1                 # 用缓存，超过 TTL 才拉订阅
.\build.ps1 -Refresh        # 强制重新拉取订阅
.\build.ps1 -Restart        # 构建后自动重启 sing-box
.\build.ps1 -NoCheck        # 跳过 sing-box check
.\build.ps1 -DryRun         # 只打印摘要，不写文件
.\build.ps1 -AllowPartial   # 某路订阅失败时继续
```

脚本会优先使用环境变量 `PYTHON`，否则查找 `python` / `python3`。
