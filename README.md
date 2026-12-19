# IIIF Annotation Parser & Relation Analyzer

面向 IIIF / SimpleAnnotationServer 标注数据的解析与视觉关系分析工具集：把标注转成结构化表格，为每条标注生成 IIIF Image API 区域 URL，并按画布坐标 `xywh` 计算标注之间的空间关系，输出交互 HTML、PNG、CSV 与 JSON。

![IIIF 标注关系分析器](ui/relation-preview.png)

> [打开交互式架构总览](https://jarviefu.github.io/IIIF-Annotation-Parser/architecture.html)：查看 Annotation Parser 在完整 IIIF 研究工作流中的位置（可缩放、可点击）。

## 功能

- **标注解析**：OA v2 `sc:AnnotationList`、W3C v3 `AnnotationPage` / `AnnotationCollection`、单条 `Annotation`，以及 `parsed.json` / `annotations.csv`
- **区域 URL**：为每条标注生成 Image API 区域 URL、检查 HTTP 状态、生成 ContentState 与裁切图
- **关系分析**：按 `xywh` 计算拓扑（包含 / 交叉 / 相接 / 邻近 / 重合）与方位（八方向）两个独立维度
- **图形界面**：`IIIF标注关系分析器.exe`，选择标注 JSON → 检测图像服务 → 一键生成 HTML / PNG / CSV
- **多种输出**：JSON、中文关系表 CSV、机器边表 CSV、Markdown 报告、交互 HTML、PNG

## 环境要求

| 组件 | 要求 | 用途 |
|---|---|---|
| Windows | 10 / 11 x64 | 图形界面与脚本 |
| Python | 3.10+ | 三个 Python 脚本 |
| Pillow | 10+（建议 12.x） | PNG 覆盖图、裁切图、关系图 |

`IIIF标注关系分析器.exe` 调用同目录的 Python 脚本，必须与 `annotation_relations.py`、`parse_annotation_list.py` 放在同一目录；只使用命令行时不需要它。

## 安装

从 [Releases](https://github.com/JarvieFu/IIIF-Annotation-Parser/releases) 下载便携包解压，或克隆本仓库，然后安装 Python 依赖：

```powershell
pip install pillow
```

## 快速开始

### 1. 解析标注

```powershell
python parse_annotation_list.py annotations.json `
  --json parsed.json --csv annotations.csv --md annotations.md --html overlay.html
```

可选 `--image` 指定底图生成 PNG 覆盖图；`--no-fetch` 跳过 Manifest 访问。HTML 默认把底图复制到输出目录（`--html-image copy`）。

### 2. 生成区域 URL / 裁切图

```powershell
python annotation_image_urls.py annotations.csv `
  --image-service "http://localhost:8182/iiif/2/<id>" `
  --out urls.csv --crops crops
```

### 3. 分析视觉关系

```powershell
python annotation_relations.py annotations.json `
  --no-fetch --canvas-size 6674x720 `
  --image-service "http://localhost:8182/iiif/2/<id>" `
  --outdir relations
```

也可以使用本地底图：

```powershell
python annotation_relations.py annotations.json --image scroll.png --outdir relations
```

`--image-service` 默认自动选图：小图用原图，大图取 2000 px 宽缩放图；可用 `--image-width N` 指定宽度（`-1` 为 full/max）。自测几何实现：`python annotation_relations.py --self-test`。

### 4. 图形界面

1. 启动 IIIF 图像服务（默认 8182，属于 [IIIF Service Workbench](https://github.com/JarvieFu/IIIF-Service-Workbench)）
2. 双击 `IIIF标注关系分析器.exe`，选择标注 JSON
3. 点【检测】确认服务在线（可先点【运行环境自检】）
4. 按需调整参数，点【开始分析】

结果默认输出到 `文档\IIIF关系分析结果\<文件名>\`。程序只检测、不启动图像服务；服务离线时拒绝分析。托管服务（如 Internet Archive）的底图地址从 Manifest 的 `service.@id` 自动填入。

## 输入格式

| 输入 | 说明 |
|---|---|
| `sc:AnnotationList` | Open Annotation / IIIF Presentation 2，SAS 导出格式 |
| `AnnotationPage` / `AnnotationCollection` | W3C Web Annotation（v3），支持内联分页与远程 page |
| `parsed.json` | `parse_annotation_list.py` 的记录数组 |
| `annotations.csv` | `parse_annotation_list.py` 生成的中文表头 CSV |
| `*.relations.json` | 本工具自己的关系 JSON（可重建标注并重算关系） |

关系计算只使用画布坐标 `xywh`，不依赖 `info.json`；换更高清底图后关系结论不变。Manifest / 图像服务只用于底图与可视化。

## 输出

| 文件 | 内容 |
|---|---|
| `*.relations.html` | 交互关系图：缩放、过滤、悬停高亮、包含树、方位列表；底图默认复制为同目录 `*.canvas.jpg` 供离线查看，顶部可隐藏底图 |
| `*.relations.png` | 静态出版图（底图来自图像服务） |
| `*.relations.csv` | 中文长表：关系维度、关系、标注项、xywh、URL、方位/反向方位 |
| `*.relations.json` | 完整结构：标注、`topology`、`directions`、包含树、统计、参数 |
| `*.relations.md` | 中文分析报告 |
| `*.relations.machine.csv` | 英文列名边表，适合 pandas / Gephi |

## 关系模型

### 拓扑关系

| 关系 | 说明 |
|---|---|
| 包含 `contains` | 子框落在父框内 |
| 交叉 `overlaps` | 两框内部相交，但不构成包含 |
| 相接 `touches` | 边界接触、内部不重叠 |
| 邻近 `near` | 边框最近间距与几何中心距同时不超过各自阈值 |
| 重合 `same` | IoU 与面积近似相等（默认不输出，加 `--include-same` 开启） |

拓扑优先级：重合 > 包含 > 交叉 > 相接 > 邻近；每对标注至多一条拓扑关系。包含关系输出所有祖先对，包含树只保留直接父框。

### 方位关系

按两个标注框的几何中心判断八方位：上、下、左、右、左上、右上、左下、右下。方位与拓扑相互独立，同一对标注可以同时具有两者。

- 每对标注输出 A→B 与 B→A 两条有向记录，并给出反向方位（`inverse`）
- 默认只对中心距不超过 `max(8 px, 2.5 × 较小框等效边长)` 的标注对输出方位；更远的对计入 `summary.directions_skipped`
- 中心重合时无法判断方位，不输出

### 主要参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--contain-tol` | 0.005 | 包含判定允许落在父框外的面积比例 |
| `--near-rel` | 0.35 | 邻近的边框间距阈值系数 |
| `--near-center-rel` | 2.5 | 邻近的中心距阈值系数 |
| `--near-px` | 8 | 邻近两个距离指标的绝对下限（px） |
| `--direction-max-rel` | 2.5 | 方位关系的中心距上限（×较小框等效边长；0 = 不限） |
| `--direction-max-center` | 0 | 方位关系的中心距绝对上限（px；0 = 不限） |
| `--equal-tol` | 0.005 | 重合判定的 IoU 与面积相对差容差 |
| `--touch-tol` | 0.5 | 相接容差（px） |
| `--include-same` | 关 | 输出重合（重复框）关系 |

距离同时记录两个指标：边框最近间距（gap）与几何中心距（center），`near` 需要两者同时满足。阈值属于研究口径，请在论文中报告实际取值。

## 已知限制

- 只处理轴对齐矩形；SVG 选择器取路径包围盒，旋转或异形框会偏大
- 一次处理一个文件；跨画布只分组、不聚合；PNG 只绘制第一个画布
- 关系是几何判断，不含语义解释
- 邻近与方位的默认阈值适用于一组参考样本，换材料请重新校准

## 相关工具

图像发布与标注服务（IIIF Image API / Manifest / SimpleAnnotationServer）由 [IIIF Service Workbench](https://github.com/JarvieFu/IIIF-Service-Workbench) 提供。关系分析的 PNG 底图来自其 8182 图像服务，因此先启动服务，再运行图形界面。

## 许可证

本项目自写部分采用 **MIT License**，见 [LICENSE](LICENSE)。

第三方组件遵循各自许可证：[Pillow](https://python-pillow.org/)（HPND）；[SimpleAnnotationServer](https://github.com/glenrobson/SimpleAnnotationServer)（Apache-2.0，仅作为数据来源对接，不随本仓库分发）。
