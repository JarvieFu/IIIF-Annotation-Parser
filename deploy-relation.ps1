<#
.SYNOPSIS
    把 IIIF标注关系分析器复制到当前用户的“文档”目录，并生成使用说明。

.DESCRIPTION
    工作区 E:\DSH_IIIF 由 DSH 沙箱维护，目录/文件带有 Low Mandatory Level
    完整性标签；部分机器上从该目录直接双击 exe 会被 UAC/安全软件拦截。
    复制到普通用户目录（文档/桌面）后，文件继承普通目录的权限与完整性级别，
    通常即可直接双击运行。

    复制内容：exe + annotation_relations.py + parse_annotation_list.py + README.md。
    不复制 start-image.ps1：程序不再提供“启动服务”按钮。

.EXAMPLE
    .\deploy-relation.ps1
    .\deploy-relation.ps1 -Dest "D:\Tools\IIIF关系分析器"
#>
param(
    [string]$Dest = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'IIIF标注关系分析器')
)

$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
$files = @(
    'IIIF标注关系分析器.exe',
    'annotation_relations.py',
    'parse_annotation_list.py',
    'README.md'
)
foreach ($f in $files) {
    if (-not (Test-Path (Join-Path $src $f))) { throw "缺少文件：$f" }
}

New-Item -ItemType Directory -Force -Path $Dest | Out-Null
foreach ($f in $files) {
    Copy-Item (Join-Path $src $f) (Join-Path $Dest $f) -Force
}

$readme = @'
IIIF 标注关系分析器 使用说明
============================

1. 先启动 8182 IIIF 图像服务（IIIF 服务控制台，或工作台里的 start-image.ps1）。
2. 双击 IIIF标注关系分析器.exe。
3. 【浏览…】选择 SAS 导出的标注 JSON。
4. 点【检测】确认 IIIF 服务在线。
5. 点【开始分析】，默认输出到「文档\IIIF关系分析结果\<文件名>\」。

生成：
  *.relations.html       交互关系图
  *.relations.png        静态关系图（底图从图像服务获取）
  *.relations.csv        中文关系表（标注项1/2、关系、xywh、URL）
  *.relations.json / .md / .machine.csv

要求：
  - Python 3.10+ 与 Pillow（工作台便携目录已包含）。
  - 本程序必须和 annotation_relations.py、parse_annotation_list.py 放在同一目录。
  - 程序不会启动图像服务；服务不在线时会拒绝分析。

如果双击仍提示需要管理员权限：
  本目录是从 DSH 工作区复制出来的普通副本；若仍被拦截，请检查
  360/杀毒软件/组策略是否对该 exe 做了限制，或把 exe 加入信任。
'@
Set-Content -Path (Join-Path $Dest '使用说明.txt') -Value $readme -Encoding UTF8

Write-Host "已复制到：$Dest"
Write-Host "请从该目录运行 IIIF标注关系分析器.exe（不要从 E:\DSH_IIIF 原目录运行）。"
Start-Process explorer.exe $Dest
