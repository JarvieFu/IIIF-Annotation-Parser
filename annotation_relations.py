#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
annotation_relations.py — IIIF 标注视觉关系分析器

核心任务：把每条标注的矩形（x, y, w, h）当作平面上的一个框，计算同一画布上
两两之间的视觉关系：

  包含 contains   A 完全落在 B 的框内（可容忍少量取整误差）
  交叉 overlaps   A、B 的内部区域有重叠，但不构成包含
  相接 touches    两框边界接触（间距 <= 接触容差），但内部不重叠
  邻近 near      既无包含/交叉/相接，且边框间距与中心距同时小于阈值
  重合 same       几乎完全相同的两个框（重复标注）

  方位 direction  独立维度：每对输出 A→B 与 B→A 两条有向记录（上/下/左/右/左上/右上/左下/右下）

输入兼容：
  1. sc:AnnotationList（Open Annotation / Presentation 2，SAS 导出）
  2. AnnotationPage / AnnotationCollection / 单条 Annotation（W3C v3）
  3. parse_annotation_list.py 产出的 parsed.json（记录数组）
  4. 分析器自己产出的 relations JSON（可再次渲染）

输出：控制台摘要 + JSON / CSV 长表 / Markdown 报告 / 交互式 HTML / 静态 PNG。

用法示例：
  python annotation_relations.py annotations.json --outdir relations/
  python annotation_relations.py annotations.json --manifest URL --image scroll.png \\
      --json r.json --csv r.csv --md r.md --html r.html --png r.png
  python annotation_relations.py --self-test
"""

from __future__ import annotations

import argparse
import base64
import copy
import csv
import io
import json
import math
import os
import re
from html import escape as html_escape
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from parse_annotation_list import (  # noqa: E402
    annotations_of,
    build_record,
    canvas_info,
    load_json,
    looks_like_annotation,
)

TOOL_VERSION = "0.5.3"
DEFAULT_NEAR_REL = 0.35
DEFAULT_NEAR_CENTER_REL = 2.5
DEFAULT_DIRECTION_MAX_REL = 2.5
DEFAULT_DIRECTION_MAX_CENTER = 0.0
DEFAULT_NEAR_PX = 8.0
DEFAULT_TOUCH_TOL = 0.5
DEFAULT_CONTAIN_TOL = 0.005
DEFAULT_EQUAL_TOL = 0.005

REL_ORDER = ["same", "contains", "overlaps", "touches", "near"]
REL_CN = {
    "same": "重合",
    "contains": "包含",
    "overlaps": "交叉",
    "touches": "相接",
    "near": "邻近",
}
DIR_ORDER = ["above", "below", "left", "right",
             "above-left", "above-right", "below-left", "below-right"]
DIR_CN = {
    "right": "右",
    "below-right": "右下",
    "below": "下",
    "below-left": "左下",
    "left": "左",
    "above-left": "左上",
    "above": "上",
    "above-right": "右上",
}
DIR_INVERSE = {
    "right": "left",
    "left": "right",
    "above": "below",
    "below": "above",
    "above-left": "below-right",
    "below-right": "above-left",
    "above-right": "below-left",
    "below-left": "above-right",
}
KIND_COLOR = {
    "transcription": "#2f7fd8",
    "person": "#2e9e5b",
    "thing": "#d9822b",
    "other": "#8e44ad",
}
REL_COLOR = {
    "same": "#5b5b5b",
    "contains": "#8e44ad",
    "overlaps": "#d64545",
    "touches": "#2f7fd8",
    "near": "#e08a1e",
}


# --------------------------------------------------------------------------
# 几何
# --------------------------------------------------------------------------
@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float

    def __post_init__(self):
        if self.w < 0:
            self.x += self.w
            self.w = -self.w
        if self.h < 0:
            self.y += self.h
            self.h = -self.h

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    @property
    def area(self) -> float:
        return self.w * self.h

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    def as_list(self):
        return [round(self.x, 2), round(self.y, 2), round(self.w, 2), round(self.h, 2)]


def intersection(a: Rect, b: Rect):
    x0 = max(a.x, b.x)
    y0 = max(a.y, b.y)
    x1 = min(a.x2, b.x2)
    y1 = min(a.y2, b.y2)
    if x1 <= x0 or y1 <= y0:
        return None
    return Rect(x0, y0, x1 - x0, y1 - y0)


def gap_components(a: Rect, b: Rect):
    """两框在 x / y 方向的空隙；重叠时为 0。"""
    dx = max(0.0, max(a.x - b.x2, b.x - a.x2))
    dy = max(0.0, max(a.y - b.y2, b.y - a.y2))
    return dx, dy


def gap_distance(a: Rect, b: Rect) -> float:
    dx, dy = gap_components(a, b)
    return math.hypot(dx, dy)


def nearest_points(a: Rect, b: Rect):
    """两框之间最近的一对点（轴对齐矩形，距离 > 0 时取角点组合）。"""
    best = None
    for ax in (a.x, a.x2):
        for ay in (a.y, a.y2):
            for bx in (b.x, b.x2):
                for by in (b.y, b.y2):
                    d = math.hypot(ax - bx, ay - by)
                    if best is None or d < best[0]:
                        best = (d, (ax, ay), (bx, by))
    return (best[1], best[2]) if best else ((a.cx, a.cy), (b.cx, b.cy))


def union_rect(rects):
    rects = [r for r in rects if r is not None]
    if not rects:
        return None
    x0 = min(r.x for r in rects)
    y0 = min(r.y for r in rects)
    x1 = max(r.x2 for r in rects)
    y1 = max(r.y2 for r in rects)
    return Rect(x0, y0, x1 - x0, y1 - y0)


def direction_of(a: Rect, b: Rect) -> str:
    """以 A 为参照，B 的八方向。y 轴向下。"""
    dx = b.cx - a.cx
    dy = b.cy - a.cy
    if dx == 0 and dy == 0:
        return "same"
    sectors = ["right", "below-right", "below", "below-left",
               "left", "above-left", "above", "above-right"]
    idx = int(round(math.atan2(dy, dx) / (math.pi / 4.0))) % 8
    return sectors[idx]


def relative_direction_of(a: Rect, b: Rect) -> str:
    """以 B 为参照，A 的八方向（输出统一为“A 相对 B”）。"""
    return direction_of(b, a)


# --------------------------------------------------------------------------
# 参数与分类
# --------------------------------------------------------------------------
@dataclass
class Config:
    contain_tol: float = DEFAULT_CONTAIN_TOL
    near_rel: float = DEFAULT_NEAR_REL
    near_center_rel: float = DEFAULT_NEAR_CENTER_REL
    direction_max_rel: float = DEFAULT_DIRECTION_MAX_REL
    direction_max_center: float = DEFAULT_DIRECTION_MAX_CENTER
    near_px: float = DEFAULT_NEAR_PX
    touch_tol: float = DEFAULT_TOUCH_TOL
    equal_tol: float = DEFAULT_EQUAL_TOL
    min_area: float = 0.0
    include_same: bool = False
    relations: set = field(default_factory=lambda: set(REL_ORDER) - {"same"})

    def as_dict(self):
        return {
            "contain_tol": self.contain_tol,
            "near_rel": self.near_rel,
            "near_center_rel": self.near_center_rel,
            "direction_max_rel": self.direction_max_rel,
            "direction_max_center": self.direction_max_center,
            "near_px": self.near_px,
            "touch_tol": self.touch_tol,
            "equal_tol": self.equal_tol,
            "min_area": self.min_area,
            "include_same": self.include_same,
            "topology_types": sorted(self.relations),
        }

    def summary_text(self):
        return ("包含容差 {:.1%}（子框面积） · 邻近：边框间距 max({:g}px, {:g}×等效边长) "
                "且中心距 max({:g}px, {:g}×等效边长) · 方位截断 {:g}×等效边长 · "
                "接触容差 {:g}px").format(
                    self.contain_tol, self.near_px, self.near_rel,
                    self.near_px, self.near_center_rel,
                    self.near_px, self.direction_max_rel, self.touch_tol)


def classify(a: Rect, b: Rect, cfg: Config):
    """返回 (type, canonical_a, canonical_b, metrics)；无关系返回 None。

    对称关系 canonical 顺序保持 (a, b)；包含关系 canonical_a 是父框。
    """
    inter = intersection(a, b)
    inter_area = inter.area if inter else 0.0
    area_a, area_b = a.area, b.area
    union_area = area_a + area_b - inter_area
    iou = inter_area / union_area if union_area > 0 else 0.0
    ratio_a = inter_area / area_a if area_a > 0 else 0.0
    ratio_b = inter_area / area_b if area_b > 0 else 0.0
    gap_dx, gap_dy = gap_components(a, b)
    gap = math.hypot(gap_dx, gap_dy)
    center_dx = b.cx - a.cx
    center_dy = b.cy - a.cy
    center_distance = math.hypot(center_dx, center_dy)
    ref = min(math.sqrt(area_a), math.sqrt(area_b))
    if ref <= 0:
        ref = max(a.w, a.h, b.w, b.h) / 2.0
    normalized_gap = gap / ref if ref > 0 else 0.0
    normalized_center = center_distance / ref if ref > 0 else 0.0
    gap_threshold = max(cfg.near_px, cfg.near_rel * ref)
    center_threshold = max(cfg.near_px, cfg.near_center_rel * ref)
    metrics = {
        "iou": round(iou, 4),
        "overlap_a": round(ratio_a, 4),
        "overlap_b": round(ratio_b, 4),
        "intersection_area": round(inter_area, 2),
        "intersection": inter.as_list() if inter else None,
        "gap": round(gap, 2),
        "center_distance": round(center_distance, 2),
        "normalized_gap": round(normalized_gap, 4),
        "normalized_center": round(normalized_center, 4),
        "gap_threshold": round(gap_threshold, 2),
        "center_threshold": round(center_threshold, 2),
        "gap_dx": round(gap_dx, 2),
        "gap_dy": round(gap_dy, 2),
        "center_dx": round(center_dx, 2),
        "center_dy": round(center_dy, 2),
        "direction": relative_direction_of(a, b),
    }

    # 1) 重合：IoU 与面积都近似相等
    if (iou >= 1.0 - cfg.equal_tol
            and abs(area_a - area_b) <= cfg.equal_tol * max(area_a, area_b, 1.0)):
        return "same", a, b, metrics

    # 2) 包含：只允许大框包含小框，避免等面积互相包含
    if area_a > area_b and ratio_b >= 1.0 - cfg.contain_tol:
        m = dict(metrics)
        m["containment_ratio"] = round(ratio_b, 4)
        m["area_ratio"] = round(area_a / area_b, 4) if area_b else None
        return "contains", a, b, m
    if area_b > area_a and ratio_a >= 1.0 - cfg.contain_tol:
        m = dict(metrics)
        m["containment_ratio"] = round(ratio_a, 4)
        m["area_ratio"] = round(area_b / area_a, 4) if area_a else None
        # 规范化后 a=父框、b=子框，占比字段随之交换
        m["overlap_a"], m["overlap_b"] = metrics["overlap_b"], metrics["overlap_a"]
        m["direction"] = relative_direction_of(b, a)
        return "contains", b, a, m

    # 3) 交叉：内部有真实重叠
    if inter_area > 0:
        return "overlaps", a, b, metrics

    # 4) 相接：边界接触
    if gap <= cfg.touch_tol:
        return "touches", a, b, metrics

    # 5) 邻近：边框间距与中心距必须同时满足阈值
    if gap <= gap_threshold and center_distance <= center_threshold:
        return "near", a, b, metrics

    return None


# --------------------------------------------------------------------------
# 标注记录
# --------------------------------------------------------------------------
def _primary_text(rec):
    parts = [t.get("text", "") for t in (rec.get("texts") or []) if t.get("text")]
    return " / ".join(p for p in parts if p)


def kind_of(rec) -> str:
    tags = [str(t).lower() for t in (rec.get("tags") or [])]
    if "person" in tags or "emperor" in tags:
        return "person"
    if "text" in tags or "transcription" in tags:
        return "transcription"
    if any(t in tags for t in ("thing", "cloth", "object", "crown")):
        return "thing"
    if _primary_text(rec):
        return "transcription"
    return "other"


def label_of(rec) -> str:
    text = _primary_text(rec)
    if text:
        return text
    tags = " / ".join(str(t) for t in (rec.get("tags") or []) if t)
    return tags or f"#{rec.get('index', '?')}"


def normalize_record(rec, index):
    """把 parsed.json 记录补成分析器需要的字段。"""
    out = dict(rec)
    out.setdefault("index", index)
    out.setdefault("tags", [])
    out.setdefault("texts", [])
    xywh = out.get("xywh") or out.get("image_xywh") or out.get("svg_bbox")
    out["xywh"] = list(xywh) if xywh else None
    if not out.get("canvas"):
        out["canvas"] = "（未指定画布）"
    return out


def looks_like_records(doc) -> bool:
    return (isinstance(doc, list) and bool(doc)
            and all(isinstance(x, dict) for x in doc)
            and any(("xywh" in x or "image_xywh" in x) for x in doc)
            and not any(("on" in x or "target" in x) for x in doc))


def deep_annotations(doc, fetch_remote=True):
    """递归收集 AnnotationCollection / AnnotationPage 中的标注（兼容 v3 分页）。"""
    out, seen, fetched = [], set(), set()

    def walk(node, depth=0):
        if depth > 8 or node is None:
            return
        if isinstance(node, list):
            for child in node:
                walk(child, depth + 1)
            return
        if not isinstance(node, dict):
            return
        if looks_like_annotation(node):
            key = node.get("@id") or node.get("id") or id(node)
            if key not in seen:
                seen.add(key)
                out.append(node)
            return
        for key in ("resources", "items", "annotations", "first", "last", "next"):
            child = node.get(key)
            if isinstance(child, str) and fetch_remote and re.match(r"^https?://", child) and child not in fetched:
                fetched.add(child)
                try:
                    walk(load_json(child), depth + 1)
                except Exception:  # noqa: BLE001
                    pass
                continue
            if isinstance(child, dict) and not child.get("items") and not child.get("resources"):
                url = child.get("@id") or child.get("id")
                if fetch_remote and isinstance(url, str) and re.match(r"^https?://", url) and url not in fetched:
                    fetched.add(url)
                    try:
                        walk(load_json(url), depth + 1)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    walk(child, depth + 1)
                continue
            walk(child, depth + 1)

    walk(doc)
    return out


def load_csv_records(path):
    """读取 parse_annotation_list.py 产出的 annotations.csv（兼容中英文表头）。"""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))

    def pick(row, *names):
        for name in names:
            value = row.get(name)
            if value is not None and str(value).strip() != "":
                return value
        return None

    records = []
    for i, row in enumerate(rows, 1):
        x = pick(row, "画布x", "canvas_x", "x")
        y = pick(row, "画布y", "canvas_y", "y")
        w = pick(row, "画布w", "canvas_w", "w")
        h = pick(row, "画布h", "canvas_h", "h")
        if None in (x, y, w, h):
            x, y, w, h = (pick(row, "图像x", "image_x", "x"),
                          pick(row, "图像y", "image_y", "y"),
                          pick(row, "图像w", "image_w", "w"),
                          pick(row, "图像h", "image_h", "h"))
        try:
            xywh = [float(v) for v in (x, y, w, h)]
        except (TypeError, ValueError):
            continue
        text = pick(row, "文字", "text") or ""
        try:
            idx = int(pick(row, "序号", "index") or i)
        except (TypeError, ValueError):
            idx = i
        records.append({
            "index": idx,
            "id": pick(row, "标注ID", "id"),
            "tags": [t.strip() for t in (pick(row, "标签", "tags") or "").split(";") if t.strip()],
            "texts": [{"text": text, "html": None, "format": None}] if text else [],
            "canvas": pick(row, "画布URI", "canvas", "canvas_uri") or "（未指定画布）",
            "manifest": pick(row, "Manifest", "manifest"),
            "xywh": xywh,
        })
    return records


def load_records(source: str, manifest: str | None, no_fetch: bool):
    """读取标注文件，返回 (records, notes)。"""
    notes = []
    if source.lower().endswith(".csv"):
        records = load_csv_records(source)
        notes.append(f"输入为 CSV 表格，解析出 {len(records)} 条记录")
        return records, notes
    doc = load_json(source)
    if isinstance(doc, dict) and isinstance(doc.get("canvases"), list):
        records = []
        for canvas in doc["canvases"]:
            for a in canvas.get("annotations", []) or []:
                text = a.get("text") or a.get("label") or ""
                records.append({
                    "index": a.get("index"),
                    "id": a.get("id"),
                    "tags": list(a.get("tags") or []),
                    "texts": [{"text": text, "html": None, "format": None}] if text else [],
                    "canvas": canvas.get("uri") or a.get("canvas") or "（未指定画布）",
                    "xywh": a.get("xywh"),
                })
        notes.append(f"输入为本工具的 relations JSON，重建 {len(records)} 条标注并重算关系")
        return records, notes
    if looks_like_records(doc):
        records = [normalize_record(x, i + 1) for i, x in enumerate(doc)]
        notes.append("输入为解析后的记录数组（parsed.json 风格）")
    else:
        anns = deep_annotations(doc, fetch_remote=not no_fetch)
        if not anns:
            anns = annotations_of(doc)
        if not anns:
            raise ValueError("未发现任何标注：文件可能是空容器，或标注缺少 body/target。")
        cache = {}
        records = [build_record(a, i + 1, cache, fetch_manifest=not no_fetch)
                   for i, a in enumerate(anns)]
        notes.append(f"输入为标注容器，解析出 {len(records)} 条标注")
        if manifest:
            need = [r for r in records if not r.get("manifest")]
            for r in need:
                r["manifest"] = manifest
            if need:
                notes.append(f"--manifest 已补到 {len(need)} 条标注")

    # 补画布尺寸（parsed.json 可能缺）
    cache = {}
    for r in records:
        if r.get("canvas_size"):
            continue
        if no_fetch:
            continue
        if manifest and r.get("canvas"):
            info = canvas_info(manifest, r["canvas"], cache)
            if info:
                r["canvas_size"] = [info.get("canvas_width"), info.get("canvas_height")]
                if not r.get("image_size"):
                    r["image_size"] = [info.get("image_width"), info.get("image_height")]
                if not r.get("image_url"):
                    r["image_url"] = info.get("image_url")
    return records, notes


def probe_url(url):
    """GUI 用：探测 URL 是否可达，并尽量报告 info.json 尺寸。"""
    try:
        doc = load_json(url)
        print("OK")
        if isinstance(doc, dict) and doc.get("width") and doc.get("height"):
            print(f"SIZE {doc['width']}x{doc['height']}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print("ERR " + str(exc))
        return 1


def _canvas_image_service(canvas):
    """返回画布第一张图的 image service 基址与尺寸。"""
    for image in canvas.get("images", []) or []:
        resource = image.get("resource") or image.get("body") or {}
        service = resource.get("service") or {}
        if isinstance(service, list):
            service = service[0] if service else {}
        sid = service.get("@id") or service.get("id") if isinstance(service, dict) else None
        if sid:
            return sid, resource.get("width"), resource.get("height")
    for page in canvas.get("items", []) or []:
        for ann in page.get("items", []) or []:
            body = ann.get("body") or {}
            service = body.get("service") or {}
            if isinstance(service, list):
                service = service[0] if service else {}
            sid = service.get("@id") or service.get("id") if isinstance(service, dict) else None
            if sid:
                return sid, body.get("width"), body.get("height")
    return None, None, None


def probe_manifest(url):
    """GUI 用：探测 Manifest，输出首个图像服务基址与画布尺寸。"""
    try:
        doc = load_json(url)
    except Exception as exc:  # noqa: BLE001
        print("ERR " + str(exc))
        return 1
    from parse_annotation_list import canvases_of
    canvases = canvases_of(doc)
    service = None
    width = height = None
    for canvas in canvases:
        sid, w, h = _canvas_image_service(canvas)
        if sid:
            service = sid
            width, height = w or canvas.get("width"), h or canvas.get("height")
            break
    print("OK")
    print("SERVICE " + (service or ""))
    if width and height:
        print(f"SIZE {width}x{height}")
    return 0


def filter_records(records, args):
    out = []
    labels = [s.strip().lower() for s in (args.labels or "").split(",") if s.strip()]
    for r in records:
        xywh = r.get("xywh")
        if not xywh or len(xywh) != 4:
            continue
        try:
            x0, y0, w, h = (float(v) for v in xywh)
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x0, y0, w, h)):
            continue
        w, h = abs(w), abs(h)
        if w <= 0 or h <= 0:
            continue
        if w * h < args.min_area:
            continue
        if args.canvas and args.canvas.lower() not in str(r.get("canvas", "")).lower():
            continue
        if labels:
            blob = " ".join([str(t) for t in (r.get("tags") or [])] +
                            [_primary_text(r)]).lower()
            if not any(lab in blob for lab in labels):
                continue
        out.append(r)
    return out


# --------------------------------------------------------------------------
# 分析
# --------------------------------------------------------------------------
def build_group(uri, records, cfg: Config, canvas_size=None):
    items = []
    for r in records:
        x, y, w, h = [float(v) for v in r["xywh"]]
        rect = Rect(x, y, w, h)
        if rect.area <= 0:
            continue
        xywh_list = rect.as_list()
        region_url = (f"{uri}#xywh={xywh_list[0]:g},{xywh_list[1]:g},"
                      f"{xywh_list[2]:g},{xywh_list[3]:g}")
        items.append({
            "index": r["index"],
            "id": r.get("id"),
            "label": label_of(r),
            "tags": list(r.get("tags") or []),
            "text": _primary_text(r),
            "kind": kind_of(r),
            "canvas": uri,
            "xywh": xywh_list,
            "region_url": region_url,
            "url": r.get("id") or region_url,
            "area": round(rect.area, 2),
            "degree": 0,
            "depth": 0,
            "parent": None,
            "_rect": rect,
        })

    item_by_index = {it["index"]: it for it in items}
    relations = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            res = classify(a["_rect"], b["_rect"], cfg)
            if not res:
                continue
            rtype, ca, cb, metrics = res
            if rtype not in cfg.relations:
                continue
            ia = a["index"] if ca is a["_rect"] else b["index"]
            ib = b["index"] if cb is b["_rect"] else a["index"]
            rel = {
                "type": rtype,
                "a": ia,
                "b": ib,
                "a_label": item_by_index[ia]["label"],
                "b_label": item_by_index[ib]["label"],
                **metrics,
            }
            if rtype in ("near", "touches"):
                pa, pb = nearest_points(ca, cb)
                rel["points"] = [[round(pa[0], 2), round(pa[1], 2)],
                                 [round(pb[0], 2), round(pb[1], 2)]]
            if rtype == "contains":
                rel["parent"] = ia
                rel["child"] = ib
            rel["dimension"] = "topology"
            relations.append(rel)

    # 方位关系：与拓扑关系正交，每对标注输出 A→B 与 B→A 两条有向记录
    directions = []
    undefined_directions = 0
    skipped_directions = 0
    direction_degree = {it["index"]: 0 for it in items}
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            d = relative_direction_of(a["_rect"], b["_rect"])
            if d == "same":
                undefined_directions += 1
                continue
            center_dx = a["_rect"].cx - b["_rect"].cx
            center_dy = a["_rect"].cy - b["_rect"].cy
            center_distance = math.hypot(center_dx, center_dy)
            angle = (math.degrees(math.atan2(center_dy, center_dx)) + 360.0) % 360.0
            gap = gap_distance(a["_rect"], b["_rect"])
            ref = min(math.sqrt(a["_rect"].area), math.sqrt(b["_rect"].area))
            normalized_center = center_distance / ref if ref > 0 else 0.0
            too_far = False
            if cfg.direction_max_rel > 0:
                direction_limit = max(cfg.near_px, cfg.direction_max_rel * ref)
                if center_distance > direction_limit:
                    too_far = True
            if cfg.direction_max_center > 0 and center_distance > cfg.direction_max_center:
                too_far = True
            if too_far:
                skipped_directions += 1
                continue
            base = {
                "dimension": "direction",
                "pair_id": f"{a['index']}-{b['index']}",
                "a": a["index"],
                "b": b["index"],
                "a_label": item_by_index[a["index"]]["label"],
                "b_label": item_by_index[b["index"]]["label"],
                "relation": d,
                "relation_cn": DIR_CN[d],
                "inverse": DIR_INVERSE[d],
                "inverse_cn": DIR_CN[DIR_INVERSE[d]],
                "center_dx": round(center_dx, 2),
                "center_dy": round(center_dy, 2),
                "angle_deg": round(angle, 1),
                "gap": round(gap, 2),
                "center_distance": round(center_distance, 2),
                "normalized_gap": round(gap / ref, 4) if ref > 0 else 0.0,
                "normalized_center": round(center_distance / ref, 4) if ref > 0 else 0.0,
            }
            reverse = dict(base)
            reverse.update({
                "a": b["index"],
                "b": a["index"],
                "a_label": item_by_index[b["index"]]["label"],
                "b_label": item_by_index[a["index"]]["label"],
                "relation": DIR_INVERSE[d],
                "relation_cn": DIR_CN[DIR_INVERSE[d]],
                "inverse": d,
                "inverse_cn": DIR_CN[d],
                "center_dx": round(-center_dx, 2),
                "center_dy": round(-center_dy, 2),
                "angle_deg": round((angle + 180.0) % 360.0, 1),
            })
            directions.extend([base, reverse])
            direction_degree[a["index"]] += 1
            direction_degree[b["index"]] += 1
    for it in items:
        it["direction_degree"] = direction_degree[it["index"]]

    # 度数（拓扑）
    degree = {it["index"]: 0 for it in items}
    for rel in relations:
        degree[rel["a"]] += 1
        degree[rel["b"]] += 1
    for it in items:
        it["degree"] = degree[it["index"]]

    # 包含树：每个子框选面积最小的父框
    by_index = {it["index"]: it for it in items}
    parent_map = {}
    for rel in relations:
        if rel["type"] != "contains":
            continue
        child, parent = rel["child"], rel["parent"]
        if child not in parent_map or by_index[parent]["area"] < by_index[parent_map[child]]["area"]:
            parent_map[child] = parent
    for child, parent in parent_map.items():
        by_index[child]["parent"] = parent

    def depth_of(idx, seen=None):
        seen = seen or set()
        if idx in seen:
            return 0
        seen.add(idx)
        p = parent_map.get(idx)
        if p is None:
            return 0
        return 1 + depth_of(p, seen)

    for it in items:
        it["depth"] = depth_of(it["index"])

    children = {}
    for child, parent in parent_map.items():
        children.setdefault(parent, []).append(child)

    def tree_node(idx):
        node = {"index": idx, "label": by_index[idx]["label"], "children": []}
        for c in sorted(children.get(idx, []), key=lambda k: by_index[k]["index"]):
            node["children"].append(tree_node(c))
        return node

    roots = [it["index"] for it in items if it["index"] not in parent_map]
    tree = [tree_node(r) for r in sorted(roots, key=lambda k: by_index[k]["index"])]

    if canvas_size and canvas_size[0] and canvas_size[1]:
        width, height = int(canvas_size[0]), int(canvas_size[1])
    elif items:
        u = union_rect([it["_rect"] for it in items])
        width = int(math.ceil(u.x2 * 1.05)) if u else 0
        height = int(math.ceil(u.y2 * 1.05)) if u else 0
        width, height = max(width, 1), max(height, 1)
    else:
        width = height = 0

    counts = {t: 0 for t in REL_ORDER}
    for rel in relations:
        counts[rel["type"]] += 1
    direction_counts = {d: 0 for d in DIR_ORDER}
    for drel in directions:
        direction_counts[drel["relation"]] += 1
    pairs = len(items) * (len(items) - 1) // 2
    summary = {
        "annotations": len(items),
        "pairs": pairs,
        "topology": len(relations),
        "by_topology": counts,
        "directions": len(directions),
        "direction_pairs": len(directions) // 2,
        "directions_skipped": skipped_directions,
        "by_direction": direction_counts,
        "undefined_directions": undefined_directions,
        "max_direction_degree": max(direction_degree.values()) if direction_degree else 0,
        "density": round(len(relations) / pairs, 4) if pairs else 0.0,
        "max_degree": max(degree.values()) if degree else 0,
        "max_depth": max((it["depth"] for it in items), default=0),
        "roots": len(tree),
    }

    for it in items:
        it.pop("_rect", None)

    return {
        "uri": uri,
        "width": width,
        "height": height,
        "image": None,
        "annotations": items,
        "topology": relations,
        "directions": directions,
        "tree": tree,
        "summary": summary,
    }


def ensure_unique_indices(records):
    """CSV 或手工 JSON 可能重复 index；只给重复项分配新号，尽量保留原始序号。"""
    seen = set()
    values = []
    for r in records:
        try:
            values.append(int(r.get("index")))
        except (TypeError, ValueError):
            values.append(None)
    next_index = max([v for v in values if v is not None] + [0]) + 1
    for r, idx in zip(records, values):
        if idx is None or idx in seen:
            while next_index in seen:
                next_index += 1
            idx = next_index
            next_index += 1
            r["index"] = idx
        seen.add(idx)


def analyze(records, cfg: Config, canvas_size=None):
    ensure_unique_indices(records)
    groups = {}
    order = []
    for r in records:
        key = str(r.get("canvas") or "（未指定画布）")
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(r)

    canvases = []
    for key in order:
        recs = groups[key]
        size = canvas_size
        if not size:
            for r in recs:
                if r.get("canvas_size") and all(r["canvas_size"]):
                    size = r["canvas_size"]
                    break
        g = build_group(key, recs, cfg, size)
        for r in recs:
            if not g["image"] and r.get("image_url"):
                g["image"] = r["image_url"]
            if g["width"] <= 1 and r.get("image_size") and all(r["image_size"]):
                g["width"], g["height"] = int(r["image_size"][0]), int(r["image_size"][1])
        canvases.append(g)

    totals = {t: 0 for t in REL_ORDER}
    direction_totals = {d: 0 for d in DIR_ORDER}
    for g in canvases:
        for t, n in g["summary"]["by_topology"].items():
            totals[t] += n
        for d, n in g["summary"]["by_direction"].items():
            direction_totals[d] += n
    return {
        "tool": "annotation_relations.py",
        "version": TOOL_VERSION,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "parameters": cfg.as_dict(),
        "canvases": canvases,
        "totals": {
            "canvases": len(canvases),
            "annotations": sum(g["summary"]["annotations"] for g in canvases),
            "topology": sum(g["summary"]["topology"] for g in canvases),
            "by_topology": totals,
            "directions": sum(g["summary"]["directions"] for g in canvases),
            "direction_pairs": sum(g["summary"].get("direction_pairs", 0) for g in canvases),
            "directions_skipped": sum(g["summary"].get("directions_skipped", 0) for g in canvases),
            "by_direction": direction_totals,
        },
    }


# --------------------------------------------------------------------------
# 输出：JSON / CSV / Markdown
# --------------------------------------------------------------------------
def fmt(v, nd=2):
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        s = f"{v:.{nd}f}"
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return s or "0"
    return str(v)


def rel_title(rel):
    if rel["type"] == "contains":
        return f"#{rel['a']} {rel['a_label']} ⊃ #{rel['b']} {rel['b_label']}"
    return f"#{rel['a']} {rel['a_label']} × #{rel['b']} {rel['b_label']}"


def _xywh_text(ann):
    return ",".join(fmt(v) for v in ann.get("xywh", []))


def _pair_id(a_index, b_index):
    return f"{min(a_index, b_index)}-{max(a_index, b_index)}"


def _angle_deg(a, b):
    dx = (b["xywh"][0] + b["xywh"][2] / 2.0) - (a["xywh"][0] + a["xywh"][2] / 2.0)
    dy = (b["xywh"][1] + b["xywh"][3] / 2.0) - (a["xywh"][1] + a["xywh"][3] / 2.0)
    return round((math.degrees(math.atan2(dy, dx)) + 360.0) % 360.0, 1)


def write_edges_csv(result, path):
    """机器可读边表：拓扑与方位两个维度统一为长表（dimension 区分）。"""
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "canvas", "dimension", "pair_id",
            "a_index", "a_label", "a_id", "a_xywh", "a_url", "a_region_url",
            "b_index", "b_label", "b_id", "b_xywh", "b_url", "b_region_url",
            "relation", "relation_cn", "inverse_relation", "angle_deg",
            "gap_px", "center_distance_px", "normalized_gap", "normalized_center",
            "gap_threshold_px", "center_threshold_px", "iou",
            "overlap_a", "overlap_b", "intersection_area", "intersection_xywh",
            "parent", "child",
        ])
        for g in result["canvases"]:
            anns = {a["index"]: a for a in g["annotations"]}
            for r in g["topology"]:
                a = anns[r["a"]]
                b = anns[r["b"]]
                d = r.get("direction") or ""
                w.writerow([
                    g["uri"], "topology", _pair_id(r["a"], r["b"]),
                    r["a"], r["a_label"], a.get("id") or "", _xywh_text(a),
                    a.get("url") or a.get("region_url") or "", a.get("region_url") or "",
                    r["b"], r["b_label"], b.get("id") or "", _xywh_text(b),
                    b.get("url") or b.get("region_url") or "", b.get("region_url") or "",
                    r["type"], REL_CN[r["type"]],
                    DIR_INVERSE.get(d, ""),
                    _angle_deg(a, b),
                    r.get("gap"), r.get("center_distance"),
                    r.get("normalized_gap"), r.get("normalized_center"),
                    r.get("gap_threshold"), r.get("center_threshold"),
                    r.get("iou"), r.get("overlap_a"), r.get("overlap_b"),
                    r.get("intersection_area"),
                    ",".join(fmt(v) for v in r["intersection"]) if r.get("intersection") else "",
                    r.get("parent", ""), r.get("child", ""),
                ])
            for d in g["directions"]:
                a = anns[d["a"]]
                b = anns[d["b"]]
                w.writerow([
                    g["uri"], "direction", d.get("pair_id") or _pair_id(d["a"], d["b"]),
                    d["a"], d["a_label"], a.get("id") or "", _xywh_text(a),
                    a.get("url") or a.get("region_url") or "", a.get("region_url") or "",
                    d["b"], d["b_label"], b.get("id") or "", _xywh_text(b),
                    b.get("url") or b.get("region_url") or "", b.get("region_url") or "",
                    d["relation"], d["relation_cn"], d["inverse"], d.get("angle_deg"),
                    d.get("gap"), d.get("center_distance"),
                    d.get("normalized_gap"), d.get("normalized_center"),
                    "", "", "", "", "", "", "", "", "",
                ])


def write_relation_csv(result, path):
    """中文关系表：拓扑与方位各占一行，用“关系维度”区分。"""
    headers = [
        "画布", "关系维度", "关系", "关系类型", "配对编号",
        "标注项1", "标注项1标签", "标注项1_xywh", "标注项1_URL", "标注项1_区域URL",
        "标注项2", "标注项2标签", "标注项2_xywh", "标注项2_URL", "标注项2_区域URL",
        "边框间距px", "中心距px", "归一化边框间距", "归一化中心距",
        "边框阈值px", "中心阈值px", "IoU", "占1比例", "占2比例",
        "交集面积", "交集xywh", "方位（A相对B）", "反向方位（B相对A）", "夹角°", "父框", "子框", "关系说明",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        for g in result["canvases"]:
            anns = {a["index"]: a for a in g["annotations"]}
            for r in g["topology"]:
                a = anns[r["a"]]
                b = anns[r["b"]]
                d = r.get("direction") or ""
                inv = DIR_INVERSE.get(d, "")
                if r["type"] == "contains":
                    desc = f"#{a['index']} {a['label']} ⊃ #{b['index']} {b['label']}"
                else:
                    desc = f"#{a['index']} {a['label']} × #{b['index']} {b['label']}"
                w.writerow([
                    g["uri"], "拓扑", REL_CN[r["type"]], r["type"], _pair_id(r["a"], r["b"]),
                    f"#{a['index']} {a['label']}", a["label"], _xywh_text(a),
                    a.get("url") or "", a.get("region_url") or "",
                    f"#{b['index']} {b['label']}", b["label"], _xywh_text(b),
                    b.get("url") or "", b.get("region_url") or "",
                    fmt(r.get("gap")), fmt(r.get("center_distance")),
                    fmt(r.get("normalized_gap"), 3), fmt(r.get("normalized_center"), 3),
                    fmt(r.get("gap_threshold")), fmt(r.get("center_threshold")),
                    fmt(r.get("iou"), 4),
                    f"{100 * (r.get('overlap_a') or 0):.1f}%",
                    f"{100 * (r.get('overlap_b') or 0):.1f}%",
                    fmt(r.get("intersection_area")),
                    ",".join(fmt(v) for v in r["intersection"]) if r.get("intersection") else "",
                    DIR_CN.get(d, d), DIR_CN.get(inv, inv), _angle_deg(a, b),
                    r.get("parent", ""), r.get("child", ""), desc,
                ])
            for drel in g["directions"]:
                a = anns[drel["a"]]
                b = anns[drel["b"]]
                desc = f"#{a['index']} {a['label']} 位于 #{b['index']} {b['label']} 的{DIR_CN.get(drel['relation'], drel['relation'])}"
                w.writerow([
                    g["uri"], "方位", drel["relation_cn"], drel["relation"],
                    drel.get("pair_id") or _pair_id(drel["a"], drel["b"]),
                    f"#{a['index']} {a['label']}", a["label"], _xywh_text(a),
                    a.get("url") or "", a.get("region_url") or "",
                    f"#{b['index']} {b['label']}", b["label"], _xywh_text(b),
                    b.get("url") or "", b.get("region_url") or "",
                    fmt(drel.get("gap")), fmt(drel.get("center_distance")),
                    fmt(drel.get("normalized_gap"), 3), fmt(drel.get("normalized_center"), 3),
                    "", "", "", "", "", "", "",
                    DIR_CN.get(drel["relation"], drel["relation"]), drel["inverse_cn"],
                    drel.get("angle_deg"), "", "", desc,
                ])


def md_cell(value):
    """表格/树中的用户文本：转义竖线、折叠换行，避免破坏 Markdown 结构。"""
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " / ")


def _md_tree(nodes, lines, depth=0):
    for n in nodes:
        prefix = "  " * depth + ("- " if depth else "")
        lines.append(f"{prefix}#{n['index']} {md_cell(n['label'])}")
        _md_tree(n["children"], lines, depth + 1)


def write_markdown(result, path, source):
    lines = []
    lines.append("# IIIF 标注视觉关系分析报告")
    lines.append("")
    lines.append(f"- 来源：`{source}`")
    lines.append(f"- 生成时间：{result['generated_at']}")
    lines.append(f"- 工具：`annotation_relations.py` v{result['version']}")
    p = result["parameters"]
    lines.append(f"- 参数：包含容差 {p['contain_tol']:.2%}（子框面积）；"
                 f"邻近需同时满足边框间距 max({p['near_px']:g}px, {p['near_rel']:g}×等效边长) "
                 f"与中心距 max({p['near_px']:g}px, {p['near_center_rel']:g}×等效边长)；"
                 f"接触容差 {p['touch_tol']:g}px；重合 IoU 容差 {p['equal_tol']:.2%}")
    lines.append("")

    t = result["totals"]
    lines.append("## 一、总览")
    lines.append("")
    lines.append("| 项目 | 值 |")
    lines.append("|---|---|")
    lines.append(f"| 画布数 | {t['canvases']} |")
    lines.append(f"| 标注数 | {t['annotations']} |")
    lines.append(f"| 拓扑关系数 | {t['topology']} |")
    for rt in ("contains", "overlaps", "touches", "near", "same"):
        lines.append(f"| 拓扑·{REL_CN[rt]} | {t['by_topology'].get(rt, 0)} |")
    lines.append(f"| 方位关系数 | {t.get('directions', 0)} |")
    lines.append(f"| 方位·远距略过 | {t.get('directions_skipped', 0)} |")
    for dt in DIR_ORDER:
        lines.append(f"| 方位·{DIR_CN[dt]} | {t.get('by_direction', {}).get(dt, 0)} |")
    lines.append("")

    lines.append("## 二、关系定义")
    lines.append("")
    lines.append("| 关系 | 判定 |")
    lines.append("|---|---|")
    lines.append("| 包含 contains | 子框面积落在父框内的比例 ≥ 1−容差；只允许大框包含小框 |")
    lines.append("| 交叉 overlaps | 两框内部交集面积 > 0，且不构成包含 |")
    lines.append("| 相接 touches | 内部交集为 0，但两框最小间距 ≤ 接触容差 |")
    lines.append("| 邻近 near | 不属于以上关系，且边框间距与中心距分别 ≤ 各自的 max(绝对阈值, 相对阈值×等效边长) |")
    lines.append("| 重合 same | IoU 与面积都近似相等（默认不输出，`--include-same` 开启） |")
    lines.append("")
    lines.append("**方位关系**是独立维度，不与拓扑关系绑定：输出“标注 A 位于标注 B 的哪个方向”，"
                 "按 A 与 B 的中心向量给出上 / 下 / 左 / 右 / 左上 / 右上 / 左下 / 右下，"
                 "并附反向方位；每对标注输出两条有向记录。中心重合时无法确定八方位，不输出。")
    lines.append("")
    lines.append("距离同时记录两个指标：边框最近间距 gap = √(gdx²+gdy²)（gdx、gdy 为两框在 x、y 方向的空隙），"
                 "以及几何中心距 center = √(cdx²+cdy²)（cdx、cdy 为中心坐标差）；"
                 "两者分别除以 min(√面积A, √面积B) 得到归一化边框间距与归一化中心距。邻近判定必须同时满足两个阈值。")
    lines.append("")

    for gi, g in enumerate(result["canvases"], 1):
        s = g["summary"]
        title = f"## 三、画布 {gi}：`{g['uri']}`" if len(result["canvases"]) > 1 else "## 三、标注与关系"
        lines.append(title)
        lines.append("")
        lines.append(f"画布尺寸：{g['width']} × {g['height']} px · 标注 {s['annotations']} 条 · "
                     f"配对 {s['pairs']} 对 · 拓扑关系 {s['topology']} 条 · "
                     f"方位关系 {s.get('directions', 0)} 条（略 {s.get('directions_skipped', 0)}） · 拓扑密度 {s['density']:.1%}")
        lines.append("")

        lines.append("### 3.1 标注清单")
        lines.append("")
        lines.append("| # | 文字 / 标签 | xywh | 面积 px² | 拓扑关系数 | 方位关系数 | 包含深度 | 父框 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for a in g["annotations"]:
            lines.append(f"| {a['index']} | {md_cell(a['label'])} | {', '.join(fmt(v) for v in a['xywh'])} | "
                         f"{fmt(a['area'])} | {a['degree']} | {a.get('direction_degree', 0)} | "
                         f"{a['depth']} | {('#' + str(a['parent'])) if a['parent'] else '—'} |")
        lines.append("")

        names = {a["index"]: md_cell(a["label"]) for a in g["annotations"]}
        section = 2
        for rt in ("contains", "overlaps", "touches", "near", "same"):
            rs = [r for r in g["topology"] if r["type"] == rt]
            if not rs:
                continue
            lines.append(f"### 3.{section} {REL_CN[rt]}（{len(rs)}）")
            section += 1
            lines.append("")
            if rt == "contains":
                lines.append("| 父框 | 子框 | 覆盖率 | 面积倍数 |")
                lines.append("|---|---|---|---|")
                for r in rs:
                    lines.append(f"| #{r['a']} {names[r['a']]} | #{r['b']} {names[r['b']]} | "
                                 f"{r.get('containment_ratio', 0):.2%} | {fmt(r.get('area_ratio'))}× |")
            elif rt == "overlaps":
                lines.append("| A | B | 交集 xywh | 交面积 | IoU | 占 A | 占 B |")
                lines.append("|---|---|---|---|---|---|---|")
                for r in rs:
                    inter = ", ".join(fmt(v) for v in r["intersection"]) if r.get("intersection") else "—"
                    lines.append(f"| #{r['a']} {names[r['a']]} | #{r['b']} {names[r['b']]} | {inter} | "
                                 f"{fmt(r['intersection_area'])} | {fmt(r['iou'], 3)} | "
                                 f"{r['overlap_a']:.1%} | {r['overlap_b']:.1%} |")
            elif rt in ("touches", "near"):
                lines.append("| A | B | 边框间距 px | 中心距 px | 归一化边框 | 归一化中心 | 边框阈值 | 中心阈值 | 方位（A相对B） |")
                lines.append("|---|---|---|---|---|---|---|---|---|")
                for r in rs:
                    lines.append(f"| #{r['a']} {names[r['a']]} | #{r['b']} {names[r['b']]} | "
                                 f"{fmt(r['gap'])} | {fmt(r['center_distance'])} | "
                                 f"{fmt(r['normalized_gap'], 3)} | {fmt(r['normalized_center'], 3)} | "
                                 f"{fmt(r['gap_threshold'])} | {fmt(r['center_threshold'])} | "
                                 f"{DIR_CN.get(r['direction'], r['direction'])} |")
            else:
                lines.append("| A | B | IoU | 交面积 |")
                lines.append("|---|---|---|---|")
                for r in rs:
                    lines.append(f"| #{r['a']} {names[r['a']]} | #{r['b']} {names[r['b']]} | "
                                 f"{fmt(r['iou'], 4)} | {fmt(r['intersection_area'])} |")
            lines.append("")

        lines.append(f"### 3.{section} 方位关系（{s.get('directions', 0)}）")
        section += 1
        lines.append("")
        lines.append("| 标注 A | 参照 B | 方位（A 相对 B） | 反向（B 相对 A） | 中心 dx | 中心 dy | 夹角° | 边框间距 px | 中心距 px |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for drel in g["directions"]:
            lines.append(f"| #{drel['a']} {names[drel['a']]} | #{drel['b']} {names[drel['b']]} | "
                         f"{drel['relation_cn']} | {drel['inverse_cn']} | "
                         f"{fmt(drel.get('center_dx'))} | {fmt(drel.get('center_dy'))} | "
                         f"{fmt(drel.get('angle_deg'))} | {fmt(drel.get('gap'))} | {fmt(drel.get('center_distance'))} |")
        lines.append("")

        lines.append(f"### 3.{section} 包含树")
        lines.append("")
        if len(g["tree"]) == g["summary"]["annotations"] and g["summary"]["max_depth"] == 0:
            lines.append("无嵌套：所有标注都处在同一层。")
        else:
            tree_lines = []
            _md_tree(g["tree"], tree_lines)
            lines.append("```text")
            lines.extend(tree_lines)
            lines.append("```")
        lines.append("")

    lines.append("## 四、方法与可复现性")
    lines.append("")
    lines.append("- 坐标系：使用标注自带的画布坐标 `xywh`（原点左上、单位为画布像素）；"
                 "关系计算与画布/图像比例无关，因此不依赖 `info.json`。")
    lines.append("- 每个画布单独计算，不跨画布配对；无 `xywh` 的标注被跳过。")
    lines.append("- 拓扑关系优先级：重合 > 包含 > 交叉 > 相接 > 邻近；每对标注至多输出一条拓扑关系。")
    lines.append("- 方位关系独立于拓扑关系，每对标注输出 A→B 与 B→A 两条有向八方位；中心重合时不输出。中心距超过方位截断阈值（默认 8×较小框等效边长）的远距对不输出方位。")
    lines.append("- JSON/CSV 均为长表：拓扑与方位用 `dimension` / `关系维度` 区分；CSV 可直接进 pandas / Gephi。")
    lines.append("")
    lines.append("```powershell")
    lines.append(f"python annotation_relations.py '{source}' --outdir out\\")
    lines.append("```")
    lines.append("")

    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------
# 图片工具
# --------------------------------------------------------------------------
def open_image(source: str):
    from PIL import Image
    if re.match(r"^https?://", source or "", re.I):
        req = Request(source, headers={"User-Agent": "annotation-relations/1.0"})
        with urlopen(req, timeout=60) as resp:
            return Image.open(io.BytesIO(resp.read()))
    return Image.open(source)


def image_data_uri(source: str, max_width=2400, quality=82):
    from PIL import Image
    img = open_image(source).convert("RGB")
    if img.width > max_width:
        h = max(1, round(img.height * max_width / img.width))
        img = img.resize((max_width, h), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def copy_image_for_html(source: str, dest: str, max_width=7680, max_height=1920, quality=90):
    """把 HTML 底图复制/下载到输出目录（最大宽 7680、最大高 1920），返回相对文件名。"""
    from PIL import Image
    img = open_image(source).convert("RGB")
    scale = 1.0
    if max_width and img.width > max_width:
        scale = min(scale, max_width / img.width)
    if max_height and img.height > max_height:
        scale = min(scale, max_height / img.height)
    if scale < 1.0:
        img = img.resize((max(1, round(img.width * scale)),
                          max(1, round(img.height * scale))), Image.LANCZOS)
    img.save(dest, format="JPEG", quality=quality, optimize=True)
    return os.path.basename(dest)


# --------------------------------------------------------------------------
# 输出：PNG
# --------------------------------------------------------------------------
def _load_font(size):
    from PIL import ImageFont
    for candidate in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc",
                      "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def parse_crop(value, group):
    """'auto' / 'full' / 'x,y,w,h' → (x,y,w,h) 或 None。"""
    if not value or value == "full":
        return None
    if value == "auto":
        u = union_rect([Rect(*a["xywh"]) for a in group["annotations"]])
        if not u:
            return None
        pad = max(12.0, max(u.w, u.h) * 0.10)
        x0 = max(0.0, u.x - pad)
        y0 = max(0.0, u.y - pad)
        x1 = min(float(group["width"]), u.x2 + pad)
        y1 = min(float(group["height"]), u.y2 + pad)
        # 给出版物留出上下文：至少 640×520（受画布尺寸限制），再居中裁切
        min_w = min(float(group["width"]), 640.0)
        min_h = min(float(group["height"]), 520.0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if x1 - x0 < min_w:
            x0 = max(0.0, cx - min_w / 2)
            x1 = min(float(group["width"]), x0 + min_w)
            x0 = max(0.0, x1 - min_w)
        if y1 - y0 < min_h:
            y0 = max(0.0, cy - min_h / 2)
            y1 = min(float(group["height"]), y0 + min_h)
            y0 = max(0.0, y1 - min_h)
        return (x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0))
    parts = [float(v) for v in value.split(",")]
    if len(parts) != 4:
        raise ValueError("--png-crop 需要 auto / full / x,y,w,h")
    x, y, w, h = parts
    if w <= 0 or h <= 0:
        raise ValueError("--png-crop 的宽高必须大于 0")
    x0 = max(0.0, x)
    y0 = max(0.0, y)
    x1 = min(float(group["width"]), x + w)
    y1 = min(float(group["height"]), y + h)
    if x1 <= x0 or y1 <= y0:
        raise ValueError("--png-crop 与画布没有交集")
    return (x0, y0, x1 - x0, y1 - y0)


def write_png(result, path, image_source, crop_mode="auto", max_width=2200,
              canvas_index=0, title="IIIF 标注视觉关系"):
    from PIL import Image, ImageDraw

    group = result["canvases"][canvas_index]
    source = image_source or group.get("image")
    if not source:
        raise ValueError("PNG 需要底图：请用 --image 指定本地文件或 URL")
    img = open_image(source).convert("RGB")

    # 画布坐标 → 图片像素
    sx = img.width / group["width"] if group["width"] else 1.0
    sy = img.height / group["height"] if group["height"] else 1.0
    crop = parse_crop(crop_mode, group)
    offset_x = offset_y = 0.0
    if crop:
        cx, cy, cw, ch = crop
        img = img.crop((round(cx * sx), round(cy * sy),
                        round((cx + cw) * sx), round((cy + ch) * sy)))
        offset_x, offset_y = cx, cy
        if img.width <= 0 or img.height <= 0:
            raise ValueError("--png-crop 裁切结果为空，请检查区域")

    scale = min(1.0, max_width / img.width)
    if scale < 1.0:
        img = img.resize((round(img.width * scale), round(img.height * scale)),
                         Image.LANCZOS)
    font_main = _load_font(max(14, round(15 * scale)))
    font_small = _load_font(max(11, round(12 * scale)))
    stroke = max(2, round(2.5 * scale))

    # 底部信息栏（避免图例遮住画面）；文字按图片宽度自动换行
    def wrap_text(text, font, max_width):
        """优先按空格/斜杠断行，超长片段再逐字断行。"""
        lines, cur = [], ""
        for word in re.findall(r"\S+", text):
            pieces = re.findall(r"[^/]+/?", word) or [word]
            for piece in pieces:
                if draw0.textlength(cur + piece, font=font) <= max_width:
                    cur += piece
                else:
                    if cur:
                        lines.append(cur)
                    cur = ""
                    if draw0.textlength(piece, font=font) <= max_width:
                        cur = piece
                    else:
                        for ch in piece:
                            if draw0.textlength(cur + ch, font=font) <= max_width:
                                cur += ch
                            else:
                                if cur:
                                    lines.append(cur)
                                cur = ch
            if cur and draw0.textlength(cur + " ", font=font) <= max_width:
                cur += " "
        if cur.strip():
            lines.append(cur.rstrip())
        return lines or [""]

    draw0 = ImageDraw.Draw(img)
    margin = 12
    avail = max(120, img.width - margin * 2)
    title_lines = wrap_text(title, font_main, avail)
    uri_lines = wrap_text("画布：" + group["uri"], font_small, avail)
    s0 = group["summary"]
    info_text = (f"标注 {s0['annotations']} · 拓扑关系 {s0['topology']} "
                 f"（包含 {s0['by_topology']['contains']} / 交叉 {s0['by_topology']['overlaps']} / "
                 f"相接 {s0['by_topology']['touches']} / 邻近 {s0['by_topology']['near']}） · "
                 f"方位关系 {s0.get('directions', 0)}（略 {s0.get('directions_skipped', 0)}） · "
                 f"包含容差 {result['parameters']['contain_tol']:.1%} · "
                 f"邻近：边框 max({result['parameters']['near_px']:g}px, "
                 f"{result['parameters']['near_rel']:g}×eq) 且中心 max({result['parameters']['near_px']:g}px, "
                 f"{result['parameters']['near_center_rel']:g}×eq)")
    info_lines = wrap_text(info_text, font_small, avail)
    line_h = font_small.size + 4
    footer_h = (len(title_lines) * (font_main.size + 4) + (len(uri_lines) + len(info_lines)) * line_h
                + font_small.size + 26)
    canvas = Image.new("RGB", (img.width, img.height + footer_h), (255, 253, 249))
    canvas.paste(img, (0, 0))
    draw = ImageDraw.Draw(canvas, "RGBA")

    def tx(x):
        return (x - offset_x) * sx * scale

    def ty(y):
        return (y - offset_y) * sy * scale

    ann = {a["index"]: a for a in group["annotations"]}

    # 邻近 / 相接连线
    rel_labels = []
    for r in group["topology"]:
        if r["type"] not in ("near", "touches") or not r.get("points"):
            continue
        (x1, y1), (x2, y2) = r["points"]
        color = REL_COLOR[r["type"]]
        draw.line([(tx(x1), ty(y1)), (tx(x2), ty(y2))], fill=color, width=stroke)
        mx, my = (tx(x1) + tx(x2)) / 2, (ty(y1) + ty(y2)) / 2
        # 标签沿连线法向偏移，避免压住标注文字
        dx, dy = tx(x2) - tx(x1), ty(y2) - ty(y1)
        length = math.hypot(dx, dy) or 1.0
        ux, uy = -dy / length, dx / length
        rel_labels.append((mx, my, ux, uy, f"g{fmt(r['gap'])}/c{fmt(r['center_distance'])}", color))

    # 交叉与包含
    for r in group["topology"]:
        if r["type"] == "overlaps" and r.get("intersection"):
            x, y, w, h = r["intersection"]
            draw.rectangle([tx(x), ty(y), tx(x + w), ty(y + h)],
                           fill=(214, 69, 69, 70), outline=REL_COLOR["overlaps"],
                           width=max(1, stroke - 1))

    # 标注框
    for a in group["annotations"]:
        x, y, w, h = a["xywh"]
        color = KIND_COLOR.get(a["kind"], KIND_COLOR["other"])
        draw.rectangle([tx(x), ty(y), tx(x + w), ty(y + h)],
                       outline=color, width=stroke)

    # 包含关系：父框外侧再画一圈紫色轮廓，避免被标注框颜色盖住
    for r in group["topology"]:
        if r["type"] != "contains":
            continue
        a = ann[r["a"]]
        x, y, w, h = a["xywh"]
        draw.rectangle([tx(x) - 2, ty(y) - 2, tx(x + w) + 2, ty(y + h) + 2],
                       outline=REL_COLOR["contains"], width=max(2, stroke))

    # 标注文字：按面积从大到小放置，尝试多个位置以避开已有标签
    occupied = []
    for a in sorted(group["annotations"], key=lambda z: -z["area"]):
        x, y, w, h = a["xywh"]
        color = KIND_COLOR.get(a["kind"], KIND_COLOR["other"])
        label = f"#{a['index']} {a['label']}"
        bbox = draw.textbbox((0, 0), label, font=font_main)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        bw, bh = tw + 8, th + 6
        px, py = tx(x), ty(y)
        cands = [
            (px, py - bh - 2),
            (px + 4, py + 4),
            (px, py + (h * sy * scale) + 3),
            (px + 4, py + bh + 8),
            (px - bw - 5, py),
            (px + (w * sx * scale) + 5, py),
        ]
        chosen = cands[0]
        for cx, cy in cands:
            if cx < 1 or cy < 1 or cx + bw > canvas.width - 1 or cy + bh > img.height - 1:
                continue
            rect = (cx, cy, cx + bw, cy + bh)
            if any(not (rect[2] <= o[0] or rect[0] >= o[2] or rect[3] <= o[1] or rect[1] >= o[3])
                   for o in occupied):
                continue
            chosen = (cx, cy)
            break
        lx, ly = chosen
        draw.rectangle([lx, ly, lx + bw, ly + bh], fill=(255, 255, 255, 232))
        draw.text((lx + 4, ly + 2), label, fill=color, font=font_main)
        occupied.append((lx, ly, lx + bw, ly + bh))

    # 关系距离标签最后画，保证不被框线或标注标签遮住；沿法向试多个偏移避让
    rel_occ = list(occupied)
    for mx, my, ux, uy, label, color in rel_labels:
        bbox = draw.textbbox((0, 0), label, font=font_small)
        bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
        chosen = None
        for off in (0, 12, -12, 24, -24, 36, -36, 48, -48, 60, -60, 72, -72):
            lx, ly = mx + ux * off, my + uy * off
            rect = (lx - 2, ly - bh - 3, lx + bw + 4, ly + 2)
            if rect[0] < 1 or rect[1] < 1 or rect[2] > canvas.width - 1 or rect[3] > img.height - 1:
                continue
            if any(not (rect[2] <= o[0] or rect[0] >= o[2] or rect[3] <= o[1] or rect[1] >= o[3])
                   for o in rel_occ):
                continue
            chosen = (lx, ly, rect)
            break
        if chosen is None:
            lx, ly = mx, my
            chosen = (lx, ly, (lx - 2, ly - bh - 3, lx + bw + 4, ly + 2))
        lx, ly, rect = chosen
        draw.rectangle([rect[0], rect[1], rect[2], rect[3]], fill=(255, 255, 255, 235))
        draw.text((lx + 1, ly - bh - 2), label, fill=color, font=font_small)
        rel_occ.append(rect)

    # 底部信息
    y0 = img.height + 7
    for line in title_lines:
        draw.text((margin, y0), line, fill=(45, 42, 38), font=font_main)
        y0 += font_main.size + 4
    for line in uri_lines + info_lines:
        draw.text((margin, y0), line, fill=(90, 85, 78), font=font_small)
        y0 += line_h

    # 关系色标
    lx = margin
    ly = y0 + 3
    for key in ("contains", "overlaps", "touches", "near"):
        draw.line([(lx, ly + font_small.size / 2), (lx + 18, ly + font_small.size / 2)],
                  fill=REL_COLOR[key], width=3)
        draw.text((lx + 23, ly), REL_CN[key], fill=(70, 66, 60), font=font_small)
        lx += 23 + font_small.size * 2 + 14

    canvas.save(path)
    return path


# --------------------------------------------------------------------------
# 输出：HTML（占位符在 main 中替换）
# --------------------------------------------------------------------------
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<style>
  :root { color-scheme: light; --ink:#23211e; --muted:#6b665f; --line:#d9d3c8;
          --paper:#f7f4ef; --card:#fffdf9; --accent:#8e44ad; }
  * { box-sizing: border-box; }
  body { margin:0; font-family:"Segoe UI","Microsoft YaHei",sans-serif;
         background:var(--paper); color:var(--ink); }
  header { padding:16px 22px 10px; background:#fffdf9; border-bottom:1px solid var(--line); }
  header h1 { margin:0 0 4px; font-size:19px; font-weight:600; letter-spacing:.01em; }
  header .sub { font-size:12px; color:var(--muted); line-height:1.7; }
  header .sub code { background:#f0ece5; padding:1px 5px; border-radius:3px; }
  .stats { display:flex; gap:10px; flex-wrap:wrap; padding:12px 22px 4px; }
  .stat { background:var(--card); border:1px solid var(--line); border-radius:8px;
          padding:7px 12px; min-width:86px; }
  .stat b { display:block; font-size:18px; font-weight:650; line-height:1.15; }
  .stat span { font-size:11px; color:var(--muted); }
  .stat.c-contains b { color:#8e44ad; } .stat.c-overlaps b { color:#d64545; }
  .stat.c-touches b { color:#2f7fd8; } .stat.c-near b { color:#e08a1e; }
  .layout { display:grid; grid-template-columns:minmax(0,1fr) 372px; gap:14px;
            padding:10px 22px 22px; align-items:start; }
  .viewer { background:var(--card); border:1px solid var(--line); border-radius:10px;
            overflow:hidden; position:relative; }
  .toolbar { display:flex; align-items:center; gap:8px; padding:8px 10px;
             border-bottom:1px solid var(--line); flex-wrap:wrap; }
  .toolbar button { font:inherit; font-size:12px; padding:4px 9px; border-radius:5px;
                    border:1px solid var(--line); background:#fff; cursor:pointer; }
  .toolbar button:hover { background:#f4f0e8; }
  .toolbar .hint { font-size:11px; color:var(--muted); margin-left:auto; }
  .toolbar select { font:inherit; font-size:12px; padding:3px 6px; max-width:280px; }
  .toolbar label.bg-toggle { display:inline-flex; align-items:center; gap:4px; font-size:12px; cursor:pointer; user-select:none; }
  .toolbar label.bg-toggle input { accent-color:var(--accent); }
  .canvas-wrap { position:relative; background:
      repeating-conic-gradient(#efeae1 0% 25%, #f7f4ef 0% 50%) 50% / 18px 18px; }
  svg#stage { display:block; width:100%; height:min(66vh, 760px); background:transparent;
              cursor:grab; touch-action:none; }
  svg#stage.dragging { cursor:grabbing; }
  #base-image { opacity:.99; }
  .box { fill:transparent; stroke-width:2; vector-effect:non-scaling-stroke;
         transition:opacity .12s; cursor:pointer; }
  .box.k-transcription { stroke:#2f7fd8; } .box.k-person { stroke:#2e9e5b; }
  .box.k-thing { stroke:#d9822b; } .box.k-other { stroke:#8e44ad; }
  .box.dim { opacity:.18; }
  .box.hot { fill:rgba(255,255,255,.16); stroke-width:3.2; }
  .box.sel { stroke-width:3.6; }
  .lbl { font-family:"Segoe UI","Microsoft YaHei",sans-serif; fill:#23211e;
         paint-order:stroke; stroke:#fffdf9; stroke-width:3px;
         pointer-events:none; user-select:none; }
  .rel { pointer-events:none; }
  .rel.dim { opacity:.08; } .rel.hot { opacity:1; }
  .rel .line { fill:none; stroke-width:1.8; vector-effect:non-scaling-stroke; }
  .rel.t-near .line { stroke:#e08a1e; stroke-dasharray:5 4; }
  .rel.t-touches .line { stroke:#2f7fd8; }
  .rel.t-overlaps .fill { fill:rgba(214,69,69,.20); stroke:#d64545; stroke-width:1.4;
                          vector-effect:non-scaling-stroke; }
  .rel.t-contains .fill { fill:none; stroke:#8e44ad; stroke-width:1.6;
                          vector-effect:non-scaling-stroke; stroke-dasharray:5 4; }
  .rel.t-contains .link { fill:none; stroke:#8e44ad; stroke-width:1.5;
                          vector-effect:non-scaling-stroke; stroke-dasharray:5 4; opacity:.6; }
  .rel .met { paint-order:stroke; stroke:#fffdf9; stroke-width:3px; }
  .side { display:flex; flex-direction:column; gap:10px; position:sticky; top:10px; }
  .panel { background:var(--card); border:1px solid var(--line); border-radius:10px;
           overflow:hidden; }
  .tabs { display:flex; border-bottom:1px solid var(--line); }
  .tab { flex:1; padding:8px 6px; font:inherit; font-size:12.5px; border:0;
         background:transparent; cursor:pointer; color:var(--muted); }
  .tab.active { color:var(--ink); font-weight:600; box-shadow:inset 0 -2px 0 var(--accent); }
  .tab-body { padding:10px; max-height:calc(66vh - 42px); overflow:auto; }
  .filters { display:flex; gap:10px; flex-wrap:wrap; padding:8px 10px;
             border-bottom:1px solid var(--line); font-size:12px; }
  .filters label { display:inline-flex; align-items:center; gap:4px; cursor:pointer; }
  .filters label.filter-all { font-weight:650; padding-right:7px; margin-right:2px; border-right:1px solid var(--line); }
  .filters input { accent-color:var(--accent); }
  .group-title { font-size:11px; color:var(--muted); text-transform:uppercase;
                 letter-spacing:.06em; margin:9px 0 5px; display:flex;
                 justify-content:space-between; }
  .group-title:first-child { margin-top:0; }
  .rel-item { display:block; width:100%; text-align:left; font:inherit; font-size:12px;
              border:1px solid var(--line); border-left-width:4px; border-radius:7px;
              background:#fff; padding:7px 9px; margin-bottom:6px; cursor:pointer; }
  .rel-item:hover { background:#faf7f1; }
  .rel-item.active { background:#f3edf7; }
  .rel-item.t-contains { border-left-color:#8e44ad; } .rel-item.t-overlaps { border-left-color:#d64545; }
  .rel-item.t-touches { border-left-color:#2f7fd8; } .rel-item.t-near { border-left-color:#e08a1e; }
  .rel-item .rt { font-weight:600; } .rel-item .rm { display:block; color:var(--muted);
                    margin-top:2px; line-height:1.5; }
  .tree { list-style:none; margin:0; padding-left:14px; font-size:12.5px; }
  .tree li { margin:4px 0; position:relative; }
  .tree li::before { content:"└"; color:#b3aca1; margin-right:5px; }
  .tree > li::before { content:""; margin:0; }
  table.ann { width:100%; border-collapse:collapse; font-size:11.5px; }
  table.ann th, table.ann td { text-align:left; padding:4px 5px; border-bottom:1px solid #eee7dc; }
  table.ann th { color:var(--muted); font-weight:500; }
  .detail { padding:10px; font-size:12px; line-height:1.6; }
  .detail h3 { margin:0 0 5px; font-size:13px; }
  .detail .kv { color:var(--muted); }
  .empty { color:var(--muted); font-size:12px; padding:10px 2px; }
  .legend { display:flex; gap:12px; flex-wrap:wrap; padding:7px 10px;
            border-top:1px solid var(--line); font-size:11px; color:var(--muted); }
  .legend i { display:inline-block; width:16px; height:3px; margin-right:4px;
              vertical-align:middle; border-radius:2px; }
  @media (max-width:1080px) { .layout { grid-template-columns:1fr; }
    .side { position:static; } }
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <div class="sub">__SUBTITLE__</div>
</header>
<div class="stats" id="stats"></div>
<div class="layout">
  <div class="viewer">
    <div class="toolbar">
      <button id="btn-fit">适合标注</button>
      <button id="btn-all">整幅</button>
      <button id="btn-in">＋</button>
      <button id="btn-out">－</button>
      <label class="bg-toggle" title="隐藏/显示底图，标注和关系不受影响"><input type="checkbox" id="hide-bg">隐藏底图</label>
      <select id="canvas-select" title="切换画布"></select>
      <span class="hint">滚轮缩放 · 拖动平移 · 悬停标注高亮关系</span>
    </div>
    <div class="canvas-wrap">
      <svg id="stage" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="xMidYMid meet">
        <defs>
          <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5"
                  markerWidth="3.6" markerHeight="3.6" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" fill="#8e44ad"></path>
          </marker>
        </defs>
        <image id="base-image" preserveAspectRatio="none"></image>
        <g id="links"></g>
        <g id="boxes"></g>
        <g id="labels"></g>
      </svg>
    </div>
    <div class="legend">
      <span><i style="background:#8e44ad"></i>包含</span>
      <span><i style="background:#d64545"></i>交叉</span>
      <span><i style="background:#2f7fd8"></i>相接</span>
      <span><i style="background:#e08a1e"></i>邻近</span>
      <span><i style="background:#2e9e5b"></i>人物</span>
      <span><i style="background:#d9822b"></i>器物</span>
      <span><i style="background:#2f7fd8"></i>榜题</span>
    </div>
  </div>
  <div class="side">
    <div class="panel">
      <div class="tabs">
        <button class="tab active" data-tab="relations">拓扑</button>
        <button class="tab" data-tab="directions">方位</button>
        <button class="tab" data-tab="tree">包含树</button>
        <button class="tab" data-tab="annotations">标注</button>
        <button class="tab" data-tab="help">说明</button>
      </div>
      <div class="filters" id="filters"></div>
      <div class="tab-body" id="tab-relations"></div>
      <div class="tab-body" id="tab-directions" style="display:none"></div>
      <div class="tab-body" id="tab-tree" style="display:none"></div>
      <div class="tab-body" id="tab-annotations" style="display:none"></div>
      <div class="tab-body" id="tab-help" style="display:none"></div>
    </div>
    <div class="panel"><div class="detail" id="detail"><span class="kv">悬停标注框可高亮关系；点击右侧关系条目可定位。</span></div></div>
  </div>
</div>
<script>
const P = __PAYLOAD__;
const REL_CN = {same:'重合', contains:'包含', overlaps:'交叉', touches:'相接', near:'邻近'};
const REL_COLOR = {same:'#5b5b5b', contains:'#8e44ad', overlaps:'#d64545', touches:'#2f7fd8', near:'#e08a1e'};
const REL_ORDER = ['contains','overlaps','touches','near','same'];
const DIR_ORDER = ['above','below','left','right','above-left','above-right','below-left','below-right'];
let activeTab = 'relations';
const topoFilter = new Set(REL_ORDER.filter(t => t !== 'same'));
const dirFilter = new Set(DIR_ORDER);
let topoMasterOff = false;
let dirMasterOff = false;
const KIND_COLOR = {transcription:'#2f7fd8', person:'#2e9e5b', thing:'#d9822b', other:'#8e44ad'};
const DIR_CN = {right:'右','below-right':'右下',below:'下','below-left':'左下',left:'左','above-left':'左上',above:'上','above-right':'右上',same:'重合'};
const NS = 'http://www.w3.org/2000/svg';
let gi = 0, view = {x:0,y:0,w:100,h:100}, selected = null, pinned = null;

const svg = document.getElementById('stage');
const imageEl = document.getElementById('base-image');
const hideBgEl = document.getElementById('hide-bg');
const linksG = document.getElementById('links');
const boxesG = document.getElementById('boxes');
const labelsG = document.getElementById('labels');

function group(){ return P.canvases[gi]; }
function el(name, attrs, parent){
  const e = document.createElementNS(NS, name);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}
function fmt(v, nd){
  if (v === null || v === undefined) return '—';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(nd === undefined ? 2 : nd).replace(/\.?0+$/,'');
  return String(v);
}
function fitRect(x, y, w, h){
  const pad = Math.max(w, h) * 0.18 + 8;
  setView({x:x - pad, y:y - pad, w:w + 2*pad, h:h + 2*pad});
}
function setView(v){
  const g = group();
  const minW = Math.max(20, (g.width || 1000) / 400);
  if (v.w < minW) { const k = minW / v.w; v = {x:v.x - v.w*(k-1)/2, y:v.y - v.h*(k-1)/2, w:v.w*k, h:v.h*k}; }
  view = v;
  svg.setAttribute('viewBox', `${v.x} ${v.y} ${v.w} ${v.h}`);
  updateFont();
}
function updateFont(){
  // 让标注文字在屏幕上恒定约 13px：按当前 viewBox 与画布显示尺寸反算字号
  const vw = Math.max(1, svg.clientWidth || 1000);
  const vh = Math.max(1, svg.clientHeight || 660);
  const scale = Math.min(vw / Math.max(view.w, 1e-6), vh / Math.max(view.h, 1e-6)) || 1;
  const fs = Math.max(1e-3, 13 / scale);
  document.querySelectorAll('.lbl').forEach(t => t.setAttribute('font-size', fs));
  document.querySelectorAll('.met').forEach(t => t.setAttribute('font-size', fs * 0.82));
  layoutLabels();
}

function layoutLabels(){
  const g = group();
  const texts = [...labelsG.querySelectorAll('.box-lbl')];
  if (!texts.length) return;
  const items = texts.map(t => ({t, a:g.annotations.find(a => String(a.index) === t.dataset.i)}))
    .filter(o => o.a).sort((p, q) => q.a.area - p.a.area);
  const occ = [];
  const W = g.width || 1000, H = g.height || 1000;
  for (const {t, a} of items){
    const [x, y, w, h] = a.xywh;
    const b = t.getBBox();
    const bx = parseFloat(t.getAttribute('x') || 0), by = parseFloat(t.getAttribute('y') || 0);
    const leftOff = b.x - bx, topOff = b.y - by;
    const bw = b.width, bh = b.height, pad = Math.max(0.5, bh * 0.18);
    const cands = [
      [x + pad, y - bh - pad], [x + w + pad, y + pad], [x - bw - pad, y + pad],
      [x + pad, y + h + pad], [x + pad, y + pad], [x + w - bw - pad, y + pad],
      [x + pad, y + h - bh - pad],
    ];
    let best = null;
    for (const c of cands){
      const [cx, cy] = c;
      if (cx < 0 || cy < 0 || cx + bw > W || cy + bh > H) continue;
      const r = [cx, cy, cx + bw, cy + bh];
      if (occ.some(o => !(r[2] <= o[0] || r[0] >= o[2] || r[3] <= o[1] || r[1] >= o[3]))) continue;
      best = c; break;
    }
    if (!best) best = [x + pad, y + pad];
    t.setAttribute('x', best[0] - leftOff);
    t.setAttribute('y', best[1] - topOff);
    occ.push([best[0], best[1], best[0] + bw, best[1] + bh]);
  }
}
function applyBackgroundVisibility(){
  const g = group();
  imageEl.style.display = (!hideBgEl.checked && g.image) ? '' : 'none';
}

function fitAll(){
  const g = group();
  setView({x:0, y:0, w:g.width || 1000, h:g.height || 1000});
}
function fitContent(){
  const g = group();
  if (!g.annotations || !g.annotations.length) { fitAll(); return; }
  let x0=Infinity, y0=Infinity, x1=-Infinity, y1=-Infinity;
  g.annotations.forEach(a => { const [x,y,w,h]=a.xywh;
    x0=Math.min(x0,x); y0=Math.min(y0,y); x1=Math.max(x1,x+w); y1=Math.max(y1,y+h); });
  fitRect(x0, y0, x1-x0, y1-y0);
}

function build(){
  const g = group();
  document.getElementById('canvas-select').value = String(gi);
  imageEl.setAttribute('href', g.image || '');
  imageEl.setAttribute('width', g.width || 1);
  imageEl.setAttribute('height', g.height || 1);
  applyBackgroundVisibility();
  boxesG.innerHTML = ''; linksG.innerHTML = ''; labelsG.innerHTML = '';

  g.topology.forEach((r, i) => drawRelation(r, i));
  g.annotations.forEach(a => drawBox(a));
  buildList(); buildDirections(); buildTree(); buildTable(); buildHelp(); updateStats();
  fitContent();
  renderFilters(activeTab);
}

function drawBox(a){
  const [x, y, w, h] = a.xywh;
  const rect = el('rect', {x:x, y:y, width:w, height:h, rx:Math.max(0.5, Math.min(w,h)*0.006),
    class:'box k-' + a.kind, 'data-i':a.index}, boxesG);
  rect.dataset.index = a.index;
  const t = el('title', {}, rect);
  t.textContent = `#${a.index} ${a.label}  xywh=${a.xywh.join(',')}`;
  const label = el('text', {x:x + 2, y:y - 3, class:'lbl box-lbl', 'data-i':a.index}, labelsG);
  label.textContent = `#${a.index} ${a.label}`;
}

function drawRelation(r, i){
  const g = group();
  const gEl = el('g', {class:`rel t-${r.type}`, 'data-r':i, 'data-a':r.a, 'data-b':r.b}, linksG);
  if (r.type === 'near' || r.type === 'touches'){
    const pts = r.points || [[0,0],[0,0]];
    el('line', {x1:pts[0][0], y1:pts[0][1], x2:pts[1][0], y2:pts[1][1], class:'line'}, gEl);
    const mx = (pts[0][0]+pts[1][0])/2, my = (pts[0][1]+pts[1][1])/2;
    const t = el('text', {x:mx, y:my, class:'met', fill:REL_COLOR[r.type], 'text-anchor':'middle'}, gEl);
    t.textContent = `g${fmt(r.gap)} / c${fmt(r.center_distance)}`;
  } else if (r.type === 'overlaps' && r.intersection){
    const [x, y, w, h] = r.intersection;
    el('rect', {x:x, y:y, width:w, height:h, class:'fill'}, gEl);
    const t = el('text', {x:x + w/2, y:y + h/2, class:'met', fill:REL_COLOR.overlaps,
      'text-anchor':'middle'}, gEl);
    t.textContent = `${Math.round(100*Math.max(r.overlap_a, r.overlap_b))}%`;
  } else if (r.type === 'contains'){
    const a = g.annotations.find(x => x.index === r.a);
    const b = g.annotations.find(x => x.index === r.b);
    // 只画“直接父框”的箭头；祖先关系保留在列表/树中，避免箭头堆叠
    const parents = g.topology.filter(x => x.type === 'contains' && x.b === r.b)
      .map(x => g.annotations.find(y => y.index === x.a)).filter(Boolean)
      .sort((p, q) => p.area - q.area);
    const direct = parents[0];
    if (a && b && (!direct || direct.index === r.a)){
      const [ax, ay, aw, ah] = a.xywh, [bx, by, bw, bh] = b.xywh;
      el('line', {x1:ax + aw/2, y1:ay + ah/2, x2:bx + bw/2, y2:by,
                  class:'link', 'marker-end':'url(#arrow)'}, gEl);
    }
  }
}

function updateStats(){
  const g = group(), s = g.summary;
  const parts = [
    ['', s.annotations, '标注'],
    ['', s.topology, '拓扑关系'],
    ['', s.directions, '方位关系'],
    ['', s.direction_pairs || 0, '方位对数'],
    ['', s.directions_skipped || 0, '方位略过'],
    ['c-contains', s.by_topology.contains, '包含'],
    ['c-overlaps', s.by_topology.overlaps, '交叉'],
    ['c-touches', s.by_topology.touches, '相接'],
    ['c-near', s.by_topology.near, '邻近'],
    ['', (s.density*100).toFixed(0) + '%', '拓扑密度'],
  ];
  document.getElementById('stats').innerHTML = parts.map(([c,n,label]) =>
    `<div class="stat ${c}"><b>${n}</b><span>${label}</span></div>`).join('');
}

function relMeta(r){
  if (r.type === 'contains')
    return `子框覆盖率 ${(100*r.containment_ratio).toFixed(1)}% · 父框面积 ${fmt(r.area_ratio)}×`;
  if (r.type === 'overlaps')
    return `交 ${r.intersection ? fmt(r.intersection[2])+'×'+fmt(r.intersection[3])+' px' : '—'} · IoU ${fmt(r.iou,3)} · 占 A ${(100*r.overlap_a).toFixed(0)}% / 占 B ${(100*r.overlap_b).toFixed(0)}%`;
  if (r.type === 'touches')
    return `相接 · 边框 ${fmt(r.gap)} px / 中心 ${fmt(r.center_distance)} px · 方位 ${DIR_CN[r.direction] || r.direction}`;
  if (r.type === 'near')
    return `边框 ${fmt(r.gap)} px / 中心 ${fmt(r.center_distance)} px · 归一化 ${fmt(r.normalized_gap,3)} / ${fmt(r.normalized_center,3)} · 阈值 ${fmt(r.gap_threshold)} / ${fmt(r.center_threshold)} px · 方位 ${DIR_CN[r.direction] || r.direction}`;
  return `IoU ${fmt(r.iou,4)}`;
}

function buildList(){
  const g = group();
  const wrap = document.getElementById('tab-relations');
  if (!g.topology.length){
    wrap.innerHTML = '<div class="empty">该画布上没有达到阈值的关系。可放宽 `--near-rel` / `--near-center-rel` / `--near-px` 后重跑。</div>';
    return;
  }
  let html = '';
  REL_ORDER.forEach(t => {
    const rs = g.topology.map((r,i)=>({r,i})).filter(o => o.r.type === t);
    if (!rs.length) return;
    html += `<div class="group-title" data-type="${t}"><span>${REL_CN[t]}</span><span>${rs.length}</span></div>`;
    rs.forEach(({r,i}) => {
      html += `<button class="rel-item t-${t}" data-rel="${i}">
        <span class="rt">${t === 'contains'
          ? '#'+r.a+' '+escapeHtml(r.a_label)+' ⊃ #'+r.b+' '+escapeHtml(r.b_label)
          : '#'+r.a+' '+escapeHtml(r.a_label)+' × #'+r.b+' '+escapeHtml(r.b_label)}</span>
        <span class="rm">${relMeta(r)}</span></button>`;
    });
  });
  wrap.innerHTML = html;
  wrap.querySelectorAll('.rel-item').forEach(btn => {
    btn.addEventListener('click', () => selectRelation(Number(btn.dataset.rel)));
  });
}

function buildDirections(){
  const g = group();
  const wrap = document.getElementById('tab-directions');
  const ds = g.directions || [];
  if (!ds.length){
    wrap.innerHTML = '<div class="empty">该画布没有可输出的方位关系（中心重合、标注不足，或全部因远距被截断）。</div>';
    return;
  }
  let html = '';
  if ((g.summary.directions_skipped || 0) > 0)
    html += `<div class="empty" style="margin-bottom:8px">已略过 ${g.summary.directions_skipped} 条远距方位关系（中心距超过截断阈值）。</div>`;
  DIR_ORDER.forEach(t => {
    const rows = ds.map((d, i) => ({d, i})).filter(o => o.d.relation === t);
    if (!rows.length) return;
    html += `<div class="group-title" data-dirtype="${t}"><span>${DIR_CN[t]}</span><span>${rows.length}</span></div>`;
    rows.forEach(({d, i}) => {
      html += `<button class="rel-item t-dir dir-item" data-dir="${i}" data-dirtype="${t}">
        <span class="rt">#${d.a} ${escapeHtml(d.a_label)} &nbsp;位于&nbsp; #${d.b} ${escapeHtml(d.b_label)} 的 ${d.relation_cn}</span>
        <span class="rm">反向：${d.inverse_cn} · 中心 dx ${fmt(d.center_dx)} / dy ${fmt(d.center_dy)}</span></button>`;
    });
  });
  wrap.innerHTML = html;
  wrap.querySelectorAll('.dir-item').forEach(btn => {
    btn.addEventListener('click', () => selectDirection(Number(btn.dataset.dir)));
  });
}

function buildTree(){
  const g = group();
  const wrap = document.getElementById('tab-tree');
  if (!g.tree.length){ wrap.innerHTML = '<div class="empty">无标注。</div>'; return; }
  const nested = g.summary.max_depth > 0;
  function render(nodes){
    if (!nodes.length) return '';
    return '<ul class="tree">' + nodes.map(n =>
      `<li>#${n.index} ${escapeHtml(n.label)}${render(n.children)}</li>`).join('') + '</ul>';
  }
  wrap.innerHTML = (nested ? '' : '<div class="empty" style="padding:0 0 8px">没有嵌套：所有标注都在同一层。</div>') + render(g.tree);
}

function buildTable(){
  const g = group();
  const wrap = document.getElementById('tab-annotations');
  const rows = g.annotations.map(a =>
    `<tr><td>${a.index}</td><td>${escapeHtml(a.label)}</td><td>${a.xywh.map(v=>fmt(v)).join(', ')}</td>
     <td>${a.degree}</td><td>${a.direction_degree || 0}</td><td>${a.depth}</td><td>${a.parent ? '#'+a.parent : '—'}</td></tr>`).join('');
  wrap.innerHTML = `<table class="ann"><thead><tr><th>#</th><th>文字</th><th>xywh</th>
    <th>拓扑关系</th><th>方位关系</th><th>深度</th><th>父框</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function buildHelp(){
  const p = P.parameters;
  document.getElementById('tab-help').innerHTML = `
    <div style="font-size:12px;line-height:1.75">
      <p><b>包含</b>：子框面积落在父框内的比例 ≥ ${(100*(1-p.contain_tol)).toFixed(1)}%；只允许大框包含小框。</p>
      <p><b>交叉</b>：两框内部交集面积 &gt; 0，且不构成包含。</p>
      <p><b>相接</b>：内部不重叠，但最小间距 ≤ ${p.touch_tol} px。</p>
      <p><b>邻近</b>：边框最近间距 ≤ max(${p.near_px} px, ${p.near_rel} × 等效边长) <b>且</b> 几何中心距 ≤ max(${p.near_px} px, ${p.near_center_rel} × 等效边长)。等效边长 = min(√面积A, √面积B)。</p>
      <p><b>关系优先级</b>：重合 &gt; 包含 &gt; 交叉 &gt; 相接 &gt; 邻近；每对标注至多一条拓扑关系。</p>
      <p><b>方位关系</b>独立于拓扑关系：对每对标注输出 A→B 与 B→A 两条有向记录（上 / 下 / 左 / 右 / 左上 / 右上 / 左下 / 右下），并附反向方位。中心距超过方位截断阈值的远距对不输出。</p>
      <p><b>过滤</b>：拓扑 / 方位过滤栏最左为「全选/全不选」；勾选后所有关系类型选中，任一子项变化会自动取消全选，手动取消主开关则清空所有子项。</p>
      <p>距离同时记录两个指标：边框最近间距 gap = √(gdx²+gdy²)，几何中心距 center = √(cdx²+cdy²)；两者分别归一化到等效边长。</p>
      <p>生成时间：${escapeHtml(P.generated_at)} · 工具 v${escapeHtml(P.version)}</p>
    </div>`;
}

function escapeHtml(s){
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function selectDirection(i){
  const g = group();
  const d = (g.directions || [])[i];
  if (!d) return;
  const a = g.annotations.find(x => x.index === d.a);
  const b = g.annotations.find(x => x.index === d.b);
  const u = unionOf(a, b);
  if (u) fitRect(u.x, u.y, u.w, u.h);
  document.querySelectorAll('.rel').forEach(e => e.classList.remove('hot','dim'));
  document.querySelectorAll('.box').forEach(e => {
    const idx = Number(e.dataset.index);
    e.classList.toggle('sel', idx === d.a || idx === d.b);
    e.classList.toggle('dim', idx !== d.a && idx !== d.b);
  });
  document.querySelectorAll('.rel-item').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.dir-item').forEach(b => b.classList.toggle('active', Number(b.dataset.dir) === i));
  document.getElementById('detail').innerHTML = `
    <h3>方位 · #${d.a} ${escapeHtml(a ? a.label : d.a_label)} × #${d.b} ${escapeHtml(b ? b.label : d.b_label)}</h3>
    <div class="kv">#${d.a} 位于 #${d.b} 的${d.relation_cn}；反向：#${d.b} 位于 #${d.a} 的${d.inverse_cn}</div>
    <div class="kv" style="margin-top:6px">dx=${fmt(d.center_dx)} · dy=${fmt(d.center_dy)} · 夹角=${fmt(d.angle_deg)}° · 边框间距=${fmt(d.gap)} px · 中心距=${fmt(d.center_distance)} px</div>`;
}

function selectRelation(i){
  const g = group();
  const r = g.topology[i];
  if (!r) return;
  selected = i;
  const a = g.annotations.find(x => x.index === r.a);
  const b = g.annotations.find(x => x.index === r.b);
  const u = unionOf(a, b);
  if (u) fitRect(u.x, u.y, u.w, u.h);
  document.querySelectorAll('.rel').forEach(e => {
    const rel = g.topology[Number(e.dataset.r)];
    e.classList.toggle('hot', Number(e.dataset.r) === i);
    e.classList.toggle('dim', Number(e.dataset.r) !== i);
  });
  document.querySelectorAll('.box').forEach(e => {
    const idx = Number(e.dataset.index);
    e.classList.toggle('sel', idx === r.a || idx === r.b);
    e.classList.toggle('dim', idx !== r.a && idx !== r.b);
  });
  document.querySelectorAll('.rel-item').forEach(btn =>
    btn.classList.toggle('active', Number(btn.dataset.rel) === i));
  showDetail(r);
}

function unionOf(a, b){
  if (!a || !b) return null;
  const ax2 = a.xywh[0] + a.xywh[2], ay2 = a.xywh[1] + a.xywh[3];
  const bx2 = b.xywh[0] + b.xywh[2], by2 = b.xywh[1] + b.xywh[3];
  const x = Math.min(a.xywh[0], b.xywh[0]), y = Math.min(a.xywh[1], b.xywh[1]);
  return {x, y, w:Math.max(ax2,bx2)-x, h:Math.max(ay2,by2)-y};
}

function showDetail(r){
  const g = group();
  const a = g.annotations.find(x => x.index === r.a);
  const b = g.annotations.find(x => x.index === r.b);
  document.getElementById('detail').innerHTML = `
    <h3>${REL_CN[r.type]} · #${r.a} ${escapeHtml(a ? a.label : r.a_label)} ${r.type==='contains'?'⊃':'×'} #${r.b} ${escapeHtml(b ? b.label : r.b_label)}</h3>
    <div class="kv">${relMeta(r)}</div>
    <div class="kv" style="margin-top:6px">
      A：xywh=${a ? a.xywh.join(',') : '—'}<br>
      B：xywh=${b ? b.xywh.join(',') : '—'}<br>
      交集：${r.intersection ? r.intersection.join(',') : '无'}<br>
      IoU：${fmt(r.iou,4)} · 占 A：${(100*(r.overlap_a||0)).toFixed(1)}% · 占 B：${(100*(r.overlap_b||0)).toFixed(1)}%
    </div>`;
}

function clearSelection(){
  selected = null;
  document.querySelectorAll('.rel').forEach(e => e.classList.remove('hot','dim'));
  document.querySelectorAll('.box').forEach(e => e.classList.remove('hot','dim','sel'));
  document.querySelectorAll('.rel-item').forEach(b => b.classList.remove('active'));
  document.querySelectorAll('.dir-item').forEach(b => b.classList.remove('active'));
  const d = document.getElementById('detail');
  if (d) d.innerHTML = '<span class="kv">悬停标注框可高亮关系；点击右侧关系条目可定位。</span>';
}

function applyFilters(){
  const g = group();
  g.topology.forEach((r, i) => {
    const visible = topoFilter.has(r.type);
    const e = document.querySelector(`.rel[data-r="${i}"]`);
    if (e) e.style.display = visible ? '' : 'none';
    const item = document.querySelector(`#tab-relations .rel-item[data-rel="${i}"]`);
    if (item) item.style.display = visible ? '' : 'none';
  });
  document.querySelectorAll('#tab-relations .group-title').forEach(t => {
    const type = t.dataset.type;
    if (!type) return;
    const anyVisible = [...document.querySelectorAll(`#tab-relations .rel-item.t-${type}`)]
      .some(el => el.style.display !== 'none');
    t.style.display = anyVisible ? '' : 'none';
  });
}

function applyDirectionFilters(){
  const g = group();
  (g.directions || []).forEach((d, i) => {
    const item = document.querySelector(`#tab-directions .dir-item[data-dir="${i}"]`);
    if (item) item.style.display = dirFilter.has(d.relation) ? '' : 'none';
  });
  document.querySelectorAll('#tab-directions .group-title').forEach(t => {
    const type = t.dataset.dirtype;
    if (!type) return;
    const anyVisible = [...document.querySelectorAll(`#tab-directions .dir-item[data-dirtype="${type}"]`)]
      .some(el => el.style.display !== 'none');
    t.style.display = anyVisible ? '' : 'none';
  });
}

function renderFilters(tab){
  const filters = document.getElementById('filters');
  if (!filters) return;
  if (tab === 'relations'){
    filters.style.display = '';
    const allChecked = !topoMasterOff && REL_ORDER.every(t => topoFilter.has(t));
    filters.innerHTML = `<label class="filter-all"><input type="checkbox" id="filter-all" ${allChecked ? 'checked' : ''}>全选/全不选</label>` +
      REL_ORDER.map(t =>
        `<label><input type="checkbox" data-filter-type="${t}" ${topoFilter.has(t) ? 'checked' : ''}>${REL_CN[t]}</label>`).join('');
    const master = document.getElementById('filter-all');
    master.addEventListener('change', () => {
      const on = master.checked;
      REL_ORDER.forEach(t => on ? topoFilter.add(t) : topoFilter.delete(t));
      topoMasterOff = false;
      filters.querySelectorAll('input[data-filter-type]').forEach(c => { c.checked = on; });
      applyFilters();
    });
    filters.querySelectorAll('input[data-filter-type]').forEach(c => c.addEventListener('change', () => {
      if (c.checked) topoFilter.add(c.dataset.filterType);
      else topoFilter.delete(c.dataset.filterType);
      topoMasterOff = true;
      master.checked = false;
      applyFilters();
    }));
    applyFilters();
  } else if (tab === 'directions'){
    filters.style.display = '';
    const allChecked = !dirMasterOff && DIR_ORDER.every(t => dirFilter.has(t));
    filters.innerHTML = `<label class="filter-all"><input type="checkbox" id="filter-all" ${allChecked ? 'checked' : ''}>全选/全不选</label>` +
      DIR_ORDER.map(t =>
        `<label><input type="checkbox" data-filter-type="${t}" ${dirFilter.has(t) ? 'checked' : ''}>${DIR_CN[t]}</label>`).join('');
    const master = document.getElementById('filter-all');
    master.addEventListener('change', () => {
      const on = master.checked;
      DIR_ORDER.forEach(t => on ? dirFilter.add(t) : dirFilter.delete(t));
      dirMasterOff = false;
      filters.querySelectorAll('input[data-filter-type]').forEach(c => { c.checked = on; });
      applyDirectionFilters();
    });
    filters.querySelectorAll('input[data-filter-type]').forEach(c => c.addEventListener('change', () => {
      if (c.checked) dirFilter.add(c.dataset.filterType);
      else dirFilter.delete(c.dataset.filterType);
      dirMasterOff = true;
      master.checked = false;
      applyDirectionFilters();
    }));
    applyDirectionFilters();
  } else {
    filters.style.display = 'none';
    filters.innerHTML = '';
  }
}

function initUi(){
  const sel = document.getElementById('canvas-select');
  sel.innerHTML = P.canvases.map((g, i) =>
    `<option value="${i}">${i+1}. ${escapeHtml(g.uri)} （${g.summary.annotations} 条）</option>`).join('');
  sel.style.display = P.canvases.length > 1 ? '' : 'none';
  sel.addEventListener('change', () => { gi = Number(sel.value); clearSelection(); build(); });

  document.querySelectorAll('.tab').forEach(btn => {
    btn.addEventListener('click', () => {
      activeTab = btn.dataset.tab;
      document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b === btn));
      ['relations','directions','tree','annotations','help'].forEach(name => {
        document.getElementById('tab-' + name).style.display = name === activeTab ? '' : 'none';
      });
      renderFilters(activeTab);
    });
  });

  hideBgEl.addEventListener('change', applyBackgroundVisibility);
  document.getElementById('btn-fit').addEventListener('click', fitContent);
  document.getElementById('btn-all').addEventListener('click', fitAll);
  document.getElementById('btn-in').addEventListener('click', () => zoomAt(0.8, view.x + view.w/2, view.y + view.h/2));
  document.getElementById('btn-out').addEventListener('click', () => zoomAt(1.25, view.x + view.w/2, view.y + view.h/2));

  svg.addEventListener('wheel', e => {
    e.preventDefault();
    const p = clientToSvg(e);
    zoomAt(e.deltaY > 0 ? 1.16 : 0.86, p.x, p.y);
  }, {passive:false});

  let drag = null;
  svg.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    drag = {x:e.clientX, y:e.clientY, v:{...view}};
    svg.setPointerCapture(e.pointerId);
    svg.classList.add('dragging');
  });
  svg.addEventListener('pointermove', e => {
    if (!drag) return;
    const k = drag.v.w / svg.clientWidth;
    setView({x:drag.v.x - (e.clientX - drag.x) * k, y:drag.v.y - (e.clientY - drag.y) * k,
             w:drag.v.w, h:drag.v.h});
  });
  const end = e => { drag = null; svg.classList.remove('dragging'); };
  svg.addEventListener('pointerup', end);
  svg.addEventListener('pointercancel', end);

  svg.addEventListener('pointerover', e => {
    const box = e.target.closest && e.target.closest('.box');
    if (!box) return;
    const idx = Number(box.dataset.index);
    document.querySelectorAll('.box').forEach(b => b.classList.toggle('hot', Number(b.dataset.index) === idx));
    document.querySelectorAll('.rel').forEach(el => {
      const a = Number(el.dataset.a), b = Number(el.dataset.b);
      el.classList.toggle('hot', a === idx || b === idx);
      el.classList.toggle('dim', a !== idx && b !== idx);
    });
  });
  svg.addEventListener('pointerout', e => {
    if (pinned !== null) return;
    if (e.relatedTarget && e.relatedTarget.closest && e.relatedTarget.closest('.box')) return;
    document.querySelectorAll('.box').forEach(b => b.classList.remove('hot'));
    document.querySelectorAll('.rel').forEach(el => el.classList.remove('hot','dim'));
  });

  imageEl.addEventListener('error', () => { imageEl.style.display = 'none'; });
  build();
  const hashTab = (location.hash || '').replace('#', '');
  if (['directions', 'tree', 'annotations', 'help'].includes(hashTab)) {
    const btn = document.querySelector(`.tab[data-tab="${hashTab}"]`);
    if (btn) btn.click();
  }
}

function zoomAt(k, cx, cy){
  const minW = Math.max(20, (group().width || 1000) / 400);
  let nw = view.w * k, nh = view.h * k;
  if (nw < minW) { nw = minW; nh = minW * view.h / view.w; }
  setView({x:cx - (cx - view.x) * (nw / view.w), y:cy - (cy - view.y) * (nh / view.h), w:nw, h:nh});
}

function clientToSvg(evt){
  const pt = svg.createSVGPoint();
  pt.x = evt.clientX; pt.y = evt.clientY;
  return pt.matrixTransform(svg.getScreenCTM().inverse());
}

document.addEventListener('keydown', e => { if (e.key === 'Escape') clearSelection(); });
initUi();
</script>
</body>
</html>
"""


def write_html(result, path, title, subtitle, image_mode="copy", max_width=2400, image_width=7680, image_height=1920):
    payload = copy.deepcopy(result)
    out_dir = os.path.dirname(os.path.abspath(path))
    stem = os.path.splitext(os.path.basename(path))[0]
    counts = len(payload["canvases"])
    for idx, g in enumerate(payload["canvases"], 1):
        if not g.get("image"):
            continue
        if image_mode == "none":
            g["image"] = None
            continue
        if image_mode == "url":
            if not re.match(r"^https?://", g["image"]):
                g["image"] = None
            continue
        if image_mode == "copy":
            suffix = "" if counts == 1 else f"-{idx}"
            filename = f"{stem}.canvas{suffix}.jpg"
            try:
                copy_image_for_html(g["image"], os.path.join(out_dir, filename),
                                    max_width=image_width, max_height=image_height)
                g["image"] = filename
            except Exception as exc:  # noqa: BLE001
                g["image_error"] = str(exc)
            continue
        if image_mode == "embed" or not re.match(r"^https?://", g["image"]):
            try:
                g["image"] = image_data_uri(g["image"], max_width=max_width)
            except Exception as exc:  # noqa: BLE001
                g["image_error"] = str(exc)
    payload_json = (json.dumps(payload, ensure_ascii=False)
                    .replace("</", "<\\/")
                    .replace("\u2028", "\\u2028")
                    .replace("\u2029", "\\u2029"))
    html = (HTML_TEMPLATE
            .replace("__PAYLOAD__", "\x00PAYLOAD\x00")
            .replace("__TITLE__", html_escape(title))
            .replace("__SUBTITLE__", subtitle)
            .replace("\x00PAYLOAD\x00", payload_json))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)


# --------------------------------------------------------------------------
# 自测
# --------------------------------------------------------------------------
def self_test(verbose=True):
    cases = [
        ("包含", Rect(0, 0, 100, 100), Rect(10, 10, 20, 20), "contains"),
        ("包含（贴边）", Rect(0, 0, 100, 100), Rect(0, 0, 50, 50), "contains"),
        ("包含容差", Rect(0, 0, 100, 100), Rect(10, 10, 80.2, 89.2), "contains"),
        ("交叉", Rect(0, 0, 100, 100), Rect(50, 50, 100, 100), "overlaps"),
        ("交叉（细条）", Rect(0, 0, 100, 100), Rect(99, 0, 50, 50), "overlaps"),
        ("相接（竖边）", Rect(0, 0, 50, 50), Rect(50, 0, 50, 50), "touches"),
        ("相接（横边）", Rect(0, 0, 50, 50), Rect(0, 50, 50, 50), "touches"),
        ("相接（角）", Rect(0, 0, 50, 50), Rect(50, 50, 50, 50), "touches"),
        ("邻近", Rect(0, 0, 50, 50), Rect(60, 0, 50, 50), "near"),
        ("远离", Rect(0, 0, 50, 50), Rect(300, 300, 50, 50), None),
        ("重合", Rect(0, 0, 100, 100), Rect(0, 0, 100, 100), "same"),
    ]
    cfg = Config(include_same=True)
    cfg.relations = set(REL_ORDER)
    ok = True
    for name, a, b, expect in cases:
        res = classify(a, b, cfg)
        got = res[0] if res else None
        passed = got == expect
        ok = ok and passed
        if verbose:
            print(f"  [{'PASS' if passed else 'FAIL'}] {name}: 期望 {expect}，得到 {got}")
    # 对称性与边界性质
    import random
    random.seed(7)
    for _ in range(500):
        a = Rect(random.uniform(0, 500), random.uniform(0, 500),
                 random.uniform(1, 200), random.uniform(1, 200))
        b = Rect(random.uniform(0, 500), random.uniform(0, 500),
                 random.uniform(1, 200), random.uniform(1, 200))
        r1 = classify(a, b, cfg)
        r2 = classify(b, a, cfg)
        t1 = r1[0] if r1 else None
        t2 = r2[0] if r2 else None
        if t1 in ("overlaps", "touches", "near", "same"):
            assert t1 == t2, (t1, t2, a, b)
        if t1 == "contains":
            assert t2 == "contains", ("包含方向不对称", a, b, t2)
        iou = r1[3]["iou"] if r1 else 0
        assert -1e-9 <= iou <= 1 + 1e-9
    # 八方位（中心向量；y 轴向下）
    base = Rect(0, 0, 10, 10)
    dir_cases = [
        ("above", Rect(0, -20, 10, 10)),
        ("above-right", Rect(20, -20, 10, 10)),
        ("right", Rect(20, 0, 10, 10)),
        ("below-right", Rect(20, 20, 10, 10)),
        ("below", Rect(0, 20, 10, 10)),
        ("below-left", Rect(-20, 20, 10, 10)),
        ("left", Rect(-20, 0, 10, 10)),
        ("above-left", Rect(-20, -20, 10, 10)),
    ]
    for expected, other in dir_cases:
        got = direction_of(base, other)
        if got != expected:
            print(f"  [FAIL] 方位：期望 {expected}，得到 {got}")
            ok = False
        rel = relative_direction_of(base, other)
        if rel != DIR_INVERSE[expected]:
            print(f"  [FAIL] 方位参照系：{expected} 的反向应为 {DIR_INVERSE[expected]}，得到 {rel}")
            ok = False
    if direction_of(base, Rect(2.5, 2.5, 5, 5)) != "same":
        print("  [FAIL] 中心重合应为 same")
        ok = False
    for d, inv in DIR_INVERSE.items():
        if DIR_INVERSE.get(inv) != d:
            print(f"  [FAIL] 方位反向不一致：{d} ↔ {inv}")
            ok = False

    # 包含传递性：A⊃B、B⊃C ⇒ A⊃C
    A, B, C = Rect(0, 0, 300, 300), Rect(10, 10, 200, 200), Rect(30, 30, 100, 100)
    assert classify(A, B, cfg)[0] == "contains"
    assert classify(B, C, cfg)[0] == "contains"
    assert classify(A, C, cfg)[0] == "contains"
    print("  随机性质测试：500 对通过" if ok else "  随机性质测试：见上方失败项")
    return 0 if ok else 1


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(
        description="计算 IIIF 标注之间的拓扑关系（包含 / 交叉 / 相接 / 邻近）与八方位关系",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    parser.add_argument("source", nargs="?", help="标注 JSON 文件或 URL（或 --self-test）")
    parser.add_argument("--json", dest="json_out", help="输出完整关系 JSON")
    parser.add_argument("--csv", dest="csv_out",
                        help="输出中文关系表 CSV（标注项1/2、关系、xywh、URL）")
    parser.add_argument("--csv-machine", dest="csv_machine_out",
                        help="输出机器可读的英文列名边表 CSV")
    parser.add_argument("--md", dest="md_out", help="输出 Markdown 报告")
    parser.add_argument("--html", dest="html_out", help="输出交互式 HTML")
    parser.add_argument("--png", dest="png_out", help="输出静态 PNG 关系图")
    parser.add_argument("--outdir", help="一次性输出 json/csv/md/html/png 到该目录")
    parser.add_argument("--manifest", help="Manifest URL（补全画布尺寸/图像地址）")
    parser.add_argument("--image", help="底图文件或 URL（HTML/PNG 用）")
    parser.add_argument("--image-service",
                        help="IIIF Image API 服务基址（如 http://localhost:8182/iiif/2/scroll），"
                             "自动取整图作为 PNG/HTML 底图")
    parser.add_argument("--image-width", type=int, default=0,
                        help="经 --image-service 取图宽度：0=自动（大图 2000，小图原图），-1=强制 full/max")
    parser.add_argument("--canvas-size", help="画布尺寸 WxH，例如 6674x720")
    parser.add_argument("--canvas", help="只分析画布 URI 含此子串的标注")
    parser.add_argument("--labels", help="只保留标签/文字包含这些词的标注（逗号分隔）")
    parser.add_argument("--contain-tol", type=float, default=DEFAULT_CONTAIN_TOL,
                        help=f"包含容差（子框面积占比，默认 {DEFAULT_CONTAIN_TOL}）")
    parser.add_argument("--near-rel", type=float, default=DEFAULT_NEAR_REL,
                        help=f"邻近的边框间距相对阈值（等效边长倍数，默认 {DEFAULT_NEAR_REL}）")
    parser.add_argument("--near-center-rel", type=float, default=DEFAULT_NEAR_CENTER_REL,
                        help=f"邻近的中心距相对阈值（等效边长倍数，默认 {DEFAULT_NEAR_CENTER_REL}）")
    parser.add_argument("--near-px", type=float, default=DEFAULT_NEAR_PX,
                        help=f"邻近绝对阈值（像素，边框与中心距共用，默认 {DEFAULT_NEAR_PX}）")
    parser.add_argument("--direction-max-rel", type=float, default=DEFAULT_DIRECTION_MAX_REL,
                        help=f"方位关系中心距相对上限（×等效边长，默认 {DEFAULT_DIRECTION_MAX_REL}；0=不限）")
    parser.add_argument("--direction-max-center", type=float, default=DEFAULT_DIRECTION_MAX_CENTER,
                        help="方位关系中心距绝对上限（像素，0=不限；与相对上限同时生效）")
    parser.add_argument("--touch-tol", type=float, default=DEFAULT_TOUCH_TOL,
                        help=f"相接容差（像素，默认 {DEFAULT_TOUCH_TOL}）")
    parser.add_argument("--equal-tol", type=float, default=DEFAULT_EQUAL_TOL,
                        help=f"重合 IoU 容差（默认 {DEFAULT_EQUAL_TOL}）")
    parser.add_argument("--min-area", type=float, default=0.0, help="忽略面积小于该值的标注")
    parser.add_argument("--include-same", action="store_true", help="输出重合（重复框）关系")
    parser.add_argument("--no-fetch", action="store_true", help="不访问 Manifest")
    parser.add_argument("--title", default="IIIF 标注视觉关系图", help="HTML/PNG 标题")
    parser.add_argument("--html-image", choices=["copy", "preview", "embed", "url", "none"],
                        default="copy", help="HTML 底图处理方式（默认复制到输出目录并用相对路径）")
    parser.add_argument("--html-image-width", type=int, default=7680,
                        help="HTML 底图副本的最大宽度（像素，默认 7680）")
    parser.add_argument("--html-image-height", type=int, default=1920,
                        help="HTML 底图副本的最大高度（像素，默认 1920）")
    parser.add_argument("--max-embed-width", type=int, default=2400, help="内嵌预览图最大宽度")
    parser.add_argument("--png-crop", default="auto", help="PNG 裁切：auto / full / x,y,w,h")
    parser.add_argument("--png-width", type=int, default=2200, help="PNG 最大宽度")
    parser.add_argument("--self-test", action="store_true", help="运行几何自测后退出")
    parser.add_argument("--probe-url", help="GUI 用：探测 URL 是否可达，输出 OK/ERR 与 info.json 尺寸")
    parser.add_argument("--probe-manifest", help="GUI 用：探测 Manifest，输出图像服务基址与画布尺寸")
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    if args.self_test:
        print("annotation_relations.py 几何自测")
        return self_test()
    if args.probe_url:
        return probe_url(args.probe_url)
    if args.probe_manifest:
        return probe_manifest(args.probe_manifest)
    if not args.source:
        parser.error("需要标注文件，或使用 --self-test / --probe-url / --probe-manifest")

    cfg = Config(
        contain_tol=args.contain_tol,
        near_rel=args.near_rel,
        near_center_rel=args.near_center_rel,
        direction_max_rel=args.direction_max_rel,
        direction_max_center=args.direction_max_center,
        near_px=args.near_px,
        touch_tol=args.touch_tol,
        equal_tol=args.equal_tol,
        min_area=args.min_area,
        include_same=args.include_same,
        relations=(set(REL_ORDER) if args.include_same else set(REL_ORDER) - {"same"}),
    )

    try:
        records, notes = load_records(args.source, args.manifest, args.no_fetch)
    except Exception as exc:  # noqa: BLE001
        print(f"读取失败：{exc}", file=sys.stderr)
        return 2

    records = filter_records(records, args)
    if not records:
        print("没有可分析的标注（检查 xywh、--canvas / --labels 过滤条件）。", file=sys.stderr)
        return 2

    canvas_size = None
    if args.canvas_size:
        m = re.match(r"^\s*(\d+)\s*[x×,]\s*(\d+)\s*$", args.canvas_size)
        if not m:
            print("--canvas-size 需要 WxH，例如 6674x720", file=sys.stderr)
            return 2
        canvas_size = (int(m.group(1)), int(m.group(2)))
        if canvas_size[0] <= 0 or canvas_size[1] <= 0:
            print("--canvas-size 的宽高必须大于 0", file=sys.stderr)
            return 2

    result = analyze(records, cfg, canvas_size=canvas_size)
    result["source"] = args.source
    result["notes"] = notes

    # 底图：显式 --image 优先；否则可用 --image-service 取整图
    if args.image:
        for g in result["canvases"]:
            if not g.get("image"):
                g["image"] = args.image
        if len(result["canvases"]) >= 1:
            result["canvases"][0]["image"] = args.image
    elif args.image_service:
        base = args.image_service.strip().rstrip("/")
        if not re.match(r"^https?://", base):
            print("--image-service 需要 http(s) 基址", file=sys.stderr)
            return 2
        width = args.image_width
        if width == 0:
            # 自动：小图用原图，避免本地高清卷被缩得过小；大图用 2000，避免托管服务超时
            try:
                info = load_json(base + "/info.json")
                iw, ih = int(info.get("width") or 0), int(info.get("height") or 0)
                width = 0 if iw * ih <= 10_000_000 else 2000
            except Exception:  # noqa: BLE001
                width = 2000
        if width and width > 0:
            image_url = base + f"/full/{width},/0/default.jpg"
        else:
            image_url = base + "/full/max/0/default.jpg"
        # 多画布时每个画布的图像服务可能不同，不能共用一个基址；保留 Manifest 解析结果
        if len(result["canvases"]) == 1:
            result["canvases"][0]["image"] = image_url

    outdir = args.outdir
    if outdir:
        os.makedirs(outdir, exist_ok=True)
        stem = Path(args.source).stem if not re.match(r"^https?://", args.source) else "annotations"
        stem = re.sub(r"[^\w\-.]+", "_", stem)[:60] or "annotations"
        args.json_out = args.json_out or os.path.join(outdir, stem + ".relations.json")
        args.csv_out = args.csv_out or os.path.join(outdir, stem + ".relations.csv")
        args.csv_machine_out = args.csv_machine_out or os.path.join(
            outdir, stem + ".relations.machine.csv")
        args.md_out = args.md_out or os.path.join(outdir, stem + ".relations.md")
        args.html_out = args.html_out or os.path.join(outdir, stem + ".relations.html")
        if not args.png_out and (args.image or any(g.get("image") for g in result["canvases"])):
            args.png_out = os.path.join(outdir, stem + ".relations.png")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    if args.csv_out:
        write_relation_csv(result, args.csv_out)
    if args.csv_machine_out:
        write_edges_csv(result, args.csv_machine_out)
    if args.md_out:
        write_markdown(result, args.md_out, args.source)
    if args.html_out:
        t = result["totals"]
        subtitle = (f"来源 <code>{html_escape(args.source)}</code> · 画布 {t['canvases']} · "
                    f"标注 {t['annotations']} · 拓扑关系 {t['topology']} · "
                    f"方位关系 {t.get('directions', 0)} · {cfg.summary_text()}")
        write_html(result, args.html_out, args.title, subtitle,
                   image_mode=args.html_image, max_width=args.max_embed_width,
                   image_width=args.html_image_width, image_height=args.html_image_height)
    png_failed = False
    if args.png_out:
        try:
            write_png(result, args.png_out, args.image,
                      crop_mode=args.png_crop, max_width=args.png_width,
                      title=args.title)
        except Exception as exc:  # noqa: BLE001
            png_failed = True
            print(f"PNG 输出失败：{exc}", file=sys.stderr)

    # 控制台摘要
    t = result["totals"]
    print(f"标注 {t['annotations']} 条 · 画布 {t['canvases']} 个 · "
          f"拓扑关系 {t['topology']} 条 · 方位关系 {t.get('directions', 0)} 条"
          f"（略 {t.get('directions_skipped', 0)} 条）")
    print("  拓扑: " + " · ".join(f"{REL_CN[k]} {t['by_topology'].get(k, 0)}"
                                for k in ("contains", "overlaps", "touches", "near", "same")))
    print("  方位: " + " · ".join(f"{DIR_CN[k]} {t.get('by_direction', {}).get(k, 0)}"
                                for k in DIR_ORDER))
    for g in result["canvases"]:
        s = g["summary"]
        print(f"\n画布 {g['uri']}  {g['width']}×{g['height']}  "
              f"标注 {s['annotations']} · 配对 {s['pairs']} · 拓扑关系 {s['topology']} · "
              f"方位关系 {s.get('directions', 0)}（略 {s.get('directions_skipped', 0)}） · 拓扑密度 {s['density']:.0%}")
        for r in g["topology"]:
            if r["type"] == "contains":
                detail = f"覆盖率 {r['containment_ratio']:.2%}"
            elif r["type"] == "overlaps":
                detail = f"交 {r['intersection_area']:g}px² · IoU {r['iou']:.3f}"
            else:
                detail = (f"边框 {r['gap']:g}px / 中心 {r['center_distance']:g}px · "
                          f"方位 {DIR_CN.get(r['direction'], r['direction'])}")
            sep = " ⊃ " if r["type"] == "contains" else " × "
            print(f"  [{REL_CN[r['type']]}] #{r['a']} {r['a_label']}{sep}"
                  f"#{r['b']} {r['b_label']}  {detail}")
    outputs = [p for p in (args.json_out, args.csv_out, args.csv_machine_out,
                           args.md_out, args.html_out, args.png_out)
               if p and not (png_failed and p == args.png_out)]
    if outputs:
        print("\n输出：")
        for p in outputs:
            print(f"  {p}")
    return 3 if png_failed else 0


if __name__ == "__main__":
    sys.exit(main())
