#Requires -Version 5.1
<# Build a universal Linux CPU architecture used by both UOS and Kylin. #>
[CmdletBinding()]
param(
  [ValidateSet('x86_64','aarch64')][string]$Arch,
  [string]$Distro = '',
  [string]$DeploymentRoot = $(if ($env:DOCXTOOL_DEPLOYMENT_ROOT) { $env:DOCXTOOL_DEPLOYMENT_ROOT } else { Join-Path $PSScriptRoot '..\..\dist\release' })
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$py = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw 'WINDOWS_PYTHON_MISSING' }
if (-not (Test-Path -LiteralPath $DeploymentRoot -PathType Container)) { throw 'DEPLOYMENT_ROOT_MISSING' }
$version = [regex]::Match((Get-Content -LiteralPath (Join-Path $repo 'pyproject.toml') -Raw -Encoding UTF8),
 '(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"').Groups[1].Value
if (-not $version) { throw 'VERSION_MISSING' }
$label = "linux-$Arch"
$isolated = Join-Path $repo ("local_recycle\test-runs\release-$label-" + [guid]::NewGuid().ToString('N'))
New-Item -Path $isolated -ItemType Directory -ErrorAction Stop | Out-Null
& $py (Join-Path $repo 'scripts\release\prepare_linux_source.py') --output-dir $isolated
if ($LASTEXITCODE -ne 0) { throw 'SOURCE_SNAPSHOT_FAILED' }
$source = Join-Path $isolated "docxtool-linux-source-$version.tar.gz"
function To-Linux([string]$windows) {
  # wsl.exe strips Windows backslashes from forwarded native arguments. Use
  # slash-separated drive paths, which wslpath accepts on Windows.
  $normalized = $windows.Replace('\','/')
  $arglist = @()
  if ($Distro) { $arglist += @('--distribution',$Distro) }
  $arglist += @('--','wslpath','-u',$normalized)
  $result = & wsl.exe @arglist
  if ($LASTEXITCODE -ne 0 -or -not $result) { throw "WSL_PATH_UNAVAILABLE: $windows" }
  return ($result | Select-Object -Last 1).Trim()
}
$linuxSource=To-Linux $source
$linuxOutput=To-Linux $isolated
$linuxBuilder=To-Linux (Join-Path $repo 'scripts\release\build-linux-target.sh')
$wsl=@()
if ($Distro) { $wsl += @('--distribution',$Distro) }
$wsl += @('--','bash',$linuxBuilder,$linuxSource,$linuxOutput,$Arch,$version)
& wsl.exe @wsl
if ($LASTEXITCODE -ne 0) { throw "LINUX_TARGET_BUILD_FAILED: $label; logs in $isolated" }
$target = "linux-$Arch"
& $py (Join-Path $repo 'scripts\release\organize_artifacts.py') --target $target --version $version --source-dir $isolated --deployment-root $DeploymentRoot --strict
if ($LASTEXITCODE -ne 0) { throw 'TARGET_ARTIFACT_DELIVERY_FAILED' }
Write-Host "TARGET_BUILD_AND_DELIVERY_PASS: $target $version"
