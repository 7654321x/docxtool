#Requires -Version 5.1
<#
Enable WSL2 and install Ubuntu 22.04 for WPS一键排版工具 Linux package builds.
Run this once in an elevated PowerShell window. Never reboots automatically.
#>
[CmdletBinding()]
param(
    [string]$Distro = "Ubuntu-22.04"
)
$ErrorActionPreference = "Stop"
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "WSL_SETUP_REQUIRES_ADMIN: open PowerShell with Run as administrator, then rerun this script."
}
if ([Environment]::Is64BitOperatingSystem -ne $true) {
    throw "WSL_SETUP_ARCH_UNSUPPORTED: requires 64-bit Windows."
}
$processor = Get-CimInstance -ClassName Win32_Processor | Select-Object -First 1
if (-not $processor.VirtualizationFirmwareEnabled) {
    throw "WSL_SETUP_VIRTUALIZATION_DISABLED: enable CPU virtualization in BIOS before continuing."
}
$vm = Get-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform
$wsl = Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Windows-Subsystem-Linux
Write-Host ("WSL_SETUP_PREFLIGHT: VirtualMachinePlatform=" + $vm.State + " WSLFeature=" + $wsl.State)
$existing = (& wsl.exe --list --quiet 2>$null | Out-String) -replace "`0", ""
if ($LASTEXITCODE -eq 0 -and $existing -match "(?im)^\s*$([regex]::Escape($Distro))\s*$") {
    Write-Host ("WSL_SETUP_ALREADY_INSTALLED: " + $Distro)
    exit 0
}
Write-Host ("Installing " + $Distro + " using Microsoft's supported WSL setup command...")
& wsl.exe --install --distribution $Distro --no-launch --web-download
if ($LASTEXITCODE -eq 3010) {
    Write-Host "WSL_SETUP_REBOOT_REQUIRED: Windows reported an installation pending reboot."
} elseif ($LASTEXITCODE -ne 0) {
    throw ("WSL_INSTALL_FAILED: exit=" + $LASTEXITCODE + ". Try: wsl --install -d " + $Distro)
} else {
    Write-Host "WSL_SETUP_INSTALL_REQUEST_SUCCESS"
}
Write-Host "Restart Windows if prompted; this script will NOT restart for you."
Write-Host ("After restart, initialize your Linux user: wsl -d " + $Distro)
Write-Host "Then inside Ubuntu:"
Write-Host "  sudo apt update"
Write-Host "  sudo apt install -y python3-venv python3-pip build-essential dpkg-dev libffi-dev libssl-dev"
Write-Host "Finally return to Windows PowerShell and run:"
Write-Host "  pwsh -NoProfile -File .\scripts\build_wps_in_wsl.ps1"
