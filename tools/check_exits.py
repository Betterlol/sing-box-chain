#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
出口代理体检：绕开入口订阅和 sing-box，直接对每个出口做 SOCKS5 / HTTP 认证握手，
不依赖任何代理链路，用来区分「凭证问题」和「配置问题」。

用法：
    python tools/check_exits.py            # 检查 config/sources.json 里的全部出口
    python tools/check_exits.py --socks5   # 只测 SOCKS5
    python tools/check_exits.py --http     # 只测 HTTP
"""

from __future__ import annotations

import argparse
import base64
import json
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "config" / "sources.json"

TARGET_HOST = "ipinfo.io"
TARGET_PORT = 80

SOCKS5_ERRORS = {
    0: "成功",
    1: "一般失败",
    2: "规则不允许",
    3: "网络不可达",
    4: "主机不可达",
    5: "连接被拒",
    6: "TTL 过期",
    7: "不支持的命令",
    8: "不支持的地址类型",
}


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("对端提前关闭连接")
        buf += chunk
    return buf


def read_body(raw: bytes) -> str:
    body = raw.split(b"\r\n\r\n", 1)[-1]
    return body.decode("utf-8", "replace").strip().replace("\n", " ")[:80]


# --------------------------------------------------------------------------- #
# SOCKS5
# --------------------------------------------------------------------------- #

def socks5_check(host, port, user, pwd, timeout=15):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except Exception as exc:
        return None, f"TCP 不通（{type(exc).__name__}）"

    with s:
        s.settimeout(timeout)
        try:
            if user:
                s.sendall(b"\x05\x02\x00\x02")       # 支持 无认证 + 用户名密码
            else:
                s.sendall(b"\x05\x01\x00")

            ver, method = recv_exact(s, 2)
            if ver != 5:
                return None, f"不是 SOCKS5（ver={ver}）"

            if method == 0x02:
                u = user.encode()
                p = pwd.encode()
                s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
                _, status = recv_exact(s, 2)
                if status != 0:
                    return None, "认证被拒（用户名或密码错误）"
            elif method == 0x00:
                pass
            elif method == 0xFF:
                return None, "服务端不接受任何认证方式"
            else:
                return None, f"未知认证方式 {method}"

            # CONNECT
            req = b"\x05\x01\x00\x03" + bytes([len(TARGET_HOST)]) + TARGET_HOST.encode() \
                  + TARGET_PORT.to_bytes(2, "big")
            s.sendall(req)
            _, rep = recv_exact(s, 2)
            recv_exact(s, 1)                                  # RSV
            atyp = recv_exact(s, 1)[0]
            if atyp == 1:
                recv_exact(s, 4)
            elif atyp == 3:
                recv_exact(s, recv_exact(s, 1)[0])
            elif atyp == 4:
                recv_exact(s, 16)
            recv_exact(s, 2)
            if rep != 0:
                return None, f"CONNECT 失败（{SOCKS5_ERRORS.get(rep, rep)}）"

            s.sendall(b"GET /ip HTTP/1.0\r\nHost: %s\r\nUser-Agent: curl/8\r\n\r\n" % TARGET_HOST.encode())
            raw = b""
            while True:
                try:
                    chunk = s.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    break
                raw += chunk
            return read_body(raw), "认证通过"
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------- #
# HTTP 代理
# --------------------------------------------------------------------------- #

def http_check(host, port, user, pwd, timeout=15):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except Exception as exc:
        return None, f"TCP 不通（{type(exc).__name__}）"

    with s:
        s.settimeout(timeout)
        try:
            auth = ""
            if user:
                token = base64.b64encode(f"{user}:{pwd}".encode()).decode()
                auth = f"Proxy-Authorization: Basic {token}\r\n"
            req = (f"GET http://{TARGET_HOST}/ip HTTP/1.1\r\n"
                   f"Host: {TARGET_HOST}\r\n{auth}"
                   f"User-Agent: curl/8\r\nConnection: close\r\n\r\n")
            s.sendall(req.encode())
            raw = b""
            while True:
                try:
                    chunk = s.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    break
                raw += chunk
            head = raw.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            if " 407" in head:
                return None, "407 认证被拒"
            if " 200" not in head:
                return None, head[:60] or "无响应"
            return read_body(raw), "认证通过"
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"


def main():
    ap = argparse.ArgumentParser(description="出口认证体检（支持多渠道）")
    ap.add_argument("--socks5", action="store_true", help="只测 SOCKS5")
    ap.add_argument("--http", action="store_true", help="只测 HTTP")
    ap.add_argument("--config", default=str(SOURCES))
    args = ap.parse_args()

    do_socks = not args.http
    do_http = not args.socks5

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))

    # exits 既支持旧的单渠道 dict，也支持多渠道 list
    ex_cfg = cfg["exits"]
    channels = [dict(ex_cfg, id="exits", label="出口", prefix="WS")] if isinstance(ex_cfg, dict) else ex_cfg

    # 摊平成待测列表
    entries = []
    for ch in channels:
        label = ch.get("label") or ch.get("id") or "出口"
        proto = (ch.get("protocol") or "socks5").lower()
        user = ch.get("username", "")
        pwd = ch.get("password", "")
        for i, srv in enumerate(ch.get("servers") or [], start=1):
            entries.append({
                "label": label, "tag": f"{ch.get('prefix') or 'WS'}{i:02d}",
                "host": srv["server"], "port": int(srv["port"]),
                "user": user, "pwd": pwd, "proto": proto,
            })

    print(f"发现 {len(entries)} 个出口，来自 {len(channels)} 个渠道："
          + "、".join(f"{c.get('label', c.get('id'))}({(c.get('protocol') or 'socks5')})" for c in channels))
    print(f"目标 http://{TARGET_HOST}/ip\n")

    header = f"{'渠道':<10}{'出口':<22}{'协议':<7}"
    if do_socks:
        header += f"{'SOCKS5':<24}"
    if do_http:
        header += f"{'HTTP':<24}"
    header += "落地 IP"
    print(header)
    print("-" * len(header))

    ok = 0
    for e in entries:
        line = f"{e['label']:<10}{e['host'] + ':' + str(e['port']):<22}{e['proto']:<7}"
        ip_got = ""

        if do_socks and e["proto"] == "socks5":
            ip, note = socks5_check(e["host"], e["port"], e["user"], e["pwd"])
            if ip:
                ok += 1
                ip_got = ip
            line += f"{note:<24}"
        elif do_socks:
            line += f"{'（跳过，非 socks5）':<24}"

        if do_http and e["proto"] == "http":
            iph, note = http_check(e["host"], e["port"], e["user"], e["pwd"])
            if iph:
                ok += 1
                ip_got = ip_got or iph
            line += f"{note:<24}"
        elif do_http:
            line += f"{'（跳过，非 http）':<24}"

        print(line + ip_got)

    print()
    print(f"认证通过 {ok}/{len(entries)}")

    if ok == 0:
        print("\n结论：没有任何一个出口认证成功 —— 问题在凭证，不在链式配置。")
        print("请到对应渠道的后台确认：① 用户名密码是否最新 ② 是否为「IP 授权」模式（需把本机公网 IP 加白名单）")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
