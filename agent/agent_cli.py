#!/usr/bin/env python3
"""本地 Agent 命令行客户端。

用法（在 H618 上）：
    bash /root/start_sh/agent.sh "帮我看看系统状态"
    echo "我的相册一共有多少张照片？" | bash /root/start_sh/agent.sh
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = os.environ.get("AGENT_URL", "http://127.0.0.1:8771/chat")


def main() -> int:
    message = " ".join(sys.argv[1:]).strip() if len(sys.argv) > 1 else sys.stdin.read().strip()
    if not message:
        print("用法: agent_cli.py \"问题\"", file=sys.stderr)
        return 2
    payload = json.dumps({"message": message, "history": []}).encode("utf-8")
    req = urllib.request.Request(URL, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except Exception:
                    continue
                etype = event.get("type")
                if etype == "route":
                    mode = "工具 Agent · 14B" if event.get("need_tools") else "直答 · 7B"
                    print(f"[路由] {mode}")
                elif etype == "tool_call":
                    args = json.dumps(event.get("arguments") or {}, ensure_ascii=False)
                    print(f"[调用] {event.get('name')} {args}")
                elif etype == "tool_result":
                    result = json.dumps(event.get("result"), ensure_ascii=False)
                    print(f"[结果] {event.get('name')} -> {result[:400]}")
                elif etype == "answer":
                    print(f"\n{event.get('content')}\n")
                elif etype == "error":
                    print(f"[错误] {event.get('message')}", file=sys.stderr)
    except urllib.error.HTTPError as exc:
        print(f"请求失败：HTTP {exc.code}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"无法连接 Agent 服务（{URL}）：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
