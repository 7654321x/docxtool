#Requires -Version 5.1
# Deprecated alias kept for old callers. UOS and Kylin share one aarch64 build.
param([string]$Distro = '', [string]$DeploymentRoot = $(if ($env:DOCXTOOL_DEPLOYMENT_ROOT) { $env:DOCXTOOL_DEPLOYMENT_ROOT } else { Join-Path $PSScriptRoot '..\..\dist\release' }))
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'build-linux-aarch64.ps1') -Distro $Distro -DeploymentRoot $DeploymentRoot
if ($LASTEXITCODE -ne 0) { throw 'LINUX_AARCH64_BUILD_FAILED' }
