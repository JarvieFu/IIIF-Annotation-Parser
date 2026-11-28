#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
parse_annotation_list.py  —  IIIIF / SAS 标注列表解析器

支持三种输入：
  1. sc:AnnotationList（IIIF Presentation 2 / Open Annotation，SAS 导出格式）
  2. 单个 oa:Annotation
  3. W3C Web Annotation（AnnotationPage / AnnotationCollection，v3 风格）
自动兼容 body/resource、target/on 两种命名。

输出：
  控制台摘要 + 可选 JSON / CSV / Markdown / HTML 可视化覆盖图。

用法：
  python parse_annotation_list.py <文件或URL> [--json OUT] [--csv OUT] [--md OUT]
                                 [--html OUT] [--image PATH_OR_URL] [--no-fetch]

示例：
  python parse_annotation_list.py annotations.json --json parsed.json --csv a.csv --md a.md
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from html import unescape
from urllib.parse import urldefrag
from urllib.request import Request, urlopen

OA = "http://www.w3.org/ns/oa#"
IIIF2 = "http://iiif.io/api/presentation/2#"
IIIF3 = "http://iiif.io/api/presentation/3#"
DCTYPES = "http://purl.org/dc/dcmitype/"
DCTERMS = "http://purl.org/dc/terms/"
LLGC_FULLTEXT = "http://dev.llgc.org.uk/sas/full_text"


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def local_type(value) -> str:
    """把 'oa:Tag' / 'http://www.w3.org/ns/oa#Tag' 统一成 'Tag'。"""
    if not isinstance(value, str):
        return ""
    v = value.strip()
    for prefix in (OA, IIIF2, IIIF3, DCTYPES, DCTERMS,
                   "http://www.w3.org/1999/02/22-rdf-syntax-ns#"):
        if v.startswith(prefix):
            return v[len(prefix):]
    if v.startswith("http"):
        return re.split(r"[/#]", v)[-1]
    if ":" in v:
        return v.split(":")[-1]
    return v


def html_to_text(value: str) -> str:
    """<p>吴主孙权</p> → 吴主孙权；处理 <br>、&nbsp;、多余空行。"""
    if not isinstance(value, str):
        return ""
    s = re.sub(r"(?i)<br\s*/?>", "\n", value)
    s = re.sub(r"(?i)</p\s*>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = unescape(s).replace("\xa0", " ")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def load_json(source: str):
    """从本地文件或 http(s) URL 读 JSON（容忍 BOM）。"""
    if re.match(r"^https?://", source, re.I):
        req = Request(source, headers={
            "User-Agent": "iiif-annotation-parser/1.0",
            "Accept": "application/json, */*",
        })
        with urlopen(req, timeout=40) as resp:
            raw = resp.read()
    else:
        with open(source, "rb") as fh:
            raw = fh.read()
    if raw[:3] == b"\xef\xbb\xbf":
        raw = raw[3:]
    return json.loads(raw.decode("utf-8"))


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# --------------------------------------------------------------------------
# 标注容器拆解
# --------------------------------------------------------------------------
def looks_like_annotation(obj) -> bool:
    if not isinstance(obj, dict):
        return False
    keys = set(obj.keys())
    return bool(keys & {"on", "target"}) and bool(keys & {"resource", "body"})


def annotations_of(doc):
    """把 AnnotationList / AnnotationPage / 单条 Annotation 统一成列表。"""
    if isinstance(doc, list):
        return [x for x in doc if looks_like_annotation(x)]
    if not isinstance(doc, dict):
        return []
    for key in ("resources", "items", "annotations"):
        value = doc.get(key)
        if isinstance(value, list) and value:
            anns = [x for x in value if looks_like_annotation(x)]
            if anns:
                return anns
    if looks_like_annotation(doc):
        return [doc]
    return []


# --------------------------------------------------------------------------
# 几何解析
# --------------------------------------------------------------------------
PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|-?\d*\.?\d+(?:[eE][-+]?\d+)?")
ARGC = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


def svg_bbox(svg: str):
    """解析 SvgSelector 中 path 的 d，返回 (x, y, w, h)；只支持直线类命令的精确包围盒。"""
    if not isinstance(svg, str):
        return None
    m = re.search(r"d=[\"']([^\"']+)[\"']", svg)
    if not m:
        return None
    tokens = PATH_TOKEN.findall(m.group(1))
    xs, ys = [], []
    cx = cy = sx = sy = 0.0
    cmd = None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if re.match(r"[A-Za-z]", tok):
            cmd = tok
            i += 1
            if cmd.upper() == "Z":
                cx, cy = sx, sy
            continue
        if cmd is None:
            i += 1
            continue
        count = ARGC.get(cmd.upper(), 2)
        nums = []
        for _ in range(count):
            if i >= len(tokens) or re.match(r"[A-Za-z]", tokens[i]):
                break
            nums.append(float(tokens[i]))
            i += 1
        if len(nums) < count:
            break
        rel = cmd.islower()
        up = cmd.upper()
        if up == "M":
            cx = cx + nums[0] if rel else nums[0]
            cy = cy + nums[1] if rel else nums[1]
            sx, sy = cx, cy
            cmd = "l" if rel else "L"  # M 之后的连续坐标视为 L
            xs.append(cx); ys.append(cy)
        elif up == "L":
            cx = cx + nums[0] if rel else nums[0]
            cy = cy + nums[1] if rel else nums[1]
            xs.append(cx); ys.append(cy)
        elif up == "H":
            cx = cx + nums[0] if rel else nums[0]
            xs.append(cx); ys.append(cy)
        elif up == "V":
            cy = cy + nums[0] if rel else nums[0]
            xs.append(cx); ys.append(cy)
        else:
            # 曲线/弧：用终点近似（包围盒略偏小，仅作合理性校验）
            if up in ("C", "S", "Q", "T"):
                cx = cx + nums[-2] if rel else nums[-2]
                cy = cy + nums[-1] if rel else nums[-1]
            elif up == "A":
                cx = cx + nums[-2] if rel else nums[-2]
                cy = cy + nums[-1] if rel else nums[-1]
            xs.append(cx); ys.append(cy)
    if not xs:
        return None
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return (round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2))


def parse_xywh(value: str):
    """'xywh=4761,34,58,114' 或 '#xywh=...' → (4761.0, 34.0, 58.0, 114.0)。"""
    if not isinstance(value, str):
        return None
    m = re.search(r"xywh=(-?[\d.]+),(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)", value)
    if not m:
        return None
    return tuple(float(x) for x in m.groups())


def selector_parts(selector):
    """从 selector（含 oa:Choice）中取出 xywh 与 svg。"""
    xywh = None
    svg = None
    stack = [selector]
    while stack:
        item = stack.pop(0)
        if isinstance(item, list):
            stack = item + stack
            continue
        if not isinstance(item, dict):
            continue
        if local_type(item.get("@type") or item.get("type")) == "Choice":
            # default（矩形）优先解析，item（SVG）也取出用于交叉校验
            alternative = item.get("item")
            if alternative is not None:
                stack.insert(0, alternative)
            preferred = item.get("default")
            if preferred is not None:
                stack.insert(0, preferred)
            continue
        value = item.get("value")
        t = local_type(item.get("@type") or item.get("type"))
        if t == "FragmentSelector":
            xywh = xywh or parse_xywh(value)
        elif t == "SvgSelector":
            svg = svg or value
        elif isinstance(value, str):
            xywh = xywh or parse_xywh(value)
    return xywh, svg


# --------------------------------------------------------------------------
# Manifest / Canvas 解析
# --------------------------------------------------------------------------
def canvases_of(manifest):
    out = []
    for seq in manifest.get("sequences", []) or []:
        out.extend(seq.get("canvases", []) or [])
    for item in manifest.get("items", []) or []:
        if local_type(item.get("@type") or item.get("type")) == "Canvas":
            out.append(item)
        for child in item.get("items", []) or []:
            if local_type(child.get("@type") or child.get("type")) == "Canvas":
                out.append(child)
    return out


def first_image(canvas):
    images = canvas.get("images") or []
    if images:
        res = images[0].get("resource") or images[0].get("body") or {}
        return (res.get("@id") or res.get("id"), res.get("width"), res.get("height"))
    for page in canvas.get("items", []) or []:
        for ann in page.get("items", []) or []:
            body = ann.get("body") or {}
            if local_type(body.get("@type") or body.get("type")) in ("Image",):
                return (body.get("@id") or body.get("id"), body.get("width"), body.get("height"))
    return (None, None, None)


def canvas_info(manifest_url: str, canvas_uri: str, cache: dict):
    """按画布 URI 在 Manifest 中定位画布，返回尺寸与图片地址。"""
    if not manifest_url or not canvas_uri:
        return None
    if manifest_url not in cache:
        try:
            cache[manifest_url] = load_json(manifest_url)
        except Exception as exc:  # noqa: BLE001
            cache[manifest_url] = exc
    manifest = cache[manifest_url]
    if isinstance(manifest, Exception):
        return None
    target, _ = urldefrag(canvas_uri)
    for canvas in canvases_of(manifest):
        cid = canvas.get("@id") or canvas.get("id") or ""
        if urldefrag(cid)[0] != target and cid != canvas_uri:
            continue
        image_url, img_w, img_h = first_image(canvas)
        return {
            "canvas_width": canvas.get("width"),
            "canvas_height": canvas.get("height"),
            "image_url": image_url,
            "image_width": img_w,
            "image_height": img_h,
        }
    return None


# --------------------------------------------------------------------------
# 单条标注 → 记录
# --------------------------------------------------------------------------
def build_record(ann, index, cache, fetch_manifest=True):
    rec = {
        "index": index,
        "id": ann.get("@id") or ann.get("id"),
        "created": ann.get("dcterms:created") or ann.get("created"),
        "modified": ann.get("dcterms:modified") or ann.get("modified"),
        "motivations": [local_type(m) for m in as_list(ann.get("motivation"))],
        "tags": [],
        "texts": [],
        "canvas": None,
        "manifest": None,
        "xywh": None,
        "svg_bbox": None,
        "image_xywh": None,
        "canvas_size": None,
        "image_url": None,
        "notes": [],
    }

    for body in as_list(ann.get("resource") or ann.get("body")):
        if not isinstance(body, dict):
            continue
        btype = local_type(body.get("@type") or body.get("type"))
        chars = body.get("chars")
        if chars is None:
            chars = body.get("value")
        fulltext = body.get(LLGC_FULLTEXT)
        if btype == "Tag" or (btype == "" and isinstance(fulltext, str) and not chars):
            tag = chars if chars is not None else fulltext
            if tag:
                rec["tags"].append(str(tag).strip())
        elif btype in ("Text", "TextualBody") or chars is not None:
            raw = chars if chars is not None else fulltext
            if isinstance(raw, str):
                rec["texts"].append({
                    "html": raw if "<" in raw else None,
                    "text": html_to_text(raw),
                    "format": body.get("format"),
                })

    for target in as_list(ann.get("on") or ann.get("target")):
        if isinstance(target, str):
            fragment = parse_xywh(target)
            if fragment:
                rec["xywh"] = rec["xywh"] or fragment
            rec["canvas"] = rec["canvas"] or urldefrag(target)[0]
            continue
        if not isinstance(target, dict):
            continue
        canvas_uri = (target.get("full") or target.get("source")
                      or target.get("@id") or target.get("id"))
        if isinstance(canvas_uri, dict):
            canvas_uri = canvas_uri.get("@id") or canvas_uri.get("id")
        if isinstance(canvas_uri, str):
            rec["canvas"] = rec["canvas"] or urldefrag(canvas_uri)[0]
        within = target.get("within")
        if isinstance(within, dict):
            rec["manifest"] = within.get("@id") or within.get("id")
        elif isinstance(within, str):
            rec["manifest"] = within
        xywh, svg = selector_parts(target.get("selector"))
        if xywh:
            rec["xywh"] = rec["xywh"] or xywh
        if svg:
            rec["svg_bbox"] = rec["svg_bbox"] or svg_bbox(svg)

    if not rec["manifest"] and isinstance(ann.get("within"), dict):
        rec["manifest"] = ann["within"].get("@id")

    # 尺寸换算（画布坐标 → 图像像素坐标）
    if fetch_manifest and rec["canvas"] and rec["manifest"]:
        info = canvas_info(rec["manifest"], rec["canvas"], cache)
        if info:
            rec["canvas_size"] = (info["canvas_width"], info["canvas_height"])
            rec["image_size"] = (info["image_width"], info["image_height"])
            rec["image_url"] = info["image_url"]
            if rec["xywh"] and info["canvas_width"] and info["image_width"]:
                sx = info["image_width"] / float(info["canvas_width"])
                sy = info["image_height"] / float(info["canvas_height"])
                rec["xywh_scale"] = (round(sx, 4), round(sy, 4))
                x, y, w, h = rec["xywh"]
                rec["image_xywh"] = (round(x * sx, 2), round(y * sy, 2),
                                     round(w * sx, 2), round(h * sy, 2))
        else:
            rec["notes"].append("Manifest 不可达，未换算图像坐标")

    # 几何校验：FragmentSelector 与 SVG 包围盒是否一致
    if rec["xywh"] and rec["svg_bbox"]:
        dx = abs(rec["xywh"][0] - rec["svg_bbox"][0])
        dy = abs(rec["xywh"][1] - rec["svg_bbox"][1])
        dw = abs(rec["xywh"][2] - rec["svg_bbox"][2])
        dh = abs(rec["xywh"][3] - rec["svg_bbox"][3])
        rec["geometry_delta"] = tuple(round(v, 2) for v in (dx, dy, dw, dh))
    return rec


# --------------------------------------------------------------------------
# 输出：CSV / Markdown / HTML
# --------------------------------------------------------------------------
def write_csv(records, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["序号", "标注ID", "创建时间", "修改时间", "动机", "标签",
                         "文字", "画布x", "画布y", "画布w", "画布h",
                         "图像x", "图像y", "图像w", "图像h", "画布URI", "Manifest"])
        for r in records:
            xywh = r.get("xywh") or (None,) * 4
            ixywh = r.get("image_xywh") or (None,) * 4
            writer.writerow([
                r["index"], r["id"], r["created"], r["modified"],
                ";".join(r["motivations"]), ";".join(r["tags"]),
                " / ".join(t["text"] for t in r["texts"] if t["text"]),
                *[("" if v is None else v) for v in xywh],
                *[("" if v is None else v) for v in ixywh],
                r["canvas"], r["manifest"],
            ])


def write_markdown(records, path, source):
    lines = [f"# 标注解析结果", "", f"- 来源：`{source}`", f"- 标注数：{len(records)}"]
    lines += ["", "| # | 标签 | 文字 | 画布 xywh | 几何校验 Δ(px) |", "|---|---|---|---|---|"]
    for r in records:
        xywh = ", ".join(f"{v:g}" for v in r["xywh"]) if r["xywh"] else "—"
        delta = ", ".join(f"{v:g}" for v in r.get("geometry_delta", [])) or "—"
        tags = ", ".join(r["tags"]) or "—"
        text = " / ".join(t["text"] for t in r["texts"] if t["text"]) or "—"
        lines.append(f"| {r['index']} | {tags} | {text} | {xywh} | {delta} |")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


COLORS = {
    "transcription": "#2f7fd8",
    "person": "#2e9e5b",
    "thing": "#d9822b",
    "other": "#8e44ad",
}


def write_html(records, path, source, image_url, image_size,
               title="标注覆盖图", fallback=None):
    payload = json.dumps(records, ensure_ascii=False)
    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; font-family: "Segoe UI", "Microsoft YaHei", sans-serif; background: #f5f3ef; color: #23211e; }
  header { padding: 14px 20px 6px; }
  h1 { font-size: 17px; margin: 0 0 4px; font-weight: 600; }
  .sub { font-size: 12px; color: #6b665f; }
  .stage { position: relative; margin: 14px 20px; box-shadow: 0 2px 10px rgba(0,0,0,.12); background: #ddd; }
  .stage img { width: 100%; display: block; }
  .box { position: absolute; border: 2px solid var(--c); box-sizing: border-box; }
  .box:hover { background: color-mix(in srgb, var(--c) 18%, transparent); z-index: 3; }
  .tag { position: absolute; left: 0; top: 0; transform: translateY(-100%);
         background: var(--c); color: #fff; font-size: 11px; padding: 1px 5px; white-space: nowrap; }
  .cards { display: flex; flex-wrap: wrap; gap: 14px; padding: 6px 20px 28px; }
  .card { background: #fff; border-radius: 8px; padding: 10px; width: 268px;
          box-shadow: 0 1px 4px rgba(0,0,0,.1); }
  .card canvas { width: 248px; display: block; background: #eee; border-radius: 4px; }
  .card h3 { font-size: 14px; margin: 8px 0 3px; }
  .card p { font-size: 12px; color: #6b665f; margin: 2px 0; }
  .legend { font-size: 12px; margin-left: 20px; }
  .legend span { display: inline-flex; align-items: center; gap: 4px; margin-right: 12px; }
  .legend i { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <div class="sub">来源：__SOURCE__ · 画布 __CW__ × __CH__ px · 共 __N__ 条标注</div>
</header>
<div class="legend" id="legend"></div>
<div class="stage" id="stage"><img id="base" alt="scroll"></div>
<div class="cards" id="cards"></div>
<script>
const RECORDS = __PAYLOAD__;
const IMG = __IMAGE__;
const LOCAL_FALLBACK = __LOCAL__;
const CW = __CW__, CH = __CH__;

function kind(r) {
  const tags = r.tags.map(t => t.toLowerCase());
  if (tags.includes("person")) return "person";
  if (tags.includes("thing") || tags.includes("cloth")) return "thing";
  if (tags.includes("text") || r.texts.length) return "transcription";
  return "other";
}
const stage = document.getElementById("stage");
const base = document.getElementById("base");
base.src = IMG;
base.onerror = () => { if (LOCAL_FALLBACK) base.src = LOCAL_FALLBACK; };

let imgReady = false, pending = [];
base.onload = () => { imgReady = true; pending.forEach(fn => fn()); pending = []; };

const colors = { transcription: "#2f7fd8", person: "#2e9e5b", thing: "#d9822b", other: "#8e44ad" };
const legend = document.getElementById("legend");
Object.entries(colors).forEach(([k, c]) => {
  legend.insertAdjacentHTML("beforeend",
    `<span><i style="background:${c}"></i>${k}</span>`);
});

RECORDS.forEach((r, i) => {
  const [x, y, w, h] = r.xywh || [0, 0, 0, 0];
  const k = kind(r);
  const el = document.createElement("div");
  el.className = "box";
  el.style.cssText = `left:${x / CW * 100}%;top:${y / CH * 100}%;` +
                     `width:${w / CW * 100}%;height:${h / CH * 100}%;--c:${colors[k]};`;
  const label = document.createElement("span");
  label.className = "tag";
  label.textContent = `#${r.index} ${r.texts.map(t => t.text).join(" ") || r.tags[0] || ""}`;
  el.appendChild(label);
  stage.appendChild(el);

  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `<canvas></canvas><h3>#${r.index} ${r.texts.map(t => t.text).join(" / ") || "（无文字）"}</h3>
    <p>${r.tags.map(t => "“" + t + "”").join(" ") || "无标签"}</p>
    <p>xywh=${x},${y},${w},${h} · ${r.created || ""}</p>`;
  document.getElementById("cards").appendChild(card);
  const cv = card.querySelector("canvas");
  const draw = () => {
    const scale = 248 / w;
    cv.width = 248;
    cv.height = Math.max(40, Math.round(h * scale));
    const ctx = cv.getContext("2d");
    ctx.drawImage(base, x, y, w, h, 0, 0, cv.width, cv.height);
  };
  imgReady ? draw() : pending.push(draw);
});
</script>
</body>
</html>
"""
    local_js = json.dumps(fallback) if fallback else "null"
    html = (html
            .replace("__TITLE__", title)
            .replace("__SOURCE__", source)
            .replace("__PAYLOAD__", payload)
            .replace("__IMAGE__", json.dumps(image_url or ""))
            .replace("__LOCAL__", local_js)
            .replace("__CW__", str(image_size[0] if image_size else 0))
            .replace("__CH__", str(image_size[1] if image_size else 0))
            .replace("__N__", str(len(records))))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)


# --------------------------------------------------------------------------
# 输出：静态 PNG 覆盖图（论文/报告插图）
# --------------------------------------------------------------------------
def write_png(records, path, image_source, crop=None, max_width=2200):
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageFont

    if re.match(r"^https?://", image_source or ""):
        req = Request(image_source, headers={"User-Agent": "iiif-annotation-parser/1.0"})
        with urlopen(req, timeout=30) as resp:
            img = Image.open(BytesIO(resp.read()))
    else:
        img = Image.open(image_source)
    img = img.convert("RGB")

    offset_x = offset_y = 0
    if crop:
        cx, cy, cw, ch = crop
        img = img.crop((cx, cy, cx + cw, cy + ch))
        offset_x, offset_y = cx, cy

    scale = min(1.0, max_width / img.width)
    if scale < 1.0:
        img = img.resize((round(img.width * scale), round(img.height * scale)),
                         Image.LANCZOS)

    font_size = max(13, round(18 * scale)) if crop else 16
    font = None
    for candidate in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
                      "C:/Windows/Fonts/simsun.ttc"):
        try:
            font = ImageFont.truetype(candidate, font_size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()

    draw = ImageDraw.Draw(img, "RGBA")
    for rec in records:
        if not rec.get("xywh"):
            continue
        x, y, w, h = rec["xywh"]
        x, y, w, h = [(v - o) * scale for v, o in
                      zip((x, y, w, h), (offset_x, offset_y, 0, 0))]
        color = COLORS[kind_of(rec)]
        draw.rectangle([x, y, x + w, y + h], outline=color, width=max(2, round(3 * scale)))
        label = f"#{rec['index']}"
        if scale >= 0.6 and primary_text(rec):
            label += " " + primary_text(rec)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        ty = y - th - 8 if y - th - 8 > 0 else y + 2
        draw.rectangle([x, ty, x + tw + 8, ty + th + 8], fill=(255, 255, 255, 210))
        draw.text((x + 4, ty + 2), label, fill=color, font=font)
    img.save(path)
    return path


def kind_of(rec):
    tags = [t.lower() for t in rec.get("tags", [])]
    if "person" in tags:
        return "person"
    if "thing" in tags or "cloth" in tags:
        return "thing"
    if "text" in tags or rec.get("texts"):
        return "transcription"
    return "other"


def primary_text(rec):
    return " / ".join(t["text"] for t in rec.get("texts", []) if t["text"])


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(description="解析 IIIF / SAS 标注列表（OA v2 / W3C v3）")
    parser.add_argument("source", help="标注 JSON 文件或 URL")
    parser.add_argument("--json", dest="json_out", help="输出结构化 JSON")
    parser.add_argument("--csv", dest="csv_out", help="输出 CSV")
    parser.add_argument("--md", dest="md_out", help="输出 Markdown 表")
    parser.add_argument("--html", dest="html_out", help="输出标注覆盖图 HTML")
    parser.add_argument("--title", default="标注覆盖图", help="HTML 覆盖图标题")
    parser.add_argument("--html-fallback", dest="html_fallback",
                        help="HTML 图片加载失败时的备用地址（本地相对路径或 URL）")
    parser.add_argument("--png", dest="png_out", help="输出静态覆盖图 PNG")
    parser.add_argument("--png-crop", dest="png_crop",
                        help="PNG 裁切区域 x,y,w,h（默认整幅）")
    parser.add_argument("--png-width", dest="png_width", type=int, default=2200,
                        help="PNG 最大宽度，默认 2200")
    parser.add_argument("--image", dest="image", help="覆盖图使用的图片地址（默认取 Manifest 中的图像）")
    parser.add_argument("--no-fetch", action="store_true", help="不访问 Manifest，只解析标注本身")
    args = parser.parse_args(argv)
    try:  # Windows 控制台默认 cp936，中文会乱码
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    doc = load_json(args.source)
    annotations = annotations_of(doc)
    if not annotations:
        print("未找到标注：这不是 AnnotationList / AnnotationPage / Annotation。")
        return 1

    cache = {}
    records = [build_record(a, i + 1, cache, fetch_manifest=not args.no_fetch)
               for i, a in enumerate(annotations)]

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(records, fh, ensure_ascii=False, indent=2)
    if args.csv_out:
        write_csv(records, args.csv_out)
    if args.md_out:
        write_markdown(records, args.md_out, args.source)
    if args.html_out:
        image_url = args.image or next((r.get("image_url") for r in records if r.get("image_url")), None)
        image_size = next((r.get("image_size") for r in records if r.get("image_size")), None)
        write_html(records, args.html_out, args.source, image_url, image_size,
                   title=args.title, fallback=args.html_fallback)
    if args.png_out:
        image_source = args.image or next(
            (r.get("image_url") for r in records if r.get("image_url")), None)
        if not image_source:
            print("PNG 输出需要图片：请用 --image 指定本地文件或 URL", file=sys.stderr)
            return 2
        crop = None
        if args.png_crop:
            crop = tuple(float(v) for v in args.png_crop.split(","))
            if len(crop) != 4:
                print("--png-crop 需要 x,y,w,h 四个数字", file=sys.stderr)
                return 2
        write_png(records, args.png_out, image_source, crop=crop,
                  max_width=args.png_width)

    # 控制台摘要
    print(f"标注数: {len(records)}")
    for r in records:
        xywh = ",".join(f"{v:g}" for v in r["xywh"]) if r["xywh"] else "-"
        text = " / ".join(t["text"] for t in r["texts"] if t["text"])
        print(f"  #{r['index']}  {r['created'] or ''}  {','.join(r['tags']) or '-':<20}  "
              f"{text or '-':<10}  xywh={xywh}")
    sizes = {(r.get("canvas_size"), r.get("image_size")) for r in records}
    for canvas_size, image_size in sizes:
        if canvas_size:
            print(f"画布: {canvas_size[0]}x{canvas_size[1]}  图像: {image_size[0]}x{image_size[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
