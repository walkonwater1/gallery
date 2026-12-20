#!/usr/bin/env bash
# 调用公司 3090 主机上常驻的 Ollama (Qwen2.5-Coder-32B)
# 用法:
#   bash /root/lixin/digital_album/tools/ask_ai.sh "用一句话介绍你自己"
#   echo "问题" | bash /root/lixin/digital_album/tools/ask_ai.sh
# 可覆盖: OLLAMA_REMOTE=172.30.10.18:11434  OLLAMA_MODEL=qwen2.5-coder:32b
set -euo pipefail
MODEL="${OLLAMA_MODEL:-qwen2.5-coder:32b}"
HOSTS=("${OLLAMA_REMOTE:-172.30.10.18:11434}")
if [ "${OLLAMA_REMOTE:-}" = "" ]; then HOSTS+=("100.110.110.118:11434"); fi
if [ $# -gt 0 ]; then PROMPT="$*"; else PROMPT="$(cat)"; fi
python3 - "$MODEL" "$PROMPT" "${HOSTS[@]}" <<'PY'
import json, sys, urllib.request
model, prompt, hosts = sys.argv[1], sys.argv[2], sys.argv[3:]
body = json.dumps({"model": model, "messages": [{"role": "system", "content": "你是运行在 3090 上的本地中文助手。回答简洁准确，只给一个最佳答案，不要列多个备选或自我解释，不要编造不知道的信息。"}, {"role": "user", "content": prompt}], "stream": False, "options": {"temperature": 0.5}}).encode()
last = None
for h in hosts:
    try:
        req = urllib.request.Request(f"http://{h}/api/chat", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            print(json.load(r)["message"]["content"])
        sys.exit(0)
    except Exception as e:
        last = e
        print(f"[{h} 不可用: {e}]", file=sys.stderr)
sys.exit(f"调用失败: {last}")
PY
