<#
.SYNOPSIS
    Remove the dsh-autocad-toolkit bundle from a DSH profile.

.DESCRIPTION
    Removes the package from dsh.profile.bundles and dependencies, backing up the
    profile file. Repository files stay where they are.
#>
param(
    [string] $ProfileName = "",
    [switch] $DryRun
)

$ErrorActionPreference = 'Stop'
$PackageName = 'dsh-autocad-toolkit'

$dshHome = if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' }
if (-not $ProfileName) { $ProfileName = if ($env:DSH_PROFILE) { $env:DSH_PROFILE } else { 'desktop' } }
$profilePkg = Join-Path $dshHome (Join-Path 'profiles' (Join-Path $ProfileName 'package.json'))
if (-not (Test-Path -LiteralPath $profilePkg)) { Write-Host "profile not found: $profilePkg" -ForegroundColor Red; exit 1 }

$pkg = Get-Content -LiteralPath $profilePkg -Raw | ConvertFrom-Json
$bundles = @($pkg.dsh.profile.bundles) | Where-Object { $_ -and $_ -ne $PackageName }
$pkg.dsh.profile | Add-Member -NotePropertyName bundles -NotePropertyValue @($bundles) -Force
if ($pkg.dependencies -and $pkg.dependencies.PSObject.Properties.Name -contains $PackageName) {
    $pkg.dependencies.PSObject.Properties.Remove($PackageName)
}

if ($DryRun) {
    Write-Host "would remove $PackageName from $profilePkg"
} else {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    Copy-Item -LiteralPath $profilePkg -Destination "$profilePkg.bak-$stamp" -Force
    [IO.File]::WriteAllText($profilePkg, ($pkg | ConvertTo-Json -Depth 12), (New-Object Text.UTF8Encoding($false)))
    Write-Host "removed $PackageName (backup: package.json.bak-$stamp)" -ForegroundColor Green
}
Write-Host "restart DeepSeek Harness to unload the tools."
