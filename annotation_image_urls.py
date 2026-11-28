#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
annotation_image_urls.py  —  为每条标注生成 IIIF Image API 的图像区域 URL

输入：parse_annotation_list.py 产出的 annotations.csv（或同结构 CSV），
      其中含画布坐标、图像坐标、画布 URI、Manifest URI。
处理：
  1. 从 Manifest 里找画布的图像服务（v2 service / v3 body.service）；
     找不到就用图片 URL 反推（/i/{id}.jpg → /i/{id}），并校验 info.json。
  2. 读 info.json，确认 IIIF 版本与 compliance level。
  3. 按 Image API 拼区域 URL：{base}/{x},{y},{w},{h}/{size}/0/default.jpg
  4. 可选：HEAD 检查状态、下载整图并裁出每个区域、生成 Content State 链接。

用法：
  python annotation_image_urls.py annotations.csv --out urls.csv --md urls.md --crops crops
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urldefrag
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_annotation_list import canvases_of, load_json  # noqa: E402

UA = "iiif-region-url-builder/1.0"


# --------------------------------------------------------------------------
# 读取与解析
# --------------------------------------------------------------------------
def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def canvas_image(canvas):
    """返回 (图片 URL, 图片宽, 图片高)。"""
    images = canvas.get("images") or []
    if images:
        res = images[0].get("resource") or {}
        return res.get("@id") or res.get("id"), res.get("width"), res.get("height")
    for page in canvas.get("items", []) or []:
        for ann in page.get("items", []) or []:
            body = ann.get("body") or {}
            if body:
                return body.get("@id") or body.get("id"), body.get("width"), body.get("height")
    return None, None, None


def canvas_service(canvas):
    """从画布的图像标注里取 IIIF Image 服务基址（v2/v3 均可）。"""
    def sid(svc):
        if isinstance(svc, dict):
            return svc.get("@id") or svc.get("id")
        if isinstance(svc, list) and svc and isinstance(svc[0], dict):
            return svc[0].get("@id") or svc[0].get("id")
        return None

    for img in canvas.get("images") or []:
        base = sid((img.get("resource") or {}).get("service"))
        if base:
            return base
    for page in canvas.get("items", []) or []:
        for ann in page.get("items", []) or []:
            base = sid((ann.get("body") or {}).get("service"))
            if base:
                return base
    return None


def derive_service_base(image_url):
    """没有 service 块时，从 /i/{id}.jpg 推出 /i/{id}。"""
    if not image_url:
        return None
    head, _, name = image_url.rpartition("/")
    if not head:
        return None
    name = re.sub(r"\.(jpe?g|png|tiff?|webp|jp2)$", "", name, flags=re.I)
    return f"{head}/{name}"


def get_json(url, timeout=20):
    req = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_status(url, timeout=10):
    """HEAD 检查；服务器不支持 HEAD 时退回 GET 只读首字节。"""
    try:
        req = Request(url, method="HEAD", headers={"User-Agent": UA})
        with urlopen(req, timeout=timeout) as resp:
            return resp.status
    except HTTPError as exc:
        if exc.code in (405, 501):
            try:
                req = Request(url, headers={"User-Agent": UA, "Range": "bytes=0-0"})
                with urlopen(req, timeout=timeout) as resp:
                    return resp.status
            except HTTPError as exc2:
                return exc2.code
            except Exception:  # noqa: BLE001
                return None
        return exc.code
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------
# 服务发现
# --------------------------------------------------------------------------
def resolve_service(manifest, canvas_uri, manifest_cache):
    """按 服务块 → 图片 URL 反推 的顺序找到可用的 info.json。"""
    candidates = []
    image_url = None
    if manifest:
        for canvas in canvases_of(manifest):
            cid = canvas.get("@id") or canvas.get("id") or ""
            if urldefrag(cid)[0] != urldefrag(canvas_uri or "")[0]:
                continue
            svc = canvas_service(canvas)
            if svc:
                candidates.append(svc)
            image_url, _, _ = canvas_image(canvas)
            break
    derived = derive_service_base(image_url)
    if derived:
        candidates.append(derived)

    seen = set()
    for base in candidates:
        base = base.rstrip("/")
        if base in seen:
            continue
        seen.add(base)
        try:
            info = get_json(f"{base}/info.json")
        except Exception:  # noqa: BLE001
            continue
        return base, info, image_url
    return None, None, image_url


def service_level(info):
    profile = info.get("profile") or []
    if isinstance(profile, dict):
        profile = [profile.get("level")]
    joined = " ".join(str(p) for p in profile)
    m = re.search(r"level(\d)", joined)
    return f"level{m.group(1)}" if m else "unknown"


def service_version(info):
    ctx = info.get("@context") or ""
    return 3 if "/3/" in ctx or "image/3" in ctx else 2


def region_url(base, x, y, w, h, version):
    x, y, w, h = (int(round(float(v))) for v in (x, y, w, h))
    size = "max" if version == 3 else "full"
    return f"{base}/{x},{y},{w},{h}/{size}/0/default.jpg", (x, y, w, h)


# --------------------------------------------------------------------------
# 裁切（当图像服务不支持区域时，本地给出可用结果）
# --------------------------------------------------------------------------
def download_image(url):
    req = Request(url, headers={"User-Agent": UA})
    with urlopen(req, timeout=60) as resp:
        from io import BytesIO
        return BytesIO(resp.read())


def safe_name(text, index):
    name = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (text or "").strip()) or "region"
    return f"{index:02d}_{name}.png"


def make_crops(rows, source, out_dir, info_width=None, info_height=None):
    from PIL import Image

    os.makedirs(out_dir, exist_ok=True)
    img = Image.open(source)
    img = img.convert("RGB")
    sx = (img.width / float(info_width)) if info_width else 1.0
    sy = (img.height / float(info_height)) if info_height else 1.0
    paths = []
    for row in rows:
        x, y, w, h = (float(row[k]) for k in ("图像x", "图像y", "图像w", "图像h"))
        box = (int(round(x * sx)), int(round(y * sy)),
               int(round((x + w) * sx)), int(round((y + h) * sy)))
        crop = img.crop(box)
        path = os.path.join(out_dir, safe_name(row.get("文字"), int(row["序号"])))
        crop.save(path)
        paths.append(path)
    return paths


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="为标注生成 IIIF Image API 区域 URL")
    ap.add_argument("csv", help="annotations.csv")
    ap.add_argument("--manifest", help="Manifest URL（默认取 CSV 里的 Manifest 列）")
    ap.add_argument("--image-service", help="直接指定 IIIF Image 服务基址（跳过自动发现）")
    ap.add_argument("--out", help="输出 CSV")
    ap.add_argument("--md", help="输出 Markdown 表")
    ap.add_argument("--crops", help="裁切图输出目录")
    ap.add_argument("--source-image", help="裁切用源图（默认下载整图）")
    ap.add_argument("--no-check", action="store_true", help="不检查 URL 状态")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    rows = read_rows(args.csv)
    if not rows:
        print("CSV 为空", file=sys.stderr)
        return 1

    manifest_url = args.manifest or rows[0].get("Manifest")
    manifest = None
    if manifest_url:
        try:
            manifest = load_json(manifest_url)
        except Exception as exc:  # noqa: BLE001
            print(f"Manifest 读取失败（{manifest_url}）：{exc}", file=sys.stderr)

    service_cache = {}
    enriched = []
    for row in rows:
        canvas_uri = row.get("画布URI")
        key = (manifest_url, canvas_uri)
        if key in service_cache:
            base, info, image_url = service_cache[key]
        elif args.image_service:
            base = args.image_service.rstrip("/")
            try:
                info = get_json(f"{base}/info.json")
            except Exception:  # noqa: BLE001
                info = None
            image_url = None
            service_cache[key] = (base, info, image_url)
        else:
            base, info, image_url = resolve_service(manifest, canvas_uri, service_cache)
            service_cache[key] = (base, info, image_url)
        if not base or not info:
            print(f"找不到 {canvas_uri} 的 IIIF Image 服务", file=sys.stderr)
            return 2
        version = service_version(info)
        level = service_level(info)
        url, region = region_url(base, row["图像x"], row["图像y"],
                                 row["图像w"], row["图像h"], version)
        status = None if args.no_check else http_status(url)
        enriched.append({**row, "服务基址": base, "版本": f"v{version}",
                         "级别": level, "IIIF区域URL": url, "区域": region,
                         "状态": status, "info": info, "原图URL": image_url})

    # 裁切
    crop_paths = []
    if args.crops:
        source = args.source_image
        if not source:
            # 优先用 Manifest 里的原图（本机 etu 的 /full/ 只返回 4000px  rendition）
            image_url = enriched[0].get("原图URL")
            if image_url:
                source = download_image(image_url)
            else:
                base = enriched[0]["服务基址"]
                version = service_version(enriched[0]["info"])
                source = download_image(
                    f"{base}/full/{'max' if version == 3 else 'full'}/0/default.jpg")
        info = enriched[0]["info"]
        crop_paths = make_crops(rows, source, args.crops,
                                info.get("width"), info.get("height"))

    # 输出 CSV
    if args.out:
        cols = ["序号", "文字", "标签", "图像x", "图像y", "图像w", "图像h",
                "IIIF区域URL", "状态", "级别", "ContentState", "裁切图"]
        with open(args.out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(cols)
            for i, row in enumerate(enriched):
                x, y, w, h = row["区域"]
                cx, cy, cw, ch = (int(round(float(row[k])))
                                  for k in ("画布x", "画布y", "画布w", "画布h"))
                writer.writerow([
                    row["序号"], row.get("文字"), row.get("标签"), x, y, w, h,
                    row["IIIF区域URL"], row["状态"], row["级别"],
                    f"{urldefrag(row.get('画布URI') or '')[0]}#xywh={cx},{cy},{cw},{ch}",
                    os.path.basename(crop_paths[i]) if crop_paths else "",
                ])

    # 输出 Markdown
    if args.md:
        base = enriched[0]["服务基址"]
        level = enriched[0]["级别"]
        lines = [f"图像服务：`{base}`（IIIF Image API {enriched[0]['版本']}，{level}）", "",
                 "| # | 文字 | 图像区域 x,y,w,h | IIIF 区域 URL | 状态 |",
                 "|---|---|---|---|---|"]
        for row in enriched:
            x, y, w, h = row["区域"]
            lines.append(f"| {row['序号']} | {row.get('文字') or '—'} | {x}, {y}, {w}, {h} "
                         f"| {row['IIIF区域URL']} | {row['状态']} |")
        with open(args.md, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    # 控制台摘要
    print(f"服务基址: {enriched[0]['服务基址']}")
    print(f"版本/级别: {enriched[0]['版本']} {enriched[0]['级别']}")
    for row in enriched:
        x, y, w, h = row["区域"]
        print(f"  #{row['序号']} {row.get('文字') or '':<6} {x},{y},{w},{h}  "
              f"[{row['状态']}]  {row['IIIF区域URL']}")
    if crop_paths:
        print(f"裁切图: {len(crop_paths)} 张 → {args.crops}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
