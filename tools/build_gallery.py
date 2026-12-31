#!/usr/bin/env python3
"""
水上行走 · NAS 照片自动排版

把一个照片目录扫描成静态画册页面：

    photos/
      2026-冬-长白山/          <- 顶层文件夹 = 一册
        01-初雪/               <- 子文件夹 = 一章
          DSC_0001.NEF
          DSC_0002.NEF
        02-冻海/
          ...
      2025-秋-平潭/
        ...

运行：

    python3 tools/build_gallery.py --source /mnt/nas/photos

生成：

    gallery.html               # 相册目录
    gallery-<slug>.html        # 每册一个页面
    assets/generated/<slug>/   # 自动压缩后的图片

只依赖 Pillow。RAW 文件需要系统里有 exiftool；HEIC 需要 pillow-heif。

设计原则：
- 不修改原片，原片目录只读。
- 输出图片会去掉 EXIF/GPS，避免把家庭位置带到公网。
- 页面沿用现有画册的 CSS 和交互，不引入前端框架。
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

try:
    from PIL import Image, ImageOps
except ImportError:
    sys.exit("缺少 Pillow。请先运行：python3 -m pip install --user Pillow")

# 本地照片，允许超大图；不要把这个值用在不可信的上传文件上。
Image.MAX_IMAGE_PIXELS = None

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT
DEFAULT_CACHE = ROOT / ".gallery-cache" / "manifest.json"
DEFAULT_MISSING_CAMERA = "Olympus OM1 50 1.8"
FILM_CAMERA = DEFAULT_MISSING_CAMERA
# 胶片扫描仪/冲印设备会写进 EXIF 的 Model，不应作为拍摄相机显示
SCANNER_CAMERA_HINTS = (
    "sp-3000", "fuji photo film", "noritsu koki", "frontier",
    "scanner", "canoscan", "coolscan", "plustek", "epson scan",
)


def is_scanner_camera(camera: str) -> bool:
    s = (camera or "").lower()
    return any(hint in s for hint in SCANNER_CAMERA_HINTS)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import book_photos  # noqa: E402
import city_coords  # noqa: E402

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp",
}
RAW_EXTS = {
    ".nef", ".nrw", ".cr2", ".cr3", ".arw", ".srf", ".sr2",
    ".raf", ".orf", ".rw2", ".dng", ".pef", ".srw", ".raw",
}
HEIC_EXTS = {".heic", ".heif"}
SKIP_DIRS = {
    ".git", ".svn", "__MACOSX", "@eaDir", "#recycle",
    ".thumbnails", "thumbnails", ".gallery-cache",
}


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class Photo:
    source: Path
    rel_source: str
    digest: str
    width: int
    height: int
    taken_at: datetime | None
    camera: str = ""
    lens: str = ""
    exposure: str = ""
    aperture: str = ""
    iso: str = ""
    focal: str = ""
    caption: str = ""
    location: str = ""
    ai_description: str = ""
    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def default(self) -> dict[str, Any]:
        return self.outputs.get("1100") or self.outputs["1800"]

    @property
    def large(self) -> dict[str, Any]:
        return self.outputs["1800"]

    @property
    def date_label(self) -> str:
        return self.taken_at.strftime("%Y.%m.%d") if self.taken_at else ""


@dataclass
class Chapter:
    title: str
    en: str
    intro: str
    quote: str
    quote_cite: str
    photos: list[Photo]
    is_tag: bool = False


@dataclass
class Album:
    source: Path
    rel: str
    title: str
    subtitle: str
    slug: str
    year: str
    location: str
    prologue: str
    signature: str
    description: str
    chapters: list[Chapter]
    cover: Photo
    config: dict[str, Any]

    @property
    def photos(self) -> list[Photo]:
        seen: set[str] = set()
        result: list[Photo] = []
        for chapter in self.chapters:
            for photo in chapter.photos:
                if photo.digest in seen:
                    continue
                seen.add(photo.digest)
                result.append(photo)
        return result

    @property
    def count(self) -> int:
        return len(self.photos)

    @property
    def pages(self) -> int:
        return max(8, self.count * 2 + 4)

    @property
    def reading_minutes(self) -> int:
        return max(1, round(self.count * 0.12))

    @property
    def date_range(self) -> str:
        dates = [p.taken_at for p in self.photos if p.taken_at]
        if not dates:
            return ""
        lo, hi = min(dates), max(dates)
        if lo.date() == hi.date():
            return lo.strftime("%Y.%m.%d")
        if lo.year == hi.year:
            return f"{lo:%Y.%m.%d} — {hi:%m.%d}"
        return f"{lo:%Y.%m.%d} — {hi:%Y.%m.%d}"

    @property
    def page_name(self) -> str:
        return f"gallery-{self.slug}.html"


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def log(msg: str) -> None:
    print(f"  {msg}")


def die(msg: str) -> None:
    sys.exit(f"错误：{msg}")


def e(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def natural_key(value: str) -> list[Any]:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", value)
    ]


def slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-").lower()
    return slug


def stable_slug(rel: str) -> str:
    slug = slugify(rel)
    digest = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:8]
    # 纯数字（例如文件夹名里的年份）不适合当 slug，用稳定短哈希代替。
    if len(slug) >= 3 and re.search(r"[a-z]", slug):
        return slug[:60].strip("-")
    return f"album-{digest}"


def clean_segment(value: str) -> str:
    value = re.sub(r"[_-]+", " ", value).strip()
    value = re.sub(r"\s+", " ", value)
    return value


def display_title(rel: Path, depth: int) -> str:
    parts = list(rel.parts)
    if not parts:
        return "未命名册集"
    # 年份已作为分组显示，标题只保留最后一级地点，避免「年份 · 城市」重复。
    return clean_segment(parts[-1])


def find_years(value: str) -> list[str]:
    return re.findall(r"(?:19|20)\d{2}", value)


def derive_year(rel: Path, photos: list[Photo]) -> str:
    years = sorted(set(find_years(str(rel))))
    if years:
        if len(years) == 1:
            return years[0]
        return f"{years[0]}—{years[-1]}"
    dates = [p.taken_at for p in photos if p.taken_at]
    if dates:
        ys = sorted({d.year for d in dates})
        return str(ys[0]) if len(ys) == 1 else f"{ys[0]}—{ys[-1]}"
    return ""


def derive_location(rel: Path) -> str:
    segments = [clean_segment(p) for p in rel.parts]
    candidates = [p for p in segments if not re.fullmatch(r"(?:19|20)\d{2}(?:[—\-](?:19|20)\d{2})?", p)]
    if candidates:
        return candidates[-1]
    return clean_segment(rel.name)


def sha1_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    text = str(value).strip().replace("\x00", "")
    if not text:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "ignore").strip("\x00 ")
    return str(value).strip("\x00 ")


def as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def fmt_exposure(value: Any) -> str:
    number = as_float(value)
    if not number or number <= 0:
        return ""
    if number < 1:
        return f"1/{round(1 / number)}s"
    return f"{number:g}s"


def fmt_aperture(value: Any) -> str:
    number = as_float(value)
    return f"f/{number:g}" if number else ""


def fmt_focal(value: Any) -> str:
    number = as_float(value)
    return f"{number:g}mm" if number else ""


def fmt_iso(value: Any) -> str:
    if isinstance(value, (list, tuple)) and value:
        value = value[0]
    number = as_float(value)
    return f"ISO {number:g}" if number else ""


def read_exif(im: Image.Image) -> dict[str, Any]:
    exif = im.getexif()
    sub: dict[int, Any] = {}
    try:
        sub = exif.get_ifd(0x8769) or {}
    except Exception:
        sub = {}

    def pick(tag: int, default: Any = None) -> Any:
        if tag in sub:
            return sub.get(tag)
        return exif.get(tag, default)

    make = as_text(pick(271))
    model = as_text(pick(272))
    # 微信导出的手机原图可能清掉 Make/Model，小米私有标签 39424 仍保留机型。
    private_model = as_text(pick(39424))
    if not make and not model and private_model:
        make = private_model.split()[0]
        model = private_model
    make = re.sub(
        r"\s*(?:CORPORATION|CO\.?,?\s*LTD\.?|INC\.?|IMAGING)\s*$",
        "",
        make,
        flags=re.IGNORECASE,
    ).strip()
    if model.lower().startswith(make.lower()) or not make:
        camera = model
    elif model:
        camera = f"{make} {model}"
    else:
        camera = make
    camera = re.sub(r"\s+", " ", camera).strip()

    taken = (
        parse_datetime(pick(36867))
        or parse_datetime(pick(36868))
        or parse_datetime(pick(306))
    )

    return {
        "taken_at": taken,
        "camera": camera,
        "lens": as_text(pick(42036)),
        "exposure": fmt_exposure(pick(33434)),
        "aperture": fmt_aperture(pick(33437)),
        "iso": fmt_iso(pick(34855)),
        "focal": fmt_focal(pick(37386)),
    }


def to_rgb(im: Image.Image) -> Image.Image:
    if im.mode == "RGB":
        return im
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return im.convert("RGB")


def open_image(path: Path) -> Image.Image:
    ext = path.suffix.lower()
    if ext in HEIC_EXTS:
        try:
            import pillow_heif  # type: ignore
        except ImportError:
            raise RuntimeError(
                "HEIC 需要 pillow-heif：python3 -m pip install --user pillow-heif"
            )
        pillow_heif.register_heif_opener()

    if ext in RAW_EXTS:
        return open_raw_preview(path)

    return Image.open(path)


def open_raw_preview(path: Path) -> Image.Image:
    exiftool = shutil.which("exiftool")
    if not exiftool:
        raise RuntimeError(
            "RAW 文件需要 exiftool：sudo apt install -y libimage-exiftool-perl"
        )

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        for tag in ("PreviewImage", "JpgFromRaw", "ThumbnailImage"):
            with tmp_path.open("wb") as out:
                result = subprocess.run(
                    [exiftool, "-b", f"-{tag}", str(path)],
                    stdout=out,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            if result.returncode == 0 and tmp_path.stat().st_size > 1024:
                image = Image.open(tmp_path)
                image.load()
                return image.copy()
        raise RuntimeError("无法从 RAW 中提取预览图")
    finally:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        log(f"跳过无法解析的 {path.name}：{exc}")
        return {}


# ---------------------------------------------------------------------------
# 扫描与图片处理
# ---------------------------------------------------------------------------

def iter_images(directory: Path) -> Iterable[Path]:
    for path in sorted(directory.rglob("*"), key=lambda p: natural_key(str(p))):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if "assets" in path.parts and "generated" in path.parts:
            continue
        if path.name.startswith("."):
            continue
        if path.suffix.lower() in IMAGE_EXTS | RAW_EXTS | HEIC_EXTS:
            yield path


def find_empty_year_dirs(source: Path) -> list[str]:
    """数码/ 下已创建但还没有任何照片的年份目录。"""
    digital = source / "数码"
    if not digital.is_dir():
        return []
    years: list[str] = []
    for p in sorted(digital.iterdir(), key=lambda x: natural_key(x.name), reverse=True):
        if not p.is_dir() or not re.fullmatch(r"\d{4}", p.name):
            continue
        if not any(iter_images(p)):
            years.append(p.name)
    return years


def find_album_roots(source: Path, depth: int) -> list[Path]:
    if depth == 0:
        return [source] if any(iter_images(source)) else []
    roots: list[Path] = []
    film_roots: set[Path] = set()
    for path in sorted(source.rglob("*"), key=lambda p: natural_key(str(p))):
        if not path.is_dir() or any(part in SKIP_DIRS for part in path.parts):
            continue
        rel = path.relative_to(source)
        # 胶片以“胶片/型号/日期”为结构：型号作为册集，日期作为章节。
        if depth >= 2 and rel.parts and rel.parts[0] == "胶片":
            if len(rel.parts) >= 2 and len(rel.parts) in (depth, depth - 1):
                if any(iter_images(path)):
                    film_roots.add(path.parent if len(rel.parts) == depth else path)
            continue
        if len(rel.parts) == depth and any(iter_images(path)):
            roots.append(path)
    roots.extend(sorted(film_roots, key=lambda p: natural_key(str(p))))
    return roots


def photo_output_dir(output_root: Path, album_slug: str) -> Path:
    return output_root / "assets" / "generated" / album_slug


def process_photo(
    source: Path,
    output_root: Path,
    image_path: Path,
    output_dir: Path,
    slug: str,
    cache: dict[str, Any],
    options_key: str,
    max_edge: int,
    quality: int,
    force: bool,
    processed: set[str] | None = None,
) -> tuple[Photo | None, bool]:
    """返回 (Photo, 是否使用了缓存)。无法处理的图片返回 (None, False)。

    processed 收集本次真正处理过的照片路径：内容重复被去重跳过的照片
    也要登记进来，否则它们的缓存条目会在收尾时被过滤掉，
    下次重建又要把这些照片全部重新缩放编码一遍。
    """
    try:
        stat = image_path.stat()
    except OSError:
        return None, False

    cache_key = str(image_path.resolve())
    if processed is not None:
        processed.add(cache_key)
    cached = cache.get(cache_key)
    if (
        not force
        and cached
        and cached.get("options_key") == options_key
        and cached.get("slug") == slug
        and cached.get("mtime_ns") == stat.st_mtime_ns
        and cached.get("size") == stat.st_size
        and cached.get("outputs")
        and all((output_root / item["path"]).exists() for item in cached["outputs"].values())
    ):
        # 旧缓存里未识别到相机时补读一次 EXIF，只更新元数据不重做缩略图。
        if not cached.get("camera") and not cached.get("camera_checked"):
            try:
                with open_image(image_path) as opened:
                    refreshed = read_exif(opened)
                for field in ("camera", "lens", "exposure", "aperture", "iso", "focal"):
                    value = refreshed.get(field, "")
                    if value:
                        cached[field] = value
            except Exception:
                pass
            cached["camera_checked"] = True
        photo = Photo(
            source=image_path,
            rel_source=str(image_path.relative_to(source)),
            digest=cached["digest"],
            width=cached["width"],
            height=cached["height"],
            taken_at=datetime.fromisoformat(cached["taken_at"]) if cached.get("taken_at") else None,
            camera=cached.get("camera", ""),
            lens=cached.get("lens", ""),
            exposure=cached.get("exposure", ""),
            aperture=cached.get("aperture", ""),
            iso=cached.get("iso", ""),
            focal=cached.get("focal", ""),
            ai_description=cached.get("ai_description", ""),
            outputs=cached["outputs"],
        )
        return photo, True

    try:
        digest = sha1_file(image_path)
        with open_image(image_path) as opened:
            original_mode = opened.mode
            icc_profile = opened.info.get("icc_profile")
            im = ImageOps.exif_transpose(opened)
            metadata = read_exif(opened)
            if metadata["taken_at"] is None:
                metadata["taken_at"] = datetime.fromtimestamp(stat.st_mtime)
            im = to_rgb(im)
            # CMYK / 灰度转换后的 ICC 不再适用，避免浏览器按错误色彩空间解释。
            if original_mode not in ("RGB", "L"):
                icc_profile = None
            original_w, original_h = im.size

            base = im.copy()
            base.thumbnail((max_edge, max_edge), Image.LANCZOS)

            outputs: dict[str, dict[str, Any]] = {}
            current = base
            for edge in (1800, 1100, 480):
                if edge != max_edge and current.width > edge and current.height > edge:
                    current = current.copy()
                    current.thumbnail((edge, edge), Image.LANCZOS)
                elif edge == max_edge:
                    current = base
                else:
                    current = current.copy()
                    current.thumbnail((edge, edge), Image.LANCZOS)

                filename = f"{digest[:12]}-{edge}.jpg"
                out_path = output_dir / filename
                out_path.parent.mkdir(parents=True, exist_ok=True)
                current.save(
                    out_path,
                    "JPEG",
                    quality=quality,
                    optimize=True,
                    progressive=True,
                    icc_profile=icc_profile,
                )
                outputs[str(edge)] = {
                    "path": str(out_path.relative_to(output_root)),
                    "w": current.width,
                    "h": current.height,
                }

            # 以 1100 版本作为 HTML 的默认尺寸
            default = outputs["1100"]
            photo = Photo(
                source=image_path,
                rel_source=str(image_path.relative_to(source)),
                digest=digest,
                width=default["w"],
                height=default["h"],
                taken_at=metadata["taken_at"],
                camera=metadata.get("camera", ""),
                lens=metadata.get("lens", ""),
                exposure=metadata.get("exposure", ""),
                aperture=metadata.get("aperture", ""),
                iso=metadata.get("iso", ""),
                focal=metadata.get("focal", ""),
                ai_description=(cached or {}).get("ai_description", ""),
                outputs=outputs,
            )
            cache[cache_key] = {
                "options_key": options_key,
                "slug": slug,
                "mtime_ns": stat.st_mtime_ns,
                "size": stat.st_size,
                "digest": photo.digest,
                "width": photo.width,
                "height": photo.height,
                "taken_at": photo.taken_at.isoformat() if photo.taken_at else None,
                "camera": photo.camera,
                "lens": photo.lens,
                "exposure": photo.exposure,
                "aperture": photo.aperture,
                "iso": photo.iso,
                "focal": photo.focal,
                "ai_description": photo.ai_description,
                "outputs": photo.outputs,
                "original_width": original_w,
                "original_height": original_h,
                "camera_checked": True,
            }
            return photo, False
    except Exception as exc:
        log(f"跳过 {image_path.relative_to(source)}：{exc}")
        return None, False


def sidecar_caption(image_path: Path, config: dict[str, Any], album_dir: Path) -> str:
    candidates = config.get("captions") or {}
    if isinstance(candidates, dict):
        for key in (image_path.name, image_path.stem, str(image_path.relative_to(album_dir))):
            if key in candidates:
                return str(candidates[key]).strip()

    for suffix in (".txt", ".caption"):
        sidecar = image_path.with_suffix(suffix)
        if sidecar.exists():
            try:
                text = sidecar.read_text(encoding="utf-8").strip()
                return text.splitlines()[0].strip() if text else ""
            except OSError:
                pass
    return ""


def build_photo_caption(photo: Photo, location: str, configured: str) -> str:
    if configured:
        visible = configured
        if photo.date_label and visible.startswith(photo.date_label):
            visible = visible[len(photo.date_label):].lstrip(" ·")
        if visible:
            return configured
    parts = [photo.date_label]
    relative = Path(photo.rel_source)
    camera = photo.camera
    # 胶片与扫描仪导入的照片统一使用默认相机：Olympus OM1 50 1.8。
    if (
        not camera
        or is_scanner_camera(camera)
        or (len(relative.parts) >= 2 and relative.parts[0] == "胶片")
    ):
        camera = DEFAULT_MISSING_CAMERA
    if camera:
        parts.append(camera)
    parts.extend(
        [
            photo.aperture,
            photo.exposure,
            photo.iso,
            photo.focal,
        ]
    )
    return " · ".join(p for p in parts if p) or "影像"


# ---------------------------------------------------------------------------
# 册集构建
# ---------------------------------------------------------------------------

def discover_chapter_dirs(album_dir: Path) -> list[Path]:
    dirs = []
    for path in sorted(album_dir.iterdir(), key=lambda p: natural_key(p.name)):
        if not path.is_dir() or path.name in SKIP_DIRS or path.name.startswith("."):
            continue
        if any(iter_images(path)):
            dirs.append(path)
    return dirs


def film_chapter_groups(stock_dir: Path) -> list[tuple[str, str, list[Path]]]:
    """同一胶卷型号下按路径里的日期文件夹分章。"""
    groups: dict[str, list[Path]] = {}
    for image in iter_images(stock_dir):
        parts = image.relative_to(stock_dir).parts
        date_part = next(
            (part for part in reversed(parts[:-1]) if re.fullmatch(r"\d{8}", part)),
            None,
        )
        key = date_part or (parts[0] if len(parts) > 1 else "未分类")
        groups.setdefault(key, []).append(image)

    chapters: list[tuple[str, str, list[Path]]] = []
    for key in sorted(groups, key=natural_key):
        title = f"{key[:4]}.{key[4:6]}.{key[6:]}" if re.fullmatch(r"\d{8}", key) else key
        chapters.append((title, "", groups[key]))
    return chapters


def tag_chapter_groups(album_dir: Path) -> list[tuple[str, list[Path]]]:
    """把 album.json 里打了标签的照片聚合成独立章节。"""
    groups: dict[str, list[Path]] = {}
    configs = [album_dir / "album.json"]
    configs.extend(sorted(album_dir.rglob("album.json")))
    seen_configs: set[Path] = set()
    for config_path in configs:
        resolved = config_path.resolve()
        if resolved in seen_configs or not config_path.is_file():
            continue
        seen_configs.add(resolved)
        tags = load_json(config_path).get("tags") or {}
        if not isinstance(tags, dict):
            continue
        for name, raw_tag in tags.items():
            if not isinstance(raw_tag, str) or not raw_tag.strip():
                continue
            tag = raw_tag.strip().strip("/\\")
            photo = config_path.parent / Path(str(name)).name
            if not photo.is_file():
                matches = sorted(album_dir.rglob(Path(str(name)).name))
                if not matches:
                    continue
                photo = matches[0]
            if photo not in groups.setdefault(tag, []):
                groups[tag].append(photo)
    return [(tag, groups[tag]) for tag in sorted(groups, key=natural_key)]


def build_chapter(
    source: Path,
    output_root: Path,
    album_dir: Path,
    chapter_dir: Path | None,
    chapter_title: str,
    chapter_en: str,
    chapter_intro: str,
    chapter_quote: str,
    chapter_quote_cite: str,
    album_slug: str,
    album_config: dict[str, Any],
    album_location: str,
    cache: dict[str, Any],
    options_key: str,
    max_edge: int,
    quality: int,
    force: bool,
    extra_images: list[Path] | None = None,
    reuse_cache_slug: bool = False,
    is_tag: bool = False,
    processed: set[str] | None = None,
) -> Chapter:
    if extra_images is not None:
        images = list(extra_images)
    elif chapter_dir is None:
        # 只取册集根目录下的直接图片，避免和子章节重复。
        images = [
            p for p in sorted(album_dir.iterdir(), key=lambda p: natural_key(p.name))
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS | RAW_EXTS | HEIC_EXTS
        ]
    else:
        images = list(iter_images(chapter_dir))

    raw_hidden = album_config.get("hidden_photos") or []
    if isinstance(raw_hidden, str):
        raw_hidden = [raw_hidden]
    hidden_names = (
        {Path(str(name)).name for name in raw_hidden}
        if isinstance(raw_hidden, (list, tuple))
        else set()
    )
    images = [p for p in images if p.name not in hidden_names]

    output_dir = photo_output_dir(output_root, album_slug)
    photos: list[Photo] = []
    seen: set[str] = set()

    for image_path in images:
        photo_slug = album_slug
        photo_output = output_dir
        if reuse_cache_slug:
            cached = cache.get(str(image_path.resolve()))
            cached_slug = cached.get("slug") if isinstance(cached, dict) else None
            if cached_slug:
                photo_slug = str(cached_slug)
                photo_output = photo_output_dir(output_root, photo_slug)
        photo, _ = process_photo(
            source, output_root, image_path, photo_output, photo_slug,
            cache, options_key, max_edge, quality, force, processed,
        )
        if photo is None:
            continue
        if photo.digest in seen:
            # 内容重复（同一张照片出现在多个册集里）：不重复展示，
            # 但缓存条目要留着，否则下次重建又会把它当成新照片重算一遍缩略图。
            continue
        seen.add(photo.digest)
        configured = sidecar_caption(
            image_path,
            album_config,
            album_dir,
        )
        photo.location = album_location
        photo.caption = build_photo_caption(photo, album_location, configured)
        photos.append(photo)

    photos.sort(key=lambda p: (p.taken_at or datetime.min, p.rel_source.lower()))

    return Chapter(
        title=chapter_title,
        en=chapter_en,
        intro=chapter_intro,
        quote=chapter_quote,
        quote_cite=chapter_quote_cite,
        photos=photos,
        is_tag=is_tag,
    )


def build_album(
    source: Path,
    output_root: Path,
    album_dir: Path,
    depth: int,
    cache: dict[str, Any],
    options_key: str,
    max_edge: int,
    quality: int,
    force: bool,
    slug_registry: set[str],
    processed: set[str] | None = None,
) -> Album | None:
    config = load_json(album_dir / "album.json")
    if config.get("hidden") is True:
        return None

    rel = album_dir.relative_to(source)
    is_film_album = len(rel.parts) == 2 and rel.parts[0] == "胶片"
    default_title = album_dir.name if is_film_album else (
        album_dir.name if not rel.parts else display_title(rel, depth)
    )
    default_location = "胶片" if is_film_album else (
        album_dir.name if not rel.parts else derive_location(rel)
    )
    title = str(config.get("title") or default_title).strip()
    subtitle = str(config.get("subtitle") or config.get("en") or "").strip()
    slug_default = stable_slug(str(rel))
    slug = str(config.get("slug") or slug_default).strip()
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", slug).strip("-")[:60]
    if not slug:
        slug = slug_default
    if slug in slug_registry:
        slug = f"{slug}-{hashlib.sha1(str(rel).encode('utf-8')).hexdigest()[:6]}"
    slug_registry.add(slug)
    location = str(config.get("location") or default_location).strip()

    chapter_config = config.get("chapters") or {}
    if not isinstance(chapter_config, dict):
        chapter_config = {}

    chapters: list[Chapter] = []
    tag_chapters: list[Chapter] = []
    tagged_digests: set[str] = set()

    # 先构建标签章节，记录已归类的照片，再从普通章节中排除。
    for tag, images in tag_chapter_groups(album_dir):
        chapter = build_chapter(
            source, output_root, album_dir, None,
            tag, "", "", "", "",
            slug, config, location,
            cache, options_key, max_edge, quality, force,
            extra_images=images,
            reuse_cache_slug=is_film_album,
            is_tag=True,
            processed=processed,
        )
        tag_chapters.append(chapter)
        tagged_digests.update(photo.digest for photo in chapter.photos)

    if is_film_album:
        for chapter_title, chapter_en, images in film_chapter_groups(album_dir):
            chapters.append(build_chapter(
                source, output_root, album_dir, None,
                chapter_title, chapter_en, "", "", "",
                slug, config, location,
                cache, options_key, max_edge, quality, force,
                extra_images=images,
                reuse_cache_slug=True,
                processed=processed,
            ))
    else:
        chapter_dirs = discover_chapter_dirs(album_dir)
        direct_images = [
            p for p in album_dir.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS | RAW_EXTS | HEIC_EXTS
        ]
        if direct_images:
            chapters.append(build_chapter(
                source, output_root, album_dir, None,
                "影像", "Photographs", "",
                "", "",
                slug, config, location,
                cache, options_key, max_edge, quality, force,
                processed=processed,
            ))

        for chapter_dir in chapter_dirs:
            raw_name = chapter_dir.name
            chapter_meta = chapter_config.get(raw_name) or chapter_config.get(
                re.sub(r"^\d+[\s._-]+", "", raw_name)
            ) or {}
            if not isinstance(chapter_meta, dict):
                chapter_meta = {}
            chapter_title = str(chapter_meta.get("title") or re.sub(
                r"^\s*\d{1,3}[\s._-]+", "", raw_name
            )).strip() or raw_name
            chapter_en = str(chapter_meta.get("en") or chapter_meta.get("subtitle") or "").strip()
            chapter_intro = str(chapter_meta.get("intro") or "").strip()
            quote = chapter_meta.get("quote") or ""
            quote_cite = chapter_meta.get("quote_cite") or ""
            if isinstance(quote, dict):
                quote_cite = quote.get("cite", quote_cite)
                quote = quote.get("text", "")
            chapters.append(build_chapter(
                source, output_root, album_dir, chapter_dir,
                chapter_title, chapter_en, chapter_intro,
                str(quote), str(quote_cite),
                slug, config, location,
                cache, options_key, max_edge, quality, force,
                processed=processed,
            ))

    # 已归入标签的照片不再出现在默认/原有章节里。
    for chapter in chapters:
        chapter.photos = [
            photo for photo in chapter.photos
            if photo.digest not in tagged_digests
        ]

    seen_digests: set[str] = set()
    for chapter in chapters:
        unique_photos = []
        for photo in chapter.photos:
            if photo.digest in seen_digests:
                continue
            seen_digests.add(photo.digest)
            unique_photos.append(photo)
        chapter.photos = unique_photos

    chapters.extend(ch for ch in tag_chapters if ch.photos)
    chapters = [ch for ch in chapters if ch.photos]
    if not chapters:
        return None

    all_photos: list[Photo] = []
    all_seen: set[str] = set()
    for chapter in chapters:
        for photo in chapter.photos:
            if photo.digest in all_seen:
                continue
            all_seen.add(photo.digest)
            all_photos.append(photo)
    all_photos.sort(key=lambda p: (p.taken_at or datetime.min, p.rel_source.lower()))

    cover: Photo | None = None
    cover_name = config.get("cover")
    if cover_name:
        for photo in all_photos:
            if Path(photo.rel_source).name == Path(str(cover_name)).name:
                cover = photo
                break
    cover = cover or all_photos[0]

    year = str(config.get("year") or derive_year(rel, all_photos)).strip()
    date_range = ""
    dates = [p.taken_at for p in all_photos if p.taken_at]
    if dates:
        lo, hi = min(dates), max(dates)
        date_range = lo.strftime("%Y.%m.%d") if lo.date() == hi.date() else f"{lo:%Y.%m.%d} — {hi:%Y.%m.%d}"

    prologue = str(config.get("prologue") or "").strip()
    if not prologue:
        prologue = (
            f"这一册由 NAS 文件夹自动整理，收录 {len(all_photos)} 张照片"
            + (f"，拍摄于 {date_range}" if date_range else "")
            + "。没有经过挑选，按拍摄时间排列。"
        )

    signature = str(config.get("signature") or "").strip()
    if not signature:
        signature = f"水上行走 · 自动整理于 {datetime.now():%Y 年 %m 月}"

    description = str(config.get("description") or "").strip()
    if not description:
        first = re.split(r"(?<=[。！？!?])", prologue)[0].strip()
        description = first[:90]

    if rel.parts and rel.parts[0] == "胶片":
        for chapter in chapters:
            for photo in chapter.photos:
                photo.camera = FILM_CAMERA

    return Album(
        source=album_dir,
        rel=str(rel),
        title=title,
        subtitle=subtitle,
        slug=slug,
        year=year,
        location=location,
        prologue=prologue,
        signature=signature,
        description=description,
        chapters=chapters,
        cover=cover,
        config=config,
    )


# ---------------------------------------------------------------------------
# HTML 渲染
# ---------------------------------------------------------------------------

NAV_YEARS: tuple[str, ...] = ("2026", "2025", "2024", "2023", "2022")


def header_html(
    active: str,
    overlay: bool = False,
    show_brand: bool = True,
    brand_cn: str = "水上行走",
    brand_en: str = "WALK ON WATER",
) -> str:
    def nav(href: str, label: str, en: str) -> str:
        current = ' aria-current="page"' if active == href else ""
        return f'<a href="{href}"{current}>{label} <span>{en}</span></a>'

    years = "".join(
        f'<a href="index.html#year-{y}">{y}</a>'
        for y in NAV_YEARS
    )
    header_kind = "overlay" if overlay else "paper"
    brand_html = (
        f"""      <a class="brand" href="index.html" aria-label="水上行走首页">
        <span class="brand-cn">{brand_cn}</span>
        <span class="brand-en">{brand_en}</span>
      </a>
"""
        if show_brand
        else ""
    )
    return f"""  <header class="site-header" data-header="{header_kind}">
    <div class="shell header-inner">
{brand_html}      <nav class="site-nav" id="site-nav" aria-label="主导航">
        {years}
        <a href="index.html#film">胶片 <span>Film</span></a>
        {nav("map.html", "足迹", "Map")}
      </nav>
      <button class="menu-toggle" type="button" aria-expanded="false" aria-controls="site-nav">
        <span class="menu-label">菜单</span>
        <span class="menu-icon" aria-hidden="true"><i></i><i></i></span>
      </button>
    </div>
  </header>"""


def srcset_for(photo: Photo) -> str:
    items = []
    for edge in ("480", "1100", "1800"):
        item = photo.outputs.get(edge)
        if item:
            items.append(f'{e(item["path"])} {item["w"]}w')
    return ", ".join(items)


def sizes_for(css_class: str) -> str:
    if "full-bleed" in css_class:
        return "100vw"
    if "inset" in css_class:
        return "(max-width: 760px) 100vw, 760px"
    if "portrait" in css_class:
        return "(max-width: 760px) 100vw, 780px"
    return "(max-width: 760px) 100vw, 900px"


PHONE_CAMERA_HINTS = (
    "xiaomi", "redmi", "poco", "iphone", "apple", "huawei", "honor",
    "oppo", "vivo", "oneplus", "realme", "meizu", "samsung", "sm-",
    "pixel", "nothing", "motorola", "moto", "nokia", "xperia", "zte",
    "nubia", "iqoo",
)


def is_phone_camera(camera: str) -> bool:
    """手机拍摄的照片通常自带系统水印，保留原图水印，不再叠加相纸水印。"""
    s = (camera or "").lower()
    return any(hint in s for hint in PHONE_CAMERA_HINTS)


def wm_brand_key(camera: str) -> str | None:
    """与 Watermark APP 图标库一致的品牌识别；松下统一使用 LUMIX 图标。"""
    s = camera.lower()
    for key in ("leica", "hasselblad", "fujifilm", "olympus", "om system",
                "om1", "om-1",
                "panasonic", "lumix", "sony", "canon", "nikon", "ricoh",
                "pentax", "sigma", "apple", "xiaomi", "huawei", "dji", "gopro"):
        if key in s:
            if key in ("panasonic", "lumix"):
                return "lumix"
            if key in ("om1", "om-1"):
                return "olympus"
            return key.replace(" ", "-")
    return None


def wm_line_from(caption: str) -> tuple[str | None, str, str]:
    """把相册 caption 拆成品牌图标、相机型号与拍摄参数三段。"""
    tokens = [t.strip() for t in re.split(r"·", caption or "") if t.strip()]
    if tokens and re.match(r"^\d{4}[./-]\d{1,2}[./-]\d{1,2}$", tokens[0]):
        tokens.pop(0)
    camera, fnum, iso, exp, focal = "", "", "", "", ""
    for t in tokens:
        m = re.match(r"^f/?([0-9.]+)$", t, re.I)
        if m:
            fnum = "F" + f"{round(float(m.group(1)), 1):.1f}"
            continue
        m = re.match(r"^ISO\s*(\d+)$", t, re.I)
        if m:
            iso = "ISO" + m.group(1)
            continue
        m = re.match(r"^(\d+(?:\.\d+)?s|\d+/\d+s?)$", t, re.I)
        if m:
            v = m.group(1)
            exp = v.rstrip("s") if "/" in v else v
            continue
        m = re.match(r"^(\d+(?:\.\d+)?)mm$", t, re.I)
        if m:
            focal = str(round(float(m.group(1))))
            continue
        if not camera:
            camera = t
    brand = wm_brand_key(camera)
    if brand:
        # 去掉相机名开头的品牌词，改由嵌入行首的 Logo 图标表示，避免重复
        aliases = {"lumix": ("panasonic", "lumix")}
        for word in aliases.get(brand, (brand.replace("-", " "),)):
            camera = re.sub(r"^" + re.escape(word) + r"\s+", "", camera, flags=re.I).strip()
    exif = " ".join(p for p in (fnum, iso, exp, focal) if p)
    return brand, camera, exif


def wm_badge_html(brand: str) -> str:
    """与 Watermark APP 图标库一致的品牌图标 SVG。"""
    badge_special = {
        "lumix": ("wm-badge wm-badge--lumix", "0 0 60 13"),
        "olympus": ("wm-badge wm-badge--olympus", "0 0 240 49"),
        "fujifilm": ("wm-badge wm-badge--fujifilm", "0 0 180 32"),
    }
    badge_class, badge_box = badge_special.get(brand, ("wm-badge", "0 0 60 24"))
    return (
        f'<svg class="{badge_class}" viewBox="{badge_box}" aria-hidden="true">'
        f'<use href="#wm-brand-{brand}"></use></svg>'
    )


def figure_html(photo: Photo, number: int, css_class: str = "photo", in_grid: bool = False) -> str:
    default = photo.default
    if photo.caption and photo.location:
        separator = " " if photo.caption.endswith(("。", "！", "？", ".", "!", "?")) else "，"
        alt = f"{photo.caption}{separator}{photo.location}"
    else:
        alt = photo.caption or photo.location
    location_attr = f' data-location="{e(photo.location)}"' if photo.location else ""
    loading = "eager"
    sizes = "50vw" if in_grid else sizes_for(css_class)
    from urllib.parse import quote as _urlquote
    original_href = "originals/" + _urlquote(str(photo.rel_source))
    photo_file = Path(photo.rel_source).name
    cap_date = photo.date_label
    cap_text = photo.caption
    if cap_date and cap_text.startswith(cap_date):
        cam_text = cap_text[len(cap_date):].lstrip(" ·")
    else:
        cam_text = cap_text
    cam_html = f'<span class="cap-cam">{e(cam_text)}</span>' if cam_text else ""
    # 网格参数拆成左侧相机型号和右侧拍摄参数，只去掉日期
    grid_camera = ""
    grid_exposure = ""
    if cam_text:
        for bit in re.split(r"[·,，]", cam_text):
            b = bit.strip()
            if not b or re.match(r"^\d{4}[./-]\d{1,2}[./-]\d{1,2}", b):
                continue
            if re.match(r"^(f/|ISO|\d+/\d+s|\d+s|\d+(?:\.\d+)?mm)", b, re.I):
                grid_exposure = f"{grid_exposure} {b}".strip()
            elif not grid_camera:
                grid_camera = b
            else:
                grid_exposure = f"{grid_exposure} {b}".strip()
        if not grid_camera and not grid_exposure:
            grid_camera = cam_text
    right_html = ""
    if not in_grid:
        if photo.location:
            right_html += f'<span class="cap-loc">{e(photo.location)}</span>'
        if cap_date:
            right_html += f'<span class="cap-time">{e(cap_date)}</span>'

    # 网格缩略图：Watermark APP 相纸风格（左侧品牌图标 + 相机型号，右侧光圈/ISO/快门/焦距）
    if in_grid:
        if is_phone_camera(photo.camera):
            # 手机原图自带水印：不再叠加品牌图标和参数，保留等高空底栏以维持网格对齐。
            foot = '<span class="wm-foot wm-foot--blank" aria-hidden="true"></span>'
        else:
            brand, camera, exif = wm_line_from(photo.caption)
            left = f'<span class="wm-left">{wm_badge_html(brand)}</span>' if brand else ""
            right_text = " ".join(p for p in (camera, exif) if p)
            right = f'<span class="wm-exif">{e(right_text)}</span>' if right_text else ""
            foot = f'<span class="wm-foot">{left}{right}</span>' if (left or right) else ""
        orient = "wm-portrait" if is_portrait(photo) else "wm-landscape"
        return f"""          <figure class="{e(css_class)} {orient}">
            <a class="photo-link" href="{e(original_href)}"
               data-caption="{e(photo.caption)}"{location_attr}
               data-photo-file="{e(photo_file)}"
               data-photo-path="{e(photo.rel_source)}">
              <img src="{e(default["path"])}"
                   srcset="{e(srcset_for(photo))}"
                   sizes="{e(sizes)}"
                   alt="{e(alt)}" width="{default["w"]}" height="{default["h"]}" loading="{loading}">
              {foot}
            </a>
          </figure>"""

    # 宽幅/独行照片同样按 Watermark 相纸风格统一分割：品牌图标 + 相机型号 + EXIF
    shown_cam_html = ""
    if cam_text:
        if is_phone_camera(photo.camera):
            shown_cam_html = f'<span class="cap-cam">{e(cam_text)}</span>'
        else:
            brand, camera, exif = wm_line_from(cam_text)
            badge = wm_badge_html(brand) if brand else ""
            left = f'<span class="wm-left">{badge}</span>' if badge else ""
            split_text = " ".join(p for p in (camera, exif) if p) or cam_text
            line = f'<span class="wm-line">{e(split_text)}</span>'
            shown_cam_html = f"{left}{line}"
    return f"""          <figure class="{e(css_class)}">
            <a class="photo-link" href="{e(original_href)}"
               data-caption="{e(photo.caption)}"{location_attr}
               data-photo-file="{e(photo_file)}"
               data-photo-path="{e(photo.rel_source)}">
              <img src="{e(default["path"])}"
                   srcset="{e(srcset_for(photo))}"
                   sizes="{e(sizes)}"
                   alt="{e(alt)}" width="{default["w"]}" height="{default["h"]}" loading="{loading}">
            </a>
            <figcaption>
              <span class="cap-left">{shown_cam_html}</span>
              <span class="cap-right">{right_html}</span>
            </figcaption>
          </figure>"""


def is_portrait(photo: Photo) -> bool:
    return photo.width / max(photo.height, 1) < 0.95


def photos_html(photos: list[Photo], start_number: int = 1) -> str:
    """紧凑网格：普通照片一排 3-4 张，宽幅照片单独一行完整展示。"""
    blocks: list[str] = []
    number = start_number
    wide_ratio = 1.75  # 超过此比例视为宽幅，单独一行

    def is_wide(p: Photo) -> bool:
        return p.width / max(p.height, 1) >= wide_ratio

    def grid_block(group: list[Photo], start_no: int) -> str:
        body = "\n".join(
            figure_html(p, start_no + k, "photo", in_grid=True)
            for k, p in enumerate(group)
        )
        portrait = all(is_portrait(p) for p in group)
        cls = "photo-grid--portrait" if portrait else "photo-grid--mixed"
        ratios = [p.width / max(p.height, 1) for p in group]
        ratio_sum = sum(ratios)
        # 列宽严格按宽高比分配，配合统一比例的相纸白边，使同排照片等高、底部对齐
        columns = " ".join(
            f"calc((100% - {len(group) - 1} * var(--photo-grid-gap)) * {r / ratio_sum:.6f})"
            for r in ratios
        )
        return f'          <div class="photo-grid {cls}" style="--photo-columns: {columns}">\n{body}\n          </div>'

    pending: list[Photo] = []

    def flush_pending():
        nonlocal number
        if not pending:
            return

        # 保持照片顺序，优先排满四张；比例差距大时调整相邻行的边界。
        length = len(pending)
        best = [float("inf")] * (length + 1)
        choices = [0] * (length + 1)
        best[length] = 0.0
        for start in range(length - 1, -1, -1):
            for count in (4, 3, 2, 1):
                end = start + count
                if end > length or (count == 1 and length != 1):
                    continue
                if count == 2 and length > 5:
                    continue
                ratios = [p.width / max(p.height, 1) for p in pending[start:end]]
                mismatch = (max(ratios) / min(ratios) - 1) if count > 1 else 0
                penalty = {4: 0, 3: 0.3, 2: 1.5, 1: 0}[count]
                score = mismatch + penalty + best[end]
                if score < best[start]:
                    best[start] = score
                    choices[start] = count

        start = 0
        while start < length:
            count = choices[start]
            group = pending[start:start + count]
            if count == 1:
                p = group[0]
                cls = "photo photo--portrait" if is_portrait(p) else "photo photo--inset-wide"
                blocks.append(figure_html(p, number, cls))
            else:
                blocks.append(grid_block(group, number))
            start += count
            number += count
        pending.clear()

    for photo in photos:
        if is_wide(photo):
            flush_pending()
            blocks.append(figure_html(photo, number, "photo photo--full-bleed"))
            number += 1
        else:
            pending.append(photo)
    flush_pending()

    return "\n\n".join(blocks)


def chapter_html(chapter: Chapter, index: int, is_last: bool, start_number: int) -> str:
    chapter_id = f"chapter-{index}"
    last_class = " chapter--last" if is_last else ""
    en_label = chapter.en or "Tag Chapter" if chapter.is_tag else chapter.en or "Photographs"
    en_small = f"<small>{e(chapter.en)}</small>" if chapter.en else ""
    select_all = (
        '<button type="button" class="chapter-select-all" data-select-chapter '
        'aria-label="全选本章照片">全选本章</button>'
        if chapter.is_tag else ""
    )
    tag_class = " chapter-tag" if chapter.is_tag else ""
    return f"""      <section class="chapter shell{tag_class}{last_class}" aria-labelledby="{chapter_id}">
        <div class="chapter-head">
          <p class="chapter-no">Chapter {index:02d}<span>{e(en_label)}</span></p>
          <h2 id="{chapter_id}">{e(chapter.title)}{en_small}</h2>
          {select_all}
        </div>

{photos_html(chapter.photos, start_number)}
      </section>"""


def album_html(album: Album, index: int, total: int, next_album: Album | None) -> str:
    cover = album.cover.large
    next_link = (
        f"""          <a class="next-album" href="{e(next_album.page_name)}">
            <span class="next-label"><span>下一册 / Next Album</span><span>{index + 1:02d} / {total:02d}</span></span>
            <h2>{e(next_album.title)}</h2>
            <p>{e(next_album.subtitle or next_album.year)}</p>
            <span class="next-arrow">继续翻阅 →</span>
          </a>"""
        if next_album
        else f"""          <a class="next-album" href="gallery.html">
            <span class="next-label"><span>返回 / Back</span><span>{total:02d} / {total:02d}</span></span>
            <h2>相册</h2>
            <span class="next-arrow">返回目录 →</span>
          </a>"""
    )

    subtitle_html = f'<p class="album-en">{e(album.subtitle)}</p>' if album.subtitle else ""
    chapter_blocks = []
    photo_number = 1
    for i, ch in enumerate(album.chapters, start=1):
        chapter_blocks.append(
            chapter_html(ch, i, i == len(album.chapters), photo_number)
        )
        photo_number += len(ch.photos)
    chapters = "\n\n".join(chapter_blocks)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="theme-color" content="#141310">
  <title>{e(album.title)} · 水上行走</title>
  <meta name="description" content="{e(album.description)}">
  <link rel="icon" href="assets/favicon.svg" type="image/svg+xml">
  <script>document.documentElement.classList.add("js");</script>
  <link rel="stylesheet" href="css/style.css">
</head>
<body id="top" class="page-album album-auto">
  <a class="skip-link" href="#main">跳到主要内容</a>

{header_html("gallery.html", overlay=True)}

  <div class="reading-progress" aria-hidden="true"><span></span></div>

  <main id="main">
    <article class="album">
      <header class="album-hero">
        <img class="album-hero-bg" src="{e(cover["path"])}" alt="{e(album.title)}封面"
             width="{cover["w"]}" height="{cover["h"]}">
        <div class="album-hero-top">
          <div class="shell album-hero-actions">
            <a class="back-link" href="gallery.html">返回相册</a>
          </div>
        </div>
        <div class="album-hero-content">
          <div class="shell album-hero-grid">
            <div class="album-hero-main">
              <p class="eyebrow">Auto Album · {e(album.year or album.date_range)}</p>
              <h1>{e(album.title)}</h1>
              {subtitle_html}
              <div class="album-hero-meta">
                <span>约 {album.reading_minutes} 分钟阅读</span>
              </div>
            </div>
            <div class="album-hero-side">
              <dl class="album-facts album-facts--hero">
                <div><dt>年份</dt><dd>{e(album.year or "—")}</dd></div>
                <div><dt>地点</dt><dd>{e(album.location or "—")}</dd></div>
                <div><dt>影像</dt><dd>{album.count} 幅</dd></div>
                <div><dt>页数</dt><dd>{album.pages} 页</dd></div>
                <div><dt>介质</dt><dd>数码 · 自动整理</dd></div>
              </dl>
              <button class="album-edit-toggle" type="button" data-edit-toggle aria-pressed="false">编辑</button>
            </div>
          </div>
        </div>
      </header>

{chapters}

      <section class="album-end">
        <div class="shell album-end-inner">
{next_link}
        </div>
      </section>
    </article>
  </main>


  <script src="js/main.js"></script>
</body>
</html>
"""


def gallery_html(albums: list[Album], depth: int, empty_years: list[str] | None = None) -> str:
    def card(album: Album) -> str:
        cover = album.cover.default
        thumb = album.cover.outputs.get("480") or cover
        orientation = "is-portrait" if cover["h"] > cover["w"] else "is-landscape"
        subtitle = (album.subtitle or "").strip()
        subtitle_html = (
            f'<p class="album-en">{e(subtitle)}</p>'
            if subtitle and subtitle != album.title
            else ""
        )
        return f"""        <article class="archive-item {orientation} reveal">
          <a class="archive-visual is-progressive" href="{e(album.page_name)}" aria-label="翻阅《{e(album.title)}》" style="--cover-ratio: {cover["w"]} / {cover["h"]}; --thumb-url: url('{e(thumb["path"])}')">
            <img src="{e(thumb["path"])}" data-hi="{e(cover["path"])}" alt="{e(album.title)}封面"
                 width="{cover["w"]}" height="{cover["h"]}" loading="lazy" decoding="async">
          </a>
          <div class="archive-copy">
            <h2>{e(album.title)}</h2>
            {subtitle_html}
            <div class="archive-meta">
              <span>{album.count} 幅影像</span>
            </div>
          </div>
        </article>"""

    def placeholder_card(year: str) -> str:
        return f"""        <article class="archive-item is-landscape archive-item--empty reveal">
          <div class="archive-visual archive-visual--empty" aria-label="{e(year)} 年相册，等待放入照片">
            <span class="archive-empty-mark">{e(year)}</span>
          </div>
          <div class="archive-copy">
            <h2>{e(year)}</h2>
            <div class="archive-meta">
              <span>等待放入照片</span>
            </div>
          </div>
        </article>"""

    digital = [a for a in albums if a.rel == "数码" or a.rel.startswith("数码/")]
    film = [a for a in albums if a.rel == "胶片" or a.rel.startswith("胶片/")]
    other = [a for a in albums if not (
        a.rel == "数码" or a.rel.startswith("数码/")
        or a.rel == "胶片" or a.rel.startswith("胶片/")
    )]

    by_year: dict[str, list[Album]] = {}
    for album in digital:
        parts = album.rel.split("/")
        year = parts[1] if len(parts) > 1 else (album.year or "其他")
        by_year.setdefault(year, []).append(album)
    for year in (empty_years or []):
        by_year.setdefault(year, [])
    year_keys = sorted(by_year, reverse=True)

    sections: list[str] = []
    for year in year_keys:
        anchor = f"year-{year}"
        cards = chr(10).join(card(a) for a in by_year[year]) or placeholder_card(year)
        sections.append(f"""    <section class="archive year-group" id="{anchor}" aria-label="{e(year)} 年数码册">
      <div class="shell">
        <div class="group-head reveal">
          <h2>{e(year)}<span>Digital</span></h2>
          <span class="group-count">{len(by_year[year])} 册</span>
        </div>
{cards}
      </div>
    </section>""")

    if film:
        cards = chr(10).join(card(a) for a in film)
        sections.append(f"""    <section class="archive film-group" id="film" aria-label="胶片册">
      <div class="shell">
        <div class="group-head reveal">
          <h2>胶片<span>Film</span></h2>
          <span class="group-count">{len(film)} 册</span>
        </div>
{cards}
      </div>
    </section>""")

    if other:
        cards = chr(10).join(card(a) for a in other)
        sections.append(f"""    <section class="archive other-group" aria-label="其他册集">
      <div class="shell">
        <div class="group-head reveal"><h2>其他<span>Other</span></h2></div>
{cards}
      </div>
    </section>""")

    if not sections:
        sections.append('    <section class="archive"><div class="shell"><div class="archive-end reveal"></div></div></section>')

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="theme-color" content="#141310">
  <title>相册 · 水上行走</title>
  <meta name="description" content="相册。">
  <link rel="icon" href="assets/favicon.svg" type="image/svg+xml">
  <script>document.documentElement.classList.add("js");</script>
  <link rel="stylesheet" href="css/style.css">
</head>
<body id="top" class="page-archive page-gallery">
  <a class="skip-link" href="#main">跳到主要内容</a>

{header_html("gallery.html", brand_en="Walk on Water")}

  <main id="main">
{chr(10).join(sections)}
  </main>


  <script src="js/main.js"></script>
</body>
</html>
"""


def map_data(albums: list[Album]) -> dict[str, Any]:
    """聚合足迹地图数据：地点 -> 照片数 / 年份 / 缩略图 / AI 描述 / 画廊采样。

    每个地点额外保留最多 12 张带描述的照片样本，供 3D 地球的照片画廊浮层使用。
    采样按时间均匀取，避免只显示同一册的连续照片。
    """
    MAX_GALLERY = 12
    places: dict[str, dict[str, Any]] = {}
    years: dict[str, int] = {}
    cameras: dict[str, int] = {}
    total = 0
    for album in albums:
        rel_parts = str(album.rel).split("/")
        # 册集路径：数码/2025/成都 或 胶片/Foma Pan 200
        place = ""
        if len(rel_parts) >= 3 and rel_parts[0] == "数码":
            place = rel_parts[2]
        elif len(rel_parts) >= 2 and rel_parts[0] == "胶片":
            place = rel_parts[1]
        if place not in city_coords.CITY_COORDS:
            place = ""
        for photo in album.photos:
            total += 1
            year = photo.taken_at.strftime("%Y") if photo.taken_at else ""
            if year:
                years[year] = years.get(year, 0) + 1
            cam = (photo.camera or "").strip()
            if is_scanner_camera(cam) or (
                len(rel_parts) >= 2 and rel_parts[0] == "胶片"
            ):
                cam = DEFAULT_MISSING_CAMERA
            if cam:
                cameras[cam] = cameras.get(cam, 0) + 1
            if not place:
                continue
            item = places.setdefault(place, {
                "name": place, "count": 0, "years": set(),
                "cover": "", "albums": set(), "samples": [],
            })
            item["count"] += 1
            if year:
                item["years"].add(year)
            item["albums"].add(album.title)
            thumb = photo.outputs.get("480", {}).get("path") or \
                photo.outputs.get("1100", {}).get("path") or ""
            if not item["cover"] and thumb:
                item["cover"] = thumb
            if thumb:
                item["samples"].append({
                    "path": thumb,
                    "date": photo.taken_at.strftime("%Y-%m-%d") if photo.taken_at else "",
                    "desc": (photo.ai_description or "").strip(),
                    "album": album.title,
                })
    points = []
    for name, item in places.items():
        lon, lat = city_coords.CITY_COORDS[name]
        ys = sorted(item["years"])
        samples = item["samples"]
        # 均匀采样：按索引等距取，保证跨年份/册集分布
        if len(samples) > MAX_GALLERY:
            step = len(samples) / MAX_GALLERY
            samples = [samples[int(i * step)] for i in range(MAX_GALLERY)]
        points.append({
            "name": name,
            "lon": lon, "lat": lat,
            "count": item["count"],
            "years": ys,
            "span": ys[0] + "–" + ys[-1] if ys else "",
            "cover": item["cover"],
            "photos": samples,
            "albums": sorted(item["albums"]),
        })
    points.sort(key=lambda p: (-p["count"], p["name"]))
    return {
        "total_photos": total,
        "total_places": len(points),
        "years": dict(sorted(years.items(), reverse=True)),
        "top_cameras": [
            {"name": n, "count": c}
            for n, c in sorted(cameras.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        ],
        "points": points,
    }


def site_stats_js(albums: list[Album]) -> str:
    """生成关于页数据看板用的轻量脚本（随构建更新）。"""
    data = map_data(albums)
    payload = {
        "photos": data["total_photos"],
        "albums": len(albums),
        "places": data["total_places"],
        "years": data["years"],
        "cameras": data["top_cameras"],
    }
    js = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    return f"window.SITE_STATS = {js};\n"


def map_page_html(albums: list[Album]) -> str:
    data = map_data(albums)
    data_js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    year_filters = "".join(
        f'<button type="button" class="globe-year" data-year="{y}" aria-pressed="false">{y}</button>'
        for y in data["years"]
    )
    top_camera = data["top_cameras"][0]["name"] if data["top_cameras"] else "—"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="theme-color" content="#061422">
  <title>足迹 · 水上行走</title>
  <meta name="description" content="在中国地图上回看「水上行走」相册走过的城市与影像。">
  <link rel="icon" href="assets/favicon.svg" type="image/svg+xml">
  <script>document.documentElement.classList.add("js");</script>
  <link rel="stylesheet" href="css/style.css">
  <link rel="stylesheet" href="css/globe.css">
</head>
<body id="top" class="page-globe">
  <a class="skip-link" href="#globe-stage">跳到地图</a>

{header_html("map.html")}

  <main id="globe-stage" class="globe-stage">
    <div class="globe-shell">
      <!-- 页首标题 -->
      <div class="globe-heading">
        <h1>足迹<small>China Footprint</small></h1>
        <p>把走过的路，标在中国地图上</p>
      </div>

      <!-- 顶部指标卡 -->
      <aside class="globe-stats" aria-label="足迹数据">
        <div class="stat-card">
          <span class="stat-icon" aria-hidden="true">◎</span>
          <span class="stat-label">覆盖城市</span>
          <div class="stat-value"><strong>{data['total_places']}</strong><span>座</span></div>
        </div>
        <div class="stat-card">
          <span class="stat-icon" aria-hidden="true">▣</span>
          <span class="stat-label">影像记录</span>
          <div class="stat-value"><strong>{data['total_photos']}</strong><span>张</span></div>
        </div>
        <div class="stat-card">
          <span class="stat-icon" aria-hidden="true">◷</span>
          <span class="stat-label">记录年份</span>
          <div class="stat-value"><strong>{len(data['years'])}</strong><span>年</span></div>
        </div>
        <div class="stat-card stat-card--camera">
          <span class="stat-icon" aria-hidden="true">◉</span>
          <span class="stat-label">主要相机</span>
          <div class="stat-camera">{e(top_camera)}</div>
        </div>
      </aside>

      <div class="globe-grid">
        <!-- 左侧：年份时间线 -->
        <aside class="globe-timeline" aria-label="按年份筛选">
          <span class="globe-timeline-label">时间线</span>
          <div class="globe-years" id="globe-years">
            <button type="button" class="globe-year is-active" data-year="all" aria-pressed="true">全部</button>
            {year_filters}
          </div>
          <span class="globe-timeline-hint">滚轮缩放 · 拖动平移 · 点击光点看照片</span>
        </aside>

        <!-- 中间：中国地图面板 -->
        <section class="globe-map-panel" aria-label="中国足迹地图">
          <div class="map-panel-head">
            <span class="map-panel-title">中国拍摄地点分布</span>
            <span class="map-panel-legend"><i class="legend-dot" aria-hidden="true"></i>拍摄城市</span>
          </div>

          <div class="globe-flat" id="globe-flat">
            <svg class="globe-flat-map" id="globe-flat-map" viewBox="0 0 1000 820" role="img" aria-label="中国地图上的拍摄地点">
              <g id="globe-flat-provinces"></g>
              <path class="globe-flat-china" id="globe-flat-china" d=""></path>
              <g id="globe-flat-points"></g>
              <g id="globe-flat-callout"></g>
            </svg>
            <svg class="globe-inset" id="globe-inset" viewBox="550 650 270 490" aria-hidden="true">
              <g id="globe-inset-provinces"></g>
            </svg>
          </div>

          <!-- 选中城市信息卡 -->
          <div class="globe-city-card" id="globe-city-card">
            <div class="city-card-thumb" id="city-card-thumb" aria-hidden="true"></div>
            <div class="city-card-body">
              <div class="city-card-name" id="city-card-name">—</div>
              <div class="city-card-meta" id="city-card-meta">点击地图光点查看城市</div>
              <button type="button" class="city-card-btn" id="city-card-btn">查看此地照片 →</button>
            </div>
          </div>

          <div class="globe-map-count" id="globe-map-count"></div>

          <div class="globe-controls" aria-label="地图控制">
            <button type="button" class="globe-ctrl" id="globe-zoom-in" title="放大" aria-label="放大">＋</button>
            <button type="button" class="globe-ctrl" id="globe-zoom-out" title="缩小" aria-label="缩小">－</button>
            <button type="button" class="globe-ctrl" id="globe-reset" title="重置视角" aria-label="重置视角">⟲</button>
          </div>
        </section>

        <!-- 右侧：排行与概况 -->
        <aside class="globe-side">
          <section class="side-panel">
            <h2 class="side-panel-title">城市影像排行</h2>
            <div class="rank-list" id="globe-rank-list"></div>
          </section>
          <section class="side-panel side-panel--overview">
            <h2 class="side-panel-title">足迹概况</h2>
            <div class="overview-ring">
              <svg viewBox="0 0 100 100" aria-hidden="true">
                <circle class="ring-bg" cx="50" cy="50" r="40"></circle>
                <circle class="ring-fg" id="globe-ring-fg" cx="50" cy="50" r="40"></circle>
              </svg>
              <div class="ring-text"><strong id="globe-ring-value">—</strong><span>地点覆盖</span></div>
            </div>
            <ul class="overview-list">
              <li><i class="ov-dot ov-dot--green" aria-hidden="true"></i>记录跨度 <strong id="globe-overview-span">—</strong></li>
              <li><i class="ov-dot ov-dot--blue" aria-hidden="true"></i>最多照片 <strong id="globe-overview-top">—</strong></li>
              <li><i class="ov-dot ov-dot--purple" aria-hidden="true"></i>主要相机 <strong id="globe-overview-camera">—</strong></li>
            </ul>
          </section>
        </aside>
      </div>
    </div>

    <!-- 地点画廊浮层 -->
    <section class="globe-gallery" id="globe-gallery" hidden aria-live="polite">
      <button type="button" class="globe-gallery-close" id="globe-gallery-close" aria-label="关闭">×</button>
      <div class="globe-gallery-head">
        <p class="globe-gallery-kicker" id="globe-gallery-span"></p>
        <h2 id="globe-gallery-name"></h2>
        <p class="globe-gallery-count" id="globe-gallery-count"></p>
      </div>
      <div class="globe-gallery-track" id="globe-gallery-track"></div>
    </section>
  </main>

  <script>window.MAP_DATA = {data_js};</script>
  <script src="js/main.js"></script>
  <script src="js/globe.js"></script>
</body>
</html>
"""


BOOK_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="theme-color" content="#141310">
  <title>__BOOK_TITLE__ · 水上行走</title>
  <meta name="description" content="可在线翻阅的摄影画册。">
  <link rel="icon" href="assets/favicon.svg" type="image/svg+xml">
  <script>document.documentElement.classList.add("js");</script>
  <link rel="stylesheet" href="css/style.css">
</head>
<body class="page-book">
  <a class="book-back" href="index.html" aria-label="返回相册">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M15 5 8 12l7 7"/></svg>
  </a>

  <section class="cover-view" id="cover-view" aria-label="画册封面">
    <button class="cover-book" id="cover-enter" type="button" aria-label="打开画册">
      <span class="cover-book-spine" aria-hidden="true"></span>
      <span class="cover-book-face">
        <span class="cover-book-kicker">Photography Book</span>
        <span class="cover-book-title">__BOOK_TITLE__</span>
        <span class="cover-book-author">摄影　__BOOK_AUTHOR__</span>
        <span class="cover-book-year">__BOOK_YEAR__</span>
      </span>
      <span class="cover-book-edge" aria-hidden="true"></span>
    </button>
    <span class="cover-hint">点击打开</span>
  </section>

  <main class="book-stage" id="book-stage" hidden>
    <div class="book-bar">
      <button class="book-mini" id="book-cover" type="button">封面</button>
      <button class="book-mini" id="book-toc" type="button">目录</button>
      <span class="book-chapter" id="book-chapter"></span>
      <span class="book-page-label" id="book-page-label"></span>
    </div>

    <button class="book-flip book-flip--prev" id="book-prev" type="button" aria-label="上一页">‹</button>
    <div class="book" id="book-volume">
      <div class="book-static book-static--left" id="book-static-left"></div>
      <div class="book-static book-static--right" id="book-static-right"></div>
      <div class="book-leaves" id="book-leaves"></div>
      <div class="book-spine" aria-hidden="true"></div>
    </div>
    <button class="book-flip book-flip--next" id="book-next" type="button" aria-label="下一页">›</button>
  </main>

  <aside class="book-toc" id="book-toc-panel" aria-label="目录" hidden>
    <button class="book-toc-close" id="book-toc-close" type="button" aria-label="关闭目录">×</button>
    <p class="book-toc-kicker">Contents</p>
    <h2 class="book-toc-title">目录</h2>
    <div class="book-toc-grid" id="book-toc-grid"></div>
  </aside>

  <script>window.BOOK_PHOTOS = __BOOK_PHOTOS__; window.BOOK_META = __BOOK_META__;</script>
  <script>
  (function () {
    "use strict";

    var photos = window.BOOK_PHOTOS || [];
    var meta = window.BOOK_META || {};
    var coverView = document.getElementById("cover-view");
    var coverEnter = document.getElementById("cover-enter");
    var coverBook = document.querySelector(".cover-book");
    var bookView = document.getElementById("book-stage");
    var leavesBox = document.getElementById("book-leaves");
    var staticLeft = document.getElementById("book-static-left");
    var staticRight = document.getElementById("book-static-right");
    var volume = document.getElementById("book-volume");
    var prevBtn = document.getElementById("book-prev");
    var nextBtn = document.getElementById("book-next");
    var labelEl = document.getElementById("book-page-label");
    var chapterEl = document.getElementById("book-chapter");
    var tocPanel = document.getElementById("book-toc-panel");
    var tocGrid = document.getElementById("book-toc-grid");
    var tocBtn = document.getElementById("book-toc");
    var tocClose = document.getElementById("book-toc-close");
    var coverBtn = document.getElementById("book-cover");
    var mobileQuery = window.matchMedia("(max-width: 760px)");
    var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var spreads = [];
    var leaves = [];
    var index = 0;
    var side = 0;
    var animating = false;

    function pad(n) { return n < 10 ? "0" + n : String(n); }
    function isMobile() { return mobileQuery.matches; }

    function chapterOf(p) { return (p && p.album) || meta.album || "画册"; }

    function ratioOf(p) { return (p.w || 3) / (p.h || 2); }
    function dirOf(p) {
      var r = ratioOf(p);
      if (r < 0.95) return "portrait";
      if (r < 1.15) return "square";
      if (r >= 1.45 && r <= 1.55) return "classic";
      if (r < 1.45) return "landscape";
      return "wide";
    }
    function variantFor(d) { return d === "classic" ? "landscape" : d; }
    function photoDesc(p, d) { return { kind: "photo", photo: p, variant: variantFor(d) }; }
    function blankDesc() { return { kind: "blank" }; }

    // 版式节奏：竖幅单/双页、横幅双图、跨页大图、横幅单页、留白页交替。
    // 竖幅一律单独一页或双竖图；横图分两类：接近 3:2 且间隔足够的才跨页，
    // 其余横图做单页大图或双图组合，避免全部硬塞进跨页。
    var plans = ["pair", "portrait", "pair", "single", "blank", "pair"];
    var cursor = 0;
    var lastType = "";
    var sinceSpread = 9;
    var turn = 0;

    while (cursor < photos.length) {
      var p = photos[cursor];
      var q = photos[cursor + 1];
      var d = dirOf(p);
      var d2 = q ? dirOf(q) : null;
      var plan = plans[turn % plans.length];
      var type, left, right, used = 1;

      if (d === "portrait") {
        if (d2 === "portrait" && chapterOf(q) === chapterOf(p)) {
          type = "portrait-pair";
          left = photoDesc(p, d);
          right = photoDesc(q, d2);
          used = 2;
        } else {
          type = "portrait-single";
          left = photoDesc(p, d);
          right = blankDesc();
        }
      } else if (d === "classic" && sinceSpread >= 4 && lastType !== "spread") {
        type = "spread";
        left = { kind: "spread", photo: p, half: "left" };
        right = { kind: "spread", photo: p, half: "right" };
        sinceSpread = 0;
      } else if (plan === "blank") {
        type = "blank";
        left = blankDesc();
        right = blankDesc();
        used = 0;
      } else if (d2 && d2 !== "portrait" && chapterOf(q) === chapterOf(p) && plan !== "single" && lastType !== "pair") {
        type = "pair";
        left = photoDesc(p, d);
        right = photoDesc(q, d2);
        used = 2;
      } else {
        type = "single";
        left = photoDesc(p, d);
        right = blankDesc();
      }

      if (type === lastType && type === "single" && d2 && d2 !== "portrait" && chapterOf(q) === chapterOf(p)) {
        type = "pair";
        left = photoDesc(p, d);
        right = photoDesc(q, d2);
        used = 2;
      }

      spreads.push({ left: left, right: right, chapter: chapterOf(p), type: type });
      cursor += used;
      lastType = type;
      sinceSpread++;
      turn++;
    }
    if (!spreads.length) {
      spreads.push({ left: blankDesc(), right: blankDesc(), chapter: meta.album || "画册", type: "blank" });
    }
    var chapters = [];
    spreads.forEach(function (sp, i) {
      var last = chapters[chapters.length - 1];
      if (!last || last.name !== sp.chapter) {
        chapters.push({ name: sp.chapter, from: i, to: i });
      } else {
        last.to = i;
      }
    });

    var withDividers = [];
    spreads.forEach(function (sp, i) {
      chapters.forEach(function (ch) {
        if (ch.from === i && chapters.indexOf(ch) > 0) {
          withDividers.push({
            left: { kind: "chapter", chapter: ch.name, number: chapters.indexOf(ch) + 1 },
            right: { kind: "blank" },
            chapter: ch.name
          });
        }
      });
      withDividers.push(sp);
    });
    spreads = withDividers;

    function currentChapter() {
      for (var i = index; i >= 0; i--) {
        if (spreads[i] && spreads[i].left.kind === "chapter") {
          return { number: spreads[i].left.number, name: spreads[i].left.chapter };
        }
      }
      return { number: 1, name: meta.album || "画册" };
    }

    function makePage(desc, pageSide) {
      var node = document.createElement("div");
      node.className = "book-page book-page--" + pageSide;
      if (desc.kind === "blank") {
        node.classList.add("book-page--blank");
        return node;
      }
      if (desc.kind === "chapter") {
        node.classList.add("book-page--chapter");
        var mark = document.createElement("div");
        mark.className = "book-chapter-mark";
        var num = document.createElement("span");
        num.className = "book-chapter-no";
        num.textContent = pad(desc.number);
        var name = document.createElement("span");
        name.className = "book-chapter-name";
        name.textContent = desc.chapter;
        mark.appendChild(num);
        mark.appendChild(name);
        node.appendChild(mark);
        return node;
      }
      if (desc.kind === "spread") {
        node.classList.add("book-page--spread");
        var bg = document.createElement("div");
        bg.className = "book-spread-image";
        bg.setAttribute("data-bg", desc.photo.src);
        bg.style.backgroundPosition = desc.half === "left" ? "left center" : "right center";
        node.appendChild(bg);
        return node;
      }
      node.classList.add("book-page--photo", "book-page--" + desc.variant);
      var fig = document.createElement("figure");
      fig.className = "book-photo";
      var a = document.createElement("a");
      a.className = "photo-link";
      a.setAttribute("href", desc.photo.href);
      a.setAttribute("data-caption", desc.photo.caption || "");
      if (desc.photo.location) a.setAttribute("data-location", desc.photo.location);
      a.setAttribute("data-photo-file", desc.photo.file);
      a.setAttribute("data-photo-path", desc.photo.path || desc.photo.file);
      var img = document.createElement("img");
      img.setAttribute("data-src", desc.photo.src);
      img.alt = desc.photo.caption || "";
      img.width = desc.photo.w;
      img.height = desc.photo.h;
      a.appendChild(img);
      fig.appendChild(a);
      node.appendChild(fig);
      return node;
    }

    function loadImages(node) {
      if (!node) return;
      var imgs = node.querySelectorAll("img[data-src]");
      for (var i = 0; i < imgs.length; i++) {
        imgs[i].src = imgs[i].getAttribute("data-src");
        imgs[i].removeAttribute("data-src");
      }
      var bgs = node.querySelectorAll("[data-bg]");
      for (var j = 0; j < bgs.length; j++) {
        bgs[j].style.backgroundImage = 'url("' + bgs[j].getAttribute("data-bg") + '")';
        bgs[j].removeAttribute("data-bg");
      }
    }

    var pages = [];
    spreads.forEach(function (sp) {
      pages.push({ desc: sp.left, side: "left" });
      pages.push({ desc: sp.right, side: "right" });
    });

    staticLeft.appendChild(makePage(pages[0].desc, "left"));
    var evenPages = pages.length % 2 === 0;
    staticRight.appendChild(makePage(evenPages ? pages[pages.length - 1].desc : { kind: "blank" }, "right"));

    var leafCount = Math.floor((pages.length - 1) / 2);
    for (var k = 0; k < leafCount; k++) {
      var leaf = document.createElement("div");
      leaf.className = "book-leaf";
      var front = makePage(pages[2 * k + 1].desc, "right");
      front.className += " book-face book-face--front";
      var back = makePage(pages[2 * k + 2].desc, "left");
      back.className += " book-face book-face--back";
      leaf.appendChild(front);
      leaf.appendChild(back);
      leavesBox.appendChild(leaf);
      leaves.push({ el: leaf, front: front, back: back });
    }

    var tocGroup = null;
    spreads.forEach(function (sp, i) {
      if (sp.left.kind === "chapter" || !tocGroup) {
        var title = document.createElement("p");
        title.className = "book-toc-group-title";
        var ch = sp.left.kind === "chapter"
          ? { number: sp.left.number, name: sp.left.chapter }
          : { number: 1, name: sp.chapter };
        title.textContent = pad(ch.number) + " · " + ch.name;
        tocGrid.appendChild(title);
        tocGroup = document.createElement("div");
        tocGroup.className = "book-toc-grid-row";
        tocGrid.appendChild(tocGroup);
      }
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = pad(i + 1);
      b.setAttribute("aria-label", "跳到第 " + (i + 1) + " 跨页");
      b.addEventListener("click", function () {
        tocPanel.hidden = true;
        goTo(i, 0);
      });
      tocGroup.appendChild(b);
    });

    function updateZ() {
      var total = leaves.length;
      leaves.forEach(function (item, k) {
        item.el.style.zIndex = String(k < index ? k + 1 : total * 2 - k + 1);
      });
    }

    function loadNear() {
      loadImages(staticLeft);
      loadImages(staticRight);
      [index - 1, index, index + 1].forEach(function (n) {
        if (!leaves[n]) return;
        loadImages(leaves[n].front);
        loadImages(leaves[n].back);
      });
    }

    function updateLabel() {
      if (isMobile()) {
        var pageNo = index * 2 + side + 1;
        labelEl.textContent = pad(pageNo) + " / " + pad(pages.length);
      } else {
        labelEl.textContent = pad(index + 1) + " / " + pad(spreads.length);
      }
    }

    function updateChapter() {
      var ch = currentChapter();
      chapterEl.textContent = pad(ch.number) + " · " + ch.name;
    }

    function applyMobileSide() {
      updateChapter();
      document.body.classList.toggle("book-side-right", side === 1);
      document.body.classList.toggle("book-at-start", index === 0 && side === 0);
      document.body.classList.toggle("book-at-end", index === spreads.length - 1 && side === 1);
      updateLabel();
    }

    function turnMs() { return isMobile() ? 700 : 1300; }

    function animateLeaf(delta, targetIndex) {
      var moving = leaves[targetIndex];
      if (!moving || reduceMotion) return;
      moving.el.classList.add(delta > 0 ? "is-turning-next" : "is-turning-prev");
      window.setTimeout(function () {
        moving.el.classList.remove("is-turning-next", "is-turning-prev");
      }, turnMs());
    }

    function goTo(next, direction) {
      index = Math.max(0, Math.min(next, spreads.length - 1));
      leaves.forEach(function (item, k) {
        item.el.classList.toggle("is-turned", k < index);
        item.el.classList.remove("is-turning-next", "is-turning-prev");
      });
      updateZ();
      volume.classList.toggle("is-spread", spreads[index] && spreads[index].type === "spread");
      if (direction && !reduceMotion) {
        animateLeaf(direction, direction > 0 ? index - 1 : index);
      }
      prevBtn.disabled = index === 0 && side === 0;
      nextBtn.disabled = index === spreads.length - 1 && side === 1;
      loadNear();
      applyMobileSide();
      if (window.SHIGUANG_LIGHTBOX && window.SHIGUANG_LIGHTBOX.refresh) {
        window.SHIGUANG_LIGHTBOX.refresh();
      }
    }

    function flip(delta) {
      if (animating) return;
      if (isMobile()) {
        var nextSide = side + delta;
        if (nextSide >= 0 && nextSide <= 1) {
          side = nextSide;
          animating = true;
          goTo(index, 0);
          animateLeaf(delta, index);
          window.setTimeout(function () { animating = false; }, reduceMotion ? 0 : turnMs() + 40);
          return;
        }
        if (delta > 0 && index < spreads.length - 1) {
          index++;
          side = 0;
        } else if (delta < 0 && index > 0) {
          index--;
          side = 1;
        } else {
          return;
        }
        animating = true;
        goTo(index, delta);
        window.setTimeout(function () { animating = false; }, reduceMotion ? 0 : turnMs() + 40);
        return;
      }
      var target = index + delta;
      if (target < 0 || target >= spreads.length) return;
      animating = true;
      goTo(target, delta);
      window.setTimeout(function () { animating = false; }, reduceMotion ? 0 : turnMs() + 40);
    }

    coverEnter.addEventListener("click", function () {
      if (!reduceMotion && coverBook) coverBook.classList.add("is-opening");
      window.setTimeout(function () {
        coverView.hidden = true;
        bookView.hidden = false;
        volume.classList.add("is-opening");
        window.setTimeout(function () { volume.classList.remove("is-opening"); }, 620);
        goTo(0, 0);
      }, reduceMotion ? 0 : 420);
    });
    coverBtn.addEventListener("click", function () {
      bookView.hidden = true;
      tocPanel.hidden = true;
      coverView.hidden = false;
      if (coverBook) coverBook.classList.remove("is-opening");
    });
    tocBtn.addEventListener("click", function () { tocPanel.hidden = false; });
    tocClose.addEventListener("click", function () { tocPanel.hidden = true; });
    tocPanel.addEventListener("click", function (event) {
      if (event.target === tocPanel) tocPanel.hidden = true;
    });
    prevBtn.addEventListener("click", function () { flip(-1); });
    nextBtn.addEventListener("click", function () { flip(1); });

    document.addEventListener("keydown", function (event) {
      if (document.body.classList.contains("lightbox-open")) return;
      if (!tocPanel.hidden) {
        if (event.key === "Escape") { event.preventDefault(); tocPanel.hidden = true; }
        return;
      }
      if (bookView.hidden) {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); coverEnter.click(); }
        return;
      }
      if (event.key === "ArrowLeft") { event.preventDefault(); flip(-1); }
      else if (event.key === "ArrowRight") { event.preventDefault(); flip(1); }
      else if (event.key === "Home") { event.preventDefault(); goTo(0, 0); }
      else if (event.key === "End") { event.preventDefault(); goTo(spreads.length - 1, 0); }
    });

    var touchX = 0;
    var touchY = 0;
    volume.addEventListener("touchstart", function (event) {
      if (event.touches.length !== 1) return;
      touchX = event.touches[0].clientX;
      touchY = event.touches[0].clientY;
    }, { passive: true });
    volume.addEventListener("touchend", function (event) {
      var t = event.changedTouches[0];
      if (!t) return;
      var dx = t.clientX - touchX;
      var dy = t.clientY - touchY;
      if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.2) flip(dx < 0 ? 1 : -1);
    }, { passive: true });

    goTo(0, 0);
  })();
  </script>
  <script src="js/main.js"></script>
</body>
</html>
"""


def select_book_photos(albums: list[Album], config: dict[str, Any]) -> list[Photo]:
    """默认取整个泉州册，再追加网页上手动加入的照片。"""
    if not albums:
        return []

    by_name: dict[str, Photo] = {}
    for album in albums:
        for photo in album.photos:
            photo.book_album = album.title
            by_name.setdefault(Path(photo.rel_source).name, photo)

    base_album = next((a for a in albums if a.title == config["album"]), None)
    removed = set(config["removed"])
    base = []
    if base_album:
        base = [p for p in base_album.photos if Path(p.rel_source).name not in removed]
    else:
        print(f"警告：画册默认册集「{config['album']}」不存在，画册只保留手动加入的照片。")

    result: list[Photo] = []
    seen: set[str] = set()
    for photo in base:
        key = str(photo.rel_source)
        if key not in seen:
            seen.add(key)
            result.append(photo)
    for name in config["added"]:
        photo = by_name.get(name)
        if not photo:
            continue
        key = str(photo.rel_source)
        if key not in seen:
            seen.add(key)
            result.append(photo)
    return result


def book_html(photos: list[Photo], meta: dict[str, str] | None = None) -> str:
    """把选中的照片渲染为唯一一本画册，不保留册集标题与选择器。"""
    from urllib.parse import quote as _urlquote

    meta = meta or {}
    title = meta.get("title") or "水上行走影像"
    author = meta.get("author") or "水上行走"
    year = meta.get("year") or str(datetime.now().year)

    data = []
    supported = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"}
    for photo in photos:
        view = photo.default
        original = "originals/" + _urlquote(str(photo.rel_source))
        # 画册优先直接使用原图；浏览器无法直接显示的格式才退回生成图。
        src = original if Path(photo.rel_source).suffix.lower() in supported else view["path"]
        data.append(
            {
                "src": src,
                "w": view["w"],
                "h": view["h"],
                "href": original,
                "caption": photo.caption,
                "location": photo.location,
                "file": Path(photo.rel_source).name,
                "path": str(photo.rel_source),
                "album": getattr(photo, "book_album", "") or meta.get("album", ""),
            }
        )

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    meta_payload = json.dumps(
        {"title": title, "author": author, "year": year, "album": meta.get("album", "")},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return (
        BOOK_TEMPLATE.replace("__BOOK_TITLE__", e(title))
        .replace("__BOOK_AUTHOR__", e(author))
        .replace("__BOOK_YEAR__", e(year))
        .replace("__BOOK_PHOTOS__", payload)
        .replace("__BOOK_META__", meta_payload)
    )


# ---------------------------------------------------------------------------
# 写文件与清理
# ---------------------------------------------------------------------------

def write_if_changed(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == content:
                return False
        except OSError:
            pass
    path.write_text(content, encoding="utf-8")
    return True


def cleanup_old(output: Path, old_files: list[str], new_files: set[str]) -> None:
    for rel in old_files:
        if rel in new_files:
            continue
        target = (output / rel).resolve()
        try:
            target.relative_to(output.resolve())
        except ValueError:
            continue
        if target.is_file():
            target.unlink()
        # 清理空的生成目录
        parent = target.parent
        generated_root = (output / "assets" / "generated").resolve()
        while parent != generated_root and generated_root in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="扫描 NAS 照片文件夹，生成静态画册页面。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--source", help="照片根目录，例如 /mnt/nas/photos")
    parser.add_argument("--config", default=str(ROOT / "gallery.config.json"),
                        help="可选配置文件")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT),
                        help="输出目录（网站根目录）")
    parser.add_argument("--album-depth", type=int, default=None,
                        help="第几层文件夹算一册：1=顶层，2=第二层，0=source 本身")
    parser.add_argument("--max-albums", type=int, default=None,
                        help="只生成前 N 册（按自然排序），用于分阶段发布")
    parser.add_argument("--max-edge", type=int, default=None,
                        help="大图最长边像素")
    parser.add_argument("--quality", type=int, default=None,
                        help="JPEG 质量 1-100")
    parser.add_argument("--cache", default=str(DEFAULT_CACHE),
                        help="构建缓存文件")
    parser.add_argument("--force", action="store_true",
                        help="忽略缓存，重新处理所有图片")
    parser.add_argument("--dry-run", action="store_true",
                        help="只扫描和统计，不写文件")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = load_json(Path(args.config))

    source_value = args.source or config.get("source")
    if not source_value:
        die("请用 --source 指定照片目录，或在 gallery.config.json 里设置 source")
    source = Path(source_value).expanduser().resolve()
    if not source.is_dir():
        die(f"照片目录不存在或不是目录：{source}")

    output = Path(args.output).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)

    depth = args.album_depth if args.album_depth is not None else int(config.get("album_depth", 1))
    max_edge = args.max_edge if args.max_edge is not None else int(config.get("max_edge", 1800))
    quality = args.quality if args.quality is not None else int(config.get("quality", 82))
    if depth < 0:
        die("--album-depth 不能小于 0")
    if not 1 <= quality <= 100:
        die("--quality 必须在 1 到 100 之间")

    cache_path = Path(args.cache).expanduser().resolve()
    cache_doc: dict[str, Any] = load_json(cache_path)
    options_key = f"v2:{max_edge}:{quality}:1800,1100,480"
    if cache_doc.get("options_key") != options_key:
        # 图片处理参数变化时只保留 AI 描述，缩略图等仍会重新生成。
        old_photos = cache_doc.get("photos") or {}
        cache: dict[str, Any] = {
            key: {"ai_description": value.get("ai_description", "")}
            for key, value in old_photos.items()
            if value.get("ai_description")
        }
    else:
        cache = cache_doc.get("photos") or {}
    old_files = cache_doc.get("files") or []

    print(f"照片目录：{source}")
    print(f"输出目录：{output}")
    print(f"册集层级：{depth}  ·  大图 {max_edge}px  ·  JPEG {quality}")
    print()

    roots = find_album_roots(source, depth)
    if args.max_albums is not None and args.max_albums >= 0:
        if args.max_albums == 0:
            roots = []
        else:
            roots = roots[:args.max_albums]
    if not roots:
        if args.dry_run:
            print("没有找到包含照片的册集文件夹")
            return
        print("没有找到包含照片的册集文件夹，生成空白相册。")
        write_if_changed(output / "gallery.html", gallery_html([], depth))
        write_if_changed(output / "map.html", map_page_html([]))
        write_if_changed(output / "js" / "site-stats.js", site_stats_js([]))
        book_photos.write_manifest(
            output, book_photos.load(args.config)["album"], []
        )
        return

    if args.dry_run:
        total = sum(1 for root in roots for _ in iter_images(root))
        print(f"试运行：{len(roots)} 个册集文件夹，约 {total} 张照片")
        for root in roots:
            print(f"  - {root.relative_to(source)}")
        return

    albums: list[Album] = []
    slug_registry: set[str] = set()
    # 记录本次真正处理过的照片（含因内容重复被去重跳过的），
    # 收尾时据此保留缓存条目，避免下次重建重复缩放编码。
    processed: set[str] = set()
    for root in roots:
        rel = root.relative_to(source)
        print(f"扫描：{rel}")
        album = build_album(
            source, output, root, depth, cache, options_key,
            max_edge, quality, args.force, slug_registry, processed,
        )
        if album:
            albums.append(album)
            print(f"  ✓ {album.title} · {album.count} 张 · {len(album.chapters)} 章")
        else:
            print("  - 跳过（没有可用照片）")

    book_config = book_photos.load(args.config)

    if not albums:
        print("所有文件夹都没有可用照片，生成空白相册。")
        write_if_changed(output / "gallery.html", gallery_html([], depth))
        write_if_changed(output / "map.html", map_page_html([]))
        write_if_changed(output / "js" / "site-stats.js", site_stats_js([]))
        book_photos.write_manifest(output, book_config["album"], [])
        return

    # 新册在前；同一年按标题排序。
    albums.sort(key=lambda a: (a.year or "", a.title), reverse=True)

    global NAV_YEARS
    nav_years = {
        (a.rel.split("/")[1] if len(a.rel.split("/")) > 1 else (a.year or "其他"))
        for a in albums
        if a.rel == "数码" or a.rel.startswith("数码/")
    }
    empty_years = find_empty_year_dirs(source)
    nav_years.update(empty_years)
    if nav_years:
        NAV_YEARS = tuple(sorted(nav_years, reverse=True))

    book_selected = select_book_photos(albums, book_config)

    new_files: set[str] = {
        "gallery.html", "map.html", book_photos.MANIFEST_NAME,
        "js/site-stats.js",
    }
    pages: dict[str, str] = {
        "gallery.html": gallery_html(albums, depth, empty_years),
        "map.html": map_page_html(albums),
        "js/site-stats.js": site_stats_js(albums),
    }

    for index, album in enumerate(albums, start=1):
        next_album = albums[index] if index < len(albums) else None
        pages[album.page_name] = album_html(album, index, len(albums), next_album)
        new_files.add(album.page_name)
        for photo in album.photos:
            for item in photo.outputs.values():
                new_files.add(item["path"])

    # 页面级注入 Watermark APP 的品牌图标库，供缩略图 <use> 引用
    symbols_file = Path(__file__).resolve().parent.parent / "brand-symbols.html"
    if symbols_file.exists():
        symbols = symbols_file.read_text(encoding="utf-8")
        for name, content in list(pages.items()):
            if name.endswith(".html"):
                m = re.search(r"<body[^>]*>", content)
                if m:
                    pages[name] = content[:m.end()] + "\n" + symbols + content[m.end():]

    if args.dry_run:
        print()
        print(f"试运行：{len(albums)} 册，{sum(a.count for a in albums)} 张照片")
        print(f"将生成 {len(pages)} 个页面，{len(new_files) - len(pages)} 个图片文件")
        return

    changed = 0
    for name, content in pages.items():
        if write_if_changed(output / name, content):
            changed += 1
            print(f"写入：{name}")

    book_photos.write_manifest(
        output,
        book_config["album"],
        [Path(p.rel_source).name for p in book_selected],
    )

    cleanup_old(output, old_files, new_files)

    active_keys = {str(p.source.resolve()) for a in albums for p in a.photos}
    # processed 覆盖了所有真正处理过的照片，
    # active_keys 兜住那些因内容重复去重、没进 photos 列表的照片。
    active_keys |= processed
    cache = {key: value for key, value in cache.items() if key in active_keys}

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_doc = {
        "options_key": options_key,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(source),
        "files": sorted(new_files),
        "photos": cache,
    }
    cache_path.write_text(
        json.dumps(cache_doc, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print()
    print(f"完成：{len(albums)} 册，{sum(a.count for a in albums)} 张照片，{changed} 个页面有更新")
    print(f"打开：{output / 'gallery.html'}")
    print(f"缓存：{cache_path}")


if __name__ == "__main__":
    main()
