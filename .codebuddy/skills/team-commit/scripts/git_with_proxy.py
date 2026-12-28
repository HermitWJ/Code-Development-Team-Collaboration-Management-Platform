#!/usr/bin/env python3
"""执行 git 命令：GitHub 网络异常时优先探测并使用本地代理端口，失败再走默认方式。

用法：
    python git_with_proxy.py fetch origin
    python git_with_proxy.py push origin feat/xxx

说明：
- 先用默认配置执行原 git 命令；成功就直接返回，不改动用户代理配置。
- 若失败原因是 GitHub 网络问题（SSL EOF、CONNECT 504、连接/超时等），自动枚举
  本机回环监听端口并探测 HTTP CONNECT 到 github.com:443 的能力，按序用
  `git -c http.proxy=http://127.0.0.1:<port> ...` 重试（仅单次生效，不改全局配置）。
- 本地代理全部不可用时，最后再用默认配置尝试一次（兼容环境代理稍后恢复的情况）。
"""

from __future__ import annotations

import concurrent.futures
import os
import re
import socket
import subprocess
import sys
from urllib.parse import urlparse

NETWORK_ERROR_PATTERNS = (
    "ssl_read",
    "unexpected eof",
    "connect tunnel failed",
    "failed to connect",
    "could not connect to server",
    "could not resolve host",
    "operation timed out",
    "connection timed out",
    "timed out",
    "recv failure",
    "send failure",
    "tls connect error",
    "gateway_timeout",
    "connection reset by peer",
    "connection refused",
)

COMMON_PROXY_PORTS = (
    7897, 7890, 7891, 10809, 10808, 10807, 1080, 1081,
    8889, 8888, 8080, 8087, 8118, 9050, 9051, 1086, 2080,
)

# 单次 git 尝试超时上限与代理重试上限，保证整条回退链在外层 120s 预算内收敛
GIT_TIMEOUT_SECONDS = 20
MAX_PROXY_RETRIES = 3
GIT_LOW_SPEED_CONFIG = ("-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=15")


def _run_git(argv: list[str], cwd: str | None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        err += f"\n[team-commit] git network timed out after {GIT_TIMEOUT_SECONDS}s\n"
        return subprocess.CompletedProcess(argv, returncode=124, stdout=out, stderr=err)


def _is_github_remote(root_args: list[str]) -> bool:
    for arg in root_args:
        if "github.com" in arg:
            return True
    try:
        url = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout
        return "github.com" in url
    except (OSError, subprocess.TimeoutExpired):
        return False


def _is_network_error(output: str) -> bool:
    low = output.lower()
    return any(pat in low for pat in NETWORK_ERROR_PATTERNS)


def _loopback_listening_ports() -> list[int]:
    ports: set[int] = set()
    try:
        if os.name == "nt":
            proc = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            for line in proc.stdout.splitlines():
                m = re.search(r"127\.0\.0\.1:(\d+)\s+\S+\s+LISTENING", line)
                if m:
                    ports.add(int(m.group(1)))
        else:
            for cmd in (["ss", "-ltn"], ["netstat", "-ltn"]):
                try:
                    proc = subprocess.run(
                        cmd, capture_output=True, text=True, timeout=5, check=False
                    )
                except OSError:
                    continue
                for line in proc.stdout.splitlines():
                    m = re.search(r"127\.0\.0\.1:(\d+)", line)
                    if m:
                        ports.add(int(m.group(1)))
                if ports:
                    break
    except (OSError, subprocess.TimeoutExpired):
        pass
    return sorted(ports)


def _env_proxy_ports() -> set[int]:
    result: set[int] = set()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        raw = os.environ.get(key)
        if not raw:
            continue
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        if parsed.hostname in ("127.0.0.1", "localhost", "::1") and parsed.port:
            result.add(parsed.port)
    return result


def _http_connect_ok(port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b"CONNECT github.com:443 HTTP/1.1\r\nHost: github.com:443\r\n\r\n")
            resp = b""
            while b"\r\n" not in resp and len(resp) < 256:
                chunk = sock.recv(128)
                if not chunk:
                    break
                resp += chunk
            line = resp.split(b"\r\n", 1)[0].decode("latin1", errors="ignore")
            parts = line.split()
            return len(parts) >= 2 and parts[1] == "200"
    except OSError:
        return False


def find_working_local_proxies() -> list[str]:
    skip_ports = _env_proxy_ports()
    common = [p for p in COMMON_PROXY_PORTS if p not in skip_ports]
    others = [
        p for p in _loopback_listening_ports()
        if p not in skip_ports and p not in common
    ]
    ordered = common + others
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        checks = list(pool.map(_http_connect_ok, ordered))
    return [f"http://127.0.0.1:{p}" for p, ok in zip(ordered, checks) if ok]


def run_with_local_proxy_fallback(args: list[str], cwd: str | None = None) -> int:
    first = _run_git(["git", *GIT_LOW_SPEED_CONFIG, *args], cwd=cwd)
    combined = (first.stdout or "") + (first.stderr or "")
    if first.returncode == 0:
        sys.stdout.write(first.stdout or "")
        sys.stderr.write(first.stderr or "")
        return 0

    sys.stdout.write(first.stdout or "")
    sys.stderr.write(first.stderr or "")

    if not _is_network_error(combined) or not _is_github_remote(args):
        return first.returncode

    for proxy in find_working_local_proxies()[:MAX_PROXY_RETRIES]:
        print(f"[team-commit] GitHub 网络异常，尝试本地代理 {proxy}", file=sys.stderr)
        retry = _run_git(
            ["git", *GIT_LOW_SPEED_CONFIG, "-c", f"http.proxy={proxy}", *args],
            cwd=cwd,
        )
        sys.stdout.write(retry.stdout or "")
        sys.stderr.write(retry.stderr or "")
        if retry.returncode == 0:
            return 0

    # 本地代理均不可用时回退默认方式再试一次
    print("[team-commit] 本地代理不可用，回退默认网络方式重试", file=sys.stderr)
    last = _run_git(["git", *GIT_LOW_SPEED_CONFIG, *args], cwd=cwd)
    sys.stdout.write(last.stdout or "")
    sys.stderr.write(last.stderr or "")
    return last.returncode


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法：python git_with_proxy.py <git子命令及参数>", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(run_with_local_proxy_fallback(sys.argv[1:]))
