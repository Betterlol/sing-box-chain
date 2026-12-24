#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从多路订阅 + 可插拔出口代理，生成 sing-box 链式代理配置。

链路：
    客户端 -> 入口池（订阅节点，urltest 取延迟最低）-> 出口代理 -> 目标
    UDP    -> 入口池（部分出口不支持 UDP，见 README）

用法：
    python tools/build_config.py            # 有缓存就用缓存（超过 TTL 才重拉）
    python tools/build_config.py --refresh  # 强制重新拉订阅
    python tools/build_config.py --no-check # 不跑 sing-box check
    python tools/build_config.py --dry-run  # 只打印摘要，不写文件

输入：config/sources.json
输出：sing-box/config.chain.json、build/last-build.md
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import re
import ssl
import subprocess
import sys
import time
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Windows 上 stdout 被重定向时可能默认使用 cp1252，打印中文日志会抛
# UnicodeEncodeError；脚本日志统一改用 UTF-8，避免 CI/重定向输出失败。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
SOURCES = ROOT / "config" / "sources.json"
OUT_CONFIG = ROOT / "sing-box" / "config.chain.json"
SING_BOX = ROOT / "bin" / "sing-box" / "sing-box.exe"

# 支持转换的订阅节点协议
SUPPORTED = {"vmess", "vless", "trojan", "hysteria2", "shadowsocks"}

GEO_CACHE = BUILD / "geo.json"

# 国家代码 -> 中文，用于给出口节点打地区标签
CN_COUNTRY = {
    "US": "美国", "GB": "英国", "DE": "德国", "NL": "荷兰", "CA": "加拿大",
    "JP": "日本", "SG": "新加坡", "HK": "香港", "TW": "台湾", "RU": "俄罗斯",
    "IN": "印度", "FR": "法国", "AU": "澳大利亚", "KR": "韩国", "BR": "巴西",
    "SE": "瑞典", "CH": "瑞士", "IT": "意大利", "ES": "西班牙", "PL": "波兰",
    "TR": "土耳其", "UA": "乌克兰", "VN": "越南", "TH": "泰国", "MY": "马来西亚",
    "ID": "印度尼西亚", "AE": "阿联酋", "IL": "以色列", "ZA": "南非",
    "MX": "墨西哥", "AR": "阿根廷", "FI": "芬兰", "NO": "挪威", "DK": "丹麦",
    "IE": "爱尔兰", "AT": "奥地利", "BE": "比利时", "CZ": "捷克", "RO": "罗马尼亚",
}

CN_CITY = {
    "London": "伦敦", "Los Angeles": "洛杉矶", "Piscataway": "皮斯卡塔韦",
    "Santa Clara": "圣克拉拉", "Orem": "奥勒姆", "New York": "纽约",
    "Reston": "雷斯顿", "Frankfurt am Main": "法兰克福", "Frankfurt": "法兰克福",
    "Amsterdam": "阿姆斯特丹", "Tokyo": "东京", "Singapore": "新加坡",
    "Hong Kong": "香港", "Taipei": "台北", "Moscow": "莫斯科", "Mumbai": "孟买",
    "Paris": "巴黎", "Sydney": "悉尼", "Seoul": "首尔", "Toronto": "多伦多",
    "Seattle": "西雅图", "San Jose": "圣何塞", "Dallas": "达拉斯",
    "Chicago": "芝加哥", "Miami": "迈阿密", "Ashburn": "阿什本",
    "Atlanta": "亚特兰大", "Phoenix": "凤凰城", "Denver": "丹佛",
    "Milan": "米兰", "Madrid": "马德里", "Warsaw": "华沙", "Vienna": "维也纳",
}


def geo_label(info):
    """把 geo 结果变成 '美国·洛杉矶' 这种短标签。"""
    if not info:
        return ""
    cc = (info.get("cc") or "").upper()
    country = CN_COUNTRY.get(cc, cc)
    if not country:
        return ""
    city = (info.get("city") or "").strip()
    if city:
        city = CN_CITY.get(city, city)
    return f"{country}·{city}" if city else country


def geo_lookup(ips, refresh=False):
    """查 IP 归属。结果缓存到 build/geo.json，断网也能复用。"""
    cache = {}
    if GEO_CACHE.exists() and not refresh:
        try:
            cache = json.loads(GEO_CACHE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    todo = [ip for ip in ips if ip and ip not in cache]
    if not todo:
        return cache

    try:
        body = json.dumps([
            {"query": ip, "fields": "status,countryCode,city,query"} for ip in todo
        ]).encode()
        req = urllib.request.Request(
            "http://ip-api.com/batch", data=body,
            headers={"Content-Type": "application/json", "User-Agent": "curl/8"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            for row in json.loads(resp.read()):
                key = row.get("query") or ""
                if row.get("status") == "success":
                    cache[key] = {"cc": row.get("countryCode") or "",
                                  "city": row.get("city") or ""}
                else:
                    cache[key] = {"cc": "", "city": ""}
    except Exception as exc:
        log(f"    [geo] 归属查询失败（{type(exc).__name__}），出口标签暂不带地区")
        for ip in todo:
            cache.setdefault(ip, {"cc": "", "city": ""})

    try:
        BUILD.mkdir(parents=True, exist_ok=True)
        GEO_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return cache


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #

def log(msg=""):
    print(msg, flush=True)


def key_of(text):
    return re.sub(r"\s+", "", text or "")


def b64_text(text):
    """宽松的 base64 解码：容忍 URL-safe 字符和缺失的 padding。"""
    s = key_of(text).replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s).decode("utf-8", "replace")


EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u2B00-\u2BFF\u3030\u303D]"
)


def clean_name(name):
    """去掉 emoji 和装饰性括号，压平空白，给 tag 用。"""
    name = urllib.parse.unquote(name or "")
    name = EMOJI.sub("", name)
    name = re.sub(r"[|｜\[\]【】()（）<>《》{}]", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name


def fetch(url, ua, timeout=45, attempts=3):
    """带重试的拉取。机场面板偶发 TLS 中断，重试一次基本都能过。"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    last = None
    for i in range(1, attempts + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise
            last = exc
            if i < attempts:
                log(f"    第 {i} 次失败（{type(exc).__name__}），2 秒后重试")
                time.sleep(2)
        except Exception as exc:
            last = exc
            if i < attempts:
                log(f"    第 {i} 次失败（{type(exc).__name__}），2 秒后重试")
                time.sleep(2)
    raise last


# --------------------------------------------------------------------------- #
# 订阅解析：统一产出 (name, outbound) 列表
# --------------------------------------------------------------------------- #

def parse_vmess(line):
    obj = json.loads(b64_text(line[len("vmess://"):]))
    server = (obj.get("add") or "").strip()
    port = int(str(obj.get("port") or 0).strip() or 0)
    uuid = (obj.get("id") or "").strip()
    if not server or not port or not uuid:
        raise ValueError("vmess 缺少 server/port/id")

    out = {
        "type": "vmess",
        "server": server,
        "server_port": port,
        "uuid": uuid,
        "security": obj.get("scy") or "auto",
        "alter_id": int(str(obj.get("aid") or 0).strip() or 0),
    }

    net = (obj.get("net") or "tcp").strip()
    host = (obj.get("host") or "").strip()
    path = (obj.get("path") or "").strip()
    if net == "ws":
        transport = {"type": "ws", "path": path or "/"}
        if host:
            transport["headers"] = {"Host": host}
        out["transport"] = transport
    elif net == "grpc":
        out["transport"] = {"type": "grpc", "service_name": path.lstrip("/")}
    elif net in ("h2", "http"):
        transport = {"type": "http", "path": path or "/"}
        if host:
            transport["host"] = [h for h in host.split(",") if h]
        out["transport"] = transport

    if (obj.get("tls") or "").strip() == "tls":
        tls = {"enabled": True, "server_name": (obj.get("sni") or host or server)}
        alpn = (obj.get("alpn") or "").strip()
        if alpn:
            tls["alpn"] = [a for a in alpn.split(",") if a]
        out["tls"] = tls
    else:
        out["tls"] = {"enabled": False}

    return clean_name(obj.get("ps") or obj.get("remark")), out


def parse_hysteria2(line):
    u = urllib.parse.urlsplit(line)
    q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    out = {
        "type": "hysteria2",
        "server": u.hostname,
        "server_port": u.port or 443,
        "password": urllib.parse.unquote(u.username or ""),
        "tls": {
            "enabled": True,
            "server_name": q.get("sni") or q.get("peer") or u.hostname,
        },
    }
    if q.get("insecure") in ("1", "true"):
        out["tls"]["insecure"] = True
    if q.get("obfs"):
        out["obfs"] = {"type": q["obfs"], "password": q.get("obfs-password", "")}
    return clean_name(u.fragment), out


def parse_trojan(line):
    u = urllib.parse.urlsplit(line)
    q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    out = {
        "type": "trojan",
        "server": u.hostname,
        "server_port": u.port or 443,
        "password": urllib.parse.unquote(u.username or ""),
        "tls": {
            "enabled": True,
            "server_name": q.get("sni") or q.get("peer") or u.hostname,
        },
    }
    if q.get("allowInsecure") in ("1", "true"):
        out["tls"]["insecure"] = True

    net = (q.get("type") or "tcp").strip()
    if net == "ws":
        transport = {"type": "ws", "path": q.get("path") or "/"}
        if q.get("host"):
            transport["headers"] = {"Host": q["host"]}
        out["transport"] = transport
    elif net == "grpc":
        out["transport"] = {"type": "grpc", "service_name": (q.get("serviceName") or "").lstrip("/")}
    return clean_name(u.fragment), out


def parse_vless(line):
    u = urllib.parse.urlsplit(line)
    q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    security = (q.get("security") or "none").strip()

    out = {
        "type": "vless",
        "server": u.hostname,
        "server_port": u.port or 443,
        "uuid": urllib.parse.unquote(u.username or ""),
    }
    if q.get("flow"):
        out["flow"] = q["flow"]

    if security in ("tls", "reality"):
        tls = {"enabled": True, "server_name": q.get("sni") or u.hostname}
        if q.get("fp"):
            tls["utls"] = {"enabled": True, "fingerprint": q["fp"]}
        if security == "reality" and q.get("pbk"):
            tls["reality"] = {"enabled": True, "public_key": q["pbk"]}
            if q.get("sid"):
                tls["reality"]["short_id"] = q["sid"]
        out["tls"] = tls
    else:
        out["tls"] = {"enabled": False}

    net = (q.get("type") or "tcp").strip()
    if net == "ws":
        transport = {"type": "ws", "path": q.get("path") or "/"}
        if q.get("host"):
            transport["headers"] = {"Host": q["host"]}
        out["transport"] = transport
    elif net == "grpc":
        out["transport"] = {"type": "grpc", "service_name": (q.get("serviceName") or "").lstrip("/")}
    elif net == "http" or net == "h2":
        transport = {"type": "http", "path": q.get("path") or "/"}
        if q.get("host"):
            transport["host"] = [h for h in q["host"].split(",") if h]
        out["transport"] = transport
    return clean_name(u.fragment), out


def parse_shadowsocks(line):
    body = line[len("shadowsocks://"):] if line.startswith("shadowsocks://") else line[len("ss://"):]
    fragment = ""
    if "#" in body:
        body, fragment = body.split("#", 1)
    body = body.split("?", 1)[0]
    if "@" not in body:
        body = b64_text(body)  # 旧格式：整段 base64
    userinfo, hostport = body.rsplit("@", 1)
    if ":" in userinfo and not userinfo.count(":") == 2:
        method, password = userinfo.split(":", 1)
    else:
        method, password = b64_text(userinfo).split(":", 1)
    host, port = hostport.rsplit(":", 1)
    out = {
        "type": "shadowsocks",
        "server": host.strip("[]"),
        "server_port": int(port),
        "method": method,
        "password": password,
    }
    return clean_name(fragment), out


PARSERS = {
    "vmess": parse_vmess,
    "hysteria2": parse_hysteria2,
    "hy2": parse_hysteria2,
    "trojan": parse_trojan,
    "vless": parse_vless,
    "ss": parse_shadowsocks,
    "shadowsocks": parse_shadowsocks,
}


def nodes_from_uri_list(text):
    """base64 节点列表（v2rayN 风格）。返回 [(name, outbound, raw_scheme)]。"""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if "://" not in line:
            continue
        scheme = line.split("://", 1)[0].lower()
        parser = PARSERS.get(scheme)
        if not parser:
            out.append((None, None, scheme))
            continue
        try:
            name, ob = parser(line)
        except Exception:
            out.append((None, None, scheme))
            continue
        out.append((name, ob, scheme))
    return out


def nodes_from_singbox_json(text):
    """订阅直接给 sing-box JSON 时，抽出可用出站。返回 [(name, outbound, scheme)]。"""
    data = json.loads(text)
    out = []
    for ob in data.get("outbounds") or []:
        t = ob.get("type")
        if t not in SUPPORTED:
            continue
        ob = dict(ob)
        name = ob.pop("tag", t)
        out.append((name, ob, t))
    return out


def parse_subscription(raw_bytes):
    """自动识别格式：base64 节点列表 / sing-box JSON。"""
    text = raw_bytes.decode("utf-8", "replace").strip()

    # 1) 直接是 JSON
    if text.startswith("{"):
        try:
            return nodes_from_singbox_json(text), "singbox-json"
        except Exception:
            pass

    # 2) base64 包了一层节点列表
    try:
        decoded = b64_text(text)
        if "://" in decoded:
            return nodes_from_uri_list(decoded), "uri-list(base64)"
    except Exception:
        pass

    # 3) 明文节点列表
    if "://" in text:
        return nodes_from_uri_list(text), "uri-list(plain)"

    raise ValueError(
        "无法识别的订阅格式（既不是 base64 节点列表，也不是 sing-box JSON）。"
        "如果是 Clash YAML，请尝试使用 v2rayN 或 sing-box User-Agent。"
    )


# --------------------------------------------------------------------------- #
# 抓取 + 缓存
# --------------------------------------------------------------------------- #

def load_source(src, refresh, ttl_minutes, deny=()):
    cache_file = CACHE / f"{src['id']}.txt"
    cached = cache_file.exists()
    age_min = (time.time() - cache_file.stat().st_mtime) / 60 if cached else None

    def validated(raw):
        nodes, fmt = parse_subscription(raw)
        if not any(ob and ob.get("type") in SUPPORTED and ob.get("server") and ob.get("server_port")
                   and not any(p in (name or "").lower() for p in deny)
                   for name, ob, _ in nodes):
            raise ValueError("订阅没有可用节点")
        return nodes, fmt

    if cached and not refresh and age_min <= ttl_minutes:
        try:
            return validated(cache_file.read_bytes()) + (f"缓存（{int(age_min)} 分钟前）",)
        except ValueError:
            log("    缓存无有效节点，尝试重新拉取")

    agents = list(dict.fromkeys(filter(None, [src.get("ua"), "v2rayN", "sing-box", "Mozilla/5.0"])))
    last = None
    for i, ua in enumerate(agents):
        try:
            raw = fetch(src["url"], ua)
            parsed = validated(raw)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code != 403:
                break
        except ValueError as exc:
            last = exc
        except Exception as exc:
            last = exc
            break
        else:
            CACHE.mkdir(parents=True, exist_ok=True)
            cache_file.write_bytes(raw)
            return parsed + (f"在线拉取 {len(raw)} 字节（UA: {ua}）",)
        if i + 1 < len(agents):
            log(f"    订阅被拒绝或无有效节点，尝试备用 User-Agent：{agents[i + 1]}")

    if cached:
        try:
            parsed = validated(cache_file.read_bytes())
        except ValueError:
            pass
        else:
            log(f"    订阅未更新（{type(last).__name__}: {last}），退回 {int(age_min)} 分钟前的缓存")
            return parsed + (f"⚠ 订阅未更新，使用 {int(age_min)} 分钟前的缓存",)
    raise last


# --------------------------------------------------------------------------- #
# 组装配置
# --------------------------------------------------------------------------- #

def is_ip_address(value):
    """判断字符串是否是 IP 字面量（节点 server 用域名时才需要 domain_resolver）。"""
    try:
        ipaddress.ip_address(str(value or "").strip())
        return True
    except ValueError:
        return False


def dedupe_key(ob):
    ident = [ob.get("type"), (ob.get("server") or "").lower(), ob.get("server_port")]
    for field in ("uuid", "password"):
        if ob.get(field):
            ident.append(ob[field])
    return tuple(ident)


def build(cfg, refresh, allow_partial=False):
    user_route = cfg.get("route") or {}
    if "exit_filter_domains" in user_route or "exit_mode" in user_route:
        raise SystemExit("route.exit_filter_domains / exit_mode 已移除；请迁移为 front_only_domains、"
                         "exit_only_domains 和各自的 enabled 开关")
    direct_enabled = user_route.get("direct_enabled", True)
    if not isinstance(direct_enabled, bool):
        raise SystemExit("route.direct_enabled 必须是 true 或 false")
    builtin_direct = {}
    for key in ("private_direct_enabled", "geosite_cn_direct_enabled", "geoip_cn_direct_enabled"):
        value = user_route.get(key, True)
        if not isinstance(value, bool):
            raise SystemExit(f"route.{key} 必须是 true 或 false")
        builtin_direct[key] = value
    for prefix in ("front_only", "exit_only"):
        domains = user_route.get(f"{prefix}_domains", [])
        enabled = user_route.get(f"{prefix}_enabled")
        if not isinstance(domains, list) or any(not isinstance(d, str) for d in domains):
            raise SystemExit(f"route.{prefix}_domains 必须是域名字符串数组")
        if enabled is not None and not isinstance(enabled, bool):
            raise SystemExit(f"route.{prefix}_enabled 必须是 true 或 false")
        if domains and enabled is None:
            raise SystemExit(f"请明确设置 route.{prefix}_enabled 为 true 或 false")

    ttl = int(cfg.get("cache_ttl_minutes", 60))
    test_url = cfg.get("test_url") or "https://www.gstatic.com/generate_204"
    deny = [p.lower() for p in (cfg.get("filter", {}).get("deny_name_patterns") or [])]

    outbounds = []
    report = []
    seen = set()
    front_tags = []          # 全部入口节点
    per_source_tags = {}     # source id -> [tag]
    failures = []

    sources = cfg["sources"]
    active_sources = []
    for src in sources:
        enabled = src.get("enabled", True)
        if not isinstance(enabled, bool):
            raise SystemExit(f"sources.{src['id']}.enabled 必须是 true 或 false")
        if enabled:
            active_sources.append(src)

    for src in active_sources:
        sid, label, prefix = src["id"], src.get("label", src["id"]), src["prefix"]
        try:
            nodes, fmt, origin = load_source(src, refresh, ttl, deny)
        except Exception as exc:
            report.append({"source": label, "error": str(exc)})
            log(f"[{label}] 拉取失败：{exc}")
            failures.append(label)
            continue

        kept, dropped_info, dropped_dup, dropped_unsupported = [], [], [], []
        idx = 0
        for name, ob, scheme in nodes:
            if ob is None:
                dropped_unsupported.append(scheme)
                continue
            if any(p in (name or "").lower() for p in deny):
                dropped_info.append(name)
                continue
            key = dedupe_key(ob)
            if key in seen:
                dropped_dup.append(name)
                continue
            seen.add(key)

            idx += 1
            short = clean_name(name)[:14]
            tag = f"{prefix}{idx:02d} {short}".strip() if short else f"{prefix}{idx:02d}"
            ob = {"tag": tag, **ob}
            ob["tag"] = tag
            if ob.get("server") and not is_ip_address(ob["server"]):
                # 节点服务器域名单独走本机解析器，不再和目的地分流共用 223.5.5.5
                ob["domain_resolver"] = "dns-node"
            outbounds.append(ob)
            kept.append(tag)

        per_source_tags[sid] = kept
        front_tags.extend(kept)
        report.append({
            "source": label, "id": sid, "prefix": prefix, "format": fmt, "origin": origin,
            "total": len(nodes), "kept": len(kept),
            "dropped_info": dropped_info, "dropped_dup": dropped_dup,
            "dropped_unsupported": dropped_unsupported,
        })
        log(f"[{label}] {fmt} / {origin}：共 {len(nodes)} 条 -> 保留 {len(kept)}，"
            f"丢弃 信息节点 {len(dropped_info)}、重复 {len(dropped_dup)}、不支持 {len(dropped_unsupported)}")

    if failures and not allow_partial:
        raise SystemExit(
            f"以下订阅拉取失败：{'、'.join(failures)}。"
            "为避免悄悄丢掉一路节点池，本次构建中止（加重试通常能自愈）；"
            "确认要用残缺配置请加 --allow-partial。"
        )
    if not front_tags:
        raise SystemExit("所有订阅都没有可用节点，中止。")

    # ---- 入口组 ----
    groups = []
    if len(front_tags) > 1:
        groups.append({
            "type": "urltest", "tag": "front-all",
            "outbounds": front_tags, "url": test_url,
            "interval": "3m", "tolerance": 50,
        })
    for sid, tags in per_source_tags.items():
        if not tags:
            continue
        src = next(s for s in active_sources if s["id"] == sid)
        tag = f"{src['prefix'].lower()}-auto"
        groups.append({
            "type": "urltest", "tag": tag,
            "outbounds": tags, "url": test_url,
            "interval": "5m", "tolerance": 50,
        })

    front_options = (["front-all"] if len(front_tags) > 1 else []) + [
        f"{s['prefix'].lower()}-auto" for s in active_sources if per_source_tags.get(s["id"])
    ]
    if not front_options:
        front_options = front_tags[:]
    default_front = front_options[0]
    groups.append({
        "type": "selector", "tag": "front",
        "outbounds": front_options,
        "default": default_front,
    })

    # ---- 出口组：支持多个渠道（每种渠道独立配置协议、账号与入口）----
    exit_cfg = cfg.get("exits")
    if isinstance(exit_cfg, dict):          # 兼容旧的单渠道写法
        channels = [dict(exit_cfg, id="exits", label="出口", prefix="WS")]
    else:
        channels = exit_cfg or []

    all_exit_tags = []
    channel_auto = []
    channel_selectors = []
    channel_defaults = []
    channel_summary = []

    # 先查一遍所有出口 IP 的归属，写进 tag，方便在面板上直接看出地区
    all_ips = []
    for ch in channels:
        for srv in (ch.get("servers") or []):
            if srv.get("server"):
                all_ips.append(srv["server"])
    geo = geo_lookup(all_ips) if all_ips else {}

    for ch in channels:
        ch_id = ch.get("id") or "exit"
        ch_prefix = ch.get("prefix") or "WS"
        proto = (ch.get("protocol") or "socks5").lower()
        # 每个渠道可以指定自己的入口：有的免费代理只接受某些入口 IP 连过来
        ch_detour = ch.get("detour") or "front"
        tags = []
        for i, srv in enumerate(ch.get("servers") or [], start=1):
            base = f"{ch_prefix}{i:02d}"
            area = geo_label(geo.get(srv["server"]))
            tag = f"{base} {area}".strip()
            ob = {
                "type": "socks" if proto == "socks5" else "http",
                "tag": tag,
                "server": srv["server"],
                "server_port": int(srv["port"]),
                "detour": ch_detour,
            }
            if ch.get("username"):
                ob["username"] = ch["username"]
            if ch.get("password"):
                ob["password"] = ch["password"]
            if ob["type"] == "socks":
                ob["version"] = "5"
                ob["network"] = "tcp"   # 这类出口都不支持 UDP，写死便于排错
            if srv.get("server") and not is_ip_address(srv["server"]):
                ob["domain_resolver"] = "dns-node"
            outbounds.append(ob)
            tags.append(tag)

        if not tags:
            continue

        all_exit_tags.extend(tags)
        d_idx = int(ch.get("default_index", 1))
        channel_defaults.append(tags[max(0, min(d_idx - 1, len(tags) - 1))])

        # 每个渠道一个 selector（只列本渠道的节点），面板上先选渠道再选节点
        ch_selector = f"exit-{ch_id}"
        groups.append({
            "type": "selector", "tag": ch_selector,
            "outbounds": tags, "default": channel_defaults[-1],
        })
        channel_selectors.append(ch_selector)

        if len(tags) >= 2:
            atag = f"{ch_selector}-auto"
            groups.append({
                "type": "urltest", "tag": atag,
                "outbounds": tags, "url": test_url,
                "interval": "10m", "tolerance": 100,
            })
            channel_auto.append(atag)

        channel_summary.append(f"{ch.get('label', ch_id)}={len(tags)}")
        log(f"    出口渠道 {ch.get('label', ch_id)}：{len(tags)} 个"
            f"（{proto}，前缀 {ch_prefix}，经 {ch_detour}）")

    if not all_exit_tags:
        raise SystemExit("没有任何可用出口（sources.json 的 exits 为空）")

    # 跨渠道总择优
    groups.append({
        "type": "urltest", "tag": "exit-auto",
        "outbounds": all_exit_tags, "url": test_url,
        "interval": "10m", "tolerance": 100,
    })

    # 出口选择器：先按渠道分组，再选具体节点
    exit_options = channel_selectors + channel_auto + ["exit-auto"]

    default_exit = channel_selectors[0]

    groups.append({
        "type": "selector", "tag": "exit",
        "outbounds": exit_options,
        "default": default_exit,
    })
    groups.append({
        "type": "selector", "tag": "udp-exit",
        "outbounds": ["front", "exit", "direct"],
        "default": "front",
    })
    # 默认路径：只影响未被前面的路由规则匹配的流量
    groups.append({
        "type": "selector", "tag": "proxy",
        "outbounds": ["exit", "front", "direct"],
        "default": "exit",
    })
    groups.append({"type": "direct", "tag": "direct"})

    # ---- 路由规则 ----
    # 直连规则优先；名单例外在地理规则和默认路径之前。
    rule_sets = []
    for tag, filename in (("geosite-cn", "geosite-cn.srs"), ("geoip-cn", "geoip-cn.srs")):
        path = ROOT / "rules" / filename
        if path.exists():
            rule_sets.append({
                "tag": tag, "type": "local", "format": "binary", "path": str(path),
            })
    have = {r["tag"] for r in rule_sets}

    direct_domains = [d for d in (user_route.get("direct_domains") or []) if d]
    front_only_domains = [d for d in user_route.get("front_only_domains", []) if d]
    exit_only_domains = [d for d in user_route.get("exit_only_domains", []) if d]

    rules = []
    if builtin_direct["private_direct_enabled"]:
        rules.append({"ip_is_private": True, "outbound": "direct"})
    if direct_enabled and direct_domains:
        rules.append({"domain_suffix": direct_domains, "outbound": "direct"})
    if user_route.get("front_only_enabled") and front_only_domains:
        rules.append({"domain_suffix": front_only_domains, "network": "tcp", "outbound": "front"})
    if user_route.get("exit_only_enabled") and exit_only_domains:
        rules.append({"domain_suffix": exit_only_domains, "network": "tcp", "outbound": "exit"})
    if "geosite-cn" in have and builtin_direct["geosite_cn_direct_enabled"]:
        rules.append({"rule_set": ["geosite-cn"], "outbound": "direct"})
    if "geoip-cn" in have and builtin_direct["geoip_cn_direct_enabled"]:
        rules.append({"rule_set": ["geoip-cn"], "outbound": "direct"})
    rules.append({"network": "udp", "outbound": "udp-exit"})

    route = {"rules": rules, "final": "proxy", "auto_detect_interface": True}
    if rule_sets:
        route["rule_set"] = rule_sets

    # ---- DNS ----
    # 为什么要配：geoip-cn 规则需要把目标域名解析成 IP 才能判断，
    # 而本地 ISP 的 DNS 会被污染（实测 www.google.com 解析到 Facebook 的 IP），
    # 脏 IP 一旦落在国内网段就会把国外站点误判成"直连"。
    # 所以：国内域名用国内 DNS 直连解析，其余走远端 DNS（经入口代理）拿干净结果。
    dns_cfg = cfg.get("dns") or {}
    dns = {
        "servers": [
            # 节点服务器域名 / dial 字段专用：走本机系统 DNS（prefer_go 让 sing-box
            # 自己绑定物理网卡发查询，TUN 下不会被 hijack-dns 绕回来）。
            {"type": "local", "tag": "dns-node", "prefer_go": True},
            {"type": "udp", "tag": "dns-cn", "server": dns_cfg.get("cn") or "223.5.5.5"},
            {"type": "https", "tag": "dns-remote", "server": dns_cfg.get("remote") or "1.1.1.1",
             "detour": "front"},
        ],
        "rules": [],
        "final": "dns-remote",
    }
    if "geosite-cn" in have:
        dns["rules"].append({"rule_set": ["geosite-cn"], "server": "dns-cn"})
        # 注意：dns-node 不参与目的地分流，只通过 outbound.domain_resolver /
        # route.default_domain_resolver 解析节点服务器自己的域名。
        # 节点域名不要走 dns-remote（detour front），否则"解析要走代理、代理又要解析"会死循环；
        # 也不要全部压在 223.5.5.5 单点上：启动时上百个节点域名并发解析，一次超时就会让
        # urltest 测速全失败并卡在 cache.db 里的旧节点上。
    route["default_domain_resolver"] = "dns-node"

    inbound = cfg.get("inbound", {})
    clash_api = {"external_controller": cfg.get("clash_api", "127.0.0.1:19090")}
    # 面板文件存在才挂，避免挪目录后 sing-box 起不来
    ui_dir = ROOT / "sing-box" / "ui"
    if (ui_dir / "index.html").exists():
        clash_api["external_ui"] = str(ui_dir)

    # ---- 入站 ----
    inbounds = [{
        "type": "mixed", "tag": "mixed-in",
        "listen": inbound.get("listen", "127.0.0.1"),
        "listen_port": int(inbound.get("port", 2080)),
    }]

    # TUN：全局接管，需要管理员权限。
    # strict_route 默认关——打开会加防火墙规则防泄漏，但也会打断局域网共享，
    # 并且和其它自带默认路由的虚拟网卡容易冲突。
    tun_cfg = cfg.get("tun") or {}
    if tun_cfg.get("enabled"):
        inbounds.append({
            "type": "tun",
            "tag": "tun-in",
            "interface_name": tun_cfg.get("interface_name") or "singbox-tun",
            "address": tun_cfg.get("address") or ["172.19.0.1/30"],
            "mtu": int(tun_cfg.get("mtu") or 9000),
            "stack": tun_cfg.get("stack") or "mixed",
            "auto_route": bool(tun_cfg.get("auto_route", True)),
            "strict_route": bool(tun_cfg.get("strict_route", False)),
        })
        # TUN 下必须自己应答 DNS：先嗅探出协议，再把 53 端口劫持进 dns 配置
        route["rules"].insert(0, {"protocol": "dns", "action": "hijack-dns"})
        route["rules"].insert(0, {"action": "sniff"})

    config = {
        "log": {"level": "info", "timestamp": True},
        "dns": dns,
        "experimental": {
            "clash_api": clash_api,
            "cache_file": {"enabled": True, "path": str(BUILD / "cache.db")},
        },
        "inbounds": inbounds,
        "outbounds": outbounds + groups,
        "route": route,
    }
    return config, report, default_front, default_exit, len(front_tags), len(all_exit_tags)


# --------------------------------------------------------------------------- #
# 报告
# --------------------------------------------------------------------------- #

def write_report(report, config, default_front, default_exit):
    lines = ["# 最近一次构建", ""]
    for r in report:
        if "error" in r:
            lines.append(f"- **{r['source']}**：失败 —— {r['error']}")
            continue
        lines.append(
            f"- **{r['source']}**（{r['format']}，{r['origin']}）："
            f"共 {r['total']} 条 → 保留 {r['kept']}，"
            f"丢弃 信息节点 {len(r['dropped_info'])} / 重复 {len(r['dropped_dup'])} / "
            f"不支持 {len(r['dropped_unsupported'])}"
        )
        if r["dropped_info"]:
            lines.append(f"  - 过滤掉的信息节点：{'、'.join(x or '?' for x in r['dropped_info'][:8])}"
                         + ("…" if len(r["dropped_info"]) > 8 else ""))
        if r["dropped_unsupported"]:
            lines.append(f"  - 不支持的协议：{', '.join(sorted(set(r['dropped_unsupported'])))}")

    lines += ["", f"默认入口组：`{default_front}`　默认出口：`{default_exit}`", "", "## 节点清单", "",
              "| tag | 类型 | 服务器 | 端口 |", "| --- | --- | --- | --- |"]
    for ob in config["outbounds"]:
        if ob["type"] in SUPPORTED:
            lines.append(f"| `{ob['tag']}` | {ob['type']} | {ob['server']} | {ob['server_port']} |")

    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "last-build.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_check(path):
    if not SING_BOX.exists():
        log(f"跳过校验：找不到 {SING_BOX}")
        return 0
    proc = subprocess.run([str(SING_BOX), "check", "-c", str(path)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        log(proc.stdout.strip() or proc.stderr.strip())
    return proc.returncode


def write_config(payload, path, check=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as temp:
            temp.write(payload + "\n")
            temp.flush()
            os.fsync(temp.fileno())
        if check and run_check(temp_path) != 0:
            return 1
        os.replace(temp_path, path)
        return 0
    finally:
        temp_path.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main():
    ap = argparse.ArgumentParser(description="生成 sing-box 链式代理配置")
    ap.add_argument("--refresh", action="store_true", help="强制重新拉取订阅")
    ap.add_argument("--no-check", action="store_true", help="不运行 sing-box check")
    ap.add_argument("--dry-run", action="store_true", help="只打印摘要，不写文件")
    ap.add_argument("--allow-partial", action="store_true", help="某路订阅失败时仍继续构建")
    ap.add_argument("--config", default=str(SOURCES), help="输入配置文件")
    ap.add_argument("--out", default=str(OUT_CONFIG), help="输出的 sing-box 配置路径")
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    config, report, dfront, dexit, n_front, n_exit = build(cfg, args.refresh, args.allow_partial)

    payload = json.dumps(config, ensure_ascii=False, indent=2)
    log()
    log(f"入口节点 {n_front} 个，出口 {n_exit} 个；默认入口组 {dfront}，默认出口 {dexit}")

    if args.dry_run:
        log("[dry-run] 不写文件")
        return 0

    out = Path(args.out)
    code = write_config(payload, out, check=not args.no_check)
    if code != 0:
        log("配置校验失败；保留上一份配置")
        return code
    write_report(report, config, dfront, dexit)
    log(f"已写入 {out}（{len(payload)} 字节）")
    log(f"报告   {BUILD / 'last-build.md'}")

    if not args.no_check:
        log("配置校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
