<#
.SYNOPSIS
    给 IIIF标注关系分析器.exe 做本地代码签名。

.DESCRIPTION
    使用当前用户证书库里名为 "CN=IIIF Research Workbench" 的自签名代码签名证书；
    证书不存在时创建一张（10 年有效），并信任到当前用户的发布者/根证书库。
    重新编译 exe 后需要再运行一次本脚本。
#>
param(
    [string]$Exe = (Join-Path $PSScriptRoot 'IIIF标注关系分析器.exe')
)

$ErrorActionPreference = 'Stop'
$subject = 'CN=IIIF Research Workbench'

if (-not (Test-Path $Exe)) { throw "找不到 $Exe" }

$cert = Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert -ErrorAction SilentlyContinue |
    Where-Object { $_.Subject -eq $subject } | Select-Object -First 1
if (-not $cert) {
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $subject `
        -KeyUsage DigitalSignature -FriendlyName 'IIIF Research Workbench' `
        -CertStoreLocation Cert:\CurrentUser\My -NotAfter (Get-Date).AddYears(10)
    $tmp = Join-Path $env:TEMP 'iiif-cert.cer'
    Export-Certificate -Cert $cert -FilePath $tmp -Force | Out-Null
    Import-Certificate -FilePath $tmp -CertStoreLocation Cert:\CurrentUser\TrustedPublisher | Out-Null
    certutil -user -addstore -f Root $tmp | Out-Null
}

Set-AuthenticodeSignature -FilePath $Exe -Certificate $cert -HashAlgorithm SHA256 | Out-Null
$sig = Get-AuthenticodeSignature -FilePath $Exe
"签名状态：$($sig.Status)  发行者：$($sig.SignerCertificate.Subject)"
if ($sig.Status -ne 'Valid') { exit 1 }
