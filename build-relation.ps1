<#
.SYNOPSIS
    重新编译并签名 IIIF标注关系分析器.exe。

.DESCRIPTION
    使用 .NET Framework 的 csc 编译 ui\RelationAnalyzer.cs，带 DPI 清单与 IIIF 图标，
    然后调用 sign-relation.ps1 做本地签名。修改 RelationAnalyzer.cs 后运行本脚本。

.EXAMPLE
    .\build-relation.ps1
#>
$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) {
    $csc = 'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path $csc)) { throw '找不到 .NET Framework 的 csc.exe' }

$src = Join-Path $dir 'ui\RelationAnalyzer.cs'
$out = Join-Path $dir 'IIIF标注关系分析器.exe'
$manifest = Join-Path $dir 'ui\relation.manifest'
$icon = Join-Path $dir 'ui\app.ico'
foreach ($p in @($src, $manifest, $icon)) {
    if (-not (Test-Path $p)) { throw "缺少文件：$p" }
}

& $csc /nologo /target:winexe /platform:anycpu /optimize+ `
    /win32manifest:"$manifest" /win32icon:"$icon" `
    /out:"$out" "$src"
if ($LASTEXITCODE -ne 0) { throw "编译失败：$LASTEXITCODE" }

& (Join-Path $dir 'sign-relation.ps1') -Exe $out
Get-Item $out | Select-Object Name, Length, LastWriteTime
