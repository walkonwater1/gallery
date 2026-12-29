#!/usr/bin/env python3
"""水上行走画册统一入口：生成部署 + 相册管理命令。

所有相册相关操作都收敛到本脚本，盒子上不再需要 /root/start_sh/ 下的相册脚本。

用法：
  python3 deploy.py [update] [源目录] [最大册数]   生成并部署（默认）
  python3 deploy.py cover [参数...]                 设置/列出封面（set_cover.py）
  python3 deploy.py hide [参数...]                  隐藏/恢复照片（hide_photo.py）
  python3 deploy.py book [参数...]                  画册清单（book_photos.py）
  python3 deploy.py tag [参数...]                   标注景点（tag_photos.py）
  python3 deploy.py caption [参数...]               批量生成照片描述（短时启停 3090 Ollama）
  python3 deploy.py similar [参数...]               找相似向量索引（build_similar_index.py）
  python3 deploy.py install                         首次安装（install-h618.sh）
"""
from __future__ import annotations

import os
import re
import sys
import shutil
import fcntl
import subprocess
from datetime import datetime
from pathlib import Path

WORK = Path('/root/lixin/digital_album')
SITE = Path('/srv/digital_album')

# 子命令 → 实际执行的脚本（相对 WORK）
TOOLS = {
    'cover': 'tools/set_cover.py',
    'hide': 'tools/hide_photo.py',
    'book': 'tools/book_photos.py',
    'tag': 'tools/tag_photos.py',
    'caption': 'tools/caption_once.py',
    'similar': 'tools/build_similar_index.py',
}


def dispatch(command: str, args: list[str]) -> None:
    if command == 'install':
        script = WORK / 'deploy/install-h618.sh'
        subprocess.run(['bash', str(script)] + args, check=True)
        return
    script = WORK / TOOLS[command]
    subprocess.run([sys.executable, str(script)] + args, check=True, cwd=script.parent)


def album_years(src: Path) -> tuple[str, ...]:
    """数码/ 下实际存在的年份目录（含尚未放照片的年份），降序。"""
    digital = Path(src) / '数码'
    years: set[str] = set()
    if digital.is_dir():
        for item in digital.iterdir():
            if item.is_dir() and re.fullmatch(r"\d{4}", item.name):
                years.add(item.name)
    return tuple(sorted(years, reverse=True)) or ('2026', '2025', '2024', '2023', '2022')


def nav_html(active: str, years_list: tuple[str, ...] | None = None) -> str:
    mp = ' aria-current="page"' if active == 'map' else ''
    years = ''.join(
        f'<a href="index.html#year-{y}">{y}</a>'
        for y in (years_list or album_years(WORK / 'photograph'))
    )
    return (
        '<nav class="site-nav" id="site-nav" aria-label="主导航">'
        f'{years}'
        '<a href="index.html#film">胶片 <span>Film</span></a>'
        f'<a href="map.html"{mp}>足迹 <span>Map</span></a>'
        '</nav>'
    )


def foot_nav_html(years_list: tuple[str, ...] | None = None) -> str:
    years = ''.join(
        f'<a href="index.html#year-{y}">{y}</a>'
        for y in (years_list or album_years(WORK / 'photograph'))
    )
    return (
        '<nav class="footer-nav" aria-label="页脚导航">'
        f'{years}'
        '<a href="index.html#film">胶片</a>'
        '<a href="map.html">足迹地图</a>'
        '</nav>'
    )


def copy_generated(src: Path, dest: Path) -> None:
    """把生成图复制到站点目录。

    生成图有 2.4G / 16584 个文件，全量 copytree 每次要一分多钟。
    缩略图文件名带内容指纹（{digest}-{edge}.jpg），内容不变文件名就不变，
    所以用 rsync 做增量复制：未变化的文件直接跳过，省掉绝大部分 IO。
    rsync 不可用或失败时回退到 copytree，保证部署总能完成。
    """
    if shutil.which('rsync'):
        result = subprocess.run(
            ['rsync', '-a', '--delete', f'{src}/', f'{dest}/'],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            return
        print('rsync 失败，回退到整体复制：' + (result.stderr or '').strip()[-200:])
        if dest.exists():
            shutil.rmtree(dest)
    shutil.copytree(src, dest)


def update(src: Path, max_albums: int | None) -> None:
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    main = f'album_{stamp}.html'
    prefix = f'album_{stamp}-'
    nav_years = album_years(src)

    def clean(html: str, active: str = 'gallery') -> str:
        html = re.sub(r'<nav class="site-nav".*?</nav>', nav_html(active, nav_years), html, flags=re.S)
        html = re.sub(r'<nav class="footer-nav".*?</nav>', foot_nav_html(nav_years), html, flags=re.S)
        html = re.sub(r'<a class="text-link" href="albums\.html">返回手工册集</a>', '', html)
        html = re.sub(
            r'href="gallery-([^"]+\.html)"',
            lambda m: f'href="{prefix}{m.group(1)}"',
            html,
        )
        html = html.replace('href="gallery.html"', 'href="index.html"')
        html = html.replace('href="css/style.css"', f'href="css/style.css?v={stamp}"')
        html = html.replace('href="css/map.css"', f'href="css/map.css?v={stamp}"')
        html = html.replace('href="css/globe.css"', f'href="css/globe.css?v={stamp}"')
        html = html.replace('href="css/similar.css"', f'href="css/similar.css?v={stamp}"')
        html = html.replace('src="js/main.js"', f'src="js/main.js?v={stamp}"')
        html = html.replace('src="js/similar.js"', f'src="js/similar.js?v={stamp}"')
        html = html.replace('src="js/map.js"', f'src="js/map.js?v={stamp}"')
        html = html.replace('src="js/globe.js"', f'src="js/globe.js?v={stamp}"')
        html = html.replace('src="js/site-stats.js"', f'src="js/site-stats.js?v={stamp}"')
        html = html.replace('href="assets/favicon.svg"', f'href="assets/favicon.svg?v={stamp}"')
        return html

    # 同一时间只允许一个重建；等待锁而不是跳过，确保每次删除最终都会被生成
    lock_file = Path('/tmp/digital-album-deploy.lock').open('w')
    fcntl.flock(lock_file, fcntl.LOCK_EX)
    print(f'源目录: {src}')
    print(f'时间戳: {stamp}')

    # 1. 生成
    cmd = [sys.executable, str(WORK / 'tools/build_gallery.py'),
           '--source', str(src), '--config', str(WORK / 'gallery.config.json')]
    if max_albums is not None:
        cmd += ['--max-albums', str(max_albums)]
    subprocess.run(cmd, check=True, cwd=WORK)

    # 2. 精简 + 部署到带时间戳的新文件名（浏览器无缓存）
    gallery = clean((WORK / 'gallery.html').read_text(encoding='utf-8'))
    (SITE / main).write_text(gallery, encoding='utf-8')
    (SITE / 'index.html').write_text(gallery, encoding='utf-8')

    count = 0
    for p in sorted(WORK.glob('gallery-*.html')):
        html = clean(p.read_text(encoding='utf-8'))
        slug = p.stem[len('gallery-'):]
        (SITE / f'{prefix}{slug}.html').write_text(html, encoding='utf-8')
        count += 1

    map_src = WORK / 'map.html'
    if map_src.exists():
        (SITE / 'map.html').write_text(
            clean(map_src.read_text(encoding='utf-8'), 'map'), encoding='utf-8'
        )
        print('写入：map.html（足迹地图）')

    # 同步相册前端源码：水印风格、灯箱逻辑、样式都随一键部署一起更新
    for folder in ('css', 'js'):
        src_dir = WORK / folder
        dst_dir = SITE / folder
        if src_dir.exists():
            dst_dir.mkdir(parents=True, exist_ok=True)
            for item in src_dir.iterdir():
                if item.is_file():
                    shutil.copy2(item, dst_dir / item.name)

    # 3. 同步生成图到站点目录
    #    直接就地增量同步：rsync 逐个文件用临时文件+改名，站点全程可用，
    #    不会出现「先删旧目录再拷 2.4G」期间所有图片 404 的空窗。
    if (WORK / 'assets/generated').exists():
        dest = SITE / 'assets/generated'
        copy_generated(WORK / 'assets/generated', dest)
        for root, dirs, files in os.walk(dest):
            for name in dirs + files:
                shutil.chown(os.path.join(root, name), 33, 33)

    # 4. 旧时间戳页面转为轻量重定向，避免浏览器/书签缓存旧链接后打不开
    latest_by_slug = {
        p.name[len(prefix):]: p.name
        for p in SITE.glob(f'{prefix}*.html')
    }
    for p in SITE.glob('album_*.html'):
        if p.name == main or p.name.startswith(prefix):
            continue
        slug = re.sub(r'^album_\d{8}_\d{6}-', '', p.name)
        target = latest_by_slug.get(slug)
        if target:
            redirect = (
                '<!doctype html><meta charset="utf-8">'
                f'<meta http-equiv="refresh" content="0;url={target}">'
                f'<script>location.replace("{target}")</script>'
            )
            if p.read_text(encoding='utf-8') != redirect:
                p.write_text(redirect, encoding='utf-8')
        else:
            p.unlink()

    print(f'完成：{count} 册，入口 index.html，新页面 {main}')


def main(argv: list[str]) -> None:
    if not argv:
        update(Path('/root/lixin/digital_album/photograph'), None)
        return
    first = argv[0]
    if first in TOOLS or first == 'install':
        dispatch(first, argv[1:])
        return
    if first == 'update':
        argv = argv[1:]
    src = Path(argv[0]) if len(argv) > 0 else Path('/root/lixin/digital_album/photograph')
    max_albums = int(argv[1]) if len(argv) > 1 else None
    update(src, max_albums)


if __name__ == '__main__':
    main(sys.argv[1:])
