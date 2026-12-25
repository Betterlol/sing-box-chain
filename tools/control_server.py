from __future__ import annotations

import copy
import hashlib
import http.server
import ipaddress
import json
import locale
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import winreg
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "control-ui"
CONFIG_PATH = ROOT / "config" / "sources.json"
PORT = 19100
ORIGIN = f"http://127.0.0.1:{PORT}"
APP_ID = "working-vpn-control"
MAX_BODY = 2 * 1024 * 1024
ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}$")
PREFIX_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,11}$")
DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
ALLOWED_ACTIONS = {"proxy_on", "proxy_off", "proxy_restore", "start_tun", "start_mixed", "stop", "apply"}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
STATE_LOCK = threading.RLock()
OPERATIONS: dict[str, dict] = {}
ACTIVE_OPERATION: str | None = None


class ConfigConflict(Exception):
    pass


class RequestError(Exception):
    pass


def powershell_executable() -> str:
    return shutil.which("pwsh") or shutil.which("pwsh.exe") or shutil.which("powershell.exe") or "powershell.exe"


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def read_config(path: Path = CONFIG_PATH) -> tuple[dict, str]:
    raw = path.read_bytes()
    config = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(config, dict):
        raise RequestError("配置文件必须是 JSON 对象。")
    return config, _hash(raw)


def _string(value, field: str, maximum: int, required: bool = False) -> str:
    if not isinstance(value, str):
        raise RequestError(f"{field} 必须是文本。")
    value = value.strip()
    if len(value) > maximum or (required and not value):
        raise RequestError(f"{field} 内容无效。")
    if any(ord(ch) < 32 for ch in value):
        raise RequestError(f"{field} 不能包含控制字符。")
    return value


def _bool(value, field: str) -> bool:
    if not isinstance(value, bool):
        raise RequestError(f"{field} 必须是 true 或 false。")
    return value


def _identifier(value, field: str, pattern: re.Pattern) -> str:
    value = _string(value, field, 32, required=True)
    if not pattern.fullmatch(value):
        raise RequestError(f"{field} 格式无效。")
    return value


def _https_url(value: str) -> str:
    value = _string(value, "订阅地址", 2048)
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
        raise RequestError("订阅地址必须是有效的 HTTP(S) URL，且不能把凭证放在 URL 用户信息中。")
    try:
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError
    except ValueError:
        raise RequestError("订阅地址端口无效。") from None
    return value


def _domain(value: str) -> str:
    value = _string(value, "域名", 253, required=True).rstrip(".").lower()
    try:
        value = value.encode("idna").decode("ascii")
    except UnicodeError:
        raise RequestError("域名格式无效。") from None
    if not value or any(not DOMAIN_LABEL_RE.fullmatch(label) for label in value.split(".")):
        raise RequestError("域名格式无效。")
    return value


def _domains(value, field: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise RequestError(f"{field} 必须是域名数组。")
    result = []
    seen = set()
    for raw in value:
        item = _domain(raw)
        if item not in seen:
            result.append(item)
            seen.add(item)
    if len(result) > 500:
        raise RequestError(f"{field} 最多允许 500 个域名。")
    return result


def _unique(rows: list[dict], key: str, label: str) -> None:
    seen = set()
    for row in rows:
        value = row[key].casefold()
        if value in seen:
            raise RequestError(f"{label} 不能重复：{row[key]}")
        seen.add(value)


def _save_sources(old_rows: list, new_rows) -> list[dict]:
    if not isinstance(new_rows, list) or not new_rows:
        raise RequestError("至少需要一个订阅来源。")
    if len(new_rows) > 20:
        raise RequestError("订阅来源最多允许 20 个。")
    old_by_id = {row.get("id"): row for row in old_rows if isinstance(row, dict)}
    result = []
    for item in new_rows:
        if not isinstance(item, dict):
            raise RequestError("订阅来源格式无效。")
        source_id = _identifier(item.get("id"), "订阅 ID", ID_RE)
        label = _string(item.get("label"), "订阅名称", 80, required=True)
        prefix = _identifier(item.get("prefix"), "节点前缀", PREFIX_RE)
        enabled = _bool(item.get("enabled", True), "订阅 enabled")
        old = old_by_id.get(source_id)
        url = _https_url(item.get("url", ""))
        if not old and not url:
            raise RequestError(f"新增订阅 {source_id} 必须填写地址。")
        row = copy.deepcopy(old) if old else {}
        row.update(id=source_id, label=label, prefix=prefix, enabled=enabled)
        if url:
            row["url"] = url
        if not row.get("url"):
            raise RequestError(f"订阅 {source_id} 缺少地址。")
        result.append(row)
    _unique(result, "id", "订阅 ID")
    _unique(result, "prefix", "节点前缀")
    if not any(row["enabled"] for row in result):
        raise RequestError("至少启用一个订阅来源。")
    return result


def _host(value: str) -> str:
    value = _string(value, "出口服务器", 253, required=True)
    try:
        return str(ipaddress.ip_address(value.strip("[]")))
    except ValueError:
        pass
    try:
        ascii_host = value.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        raise RequestError("出口服务器地址无效。") from None
    if not ascii_host or any(not DOMAIN_LABEL_RE.fullmatch(label) for label in ascii_host.split(".")):
        raise RequestError("出口服务器地址无效。")
    return ascii_host


def _save_exits(old_rows: list, new_rows) -> list[dict]:
    if not isinstance(new_rows, list) or not new_rows:
        raise RequestError("至少需要一个出口渠道。")
    if len(new_rows) > 20:
        raise RequestError("出口渠道最多允许 20 个。")
    old_by_id = {row.get("id"): row for row in old_rows if isinstance(row, dict)}
    result = []
    for item in new_rows:
        if not isinstance(item, dict):
            raise RequestError("出口渠道格式无效。")
        channel_id = _identifier(item.get("id"), "出口渠道 ID", ID_RE)
        label = _string(item.get("label"), "出口名称", 80, required=True)
        prefix = _identifier(item.get("prefix"), "出口前缀", PREFIX_RE)
        protocol = _string(item.get("protocol"), "出口协议", 16, required=True).lower()
        if protocol not in ("socks5", "http"):
            raise RequestError("出口协议目前只支持 socks5 或 http。")
        servers = item.get("servers")
        if not isinstance(servers, list) or not servers or len(servers) > 100:
            raise RequestError(f"出口 {channel_id} 必须包含 1 到 100 个节点。")
        checked_servers = []
        for server in servers:
            if not isinstance(server, dict):
                raise RequestError("出口节点格式无效。")
            host = _host(server.get("server"))
            port = server.get("port")
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise RequestError("出口端口必须是 1 到 65535 的整数。")
            checked_servers.append({"server": host, "port": port})
        default_index = item.get("default_index", 1)
        if isinstance(default_index, bool) or not isinstance(default_index, int) or not 1 <= default_index <= len(checked_servers):
            raise RequestError(f"出口 {channel_id} 默认节点序号超出范围。")
        detour = _string(item.get("detour", ""), "出口入口", 80)
        username = _string(item.get("username", ""), "出口用户名", 256)
        password = _string(item.get("password", ""), "出口密码", 1024)
        old = old_by_id.get(channel_id)
        row = copy.deepcopy(old) if old else {}
        row.update(id=channel_id, label=label, prefix=prefix, protocol=protocol,
                   servers=checked_servers, default_index=default_index)
        if detour:
            row["detour"] = detour
        elif "detour" in row:
            row.pop("detour")
        if username:
            row["username"] = username
        if password:
            row["password"] = password
        if item.get("clear_credentials") is True:
            row.pop("username", None)
            row.pop("password", None)
        result.append(row)
    _unique(result, "id", "出口渠道 ID")
    _unique(result, "prefix", "出口前缀")
    return result


def save_config(payload: dict, path: Path = CONFIG_PATH) -> dict:
    if not isinstance(payload, dict):
        raise RequestError("配置请求格式无效。")
    with STATE_LOCK:
        if ACTIVE_OPERATION:
            raise RequestError("当前有操作正在运行，请稍后再保存。")
        raw = path.read_bytes()
        revision = _hash(raw)
        if payload.get("revision") != revision:
            raise ConfigConflict("配置文件已被其他程序修改，请重新载入后再保存。")
        current = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(current, dict):
            raise RequestError("配置文件必须是 JSON 对象。")
        if "exit_mode" in current.get("route", {}) or "exit_filter_domains" in current.get("route", {}):
            raise RequestError("配置包含旧版路由字段，请先在配置文件中迁移。")
        current["sources"] = _save_sources(current.get("sources") or [], payload.get("sources"))
        current["exits"] = _save_exits(current.get("exits") or [], payload.get("exits"))
        route_payload = payload.get("route")
        if not isinstance(route_payload, dict):
            raise RequestError("路由配置格式无效。")
        route = current.setdefault("route", {})
        if not isinstance(route, dict):
            raise RequestError("route 必须是 JSON 对象。")
        for key in ("direct", "front_only", "exit_only"):
            enabled_key = f"{key}_enabled"
            domains_key = f"{key}_domains"
            route[enabled_key] = _bool(route_payload.get(enabled_key), enabled_key)
            route[domains_key] = _domains(route_payload.get(domains_key), domains_key)
        for key in ("private_direct_enabled", "geosite_cn_direct_enabled", "geoip_cn_direct_enabled"):
            route[key] = _bool(route_payload.get(key, route.get(key, True)), key)
        tun_payload = payload.get("tun")
        if not isinstance(tun_payload, dict):
            raise RequestError("TUN 设置格式无效。")
        tun = current.setdefault("tun", {})
        if not isinstance(tun, dict):
            raise RequestError("tun 必须是 JSON 对象。")
        tun["enabled"] = _bool(tun_payload.get("enabled"), "tun.enabled")

        if _hash(path.read_bytes()) != revision:
            raise ConfigConflict("配置文件保存期间发生变化，请重新载入后再保存。")
        encoded = (json.dumps(current, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".sources-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as temp:
                temp.write(encoded)
                temp.flush()
                os.fsync(temp.fileno())
            if _hash(path.read_bytes()) != revision:
                raise ConfigConflict("配置文件保存期间发生变化，请重新载入后再保存。")
            os.replace(temp_name, path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
    return config_projection(current, _hash(encoded))


def config_projection(config: dict, revision: str) -> dict:
    sources = []
    for row in config.get("sources") or []:
        if not isinstance(row, dict):
            continue
        sources.append({
            "id": row.get("id", ""), "label": row.get("label", ""),
            "prefix": row.get("prefix", ""), "enabled": row.get("enabled", True) is not False,
            "has_url": bool(row.get("url")), "existing": True,
        })
    exits = []
    for row in config.get("exits") or []:
        if not isinstance(row, dict):
            continue
        exits.append({
            "id": row.get("id", ""), "label": row.get("label", ""),
            "prefix": row.get("prefix", ""), "protocol": row.get("protocol", "socks5"),
            "detour": row.get("detour", ""), "default_index": row.get("default_index", 1),
            "has_username": bool(row.get("username")), "has_password": bool(row.get("password")),
            "existing": True,
            "servers": [{"server": server.get("server", ""), "port": server.get("port", 0)}
                        for server in row.get("servers", []) if isinstance(server, dict)],
        })
    route = config.get("route") or {}
    tun = config.get("tun") or {}
    return {
        "revision": revision,
        "sources": sources,
        "exits": exits,
        "route": {
            "direct_enabled": route.get("direct_enabled", True),
            "direct_domains": route.get("direct_domains", []),
            "private_direct_enabled": route.get("private_direct_enabled", True),
            "geosite_cn_direct_enabled": route.get("geosite_cn_direct_enabled", True),
            "geoip_cn_direct_enabled": route.get("geoip_cn_direct_enabled", True),
            "front_only_enabled": route.get("front_only_enabled", False),
            "front_only_domains": route.get("front_only_domains", []),
            "exit_only_enabled": route.get("exit_only_enabled", False),
            "exit_only_domains": route.get("exit_only_domains", []),
        },
        "tun": {"enabled": tun.get("enabled", False)},
    }


def _redact(text: str) -> str:
    try:
        config, _ = read_config()
        secrets_to_remove = []
        for source in config.get("sources", []):
            if source.get("url"):
                secrets_to_remove.append(source["url"])
        for exit_channel in config.get("exits", []):
            for key in ("username", "password"):
                if exit_channel.get(key):
                    secrets_to_remove.append(exit_channel[key])
        for secret in sorted(set(secrets_to_remove), key=len, reverse=True):
            text = text.replace(secret, "[redacted]")
    except Exception:
        pass
    text = re.sub(r"(?i)(token=)[^&\s'\"]+", r"\1[redacted]", text)
    text = re.sub(r"https?://[^\s'\"]+", "[URL redacted]", text)
    return text[-6000:]


def _run_powershell(script: str, timeout: int = 10) -> subprocess.CompletedProcess:
    return subprocess.run([powershell_executable(), "-NoProfile", "-Command", script],
                          cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _runtime_process_state() -> dict:
    script = (
        "$p=@(Get-Process -Name 'sing-box' -ErrorAction SilentlyContinue | ForEach-Object Id);"
        "$t=[bool](Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object Name -eq 'singbox-tun');"
        "[pscustomobject]@{running=($p.Count -gt 0);pids=$p;tun=$t}|ConvertTo-Json -Compress"
    )
    try:
        result = _run_powershell(script)
        state = json.loads(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else {}
        pids = state.get("pids") or []
        if isinstance(pids, int):
            pids = [pids]
        return {"running": bool(state.get("running")), "pids": pids, "tun": bool(state.get("tun"))}
    except Exception:
        return {"running": False, "pids": [], "tun": False, "error": "无法读取 sing-box 进程状态。"}


def _proxy_state() -> dict:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            enabled = bool(winreg.QueryValueEx(key, "ProxyEnable")[0])
            server = winreg.QueryValueEx(key, "ProxyServer")[0]
            bypass = winreg.QueryValueEx(key, "ProxyOverride")[0]
    except OSError:
        return {"enabled": False, "server": "", "bypass": "", "listening": False,
                "has_backup": (ROOT / "build" / "proxy-backup.json").is_file()}
    candidate = server or ""
    if ";" in candidate:
        candidate = candidate.split(";", 1)[0].split("=", 1)[-1]
    host, sep, port_text = candidate.rpartition(":")
    listening = False
    if sep and port_text.isdigit():
        try:
            with socket.create_connection((host or "127.0.0.1", int(port_text)), timeout=0.4):
                listening = True
        except OSError:
            pass
    return {"enabled": enabled, "server": server or "", "bypass": bypass or "", "listening": listening,
            "has_backup": (ROOT / "build" / "proxy-backup.json").is_file()}


def _clash_groups() -> dict:
    try:
        with urllib.request.urlopen("http://127.0.0.1:19090/proxies", timeout=2) as response:
            data = json.load(response)
        groups = data.get("proxies", {})
        return {tag: {"type": row.get("type"), "now": row.get("now"), "all": row.get("all", [])}
                for tag, row in groups.items() if row.get("type") in ("Selector", "URLTest")}
    except Exception:
        return {}


def _configured_inbound() -> tuple[str, int]:
    generated = ROOT / "sing-box" / "config.chain.json"
    if generated.exists():
        try:
            generated_config = json.loads(generated.read_text(encoding="utf-8-sig"))
            for item in generated_config.get("inbounds", []):
                if item.get("type") == "mixed":
                    listen = str(item.get("listen") or "127.0.0.1")
                    port = int(item.get("listen_port") or 2080)
                    return listen, port
        except (OSError, ValueError, TypeError):
            pass
    source = ROOT / "config" / "sources.json"
    if source.exists():
        try:
            source_config = json.loads(source.read_text(encoding="utf-8-sig"))
            inbound = source_config.get("inbound") or {}
            listen = str(inbound.get("listen") or "127.0.0.1")
            port = int(inbound.get("port") or 2080)
            return listen, port
        except (OSError, ValueError, TypeError):
            pass
    return "127.0.0.1", 2080


def runtime_status(include_groups: bool = True) -> dict:
    state = _runtime_process_state()
    proxy = _proxy_state()
    mode = "tun" if state["running"] and state["tun"] else "mixed" if state["running"] else "stopped"
    listen_host, listen_port = _configured_inbound()
    listener = False
    try:
        with socket.create_connection((listen_host, listen_port), timeout=0.4):
            listener = True
    except OSError:
        pass
    generated = ROOT / "sing-box" / "config.chain.json"
    source = ROOT / "config" / "sources.json"
    source_exists = source.exists()
    config_pending = not generated.exists() or (source_exists and source.stat().st_mtime > generated.stat().st_mtime)
    generated_tun = False
    if generated.exists():
        try:
            generated_config = json.loads(generated.read_text(encoding="utf-8-sig"))
            generated_tun = any(item.get("type") == "tun" for item in generated_config.get("inbounds", []))
        except (OSError, ValueError):
            config_pending = True
    return {"mode": mode, "running": state["running"], "pids": state["pids"],
            "tun": state["tun"], "listener": listener, "generated_tun": generated_tun,
            "config_pending": config_pending, "proxy": proxy,
            "groups": _clash_groups() if include_groups else {},
            "control": {"host": "127.0.0.1", "port": PORT}}


def _operation_args(action: str) -> list[str]:
    shell = powershell_executable()
    if action == "proxy_on":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "proxy.ps1"), "on"]
    if action == "proxy_off":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "proxy.ps1"), "off"]
    if action == "proxy_restore":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "proxy.ps1"), "restore"]
    if action == "start_tun":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "restart_singbox.ps1"), "-NoControlPage"]
    if action == "start_mixed":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "tools" / "restart_singbox.ps1"), "-NoTun", "-NoControlPage"]
    if action == "stop":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "sing-box" / "stop.ps1"), "-NoPause"]
    if action == "apply":
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "build.ps1"), "-Restart", "-NoControlPage"]
    raise RequestError("不支持的操作。")


def _decode_output(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        # 兼容旧脚本/外部命令偶尔输出的本地代码页文本：逐行先试 UTF-8，
        # 失败的行才退回系统代码页，避免一行乱码拖垮整段输出。
        fallback = locale.getpreferredencoding(False)
        lines = []
        for line in raw.splitlines(keepends=True):
            try:
                lines.append(line.decode("utf-8"))
            except UnicodeDecodeError:
                lines.append(line.decode(fallback, errors="replace"))
        return "".join(lines)


def _run_operation_command(args: list[str], timeout: int = 900) -> subprocess.CompletedProcess:
    # Use a temporary file instead of PIPE so long-lived background children (such as
    # non-elevated sing-box.exe launched by Start-Process) cannot keep stdout/stderr pipes
    # open and hang operation completion after the PowerShell script has already exited.
    env = os.environ.copy()
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONLEGACYWINDOWSSTDIO": "0",
    })
    with tempfile.TemporaryFile() as capture:
        proc = subprocess.run(args, cwd=ROOT, stdin=subprocess.DEVNULL,
                              stdout=capture, stderr=subprocess.STDOUT, timeout=timeout,
                              env=env)
        capture.seek(0)
        captured = _decode_output(capture.read())
    output = captured or ((proc.stdout or "") + (proc.stderr or ""))
    return subprocess.CompletedProcess(proc.args, proc.returncode, output, "")


def _run_operation(operation_id: str, action: str) -> None:
    global ACTIVE_OPERATION
    with STATE_LOCK:
        operation = OPERATIONS[operation_id]
        operation["status"] = "running"
    try:
        state = runtime_status()
        if action == "proxy_on" and (state["mode"] != "mixed" or not state["listener"]):
            listen_host, listen_port = _configured_inbound()
            raise RequestError(f"请先启动非 TUN 模式并确认 {listen_host}:{listen_port} 正在监听。")
        if action in ("start_tun", "start_mixed") and state["config_pending"]:
            raise RequestError("源配置尚未应用，请先重建配置。")
        if action == "start_tun" and not state["generated_tun"]:
            raise RequestError("当前生成配置未启用 TUN；请先在配置中启用并应用。")
        proc = _run_operation_command(_operation_args(action), timeout=900)
        output = _redact((proc.stdout or "") + (proc.stderr or ""))
        with STATE_LOCK:
            operation.update(status="succeeded" if proc.returncode == 0 else "failed",
                             exit_code=proc.returncode, output=output,
                             finished=time.time())
    except subprocess.TimeoutExpired:
        with STATE_LOCK:
            operation.update(status="failed", output="操作超时。", finished=time.time())
    except Exception as exc:
        with STATE_LOCK:
            operation.update(status="failed", output=_redact(str(exc)), finished=time.time())
    finally:
        with STATE_LOCK:
            ACTIVE_OPERATION = None


def begin_operation(action: str) -> str:
    global ACTIVE_OPERATION
    if action not in ALLOWED_ACTIONS:
        raise RequestError("不支持的操作。")
    with STATE_LOCK:
        if ACTIVE_OPERATION:
            raise RequestError("已有操作正在执行，请等待它完成。")
        operation_id = secrets.token_urlsafe(18)
        OPERATIONS[operation_id] = {"id": operation_id, "action": action, "status": "queued",
                                    "started": time.time(), "output": ""}
        ACTIVE_OPERATION = operation_id
    threading.Thread(target=_run_operation, args=(operation_id, action), daemon=True).start()
    return operation_id


class ControlServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, address, handler, root: Path):
        super().__init__(address, handler)
        self.root = root
        self.token = secrets.token_urlsafe(32)
        self.expected_host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.expected_host}"


class Handler(http.server.BaseHTTPRequestHandler):
    server: ControlServer
    protocol_version = "HTTP/1.1"
    server_version = "WorkingVpnControl/1"
    sys_version = ""

    def log_message(self, format, *args):
        print("control-http", self.address_string(), args[0] if args else "", flush=True)

    def _headers(self, status: int, content_type: str, length: int, static: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if static:
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.end_headers()

    def _json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def _host_valid(self) -> bool:
        return self.headers.get("Host", "").lower() == self.server.expected_host

    def _same_origin(self, require_origin: bool = False) -> bool:
        origin = self.headers.get("Origin")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if origin and origin.rstrip("/") != self.server.origin:
            return False
        if require_origin and origin is None:
            return False
        allowed_fetch_sites = {"same-origin"} if require_origin else {"same-origin", "none"}
        if fetch_site and fetch_site not in allowed_fetch_sites:
            return False
        return True

    def _authorized(self, mutation: bool = False) -> bool:
        if not self._host_valid() or not self._same_origin(require_origin=mutation):
            return False
        if mutation and self.headers.get("X-Control-Token") != self.server.token:
            return False
        if not mutation and self.path.startswith("/api/") and self.path != "/api/session":
            return self.headers.get("X-Control-Token") == self.server.token
        return True

    def do_GET(self):
        if not self._host_valid():
            return self._json(403, {"error": "Invalid host."})
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._json(200, {"app": APP_ID})
        if path == "/api/session":
            if not self._same_origin():
                return self._json(403, {"error": "Cross-origin request rejected."})
            return self._json(200, {"token": self.server.token})
        if not self._authorized():
            return self._json(403, {"error": "Request rejected."})
        if path == "/api/status":
            return self._json(200, runtime_status())
        if path == "/api/config":
            try:
                config, revision = read_config(self.server.root / "config" / "sources.json")
                return self._json(200, config_projection(config, revision))
            except Exception as exc:
                return self._json(500, {"error": _redact(str(exc))})
        if path.startswith("/api/operations/"):
            operation_id = path.removeprefix("/api/operations/")
            with STATE_LOCK:
                operation = OPERATIONS.get(operation_id)
                if not operation:
                    return self._json(404, {"error": "Operation not found."})
                return self._json(200, operation)
        static = STATIC_FILES.get(path)
        if not static:
            return self._json(404, {"error": "Not found."})
        filename, content_type = static
        try:
            body = (UI_DIR / filename).read_bytes()
        except OSError:
            return self._json(404, {"error": "Control page asset not found."})
        self._headers(200, content_type, len(body), static=True)
        self.wfile.write(body)

    def do_POST(self):
        if not self._authorized(mutation=True):
            return self._json(403, {"error": "Request rejected."})
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "Content-Type must be application/json."})
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            return self._json(413, {"error": "Request body size is invalid."})
        try:
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise RequestError("Request body must be an object.")
            path = self.path.split("?", 1)[0]
            if path == "/api/config":
                saved = save_config(body, self.server.root / "config" / "sources.json")
                return self._json(200, saved)
            if path == "/api/operations":
                operation_id = begin_operation(body.get("action", ""))
                return self._json(202, {"id": operation_id})
            return self._json(404, {"error": "Not found."})
        except ConfigConflict as exc:
            return self._json(409, {"error": str(exc)})
        except RequestError as exc:
            return self._json(400, {"error": str(exc)})
        except json.JSONDecodeError:
            return self._json(400, {"error": "JSON 格式无效。"})
        except Exception as exc:
            return self._json(500, {"error": _redact(str(exc))})


def serve(port: int = PORT) -> None:
    server = ControlServer(("127.0.0.1", port), Handler, ROOT)
    pid_path = ROOT / "build" / "control-ui.pid"
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(os.getpid()), encoding="ascii")
    try:
        print(f"{APP_ID} listening on 127.0.0.1:{port}", flush=True)
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        try:
            if pid_path.read_text(encoding="ascii").strip() == str(os.getpid()):
                pid_path.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        raise SystemExit("Invalid port")
    serve(args.port)
