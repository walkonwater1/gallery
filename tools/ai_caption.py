#!/usr/bin/env python3
"""用 3090 上的视觉模型为照片生成中文 AI 描述，写入 manifest.json。

设计：
- 只处理 manifest 的 photos 里还没有 ai_description 的条目（增量 / 断点续传）。
- 用 480px 缩略图做输入，省显存省带宽。
- 多线程并发请求，失败自动重试，结果逐条写回 manifest（每隔 N 条落盘）。
- 描述写入照片缓存，build_gallery.py 重建网站时会保留该字段。

用法（在 H618 上）：
    python3 tools/ai_caption.py                       # 处理全部未描述的照片
    python3 tools/ai_caption.py --limit 50            # 只处理 50 张（试点）
    python3 tools/ai_caption.py --album 数码/2025     # 只处理某册
    python3 tools/ai_caption.py --workers 4           # 并发数
    python3 tools/ai_caption.py --force               # 覆盖已有描述
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

DEFAULT_CACHE = Path(__file__).resolve().parent.parent / ".gallery-cache" / "manifest.json"
OLLAMA_BASE = os.environ.get("OLLAMA_BASE", "http://172.30.10.18:11434").rstrip("/")
VISION_MODEL = os.environ.get("VISION_MODEL", "llava:7b")
PROMPT = (
    "用一句简洁的中文（15到30字）客观描述这张照片的画面内容："
    "主体是什么、在什么场景、大致什么时间或光线。"
    "只输出描述本身，不要解释，不要前缀。"
)
SAVE_EVERY = 20
_write_lock = threading.Lock()


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def describe_image(image_path: Path, timeout: int = 180) -> str:
    data = base64.b64encode(image_path.read_bytes()).decode("ascii")
    payload = {
        "model": VISION_MODEL,
        "messages": [{"role": "user", "content": PROMPT, "images": [data]}],
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 96},
    }
    req = urllib.request.Request(
        OLLAMA_BASE + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        doc = json.loads(resp.read().decode("utf-8"))
    text = (doc.get("message", {}).get("content") or "").strip()
    # 去掉可能的引号和换行
    text = text.strip('"“”。 ').replace("\n", " ")
    return text


def thumb_path(cache_root: Path, info: dict[str, Any]) -> Path | None:
    outputs = info.get("outputs") or {}
    for edge in ("480", "1100", "1800"):
        item = outputs.get(edge)
        if item and item.get("path"):
            p = cache_root / item["path"]
            if p.exists():
                return p
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="为照片生成 AI 中文描述")
    ap.add_argument("--cache", default=str(DEFAULT_CACHE), help="manifest.json 路径")
    ap.add_argument("--limit", type=int, default=0, help="最多处理 N 张，0=全部")
    ap.add_argument("--album", default="", help="只处理路径包含该关键词的册集")
    ap.add_argument("--workers", type=int, default=2, help="并发请求数（显存有限，建议 1-3）")
    ap.add_argument("--force", action="store_true", help="覆盖已有描述")
    ap.add_argument("--timeout", type=int, default=180, help="单张请求超时秒数")
    ap.add_argument("--dry-run", action="store_true", help="只列出待处理数量")
    args = ap.parse_args()

    cache_path = Path(args.cache).expanduser().resolve()
    doc = json.loads(cache_path.read_text(encoding="utf-8"))
    source = Path(doc.get("source", ""))
    output_root = cache_path.parent.parent  # .gallery-cache 的上一级 = 网站根目录
    photos: dict[str, dict[str, Any]] = doc.get("photos") or {}

    pending = []
    for key, info in photos.items():
        if not args.force and info.get("ai_description"):
            continue
        if args.album and args.album not in key:
            continue
        tp = thumb_path(output_root, info)
        if tp is None:
            continue
        pending.append((key, info, tp))

    if args.limit:
        pending = pending[: args.limit]

    log(f"模型={VISION_MODEL}  ollama={OLLAMA_BASE}")
    log(f"待处理 {len(pending)} 张 / 共 {len(photos)} 张")
    if args.dry_run:
        return
    if not pending:
        return

    done = 0
    failed = 0
    lock = threading.Lock()

    def work(item):
        key, info, tp = item
        for attempt in range(2):
            try:
                desc = describe_image(tp, timeout=args.timeout)
                if desc:
                    return key, desc, None
                return key, None, "空描述"
            except Exception as exc:
                if attempt == 0:
                    time.sleep(2)
                    continue
                return key, None, str(exc)[:120]

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [pool.submit(work, item) for item in pending]
        for fut in as_completed(futures):
            key, desc, err = fut.result()
            with lock:
                if desc:
                    # 同时写进 photos 缓存每个条目；用 key 精确匹配
                    photos[key]["ai_description"] = desc
                    done += 1
                else:
                    failed += 1
                    log(f"失败 {Path(key).name}: {err}")
                if (done + failed) % SAVE_EVERY == 0:
                    doc["photos"] = photos
                    _tmp = cache_path.with_suffix(".json.tmp")
                    _tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
                    _tmp.replace(cache_path)
                    log(f"进度 {done}/{len(pending)} 已落盘")

    doc["photos"] = photos
    doc["ai_described"] = {
        "model": VISION_MODEL,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "count": sum(1 for i in photos.values() if i.get("ai_description")),
    }
    _tmp = cache_path.with_suffix(".json.tmp")
    _tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    _tmp.replace(cache_path)
    log(f"完成：成功 {done}，失败 {failed}，累计已描述 {doc['ai_described']['count']}")


if __name__ == "__main__":
    main()
