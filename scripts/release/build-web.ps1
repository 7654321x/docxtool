#Requires -Version 5.1
[CmdletBinding()]
param([string]$DeploymentRoot=$(if ($env:DOCXTOOL_DEPLOYMENT_ROOT) { $env:DOCXTOOL_DEPLOYMENT_ROOT } else { Join-Path $PSScriptRoot '..\..\dist\release' }))
$ErrorActionPreference='Stop'
$repo=(Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$py=Join-Path $repo '.venv\Scripts\python.exe'
$version=[regex]::Match((Get-Content (Join-Path $repo 'pyproject.toml') -Raw -Encoding UTF8),
 '(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"').Groups[1].Value
if (-not $version){throw 'VERSION_MISSING'}
$isolated=Join-Path $repo ("local_recycle\test-runs\web-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $isolated | Out-Null
& $py (Join-Path $repo 'scripts\build_format_vue.py')
if ($LASTEXITCODE -ne 0) {throw 'WEB_VUE_BUILD_FAILED'}
# Directly build Pages ZIP; do not call sync_deployment_package.py (it mutates backend mirror).
$code=@'
import sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1])/'scripts'))
from build_frontend_package import build_frontend_package
root=Path(sys.argv[1]);out=Path(sys.argv[2]);ver=sys.argv[3]
result=build_frontend_package(source_root=root/'src/frontend/site',
  deployment_roots=(),output_root=out,archive_names=(f'cf-pages-frontend-{ver}.zip',))
print('WEB_ZIP_BUILD_PASS',result.archives[0],result.version)
'@
& $py -c $code $repo $isolated $version
if ($LASTEXITCODE -ne 0) {throw 'WEB_PAGES_PACKAGE_FAILED'}
& $py (Join-Path $repo 'scripts\release\organize_artifacts.py') --target web --version $version --source-dir $isolated --deployment-root $DeploymentRoot --strict
if ($LASTEXITCODE -ne 0) {throw 'WEB_ZIP_DELIVERY_FAILED'}
Write-Host "WEB_BUILD_AND_DELIVERY_PASS: $version"
