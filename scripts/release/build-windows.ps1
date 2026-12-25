#Requires -Version 5.1
[CmdletBinding()]
param(
  [string]$PublicApiBaseUrl = 'https://docx.toolpp.cn',
  [string]$DeploymentRoot = $(if ($env:DOCXTOOL_DEPLOYMENT_ROOT) { $env:DOCXTOOL_DEPLOYMENT_ROOT } else { Join-Path $PSScriptRoot '..\..\dist\release' }),
  [switch]$SkipInstall
)
$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$version=[regex]::Match((Get-Content (Join-Path $repo 'pyproject.toml') -Raw -Encoding UTF8),
 '(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"').Groups[1].Value
if (-not $version) {throw 'VERSION_MISSING'}
$isolated=Join-Path $repo ("local_recycle\test-runs\windows-" + [guid]::NewGuid().ToString('N'))
New-Item -Path $isolated -ItemType Directory | Out-Null
# Existing EXE builder writes a versioned copy to DOCXTOOL_DEPLOYMENT_ROOT.
# Redirect its legacy unconditional -Force copy to a NEW isolated staging dir.
$prior=$env:DOCXTOOL_DEPLOYMENT_ROOT
$env:DOCXTOOL_DEPLOYMENT_ROOT=$isolated
try {
  & (Join-Path $repo 'src\apps\wps\scripts\build-exe.ps1') -PublicApiBaseUrl $PublicApiBaseUrl -SkipInstall:$SkipInstall
  if ($LASTEXITCODE -ne 0) {throw 'WINDOWS_BUILD_FAILED'}
} finally {
  $env:DOCXTOOL_DEPLOYMENT_ROOT=$prior
}
$py=Join-Path $repo '.venv\Scripts\python.exe'
& $py (Join-Path $repo 'scripts\release\organize_artifacts.py') --target windows --version $version --source-dir $isolated --deployment-root $DeploymentRoot --strict
if ($LASTEXITCODE -ne 0) {throw 'WINDOWS_DELIVERY_FAILED'}
Write-Host "WINDOWS_BUILD_AND_DELIVERY_PASS: $version"
