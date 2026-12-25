#Requires -Version 5.1
# Shared Linux build: one aarch64 binary for both UOS and Kylin.
param([string]$Distro = '', [string]$DeploymentRoot = $(if ($env:DOCXTOOL_DEPLOYMENT_ROOT) { $env:DOCXTOOL_DEPLOYMENT_ROOT } else { Join-Path $PSScriptRoot '..\..\dist\release' }))
$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'build-linux-target.ps1') -Arch 'aarch64' -Distro $Distro -DeploymentRoot $DeploymentRoot
if ($LASTEXITCODE -ne 0) { throw 'LINUX_AARCH64_BUILD_FAILED' }
