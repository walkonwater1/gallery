#!/usr/bin/env python3
"""为摄影站生成纯静态「找相似」向量索引。

读取 .gallery-cache/manifest.json 中每张照片的 480px 缩略图，用 CLIP 视觉编码器
(ONNX 量化版) 提取 512 维向量，L2 归一化后 int8 量化，输出紧凑的 JSON 索引文件。
前端只需加载该文件并做余弦相似度排序，无需任何后端或运行时推理。

依赖：numpy, Pillow, onnxruntime
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image


MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
DIM = 512


def preprocess(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        im = im.convert("RGB").resize((224, 224), Image.Resampling.BICUBIC)
        arr = np.asarray(im, dtype=np.float32) / 255.0
    arr = (arr - MEAN) / STD
    return arr.transpose(2, 0, 1)[None]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="/root/lixin/digital_album/.gallery-cache/manifest.json")
    ap.add_argument("--source", default="/root/lixin/digital_album/photograph")
    ap.add_argument("--site", default="/srv/digital_album")
    ap.add_argument("--model", default="/root/lixin/digital_album/.gallery-cache/clip/vision_model_quantized.onnx")
    ap.add_argument("--out", default=None)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="仅处理前 N 张（调试用）")
    args = ap.parse_args()

    import onnxruntime as ort

    manifest_path = Path(args.manifest)
    site = Path(args.site)
    source = Path(args.source)
    model_path = Path(args.model)
    out_path = Path(args.out) if args.out else site / "assets" / "similar-index.json"

    if not manifest_path.exists():
        print(f"manifest 不存在: {manifest_path}", file=sys.stderr)
        return 1
    if not model_path.exists():
        print(f"模型不存在: {model_path}", file=sys.stderr)
        return 1

    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    photos = doc.get("photos", {})

    # 已有的索引用于增量计算
    existing_vecs: dict[str, np.ndarray] = {}
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            raw = base64.b64decode(old["vecs"])
            arr = np.frombuffer(raw, dtype=np.int8).reshape(-1, old["dim"])
            for i, k in enumerate(old["keys"]):
                existing_vecs[k] = arr[i]
            print(f"载入已有索引 {len(existing_vecs)} 条，增量更新")
        except Exception as exc:
            print(f"忽略损坏的旧索引: {exc}", file=sys.stderr)

    # 收集待处理条目：key 为相对源目录路径，与 DOM 的 data-photo-path 对齐
    items: list[tuple[str, dict, Path]] = []
    for abs_key, meta in photos.items():
        outputs = meta.get("outputs") or {}
        thumb = outputs.get("480")
        if not thumb:
            continue
        p = site / thumb["path"]
        if not p.exists():
            continue
        try:
            rel = str(Path(abs_key).relative_to(source))
        except ValueError:
            continue
        items.append((rel, meta, p))
    items.sort(key=lambda x: x[0])
    if args.limit:
        items = items[: args.limit]

    todo = [it for it in items if it[0] not in existing_vecs]
    print(f"共 {len(items)} 张，待计算 {len(todo)} 张")

    if todo:
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = args.threads
        opt.inter_op_num_threads = 1
        sess = ort.InferenceSession(
            str(model_path), sess_options=opt, providers=["CPUExecutionProvider"]
        )
        input_name = sess.get_inputs()[0].name
        sess.run(None, {input_name: preprocess(todo[0][2])})

        t0 = time.time()
        for idx, (rel, _meta, p) in enumerate(todo, 1):
            try:
                vec = sess.run(None, {input_name: preprocess(p)})[0].reshape(-1)
            except Exception as exc:
                print(f"跳过 {rel}: {exc}", file=sys.stderr)
                continue
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
            existing_vecs[rel] = np.clip(np.round(vec * 127), -127, 127).astype(np.int8)
            if idx % 200 == 0 or idx == len(todo):
                elapsed = time.time() - t0
                print(f"  {idx}/{len(todo)}  {elapsed:.0f}s  {elapsed/idx:.2f}s/张", flush=True)

    # 按最终顺序输出，保证 keys 与 vecs 行对齐
    keys = [rel for rel, _m, _p in items if rel in existing_vecs]
    if not keys:
        print("没有可写入的向量", file=sys.stderr)
        return 1

    mat = np.stack([existing_vecs[k] for k in keys])
    meta_map = {}
    for abs_key, meta in photos.items():
        try:
            rel = str(Path(abs_key).relative_to(source))
        except ValueError:
            continue
        if rel not in existing_vecs:
            continue
        outputs = meta.get("outputs") or {}
        thumb = outputs.get("480", {}).get("path", "")
        default = outputs.get("1100", {}).get("path", "")
        date = (meta.get("taken_at") or "")[:10]
        desc = (meta.get("ai_description") or "").strip()
        meta_map[rel] = [thumb, default, desc, date, meta.get("slug") or ""]

    index = {
        "v": 1,
        "dim": DIM,
        "keys": keys,
        "vecs": base64.b64encode(mat.astype(np.int8).tobytes()).decode("ascii"),
        "meta": meta_map,
    }
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out_path)
    print(f"已写入 {out_path}：{len(keys)} 条，{out_path.stat().st_size/1e6:.2f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
