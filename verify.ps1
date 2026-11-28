<#
.SYNOPSIS
    Check a dsh-autocad-toolkit checkout / installation.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\verify.ps1
    powershell -ExecutionPolicy Bypass -File .\verify.ps1 -Live
#>
param(
    [string] $ProfileName = "",
    [switch] $Live
)

$ErrorActionPreference = 'Stop'
$RepoDir = $PSScriptRoot
$PackageName = 'dsh-autocad-toolkit'
$failed = 0

function Check($name, [bool] $ok, $detail = '') {
    if ($ok) { Write-Host ("  PASS  {0}{1}" -f $name, $(if ($detail) { "  ($detail)" } else { '' })) -ForegroundColor Green }
    else { Write-Host ("  FAIL  {0}{1}" -f $name, $(if ($detail) { "  ($detail)" } else { '' })) -ForegroundColor Red; $script:failed++ }
}

Write-Host "repo: $RepoDir`n" -ForegroundColor Cyan

# ------------------------------------------------------------------- files
$required = @(
    'package.json', 'cordis.patch.yml.tmpl', 'autocad-workflow-server.py',
    'acad_standards.py', 'acad_sentry.py', 'install.ps1', 'docs\REFERENCE.md'
)
$missing = @($required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $RepoDir $_)) })
Check 'required files' ($missing.Count -eq 0) ($missing -join ', ')

$dwg = @(Get-ChildItem (Join-Path $RepoDir 'demo') -Filter *.dwg -ErrorAction SilentlyContinue)
Check 'demo drawings' ($dwg.Count -eq 7) "$($dwg.Count) found"

# symbol count straight from the library (no AutoCAD needed)
$std = Get-Content -LiteralPath (Join-Path $RepoDir 'acad_standards.py') -Raw
$block = [regex]::Match($std, '(?s)SYMBOLS\s*=\s*\{(.*?)\nPORTS\s*=').Groups[1].Value
$symCount = ([regex]::Matches($block, '"zh"\s*:\s*"')).Count
Check 'symbol library' ($symCount -eq 52) "$symCount symbols"

# ------------------------------------------------------------- placeholders
$patchPath = Join-Path $RepoDir 'cordis.patch.yml'
$patched = if (Test-Path -LiteralPath $patchPath) { Get-Content -LiteralPath $patchPath -Raw } else { '' }
Check 'paths rendered' ($patched -and -not ($patched -match '\{\{[A-Z_]+\}\}'))

# ------------------------------------------------------------------ python
$py = $env:DSH_ACAD_PYTHON
if (-not $py) { $py = (Get-Command python -ErrorAction SilentlyContinue).Source }
if (-not $py) {
    $dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' }
    $py = Get-ChildItem (Join-Path $dshHome 'dsh-runtimes') -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName 'dependencies\python\python.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
Check 'python available' ([bool]$py) $py
if ($py) {
    & $py -c "import win32com.client" 2>$null
    Check 'pywin32 importable' ($LASTEXITCODE -eq 0) 'needed for every COM tool'
}
if ($patched -match "command:\s*'([^']+)'") {
    $patchPy = $Matches[1]
    Check 'patch python exists' (Test-Path -LiteralPath $patchPy) $patchPy
}
if ($patched -match "DSH_ACAD_EXE:\s*'([^']*)'") {
    $acad = $Matches[1]
    if ($acad) { Check 'acad.exe exists' (Test-Path -LiteralPath $acad) $acad }
    else { Check 'acad.exe configured' $false 'run install.ps1 again with AutoCAD installed' }
}

# ----------------------------------------------------------------- profile
$dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' }
if (-not $ProfileName) { $ProfileName = if ($env:DSH_PROFILE) { $env:DSH_PROFILE } else { 'desktop' } }
$profilePkg = Join-Path $dshHome (Join-Path 'profiles' (Join-Path $ProfileName 'package.json'))
if (Test-Path -LiteralPath $profilePkg) {
    $pkg = Get-Content -LiteralPath $profilePkg -Raw | ConvertFrom-Json
    $bundles = @($pkg.dsh.profile.bundles) | Where-Object { $_ }
    Check 'profile dependency' ([bool]$pkg.dependencies.$PackageName) $pkg.dependencies.$PackageName
    Check 'profile bundle' ($bundles -contains $PackageName) ($bundles -join ', ')
} else {
    Check 'profile package.json' $false $profilePkg
}

# -------------------------------------------------------------------- live
if ($Live) {
    Write-Host "`nlive MCP smoke test:" -ForegroundColor Cyan
    $init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"verify","version":"1.0"}}}'
    $list = '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
    $stdinFile = Join-Path $env:TEMP 'dsh-acad-verify-in.jsonl'
    $errFile = Join-Path $env:TEMP 'dsh-acad-verify-err.txt'
    Set-Content -LiteralPath $stdinFile -Value @($init, $list) -Encoding utf8
    $out = Get-Content -LiteralPath $stdinFile -Raw | & $py (Join-Path $RepoDir 'autocad-workflow-server.py') 2>$errFile
    $outText = ($out | Out-String)
    $toolCount = ([regex]::Matches($outText, '"name"\s*:\s*"autocad_')).Count
    Check 'tools/list' ($toolCount -ge 18) "$toolCount tools"
    if ($toolCount -lt 18) { Get-Content -LiteralPath $errFile -ErrorAction SilentlyContinue | Select-Object -First 10 }
}

Write-Host ""
if ($failed -gt 0) { Write-Host "$failed check(s) failed" -ForegroundColor Red; exit 1 }
Write-Host "all checks passed" -ForegroundColor Green
