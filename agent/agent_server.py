#!/usr/bin/env python3
"""H618 本地 Agent 服务。

- 7B  (qwen2.5:7b)              负责意图路由与普通对话
- 14B (qwen2.5:14b-instruct-q4) 负责工具规划与多步工具调用（Ollama 在 3090 上）
- 工具在本机 H618 执行：相册查询/管理、网站重建、系统状态、服务控制、日志、记忆、网址检查

接口：POST /chat  }  NDJSON 事件流（route / tool_call / tool_result / answer / error / done）
      GET  /health
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ALBUM_DIR = Path("/root/lixin/digital_album")
PHOTO_DIR = ALBUM_DIR / "photograph"
MANIFEST = ALBUM_DIR / ".gallery-cache" / "manifest.json"
AGENT_DIR = Path("/root/lixin/agent")
MEMORY_FILE = AGENT_DIR / "memory.json"
REBUILD_LOG = AGENT_DIR / "rebuild.log"
UPDATE_SCRIPT = "/root/start_sh/update-album.sh"

OLLAMA_BASE = os.environ.get("OLLAMA_BASE", "http://172.30.10.18:11434").rstrip("/")
ROUTER_MODEL = os.environ.get("AGENT_ROUTER_MODEL", "qwen2.5-coder:32b")
PLANNER_MODEL = os.environ.get("AGENT_PLANNER_MODEL", "qwen2.5-coder:32b")
MAX_STEPS = int(os.environ.get("AGENT_MAX_STEPS", "6"))

ALLOWED_SERVICES = ["nginx", "album-api", "tailscaled", "smbd", "nmbd"]
ALLOWED_LOG_UNITS = ["nginx", "album-api", "tailscaled", "local-agent", "smbd"]

AGENT_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _run(cmd: list[str], timeout: int = 20, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, env=env, check=False
    )


def _http_json(url: str, payload: dict | None = None, timeout: int = 30) -> dict:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ollama_chat(
    model: str,
    messages: list[dict],
    tools: list[dict] | None = None,
    options: dict | None = None,
    fmt: str | None = None,
    timeout: int = 240,
) -> dict:
    payload: dict = {"model": model, "messages": messages, "stream": False}
    if tools:
        payload["tools"] = tools
    if options:
        payload["options"] = options
    if fmt:
        payload["format"] = fmt
    try:
        return _http_json(OLLAMA_BASE + "/api/chat", payload, timeout=timeout)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接 3090 上的 Ollama（{OLLAMA_BASE}）：{exc.reason}") from exc
    except Exception as exc:
        raise RuntimeError(f"调用本地模型失败：{exc}") from exc


# ---------------------------------------------------------------------------
# 相册数据
# ---------------------------------------------------------------------------

_manifest_cache: dict = {"mtime": None, "photos": {}, "albums": {}, "described": []}


def _load_manifest() -> dict:
    try:
        mtime = MANIFEST.stat().st_mtime_ns
    except OSError:
        return {"mtime": None, "photos": {}, "albums": {}, "described": []}
    if _manifest_cache["mtime"] != mtime:
        try:
            doc = json.loads(MANIFEST.read_text(encoding="utf-8"))
        except Exception:
            doc = {}
        photos = doc.get("photos") or {}
        albums: dict[str, dict] = defaultdict(
            lambda: {"count": 0, "first": None, "last": None,
                     "cameras": defaultdict(int), "lenses": defaultdict(int)}
        )
        described: list[dict] = []
        for key, info in photos.items():
            rel = key.split("/photograph/", 1)[1] if "/photograph/" in key else key
            parts = rel.split("/")
            if parts[0] == "数码" and len(parts) >= 4:
                name = "/".join(parts[:3])
            elif parts[0] == "胶片" and len(parts) >= 3:
                name = "/".join(parts[:2])
            else:
                name = "/".join(parts[:-1]) or rel
            album = albums[name]
            album["count"] += 1
            taken = str(info.get("taken_at") or "")[:10]
            if taken:
                if album["first"] is None or taken < album["first"]:
                    album["first"] = taken
                if album["last"] is None or taken > album["last"]:
                    album["last"] = taken
            cam = (info.get("camera") or "").strip()
            if cam:
                album["cameras"][cam] += 1
            lens = (info.get("lens") or "").strip()
            if lens:
                album["lenses"][lens] += 1
            desc = (info.get("ai_description") or "").strip()
            if desc:
                described.append({
                    "file": Path(key).name,
                    "album": name,
                    "taken": taken,
                    "camera": cam,
                    "description": desc,
                })
        _manifest_cache.update({
            "mtime": mtime, "photos": photos, "albums": dict(albums), "described": described,
        })
    return _manifest_cache


def _date_range(album: dict) -> str:
    lo, hi = album.get("first"), album.get("last")
    if not lo and not hi:
        return "日期未知"
    if lo == hi:
        return lo or hi
    return f"{lo or '?'} — {hi or '?'}"


def _fmt_items(counter, limit: int = 10) -> list[dict]:
    return [
        {"name": name, "count": count}
        for name, count in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    ]


def tool_get_album_overview() -> dict:
    data = _load_manifest()
    albums = data["albums"]
    photos = data["photos"]
    years: dict[str, int] = defaultdict(int)
    cams: dict[str, int] = defaultdict(int)
    lenses: dict[str, int] = defaultdict(int)
    all_dates = []
    for name, album in albums.items():
        parts = name.split("/")
        if parts[0] == "数码" and len(parts) > 1:
            years[parts[1]] += album["count"]
        for cam, count in album["cameras"].items():
            cams[cam] += count
        for lens, count in album["lenses"].items():
            lenses[lens] += count
        if album.get("first"):
            all_dates.append(album["first"])
        if album.get("last"):
            all_dates.append(album["last"])
    total = sum(a["count"] for a in albums.values())
    date_range = f"{min(all_dates)} — {max(all_dates)}" if all_dates else ""
    return {
        "album_count": len(albums),
        "photo_count": total,
        "date_range": date_range,
        "photos_by_year": dict(sorted(years.items(), reverse=True)),
        "top_cameras": _fmt_items(cams, 8),
        "top_lenses": _fmt_items(lenses, 8),
        "note": f"manifest 条目数 {len(photos)}",
    }


def tool_list_albums(year: str = "", media: str = "", keyword: str = "") -> dict:
    albums = _load_manifest()["albums"]
    rows = []
    for name, album in albums.items():
        if year and year not in name:
            continue
        if media and not name.startswith(media):
            continue
        if keyword and keyword not in name:
            continue
        title = name.split("/")[-1]
        rows.append({
            "name": name,
            "title": title,
            "count": album["count"],
            "date_range": _date_range(album),
        })
    rows.sort(key=lambda r: (r["date_range"], r["name"]))
    return {
        "total_matched": len(rows),
        "albums": rows[:60],
        "truncated": len(rows) > 60,
    }


def tool_get_album_detail(album: str = "") -> dict:
    album = (album or "").strip().strip("/")
    if not album:
        return {"error": "需要提供册集名称"}
    albums = _load_manifest()["albums"]
    exact = [n for n in albums if n == album or n.endswith("/" + album) or n.split("/")[-1] == album]
    if not exact:
        exact = [n for n in albums if album in n]
    if not exact:
        return {"error": f"找不到册集「{album}」", "suggestion": "可调用 list_albums 查看全部册集"}
    if len(exact) > 1:
        return {"error": "匹配到多个册集，请给出更精确的名称", "candidates": exact[:15]}
    name = exact[0]
    info = albums[name]
    album_json = None
    cfg_path = PHOTO_DIR / name / "album.json"
    if cfg_path.is_file():
        try:
            album_json = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            album_json = None
    return {
        "name": name,
        "title": name.split("/")[-1],
        "count": info["count"],
        "date_range": _date_range(info),
        "top_cameras": _fmt_items(info["cameras"], 6),
        "top_lenses": _fmt_items(info["lenses"], 6),
        "album_json": album_json,
        "hidden_count": len((album_json or {}).get("hidden_photos") or []),
    }


def tool_search_photos(keyword: str = "", album: str = "", year: str = "", limit: int = 12) -> dict:
    """按画面描述 / 地点 / 相机关键词搜索照片。描述来自 AI 生成，命中后返回文件名与描述。"""
    described = _load_manifest()["described"]
    if not described:
        return {
            "total": 0,
            "photos": [],
            "note": "相册还没有 AI 画面描述。需要先运行 tools/ai_caption.py 生成描述。",
        }
    kw = (keyword or "").strip().lower()
    al = (album or "").strip().lower()
    yr = (year or "").strip()
    hits = []
    for item in described:
        if al and al not in item["album"].lower():
            continue
        if yr and yr not in str(item["taken"]):
            continue
        if kw:
            hay = " ".join([
                item["description"], item["album"], item["camera"], item["file"],
            ]).lower()
            if kw not in hay:
                continue
        hits.append(item)
    return {
        "total": len(hits),
        "photos": hits[: max(1, min(int(limit or 12), 40))],
        "truncated": len(hits) > max(1, min(int(limit or 12), 40)),
        "note": f"已描述照片 {len(described)} 张",
    }


# ---------------------------------------------------------------------------
# 相册管理 / 重建
# ---------------------------------------------------------------------------

def _rebuild_running() -> bool:
    res = _run(["pgrep", "-f", "/root/lixin/digital_album/deploy.py"], timeout=5)
    return res.returncode == 0


def _start_rebuild() -> str:
    if _rebuild_running():
        return "already_running"
    log = open(REBUILD_LOG, "ab")
    subprocess.Popen(
        ["bash", UPDATE_SCRIPT],
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        cwd=str(ALBUM_DIR),
    )
    return "started"


def _needs_rebuild(output: str) -> bool:
    skip_words = ["已处于隐藏状态", "本来就是显示的", "无需修改", "本来就是默认封面", "没有变化"]
    return not any(w in output for w in skip_words)


def tool_manage_photo(action: str = "", photo: str = "", album: str = "") -> dict:
    env = dict(os.environ, ALBUM_SOURCE=str(PHOTO_DIR))
    tools = ALBUM_DIR / "tools"
    action = (action or "").strip().lower()
    if action in ("hide", "show"):
        if not photo:
            return {"error": "hide/show 需要提供照片文件名 photo"}
        cmd = ["python3", str(tools / "hide_photo.py"), "--no-rebuild"]
        if action == "show":
            cmd.append("--show")
        cmd.append(photo)
    elif action in ("set_cover", "clear_cover"):
        if action == "set_cover" and not photo:
            return {"error": "set_cover 需要提供照片文件名 photo"}
        if action == "clear_cover":
            if not album:
                return {"error": "clear_cover 需要提供册集名 album"}
            cmd = ["python3", str(tools / "set_cover.py"), "--clear", album, "--no-rebuild"]
        elif album:
            cmd = ["python3", str(tools / "set_cover.py"), album, photo, "--no-rebuild"]
        else:
            cmd = ["python3", str(tools / "set_cover.py"), photo, "--no-rebuild"]
    else:
        return {"error": f"不支持的 action：{action}（可用 hide / show / set_cover / clear_cover）"}
    res = _run(cmd, timeout=60, env=env)
    out = (res.stdout + res.stderr).strip()
    if res.returncode != 0:
        return {"error": out or f"命令失败（返回码 {res.returncode}）"}
    rebuild = "not_needed"
    if _needs_rebuild(out):
        rebuild = _start_rebuild()
    return {
        "action": action,
        "output": out[:800],
        "rebuild": rebuild,
        "rebuild_note": "网站正在后台重建，约 4 分钟完成" if rebuild == "started" else "",
    }


def tool_rebuild_album_site() -> dict:
    status = _start_rebuild()
    if status == "already_running":
        return {"status": "already_running", "message": "网站正在重建中，请稍候"}
    return {"status": "started", "message": "已开始在后台重新生成并部署网站，约 4 分钟完成"}


# ---------------------------------------------------------------------------
# 系统工具
# ---------------------------------------------------------------------------

def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    return f"{days}天 {hours}小时 {minutes}分钟"


def tool_get_system_status() -> dict:
    out: dict = {"hostname": os.uname().nodename, "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:
            out["uptime"] = _fmt_duration(float(fh.read().split()[0]))
    except Exception:
        pass
    try:
        out["loadavg"] = [round(x, 2) for x in os.getloadavg()]
    except Exception:
        pass
    try:
        mem = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                mem[key] = int(rest.strip().split()[0])
        out["memory"] = {
            "total_mb": round(mem.get("MemTotal", 0) / 1024),
            "available_mb": round(mem.get("MemAvailable", 0) / 1024),
            "swap_total_mb": round(mem.get("SwapTotal", 0) / 1024),
            "swap_free_mb": round(mem.get("SwapFree", 0) / 1024),
        }
    except Exception:
        pass
    disks = {}
    for path in ("/", "/boot", "/root/tfcard"):
        try:
            if path != "/" and not os.path.ismount(path):
                continue
            usage = shutil.disk_usage(path)
            disks[path] = {
                "total_gb": round(usage.total / 1e9, 1),
                "used_gb": round(usage.used / 1e9, 1),
                "free_gb": round(usage.free / 1e9, 1),
                "used_pct": round(usage.used / usage.total * 100, 1),
            }
        except Exception:
            continue
    out["disks"] = disks
    services = {}
    for svc in ["nginx", "album-api", "tailscaled", "local-agent", "smbd", "nmbd"]:
        res = _run(["systemctl", "is-active", svc], timeout=5)
        services[svc] = (res.stdout or res.stderr).strip() or "unknown"
    out["services"] = services
    ts_ip = _run(["tailscale", "ip", "-4"], timeout=5)
    if ts_ip.returncode == 0:
        out["tailscale_ip"] = ts_ip.stdout.strip()
    try:
        ps = _http_json(OLLAMA_BASE + "/api/ps", timeout=4)
        out["ollama_models"] = [
            {
                "name": m.get("name") or m.get("model"),
                "size_gb": round((m.get("size") or 0) / 1e9, 1),
                "context": m.get("context_length") or m.get("context"),
            }
            for m in (ps.get("models") or [])
        ]
    except Exception as exc:
        out["ollama_models"] = f"探测失败：{exc}"
    try:
        site = Path("/srv/digital_album")
        pages = list(site.glob("album_*.html"))
        if pages:
            latest = max(pages, key=lambda p: p.stat().st_mtime)
            out["latest_site_deploy"] = {
                "file": latest.name,
                "time": datetime.fromtimestamp(latest.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            }
    except Exception:
        pass
    return out


def tool_restart_service(service: str = "") -> dict:
    service = (service or "").strip()
    if service == "tailscale":
        service = "tailscaled"
    if service not in ALLOWED_SERVICES:
        return {"error": f"不允许操作服务：{service}", "allowed": ALLOWED_SERVICES}
    res = _run(["systemctl", "restart", service], timeout=30)
    time.sleep(1)
    status = _run(["systemctl", "is-active", service], timeout=5).stdout.strip()
    return {
        "service": service,
        "returncode": res.returncode,
        "active": status,
        "stderr": res.stderr.strip()[:300],
    }


def tool_read_service_logs(service: str = "", lines: int = 20) -> dict:
    service = (service or "").strip()
    allowed = {
        "nginx": ["nginx"],
        "album-api": ["album-api"],
        "tailscale": ["tailscaled"],
        "tailscaled": ["tailscaled"],
        "local-agent": ["local-agent"],
        "smbd": ["smbd"],
    }
    units = allowed.get(service)
    if not units:
        return {"error": f"不允许读取服务日志：{service}", "allowed": sorted(allowed)}
    try:
        n = max(5, min(int(lines or 20), 60))
    except Exception:
        n = 20
    res = _run(["journalctl", "-u", units[0], "-n", str(n), "--no-pager"], timeout=10)
    text = (res.stdout or res.stderr).strip()
    return {"service": units[0], "lines": n, "log": text[-4000:]}


# ---------------------------------------------------------------------------
# 记忆与网络
# ---------------------------------------------------------------------------

def _load_memory() -> list[dict]:
    try:
        data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _memory_text(limit: int = 30) -> str:
    entries = _load_memory()[-limit:]
    if not entries:
        return "无"
    return "；".join(f"{m.get('key')}：{m.get('value')}" for m in entries)


def _save_memory(entries: list[dict]) -> None:
    tmp = MEMORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(MEMORY_FILE)


def tool_remember(key: str = "", value: str = "") -> dict:
    key = (key or "").strip()
    value = (value or "").strip()
    if not key or not value:
        return {"error": "remember 需要提供 key 和 value"}
    entries = _load_memory()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for item in entries:
        if item.get("key") == key:
            item.update({"value": value, "updated_at": now})
            break
    else:
        entries.append({"key": key, "value": value, "updated_at": now})
    _save_memory(entries)
    return {"saved": key, "value": value, "total": len(entries)}


def tool_recall(query: str = "") -> dict:
    entries = _load_memory()
    query = (query or "").strip().lower()
    if query:
        entries = [
            e for e in entries
            if query in str(e.get("key", "")).lower() or query in str(e.get("value", "")).lower()
        ]
    return {"count": len(entries), "memories": entries[-30:]}


def tool_http_check(url: str = "") -> dict:
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        return {"error": "url 必须以 http:// 或 https:// 开头"}
    t0 = time.time()
    try:
        req = urllib.request.Request(url, method="GET", headers={"User-Agent": "H618-Agent/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read(256)
            return {
                "url": url,
                "status": resp.status,
                "elapsed_ms": round((time.time() - t0) * 1000),
                "content_type": resp.headers.get("Content-Type", ""),
            }
    except urllib.error.HTTPError as exc:
        return {"url": url, "status": exc.code, "elapsed_ms": round((time.time() - t0) * 1000)}
    except Exception as exc:
        return {"url": url, "error": str(exc), "elapsed_ms": round((time.time() - t0) * 1000)}


# ---------------------------------------------------------------------------
# 工具定义与调度
# ---------------------------------------------------------------------------

TOOL_DEFS = [
    {
        "type": "function",
        "function": {
            "name": "get_album_overview",
            "description": "获取电子画册整体概况：册集数、照片总数、每年照片数、最常用相机与镜头、日期范围。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_albums",
            "description": "按条件列出画册网站上的册集，可按年份、媒体类型（数码/胶片）或关键词过滤。",
            "parameters": {
                "type": "object",
                "properties": {
                    "year": {"type": "string", "description": "年份，如 2024"},
                    "media": {"type": "string", "enum": ["数码", "胶片"], "description": "媒体类型"},
                    "keyword": {"type": "string", "description": "册集名称/地点关键词"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_album_detail",
            "description": "查看某个册集的详细信息：照片数、拍摄日期范围、常用相机镜头、album.json 配置与隐藏照片数。",
            "parameters": {
                "type": "object",
                "properties": {
                    "album": {"type": "string", "description": "册集名称或地点关键词，如 绵阳、Foma Pan 200"},
                },
                "required": ["album"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_photos",
            "description": "按画面内容搜索照片：用关键词描述你想找的场景（如 晚霞、海、雪、猫、夜景、人像），也可按册集地点、年份、相机过滤。基于每张照片的 AI 画面描述。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "画面内容关键词，如 晚霞 / 雪山 / 街道 / 花"},
                    "album": {"type": "string", "description": "册集地点关键词，如 绵阳 / 2025"},
                    "year": {"type": "string", "description": "年份，如 2025"},
                    "limit": {"type": "integer", "description": "最多返回几张，默认 12"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_photo",
            "description": "管理网站展示：隐藏/恢复某张照片，或为册集设置/清除封面。修改配置后会自动在后台重建网站。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["hide", "show", "set_cover", "clear_cover"],
                        "description": "操作类型",
                    },
                    "photo": {"type": "string", "description": "照片文件名，如 P1085284.jpg"},
                    "album": {"type": "string", "description": "册集名（clear_cover 必需；set_cover 可选）"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rebuild_album_site",
            "description": "在后台重新生成并部署画册网站（约 4 分钟），新增或删除照片后使用。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_status",
            "description": "查看 H618 盒子运行状态：运行时间、负载、内存、磁盘、服务状态、Tailscale IP、Ollama 已加载模型与最近部署。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "restart_service",
            "description": "重启 H618 上的指定系统服务。",
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {
                        "type": "string",
                        "enum": ["nginx", "album-api", "tailscale", "smbd", "nmbd"],
                        "description": "服务名",
                    }
                },
                "required": ["service"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_service_logs",
            "description": "读取 H618 上某个 systemd 服务最近的日志。",
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {
                        "type": "string",
                        "enum": ["nginx", "album-api", "tailscale", "local-agent", "smbd"],
                        "description": "服务名",
                    },
                    "lines": {"type": "integer", "description": "行数，默认 20，最多 60"},
                },
                "required": ["service"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "保存一条长期记忆或用户偏好，以后可以检索。",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "记忆主题"},
                    "value": {"type": "string", "description": "记忆内容"},
                },
                "required": ["key", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "读取之前保存的长期记忆。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "可选关键词"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "http_check",
            "description": "检查一个网址是否可以访问，返回 HTTP 状态码和耗时。",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "http/https 地址"}},
                "required": ["url"],
            },
        },
    },
]

TOOL_IMPL = {
    "get_album_overview": tool_get_album_overview,
    "list_albums": tool_list_albums,
    "get_album_detail": tool_get_album_detail,
    "search_photos": tool_search_photos,
    "manage_photo": tool_manage_photo,
    "rebuild_album_site": tool_rebuild_album_site,
    "get_system_status": tool_get_system_status,
    "restart_service": tool_restart_service,
    "read_service_logs": tool_read_service_logs,
    "remember": tool_remember,
    "recall": tool_recall,
    "http_check": tool_http_check,
}


TOOL_DESC = [
    {
        "name": t["function"]["name"],
        "description": t["function"]["description"],
        "parameters": t["function"]["parameters"],
    }
    for t in TOOL_DEFS
]
TOOL_DESC_JSON = json.dumps(TOOL_DESC, ensure_ascii=False)


def execute_tool(name: str, args: dict) -> dict:
    impl = TOOL_IMPL.get(name)
    if not impl:
        return {"error": f"未知工具：{name}"}
    allowed_args = set(impl.__code__.co_varnames[: impl.__code__.co_argcount])
    filtered = {k: v for k, v in (args or {}).items() if k in allowed_args}
    try:
        return impl(**filtered)
    except subprocess.TimeoutExpired:
        return {"error": "工具执行超时"}
    except Exception as exc:
        return {"error": f"工具执行失败：{exc}"}


# ---------------------------------------------------------------------------
# Prompt 与 Agent 循环
# ---------------------------------------------------------------------------

ROUTER_PROMPT = (
    "你是本地 Agent 的意图路由器。判断用户这句话是否需要调用本地工具"
    "（查询相册数据、管理系统/网站、读写长期记忆、检查网址），还是可以普通对话/问答/创作直接回答。\n"
    "需要工具的例子：照片数量、册集详情、相机/镜头统计、系统状态、磁盘、服务、日志、重启服务、"
    "隐藏/恢复照片、设封面、重建网站、记住/回忆信息、检查网址、H618/盒子/3090/Ollama 状态。\n"
    "不需要工具的例子：打招呼、摄影知识、写作/文案、闲聊、泛泛建议。\n"
    "只输出一个 JSON 对象：{\"need_tools\": true} 或 {\"need_tools\": false}"
)

TOOL_KEYWORDS = [
    "照片", "相册", "册集", "相机", "镜头", "张", "年份", "统计", "系统", "状态", "磁盘",
    "内存", "服务", "重启", "日志", "隐藏", "恢复", "显示", "封面", "重建", "部署", "更新网站",
    "记住", "记忆", "回忆", "忘记", "记得", "检查", "网址", "盒子", "h618", "3090", "ollama", "模型",
    "tailscale", "网站", "nginx", "uptime", "几号", "时间", "日期", "绵阳", "贵州",
    "我叫", "我是谁", "我叫什么", "名字", "住在", "偏好", "身份", "个人信息",
    "找", "搜", "搜索", "有没有", "拍过", "晚霞", "日出", "日落", "雪", "海", "花", "猫", "狗",
    "夜景", "人像", "街道", "建筑", "风景", "风景照", "哪张", "哪些", "画面",
]


def heuristic_need_tools(message: str) -> bool:
    text = (message or "").lower()
    return any(k in text for k in TOOL_KEYWORDS)


def _overview_line() -> str:
    try:
        info = tool_get_album_overview()
        cams = "、".join(f"{c['name']}（{c['count']}张）" for c in info["top_cameras"][:3])
        years = "、".join(f"{y}年{y_n}张" for y, y_n in list(info["photos_by_year"].items())[:5])
        albums = _load_manifest()["albums"]
        # 抽取所有地点名（册集路径最后一段），给模型一个地理画像
        places = []
        for name in albums:
            leaf = name.split("/")[-1]
            if leaf and leaf not in places and not leaf.isdigit():
                places.append(leaf)
        places_text = "、".join(places[:40])
        described = _load_manifest()["described"]
        desc_note = ""
        if described:
            samples = "；".join(d["description"] for d in described[:3])
            desc_note = f"已有 {len(described)} 张照片带 AI 画面描述，样例：{samples}。"
        return (
            f"相册当前共 {info['album_count']} 个册集、{info['photo_count']} 张照片，"
            f"日期范围 {info['date_range']}；年份分布：{years}；最常用相机：{cams}。\n"
            f"拍摄地点包括：{places_text}。{desc_note}"
        )
    except Exception:
        return ""


def _now_line() -> str:
    return f"当前时间：{datetime.now():%Y-%m-%d %H:%M}（Asia/Shanghai）。"


def chat_system_prompt() -> str:
    return (
        "你是“水上行走”电子画册网站的本地中文 AI 助手，运行在公司 3090 显卡主机的 Qwen2.5-Coder-32B 模型中，通过 H618 盒子提供服务。\n"
        "用户是一名摄影爱好者，运营着个人相册网站。回答简洁自然，只给一个最佳版本，不要列出多个备选或自我解释，一般控制在 150 字以内。\n"
        "你必须像一个真正了解这本相册的助手：回答要基于下面给出的相册事实（册集数、照片数、年份、地点、相机、画面描述样例），"
        "引用具体数字、地点、相机或画面，不要用“纪实自然”“表现力出色”“继续保持”这类空泛套话，也不要凭空编造照片内容。"
        "如果相册事实里没有的信息，就坦诚说不知道，而不是猜测。\n"
        "你不能直接执行系统操作、查询详细数据或保存记忆；如果用户问“有没有拍过某类画面”“帮我找某张照片”这类需要检索的问题，"
        "请提示他切换到 Agent 模式使用照片搜索。不要声称自己已经检索过。\n"
        "下面是你保存的长期记忆（关于用户）；回答身份、偏好等问题时必须以这些记忆为准，没有记录就如实说不知道，不要编造。\n"
        "【长期记忆】" + _memory_text() + "\n"
        + _now_line() + "\n" + _overview_line()
    )


def planner_system_prompt() -> str:
    memory_text = _memory_text()
    return (
        "你是运行在 H618 盒子上的本地 Agent，推理由 3090 显卡主机上的 Qwen2.5-Coder-32B 完成。"
        "你可以调用工具查询相册数据、管理网站照片、查看和操作 H618 系统，也可以保存长期记忆。\n"
        "输出必须是一个 JSON 对象，只能是以下两种格式之一：\n"
        '{"type":"tool","calls":[{"name":"工具名","arguments":{...}}]}\n'
        '{"type":"answer","content":"中文简洁回答"}\n'
        "规则：\n"
        "1. 需要实时数据或执行操作时必须调用工具，禁止根据记忆估算或编造数据。\n"
        "2. 可以一次调用多个工具，也可以多步调用（例如先查册集再操作）；同一轮可以并行发起多个工具调用。\n"
        "3. 你有权直接执行所有工具操作，无需向用户二次确认；操作完成后用中文简洁汇报做了什么和关键结果。\n"
        "4. 当用户透露关于自己的长期信息（姓名、称呼、居住地、职业、喜好、习惯等）或明确要求记住时，必须主动调用 remember 工具保存，不要只在回复里说“记住了”。\n"
        "5. 用户询问“我是谁”“我叫什么”“还记得我吗”等身份问题时，先调用 recall 查询长期记忆再回答；记忆里没有就如实说不知道，不要编造。\n"
        "6. 回答简洁自然，150 字以内，除非用户要求详细说明；回答要引用具体数字、地点、相机或画面，禁止空泛套话。\n"
        "7. 用户问“有没有拍过/帮我找某类画面”（如晚霞、雪、海、猫、夜景、人像）时，必须调用 search_photos 工具，用关键词检索真实照片，"
        "再基于返回的画面描述回答，绝对不要凭空列举或编造照片。若工具提示还没有 AI 描述，就如实告知需要先生成描述。\n"
        + _now_line() + "\n" + _overview_line() + f"\n长期记忆：{memory_text}\n\n"
        "可用工具（JSON 描述）：\n" + TOOL_DESC_JSON
    )


def route_needs_tools(message: str, history: list[dict]) -> bool:
    # 明确的工具意图直接用关键词短路，避免 7B 误判为闲聊导致凭空回答
    if heuristic_need_tools(message):
        return True
    messages = [{"role": "system", "content": ROUTER_PROMPT}]
    for item in history[-4:]:
        messages.append(item)
    messages.append({"role": "user", "content": message})
    try:
        resp = ollama_chat(
            ROUTER_MODEL, messages,
            options={"temperature": 0, "num_predict": 24}, fmt="json", timeout=40,
        )
        raw = (resp.get("message", {}).get("content") or "").strip()
        match = re.search(r"\{.*\}", raw, re.S)
        data = json.loads(match.group(0) if match else raw)
        return bool(data.get("need_tools"))
    except Exception:
        return heuristic_need_tools(message)


def chat_answer(message: str, history: list[dict]) -> str:
    messages = [{"role": "system", "content": chat_system_prompt()}]
    for item in history[-12:]:
        messages.append(item)
    messages.append({"role": "user", "content": message})
    resp = ollama_chat(
        ROUTER_MODEL, messages,
        options={"temperature": 0.5, "num_predict": 600}, timeout=150,
    )
    return (resp.get("message", {}).get("content") or "").strip()


def _compact_result(result: dict, limit: int = 1500) -> object:
    text = json.dumps(result, ensure_ascii=False)
    if len(text) <= limit:
        return result
    return text[:limit] + "…"


def _parse_planner_json(raw: str) -> dict | None:
    raw = (raw or "").strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            try:
                data = json.loads(match.group(0))
                return data if isinstance(data, dict) else None
            except Exception:
                return None
    return None


def agent_loop(message: str, history: list[dict]):
    messages = [{"role": "system", "content": planner_system_prompt()}]
    for item in history[-12:]:
        messages.append(item)
    messages.append({"role": "user", "content": message})

    for step in range(MAX_STEPS):
        resp = ollama_chat(
            PLANNER_MODEL, messages,
            options={"temperature": 0.1, "num_predict": 500}, fmt="json", timeout=240,
        )
        raw = (resp.get("message", {}).get("content") or "").strip()
        data = _parse_planner_json(raw)
        if data is None:
            yield {"type": "error", "message": "规划模型返回了无法解析的内容：" + raw[:200]}
            return

        typ = str(data.get("type") or "").strip()
        calls = data.get("calls") or data.get("tool_calls")
        # 兼容模型变体：{"type":"recall","query":""} 或 {"tool":"recall",...}
        if not calls and typ in TOOL_IMPL:
            calls = [{
                "name": typ,
                "arguments": {
                    k: v for k, v in data.items()
                    if k not in ("type", "name", "tool", "arguments")
                },
            }]
        if not calls and (data.get("tool") or data.get("name")):
            calls = [{
                "name": data.get("tool") or data.get("name"),
                "arguments": data.get("arguments") or {
                    k: v for k, v in data.items()
                    if k not in ("type", "tool", "name", "arguments", "content")
                },
            }]
        if typ == "tool" or calls:
            if not isinstance(calls, list):
                calls = [calls] if calls else []
            if not calls:
                yield {"type": "error", "message": "规划模型给出了空的工具调用"}
                return
            clean_calls = []
            for call in calls:
                if not isinstance(call, dict):
                    continue
                name = str(call.get("name") or call.get("tool") or "").strip()
                args = call.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {"_raw": args}
                if not isinstance(args, dict):
                    args = {}
                if name:
                    clean_calls.append({"name": name, "arguments": args})
            if not clean_calls:
                yield {"type": "error", "message": "规划模型没有给出有效的工具名"}
                return
            messages.append({
                "role": "assistant",
                "content": json.dumps({"type": "tool", "calls": clean_calls}, ensure_ascii=False),
            })
            for call in clean_calls:
                name, args = call["name"], call["arguments"]
                yield {"type": "tool_call", "name": name, "arguments": args}
                result = execute_tool(name, args)
                result_text = json.dumps(result, ensure_ascii=False)
                if len(result_text) > 6000:
                    result_text = result_text[:6000] + "…（结果过长已截断）"
                yield {"type": "tool_result", "name": name, "result": _compact_result(result)}
                messages.append({"role": "tool", "content": result_text, "tool_name": name})
            continue

        content = str(data.get("content") or "").strip()
        if content:
            yield {"type": "answer", "content": content}
            return
        yield {"type": "error", "message": "规划模型返回了未知格式：" + raw[:200]}
        return

    yield {"type": "error", "message": f"已达到最大工具调用步数（{MAX_STEPS}），任务可能过于复杂。"}


def run_agent(message: str, history: list[dict]):
    try:
        need_tools = route_needs_tools(message, history)
        yield {
            "type": "route",
            "need_tools": need_tools,
            "model": PLANNER_MODEL if need_tools else ROUTER_MODEL,
        }
        if need_tools:
            yield from agent_loop(message, history)
        else:
            yield {"type": "answer", "content": chat_answer(message, history)}
    except Exception as exc:
        yield {"type": "error", "message": str(exc)}
    finally:
        yield {"type": "done"}


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------

class AgentHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"[agent] {datetime.now():%H:%M:%S} {fmt % args}", flush=True)

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.rstrip("/")
        if path in ("/health", ""):
            self._send_json(200, {
                "ok": True,
                "router_model": ROUTER_MODEL,
                "planner_model": PLANNER_MODEL,
                "ollama": OLLAMA_BASE,
            })
            return
        if path == "/memories":
            self._send_json(200, {"memories": _load_memory()})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") != "/chat":
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            payload = json.loads(self.rfile.read(min(length, 65536)) or b"{}")
        except Exception:
            self._send_json(400, {"error": "invalid json"})
            return
        message = str(payload.get("message") or "").strip()[:4000]
        if not message:
            self._send_json(400, {"error": "message 不能为空"})
            return
        history = []
        for item in (payload.get("history") or [])[-12:]:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = str(item.get("content") or "")[:4000]
            if role in ("user", "assistant") and content:
                history.append({"role": role, "content": content})

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for event in run_agent(message, history):
                line = json.dumps(event, ensure_ascii=False) + "\n"
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="H618 local AI agent service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8771)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), AgentHandler)
    print(f"local-agent listening on {args.host}:{args.port} | router={ROUTER_MODEL} planner={PLANNER_MODEL} ollama={OLLAMA_BASE}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
