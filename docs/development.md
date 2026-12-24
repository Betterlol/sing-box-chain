# 开发与 CI

## 文件清单

| 路径 | 说明 |
| --- | --- |
| `config/sources.json` | 唯一输入：订阅与出口凭据（忽略，不提交） |
| `config/sources.example.json` | 脱敏配置模板 |
| `build.ps1` | 重新生成配置 |
| `tools/build_config.py` | 抓取订阅 → 解析 → 渲染 → 校验 |
| `tools/check_exits.py` | 绕开链路直接检查出口代理认证 |
| `tools/proxy.ps1` | Windows 系统代理 on / off / status / restore |
| `tools/get-sing-box.ps1` | 下载 sing-box 二进制到 `bin/sing-box/` |
| `tools/get-rulesets.ps1` | 更新本地 geosite/geoip 规则集 |
| `tools/trace.ps1` | 打印入口 + 出口完整链路 |
| `tools/control_server.py` | 本机控制页面后端 |
| `control-ui/` | 本机控制页面前端 |
| `sing-box/start.ps1` / `stop.ps1` | 启停脚本 |
| `sing-box/ctl.ps1` | 运行时策略组切换 |
| `sing-box/config.chain.json` | 生成的配置（忽略，含凭据） |
| `rules/*.srs` | 本地规则集 |
| `tests/test_*.py` | Python 单元测试 |
| `tests/chain-smoke.ps1` | 本地双实例链式冒烟测试 |
| `tests/configs/*.json` | 冒烟测试用的实例配置 |
| `clash-verge/chain-merge.yaml` | 同一链路的 Clash Verge / mihomo Merge 示例 |
| `.github/workflows/ci.yml` | GitHub Actions CI |

## 从零重建（新克隆 / 换机器）

仓库不包含二进制、面板前端和任何凭据：

```powershell
# 1) sing-box 内核
.\tools\get-sing-box.ps1

# 2) 面板前端（可选）
$zip = "$env:TEMP\metacubexd.zip"
$dir = "$env:TEMP\metacubexd"
Invoke-WebRequest 'https://github.com/MetaCubeX/metacubexd/archive/gh-pages.zip' -OutFile $zip
Expand-Archive $zip $dir -Force
New-Item -ItemType Directory -Force .\sing-box\ui | Out-Null
Copy-Item "$dir\metacubexd-gh-pages\*" .\sing-box\ui\ -Recurse -Force

# 3) 填唯一输入文件
Copy-Item .\config\sources.example.json .\config\sources.json
notepad .\config\sources.json

# 4) 生成配置并启动
.\build.ps1 -Refresh
.\sing-box\start.ps1
```

`bin/`、`sing-box/ui/`、`build/`、`config/sources.json` 和生成的 `sing-box/config.chain.json` 都在 `.gitignore` 中。

## 测试

Python 单元测试：

```powershell
python -m unittest discover -s tests -t . -p "test_*.py" -v
```

链式冒烟测试需要先安装 sing-box：

```powershell
.\tools\get-sing-box.ps1
.\tests\chain-smoke.ps1
```

冒烟测试会在本机启动两个 sing-box 实例，模拟：

```text
客户端 -> 入口 -> 出口 -> 目标
```

它会自动清理本地实例。需要能访问外网进行 HTTP/HTTPS 验证；UDP 部分使用本地回显服务，不依赖外部 UDP 服务。

## CI

`.github/workflows/ci.yml` 在 `windows-latest` 上执行：

1. setup Python
2. 下载 sing-box
3. 运行全部 Python 单元测试
4. 运行 `tests/chain-smoke.ps1`

CI 需要的 PowerShell 7、`curl.exe`、Python 和 Windows 网络栈由 GitHub 托管 runner 提供。TUN 相关脚本不会在 CI 中启动真实 TUN 网卡；冒烟测试只使用本地 mixed/socks 入站。

## 提交前检查

- 不要提交 `config/sources.json`、`sing-box/config.chain.json`、`build/`、`bin/`、`sing-box/ui/`
- 不要在代码、文档、截图中写入真实订阅 token、出口密码、本机路径或节点 IP
- 修改 `config/sources.example.json` 时保持模板可直接复制使用
- 运行 `python -m unittest ...` 与 `tests/chain-smoke.ps1`
- 变更 DNS、路由或生成配置逻辑时，同时更新 `docs/configuration.md` 和 `docs/architecture.md`
