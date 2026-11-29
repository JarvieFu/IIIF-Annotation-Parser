# IIIF Annotation Parser & Relation Analyzer

> **版本：v0.5.3**（GUI v0.5.3）
>
> 面向 IIIF / SAS 标注的**解析、区域 URL、视觉关系分析**工具集。与 `IIIF Service Workbench`（服务控制台）分开维护：本目录只处理“标注数据”，不负责启动图像服务或 SAS。

![IIIF 标注关系分析器](ui/relation-preview.png)

## 功能

- **标注解析**：兼容 OA v2 `sc:AnnotationList`、W3C v3 `AnnotationPage` / `AnnotationCollection`、单条 `Annotation`、`parsed.json`、`annotations.csv`。
- **区域 URL**：为每条标注生成 IIIF Image API 区域 URL、检查 HTTP 状态、生成 ContentState 与裁切图。
- **视觉关系**：按 `xywh` 计算两个独立维度——拓扑（包含 / 交叉 / 相接 / 邻近 / 重合）与方位（上 / 下 / 左 / 右 / 左上 / 右上 / 左下 / 右下），输出 JSON、中文关系表 CSV、机器边表 CSV、Markdown、交互 HTML、PNG。
- **图形界面**：`IIIF标注关系分析器.exe` 选择标注 JSON → 校验运行中的 IIIF 图像服务 → 一键生成 HTML / PNG / CSV。

## 目录结构

```text
IIIF Annotation Parser/
├─ annotation_relations.py       # 关系分析内核
├─ parse_annotation_list.py      # 标注解析（关系分析的上游）
├─ annotation_image_urls.py      # 区域 URL / ContentState / 裁切图
├─ IIIF标注关系分析器.exe        # 关系分析 GUI（C# WinForms）
├─ build-relation.ps1            # 重编译 GUI
├─ sign-relation.ps1             # 给 GUI 签名
├─ deploy-relation.ps1           # 复制 GUI 到「文档」普通目录
├─ ui/
│  ├─ RelationAnalyzer.cs
│  ├─ relation.manifest
│  ├─ relation-preview.png
│  └─ app.ico
└─ README.md
```

## 环境要求

| 组件 | 要求 | 用途 |
|---|---|---|
| Windows | 10 / 11 x64 | GUI 与脚本 |
| Python | 3.10+ | 三个 Python 脚本 |
| Pillow | 10+（建议 12.x） | PNG 覆盖图、裁切图、关系图 |

GUI 本身不含 Python 解释器，调用本目录的 `annotation_relations.py`；因此 exe 必须与两个 `.py` 同目录。若只使用命令行，不需要 GUI。

## 快速开始

### 1. 解析标注

```powershell
python parse_annotation_list.py annotations.json `
  --json parsed.json --csv annotations.csv --md annotations.md --html overlay.html
```

可选 `--image` 指定底图生成 PNG 覆盖图；`--no-fetch` 跳过 Manifest 访问。HTML 默认把底图复制到输出目录（`--html-image copy`），不会依赖远程 URL。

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

或使用本地底图：

```powershell
python annotation_relations.py annotations.json --image scroll.png --outdir relations
```

`--image-service` 默认自动选图：小图用原图（如本地高清卷），大图取 2000px 宽缩放图（避免托管服务整幅大图超时）；也可用 `--image-width N` 强制宽度，`-1` 表示 full/max。

自测几何实现：

```powershell
python annotation_relations.py --self-test
```

### 4. 图形界面

> 任务栏图标：IIIF 官方 logo + 右下角饼图徽章，用于与 IIIF Service Workbench（云朵徽章）区分。

1. 先启动 IIIF 图像服务（默认 8182，属于 `IIIF Service Workbench`）；
2. 双击 `IIIF标注关系分析器.exe`；
3. 选择标注 JSON，程序自动读出 Manifest URL；本地服务从 URL 推导图像服务，托管服务（如 Internet Archive）读取 Manifest 的 `resource.service.@id` 自动填入；
4. 点【检测】确认服务在线；
5. 可先点【运行环境自检】检查 Python/Pillow、内核文件、输出目录与 IIIF 服务；
6. 参数区可调邻近阈值、**方位截断**（默认 2.5×较小框等效边长）、包含容差；
7. 点【开始分析】。

默认输出到「文档\IIIF关系分析结果\<文件名>\」；每次选择新的标注 JSON 会自动建立以 JSON 文件名命名的子文件夹。选择父目录时也会自动追加该子文件夹：

| 文件 | 内容 |
|---|---|
| `*.relations.html` | 交互关系图；底图默认复制为同目录 `*.canvas.jpg`，HTML 用相对路径引用；顶部「隐藏底图」可隐藏/显示底图；过滤栏有「全选/全不选」 |
| `*.canvas.jpg` | HTML 用底图副本（默认 `--html-image copy`，最大宽 7680px、最大高 1920px；多画布为 `*.canvas-1.jpg` 等） |
| `*.relations.png` | 静态出版图（底图从图像服务获取） |
| `*.relations.csv` | 中文长表：`关系维度`（拓扑/方位）、关系、标注项1/2、xywh、URL、方位/反向方位 |
| `*.relations.json` | 完整结构：标注、`topology`（拓扑）、`directions`（方位）、树、统计、参数 |
| `*.relations.md` | 中文分析报告 |
| `*.relations.machine.csv` | 英文列名边表（pandas / Gephi） |

> 程序**不启动**图像服务，只检测；服务离线时拒绝分析，避免误连非本机 IIIF。

> GUI 在输出目录被 Windows/安全软件拒绝写入时，会自动回退到文档、本地应用数据或临时目录，并在自检日志中提示；

GUI 的 HTTP 探测由 Python 执行，会继承系统/环境代理；访问 Internet Archive 等托管服务时请确认代理可用。PNG 默认按图像大小自动选图：小图原图、大图 2000px 宽，可用 `--image-width` 覆盖。

> 界面最下方右下角保留 `Design by FuJiawei`。

## 关系模型（拓扑 + 方位）

| 关系 | 判定 | 方向 |
|---|---|---|
| 包含 `contains` | 子框落在父框内的面积 ≥ 1 − 容差（默认 0.5%） | 父 → 子 |
| 交叉 `overlaps` | 两框内部交集 > 0，且不构成包含 | 对称 |
| 相接 `touches` | 边界接触、内部不重叠（间距 ≤ 0.5 px） | 对称 |
| 邻近 `near` | 边框最近间距 **与** 几何中心距同时 ≤ 各自阈值 | 对称 |
| 重合 `same` | IoU ≥ 99.5% 且面积近似相等 | 默认不输出，`--include-same` 开启 |

拓扑优先级：重合 > 包含 > 交叉 > 相接 > 邻近；每对标注至多一条拓扑关系。包含关系输出所有祖先对，包含树只保留直接父框。

**方位关系**是独立维度，不与拓扑绑定。在默认截断范围内的每对标注输出**两条有向记录**：“A 位于 B 的哪个方向”与“B 位于 A 的哪个方向”（A 为标注项1，B 为标注项2）：

| 方位类型 | 中文 | 中心向量（A − B） |
|---|---|---|
| `above` | 上 | dy < 0 |
| `below` | 下 | dy > 0 |
| `left` | 左 | dx < 0 |
| `right` | 右 | dx > 0 |
| `above-left` | 左上 | dx < 0, dy < 0 |
| `above-right` | 右上 | dx > 0, dy < 0 |
| `below-left` | 左下 | dx < 0, dy > 0 |
| `below-right` | 右下 | dx > 0, dy > 0 |

每条有向记录同时给出 `inverse`（反向方位），例如 A 相对 B 为 `below-right`，则反向记录 B 相对 A 为 `above-left`。中心重合时无法确定八方位，不输出。

默认只提取**中心距 ≤ max(8px, 2.5 × 较小框等效边长)** 的方位关系；更远的标注对不输出方位（例如两幅独立画面中的人物）。可用 `--direction-max-rel` 调整相对上限，`--direction-max-center` 设置绝对像素上限（0=不限）。被略过的对数写入 `summary.directions_skipped`。

注意：`near_rel` 只控制拓扑 `near` 的边框间距阈值，不控制方位。方位按有向记录输出：每对输出 A→B 与 B→A 两条，`summary.directions` 是有向条数，`summary.direction_pairs` 是对数。2026-11-28 用 68 条标注校准：旧默认 8× 输出 996 条有向方位（498 对），改为 2.5× 后输出 296 条有向方位（148 对）、略过 2130 对；#13 与 #18/#25/#29 等远距对不再产生方位。论文中应同时报告 `direction_max_rel` 与 `directions_skipped`，并建议做 1.5× / 2.5× / 4.0× 敏感性。

夹角以 `+x` 为 0°、y 轴向下，顺时针计算（0°=右、90°=下、180°=左、270°=上）；向量方向为 A 的中心减去 B 的中心。

### 重合与八方位的精确口径（致罗莎琳）

**重合 `same` 的面积容差**

记 `S_A`、`S_B` 为两框面积（px²），`I` 为交集面积（px²），`U=S_A+S_B−I`，`IoU=I/U`（无量纲）。默认 `equal_tol=0.005`（0.5%，`--equal-tol`）：

```python
same = (iou >= 1.0 - equal_tol) and (
    abs(area_a - area_b) <= equal_tol * max(area_a, area_b, 1.0)
)
```

- `equal_tol` 同时作为 IoU 容差和面积相对差容差，不是两个参数；
- 面积差项单位 px²，右端是较大框面积的 0.5%，不是绝对重叠面积阈值；
- `max(...,1)` 仅防止零面积阈值退化；
- `same` 默认不输出，`--include-same` 才进入 `topology`；其优先级最高。

**八方位角度分界**

输出语义为 A 位于 B 的哪个方向：

```python
dx = cx(A) - cx(B)
dy = cy(A) - cy(B)          # y 向下
theta = math.atan2(dy, dx)  # (-π, π]
idx = int(round(theta / (math.pi / 4.0))) % 8
```

```python
sectors = ["right", "below-right", "below", "below-left",
           "left", "above-left", "above", "above-right"]
```

- 0°=右，45°=右下，90°=下，135°=左下，180°=左，225°=左上，270°=上，315°=右上；
- 理想边界为 22.5° + k×45°；
- 当前代码用 Python `round()`（银行家舍入），精确落在边界时不是统一左闭右开：22.5°→右、67.5°→下、112.5°→下、157.5°→左、202.5°→左、247.5°→上、292.5°→上、337.5°→右；
- 中心完全重合（dx=dy=0）不输出方位，计入 `undefined_directions`；
- 若论文要标准半开区间，用：

```python
idx = int(((theta + math.pi / 8) % (2 * math.pi)) // (math.pi / 4)) % 8
```

对应区间为：右 `[337.5,360)∪[0,22.5)`、右下 `[22.5,67.5)`、下 `[67.5,112.5)`、左下 `[112.5,157.5)`、左 `[157.5,202.5)`、左上 `[202.5,247.5)`、上 `[247.5,292.5)`、右上 `[292.5,337.5)`。当前 shipped 代码仍是 `round()` 版；若正文采用半开区间，需同步修改 `direction_of()` 并重跑结果。

完整推导与算例见 `knowledge_deliver.md` §0.5.4a。


参数：

| 参数 | 默认 | 含义 |
|---|---|---|
| `--contain-tol` | 0.005 | 允许落在父框外的面积比例 |
| `--near-rel` | 0.35 | 边框间距阈值：max(near_px, 0.35 × 较小框等效边长) |
| `--near-center-rel` | 2.5 | 中心距阈值：max(near_px, 2.5 × 较小框等效边长) |
| `--near-px` | 8 | 两个距离指标共用的绝对下限（px） |
| `--direction-max-rel` | 2.5 | 方位关系中心距上限（×较小框等效边长，下限 near_px；0=不限） |
| `--direction-max-center` | 0 | 方位关系中心距绝对上限（px；0=不限） |
| `--equal-tol` | 0.005 | 重合判定：IoU 与面积相对差共用的容差 |
| `--touch-tol` | 0.5 | 相接容差（px） |
| `--include-same` | 关 | 输出重合（重复框） |

距离同时记录两个指标：**边框最近间距 gap**（两矩形边界的欧氏空隙）与**几何中心距 center**（两矩形中心点的欧氏距离）。邻近必须同时满足 gap 与 center 的阈值：这样中心近但边框远的包含/大框、以及边框近但中心远的长条框都不会被误判为邻近。

阈值是研究口径，论文中应报告实际取值并做敏感性检查。方位关系默认只输出中心距不超过 max(8px, 2.5×较小框等效边长) 的标注对，远距对计入 `directions_skipped`。

## GUI 部署与重编译

GUI 需要 Python 3.10+ 与 Pillow，且必须与 `annotation_relations.py`、`parse_annotation_list.py` 同目录。

**推荐部署**：运行 `deploy-relation.ps1`，把 exe 与两个 `.py` 复制到「文档」等普通目录，再运行 exe。不要直接在 DSH 工作区目录里双击：工作区文件带 Low Mandatory Level 完整性标签，资源管理器/安全软件可能要求管理员权限；复制到普通目录即可避免。

也可以用：

```powershell
.\deploy-relation.ps1
```

重编译并签名：

```powershell
.\build-relation.ps1
```

## 输入格式

| 输入 | 说明 |
|---|---|
| `sc:AnnotationList` | Open Annotation / IIIF Presentation 2，SAS 导出格式 |
| `AnnotationPage` / `AnnotationCollection` | W3C Web Annotation（v3），支持内联分页与远程 page |
| `parsed.json` | `parse_annotation_list.py` 的记录数组 |
| `annotations.csv` | `parse_annotation_list.py` 的中文表头 CSV |
| `*.relations.json` | 本工具自己的 JSON（重建标注并重算关系） |

关系计算只用画布坐标 `xywh`，不依赖 `info.json`；换高清图后关系结论不变。Manifest / 图像服务只用于取底图与可视化。

## 已知限制

- 只处理轴对齐矩形；SVG 选择器取路径包围盒，旋转/异形框会偏大。
- 一次处理一个文件；跨画布只分组、不聚合。
- PNG 只画第一个画布。
- 反复制框（IoU ≥ 99.5%）默认归为“重合”且不输出；查重复用 `--include-same`。
- 关系是几何判断，不含语义；“榜题紧挨人物”是否构成图像志关系需研究者解释。
- 邻近阈值不是客观常数；默认 0.35 只适用于本项目两组样本，换材料请重新校准。

## 与工作台的关系

- 本目录：标注解析、区域 URL、关系分析、GUI。
- `https://github.com/JarvieFu/IIIF-Service-Workbench`：Image API / Presentation 发布服务、SAS 标注服务、图形控制台。
- 关系分析的 PNG 底图由工作台的 8182 图像服务提供；先启动服务，再运行 GUI。

工作台说明见 [IIIF Service Workbench](https://github.com/JarvieFu/IIIF-Service-Workbench)。

## 致谢

感谢 **Pillow** 提供图像处理；感谢 **IIIF Consortium** 的 Image API / Presentation API 规范；感谢 **Glen Robson** 与 **National Library of Wales** 维护 SimpleAnnotationServer，使 SAS 标注数据可用。


## 声明

本项目在代码实现、调试与文档整理方面得到 **DeepSeek Harness** 提供的支持。

本项目的解析与关系分析代码由 **FuJiawei** 设计/维护。

## 许可证

本项目自写部分（`parse_annotation_list.py`、`annotation_image_urls.py`、`annotation_relations.py`、WinForms 控制台源码与构建脚本）采用 **MIT License**，见 [LICENSE](LICENSE)。

第三方组件遵循各自许可证：[Pillow](https://python-pillow.org/)（HPND）、[SimpleAnnotationServer](https://github.com/glenrobson/SimpleAnnotationServer)（Apache-2.0，仅作为数据来源对接，不随本仓库分发）。

