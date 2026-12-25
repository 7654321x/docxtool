#Requires -Version 5.1
<#
Build a native Linux .deb inside an already initialized Ubuntu WSL2 distro.
No admin permissions, no system-package installs, no WPS modifications.
Uses the verified Windows-generated source capsule from dist/wps-linux.
#>
[CmdletBinding()]
param(
    [string]$Distro = "Ubuntu-22.04"
)
$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$match = [regex]::Match(
    (Get-Content -Raw -Encoding UTF8 (Join-Path $ProjectRoot "pyproject.toml")),
    '(?m)^version\s*=\s*"(?<version>\d+\.\d+\.\d+)"'
)
if (-not $match.Success) { throw "WSL_BUILD_PROJECT_VERSION_INVALID" }
$version = $match.Groups["version"].Value
$capsule = Join-Path $ProjectRoot ("dist\wps-linux\wps-one-click-format-linux-{0}-x86_64-build.run" -f $version)
$script = Join-Path $PSScriptRoot "wps_wsl_build.sh"
$output = Join-Path $ProjectRoot "dist\wps-linux"
$expected = Join-Path $output ("wps-one-click-format_{0}_amd64.deb" -f $version)
if (-not (Test-Path -LiteralPath $capsule -PathType Leaf)) {
    throw "WSL_BUILD_CAPSULE_MISSING: run scripts/package_wps_linux_transfer.py first"
}
if (Test-Path -LiteralPath $expected) {
    throw "WSL_BUILD_WOULD_OVERWRITE_EXISTING_DEB: $expected"
}
function Convert-ToLinuxPath([string]$WindowsPath) {
    $converted = & wsl.exe --distribution $Distro -- wslpath -u $WindowsPath
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($converted)) {
        throw "WSL_BUILD_PATH_UNAVAILABLE: $WindowsPath (initialize the WSL distro first)"
    }
    return ($converted | Select-Object -Last 1).Trim()
}
$linuxCapsule = Convert-ToLinuxPath $capsule
$linuxScript = Convert-ToLinuxPath $script
$linuxOutput = Convert-ToLinuxPath $output
Write-Host "WSL_BUILD_START: distro=$Distro version=$version"
& wsl.exe --distribution $Distro -- bash $linuxScript $linuxCapsule $linuxOutput $version
if ($LASTEXITCODE -ne 0) {
    throw "WSL_NATIVE_DEB_BUILD_FAILED: check Linux diagnostics above"
}
if (-not (Test-Path -LiteralPath $expected -PathType Leaf)) {
    throw "WSL_NATIVE_DEB_OUTPUT_MISSING: $expected"
}
$hash = (Get-FileHash -LiteralPath $expected -Algorithm SHA256).Hash
Write-Host "WSL_NATIVE_DEB_BUILD_PASS"
Write-Host "Package: $expected"
Write-Host "SHA256: $hash"
Write-Host "Next: copy this file to compatible UOS or Kylin x86-64 desktop for WPS real-host tests."
