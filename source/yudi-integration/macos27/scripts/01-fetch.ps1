# SPDX-License-Identifier: MIT
# 01-fetch.ps1 — Windows 侧用 oras.exe 下载 tart 层（每层独立重试 + SHA256）
#
# 需要 PowerShell 7+（ForEach-Object -Parallel）；oras.exe 需在 PATH 中。
#
# 用法：
#   .\01-fetch.ps1 -OutDir D:\macos27-work -Throttle 4
#   .\01-fetch.ps1 -OutDir D:\macos27-work -ListFile .\one.tsv
param(
    [string]$OutDir   = "$env:USERPROFILE\macos27-work",
    [int]$Throttle    = 4,
    [string]$Repo     = "ghcr.io/cirruslabs/macos-golden-gate-vanilla",
    [string]$Oras     = "oras.exe",
    [string]$ListFile = (Join-Path $PSScriptRoot "..\data\layers.tsv")
)

$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $OutDir "layers") | Out-Null

$rows = Get-Content $ListFile | Where-Object { $_.Trim() } | ForEach-Object {
    $p = $_ -split '\s+'
    [pscustomobject]@{ idx = [int]$p[0]; size = [long]$p[1]; digest = $p[2] }
}

$todo = @($rows | Where-Object {
    $f = Join-Path $OutDir ("layers\{0:D2}.bin" -f $_.idx)
    -not (Test-Path -LiteralPath $f) -or ((Get-Item -LiteralPath $f).Length -ne $_.size)
})

Write-Host ("layers: {0} total, {1} to fetch, throttle {2}" -f $rows.Count, $todo.Count, $Throttle)
$sw = [System.Diagnostics.Stopwatch]::StartNew()

$todo | ForEach-Object -Parallel {
    $r    = $_
    $dir  = $using:OutDir
    $repo = $using:Repo
    $oras = $using:Oras
    $f    = Join-Path $dir ("layers\{0:D2}.bin" -f $r.idx)

    for ($attempt = 1; $attempt -le 40; $attempt++) {
        if ((Test-Path -LiteralPath $f) -and ((Get-Item -LiteralPath $f).Length -eq $r.size)) {
            $h = (Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash.ToLower()
            if ("sha256:$h" -eq $r.digest) {
                Write-Host ("ok    {0}  {1:N0} MiB" -f $r.idx, ($r.size / 1MB))
                return
            }
            Remove-Item -LiteralPath $f -Force
        }
        $null = & $oras blob fetch --output $f "$repo@$($r.digest)" 2>&1
        if ($LASTEXITCODE -ne 0) { Start-Sleep -Seconds (Get-Random -Minimum 3 -Maximum 12) }
    }
    Write-Host ("FAIL  {0}" -f $r.idx)
} -ThrottleLimit $Throttle

$bad = @($rows | Where-Object {
    $f = Join-Path $OutDir ("layers\{0:D2}.bin" -f $_.idx)
    -not (Test-Path -LiteralPath $f) -or ((Get-Item -LiteralPath $f).Length -ne $_.size)
})
if ($bad.Count) {
    Write-Host ("FAILED layers: " + (($bad | ForEach-Object { $_.idx }) -join ','))
    exit 1
}
Write-Host ("done in {0:N0}s" -f $sw.Elapsed.TotalSeconds)
