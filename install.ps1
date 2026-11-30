<#
.SYNOPSIS
    Install the dsh-autocad-toolkit bundle into a DSH profile.

.DESCRIPTION
    Renders the absolute paths the bundle needs (python / repo / acad.exe), then
    registers the package in the DSH profile (dependencies + dsh.profile.bundles).
    Only the repo and that one profile file are touched; the profile file is
    backed up first.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
#>
param(
    [string] $ProfileName = "",
    [string] $Python = "",
    [string] $AcadExe = "",
    [switch] $DryRun
)

$ErrorActionPreference = 'Stop'
$RepoDir = $PSScriptRoot
$PackageName = 'dsh-autocad-toolkit'

function Write-Step($m) { Write-Host "`n== $m" -ForegroundColor Cyan }
function Write-Ok($m) { Write-Host "   ok   $m" -ForegroundColor Green }
function Write-Warn2($m) { Write-Host "   warn $m" -ForegroundColor Yellow }
function Write-Info2($m) { Write-Host "   ..   $m" -ForegroundColor Gray }
function Fail($m) { Write-Host "   FAIL $m" -ForegroundColor Red; exit 1 }
function Get-FwdPath([string] $p) { ($p -replace '\\', '/') }

# ------------------------------------------------------------------ 1. profile
Write-Step "1/6 locating the DSH profile"
$dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' }
if (-not $ProfileName) { $ProfileName = if ($env:DSH_PROFILE) { $env:DSH_PROFILE } else { 'desktop' } }
$profilePkg = Join-Path $dshHome (Join-Path 'profiles' (Join-Path $ProfileName 'package.json'))
if (-not (Test-Path -LiteralPath $profilePkg)) { Fail "profile not found: $profilePkg (pass -ProfileName <name>)" }
Write-Ok "profile: $(Split-Path $profilePkg -Parent)"

# ------------------------------------------------------------------ 2. python
Write-Step "2/6 resolving Python (needs pywin32 for COM)"
$py = $null
if ($Python) { $py = $Python }
if (-not $py -and $env:DSH_ACAD_PYTHON) { $py = $env:DSH_ACAD_PYTHON }
if (-not $py) { $cmd = Get-Command python -ErrorAction SilentlyContinue; if ($cmd) { $py = $cmd.Source } }
if (-not $py) {
    $py = Get-ChildItem (Join-Path $dshHome 'dsh-runtimes') -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName 'dependencies\python\python.exe' } |
        Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $py -or -not (Test-Path -LiteralPath $py)) { Fail "Python 3 not found; install it or pass -Python <python.exe>" }
Write-Ok "python: $py"
$comOk = $false
try { & $py -c "import win32com.client" 2>$null; $comOk = ($LASTEXITCODE -eq 0) } catch { $comOk = $false }
if ($comOk) { Write-Ok "pywin32 importable" }
else {
    Write-Warn2 "pywin32 is missing in this Python; the server starts but COM tools will refuse."
    Write-Warn2 "fix: `"$py`" -m pip install pywin32   (or pass -Python to another interpreter)"
}

# --------------------------------------------------------------- 3. autocad
Write-Step "3/6 resolving AutoCAD 2025"
$acad = $null
if ($AcadExe) { $acad = $AcadExe }
if (-not $acad -and $env:DSH_ACAD_EXE) { $acad = $env:DSH_ACAD_EXE }
if (-not $acad) {
    $roots = @("$env:ProgramFiles\Autodesk", "$env:ProgramW6432\Autodesk",
        "$env:ProgramFiles(x86)\Autodesk", 'D:\Program Files\Autodesk') | Where-Object { $_ } | Select-Object -Unique
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $hit = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like 'AutoCAD*' } |
            ForEach-Object { Join-Path $_.FullName 'acad.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($hit) { $acad = $hit; break }
    }
}
if ($acad -and (Test-Path -LiteralPath $acad)) { Write-Ok "acad: $acad" }
else { Write-Warn2 "acad.exe not found; set DSH_ACAD_EXE or pass -AcadExe before running the tools" }

# ---------------------------------------------------------------- 4. render
Write-Step "4/6 rendering paths"
$template = Join-Path $RepoDir 'cordis.patch.yml.tmpl'
$patched = Join-Path $RepoDir 'cordis.patch.yml'
if (-not (Test-Path -LiteralPath $template)) { Fail "template missing: $template" }
$text = [IO.File]::ReadAllText($template)
$tokens = @{
    '{{PYTHON}}'      = $py
    '{{INSTALL_DIR}}' = $RepoDir
    '{{ACAD_EXE}}'    = if ($acad) { $acad } else { $env:DSH_ACAD_EXE }
    # The profile name is per machine; the server uses it for its liveness
    # marker, so a hardcoded "desktop" leaks the author's profile everywhere.
    '{{PROFILE}}'     = $ProfileName
}
foreach ($k in $tokens.Keys) { $text = $text.Replace($k, [string] $tokens[$k]) }
if ($text -match '\{\{[A-Z_]+\}\}') { Fail "unrendered placeholder left in $template" }
if ($DryRun) { Write-Info2 "would write: $patched" }
else { [IO.File]::WriteAllText($patched, $text, (New-Object Text.UTF8Encoding($false))); Write-Ok "wrote $patched" }

# --------------------------------------------------------------- 5/6 profile
Write-Step "5/6 registering the bundle in profile $ProfileName"
$linkTarget = 'link:' + (Get-FwdPath $RepoDir)
$pkg = Get-Content -LiteralPath $profilePkg -Raw | ConvertFrom-Json
$deps = $pkg.dependencies
if (-not $deps) { $deps = [pscustomobject]@{} }
$deps | Add-Member -NotePropertyName $PackageName -NotePropertyValue $linkTarget -Force
$pkg | Add-Member -NotePropertyName dependencies -NotePropertyValue $deps -Force

$dsh = $pkg.dsh
if (-not $dsh) { $dsh = [pscustomobject]@{} }
$profile = $dsh.profile
if (-not $profile) { $profile = [pscustomobject]@{} }
$bundles = @($profile.bundles) | Where-Object { $_ }
if ($bundles -notcontains $PackageName) { $bundles = @($bundles) + $PackageName }
$profile | Add-Member -NotePropertyName bundles -NotePropertyValue @($bundles) -Force
$dsh | Add-Member -NotePropertyName profile -NotePropertyValue $profile -Force
$pkg | Add-Member -NotePropertyName dsh -NotePropertyValue $dsh -Force

if ($DryRun) {
    Write-Info2 "would write $PackageName -> $linkTarget"
} else {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    Copy-Item -LiteralPath $profilePkg -Destination "$profilePkg.bak-$stamp" -Force
    [IO.File]::WriteAllText($profilePkg, ($pkg | ConvertTo-Json -Depth 12), (New-Object Text.UTF8Encoding($false)))
    Write-Ok "profile updated (backup: package.json.bak-$stamp)"
}

# ------------------------------------------------------------------ 6/6 skill
Write-Step "6/6 installing the standards-registry skill"
$dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' }
$skillSrc = Join-Path $RepoDir 'skills\gb-standards-registry'
$skillDst = Join-Path $dshHome 'skills\gb-standards-registry'
if (Test-Path -LiteralPath $skillSrc) {
    if ($DryRun) {
        Write-Info2 "would copy $skillSrc -> $skillDst"
    } else {
        $skillsRoot = Split-Path $skillDst -Parent
        New-Item -ItemType Directory -Force -Path $skillsRoot | Out-Null
        if (Test-Path -LiteralPath $skillDst) {
            $skillStamp = Get-Date -Format 'yyyyMMdd-HHmmss'
            Copy-Item -LiteralPath $skillDst -Destination "$skillDst.bak-$skillStamp" -Recurse -Force
        }
        Copy-Item -LiteralPath $skillSrc -Destination $skillDst -Recurse -Force
        Write-Ok "skill installed: $skillDst"
    }
} else {
    Write-Warn2 "skills\gb-standards-registry missing; skill step skipped"
}

Write-Host ""
Write-Host "  1. restart DeepSeek Harness (or reload the profile) so the bundle loads"
Write-Host "  2. tools appear as mcp__autocadworkflow__* (autocad_app first, then autocad_draw)"
Write-Host "  3. demo drawings live in demo\ (7 .dwg) - open one before editing"
Write-Host ""
Write-Host "reminder: these tools really edit drawings - read DISCLAIMER.md." -ForegroundColor Yellow
