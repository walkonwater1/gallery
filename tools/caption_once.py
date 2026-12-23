#!/usr/bin/env python3
"""大量更新照片后，短时启动 3090 Ollama 生成照片描述，结束后自动关闭。

流程：
1. 探测 3090 上的 Ollama 是否已经在运行：
   - 未运行：通过 SSH 启动一次，并标记为本脚本启动
   - 已运行：不启停、不关闭，避免影响共用 3090 的其他人
2. 等待 /api/tags 就绪，调用 ai_caption.py 增量生成缺失的 ai_description；
3. 无论成功、失败或中断，finally 只关闭本脚本启动的 Ollama，释放显存；
4. 描述落盘后重建并部署网站（--no-build 可跳过），让描述进入足迹地图等页面。

用法（在 H618 上）：
    python3 deploy.py caption                       # 启 Ollama → 生成描述 → 关 Ollama → 重建部署
    python3 deploy.py caption --limit 50 --workers 2 # 透传 ai_caption.py 参数
    python3 deploy.py caption --dry-run              # 只看待处理数量，不启停 Ollama
    python3 deploy.py caption --no-build             # 只生成描述，不重建网站

环境变量：
    OLLAMA_SSH        3090 SSH 目标，默认 lixin@172.30.10.18
    OLLAMA_BASE       Ollama HTTP 地址，默认 http://172.30.10.18:11434
    OLLAMA_START_CMD  SSH 启动命令，默认 sudo systemctl start ollama
    OLLAMA_STOP_CMD   SSH 停止命令，默认 sudo systemctl stop ollama
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
WORK = TOOLS.parent
CAPTION = TOOLS / "ai_caption.py"
DEPLOY = WORK / "deploy" / "deploy.py"

DEFAULT_SSH = os.environ.get("OLLAMA_SSH", "lixin@172.30.10.18")
DEFAULT_BASE = os.environ.get("OLLAMA_BASE", "http://172.30.10.18:11434").rstrip("/")
DEFAULT_START = os.environ.get("OLLAMA_START_CMD", "sudo systemctl start ollama")
DEFAULT_STOP = os.environ.get("OLLAMA_STOP_CMD", "sudo systemctl stop ollama")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def ollama_alive(base: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(base + "/api/tags", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def ssh_run(target: str, command: str) -> None:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", target, command]
    subprocess.run(cmd, check=True)


def wait_ready(base: str, seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if ollama_alive(base):
            return True
        time.sleep(2)
    return False


def main() -> None:
    ap = argparse.ArgumentParser(
        description="短时启用 3090 Ollama 生成照片描述，结束后自动关闭",
        add_help=False,
    )
    ap.add_argument("--ssh", default=DEFAULT_SSH, help="3090 主机 SSH 目标")
    ap.add_argument("--ollama-base", default=DEFAULT_BASE, help="Ollama HTTP 地址")
    ap.add_argument("--start-cmd", default=DEFAULT_START, help="SSH 启动 Ollama 命令")
    ap.add_argument("--stop-cmd", default=DEFAULT_STOP, help="SSH 停止 Ollama 命令")
    ap.add_argument("--wait", type=int, default=60, help="等待 Ollama 就绪秒数")
    ap.add_argument("--no-manage", action="store_true", help="不通过 SSH 启停 Ollama")
    ap.add_argument("--keep-ollama", action="store_true", help="生成后不关闭 Ollama")
    ap.add_argument("--no-build", action="store_true", help="生成后不重建部署网站")
    ap.add_argument("--source", default="", help="重建网站时的照片源目录")
    ap.add_argument("--max-albums", type=int, default=None, help="重建时最多处理册数")
    args, passthrough = ap.parse_known_args()

    if "--help" in passthrough or "-h" in passthrough:
        ap.print_help()
        print("\n其余参数透传给 tools/ai_caption.py：")
        sys.stdout.flush()
        subprocess.run([sys.executable, str(CAPTION), "--help"], check=True, cwd=TOOLS)
        return

    # 让 ai_caption.py 使用同一个 Ollama 地址
    env = os.environ.copy()
    env["OLLAMA_BASE"] = args.ollama_base

    if "--dry-run" in passthrough:
        subprocess.run(
            [sys.executable, str(CAPTION)] + passthrough,
            check=True, cwd=TOOLS, env=env,
        )
        return

    manage = not args.no_manage
    started_by_us = False

    def stop_owned() -> None:
        nonlocal started_by_us
        if started_by_us and manage and not args.keep_ollama:
            log("关闭 3090 上的 Ollama，释放显存")
            try:
                ssh_run(args.ssh, args.stop_cmd)
            except Exception as exc:
                log(f"关闭 Ollama 失败：{exc}（请到 3090 上手动执行：{args.stop_cmd}）")
            started_by_us = False

    def on_signal(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    try:
        if manage:
            if ollama_alive(args.ollama_base):
                log("3090 上的 Ollama 已在运行，不启停、不关闭（避免影响共用者）")
            else:
                log(f"启动 3090 上的 Ollama：{args.ssh} → {args.start_cmd}")
                try:
                    ssh_run(args.ssh, args.start_cmd)
                except Exception as exc:
                    raise SystemExit(
                        f"启动 Ollama 失败：{exc}；"
                        "请检查 H618 到 3090 的免密 SSH 与 sudo 权限"
                    ) from exc
                started_by_us = True
                if not wait_ready(args.ollama_base, args.wait):
                    raise SystemExit(f"Ollama 在 {args.wait}s 内未就绪：{args.ollama_base}")
                log("Ollama 已就绪")

        log("生成缺失的照片描述")
        subprocess.run(
            [sys.executable, str(CAPTION)] + passthrough,
            check=True, cwd=TOOLS, env=env,
        )
    finally:
        stop_owned()

    if not args.no_build:
        cmd = [sys.executable, str(DEPLOY), "update"]
        if args.source:
            cmd.append(args.source)
        if args.max_albums is not None:
            cmd.append(str(args.max_albums))
        log("重建并部署网站（让新描述进入足迹地图等页面）")
        subprocess.run(cmd, check=True, cwd=WORK)


if __name__ == "__main__":
    main()
