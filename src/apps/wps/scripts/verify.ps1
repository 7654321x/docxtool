param()

$ErrorActionPreference = "Stop"
$appRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$repoRoot = (Resolve-Path (Join-Path $appRoot "..\..\..")).Path
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { "python" }

Push-Location $repoRoot
try {
    # Source launcher imports local src/ before stale installed packages.
    & $python "src/wps.py" verify
    if ($LASTEXITCODE) { throw "WPS_APP_VERIFY_FAILED" }

    & $python -m pytest "tests/wps" -q
    if ($LASTEXITCODE) { throw "WPS_APP_TESTS_FAILED" }

    & $python -m pytest "tests/paper" -q
    if ($LASTEXITCODE) { throw "PAPER_TESTS_FAILED" }

    & $python -m compileall -q "src/apps/paper"
    if ($LASTEXITCODE) { throw "PAPER_COMPILEALL_FAILED" }

    & $python -m ruff check "src/apps/reader" "src/apps/paper" "src/apps/wps"
    if ($LASTEXITCODE) { throw "WPS_APP_RUFF_FAILED" }

    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw "NODE_NOT_FOUND"
    }
    $javaScriptFiles = @(
        "src/apps/wps/main.js",
        "src/apps/wps/js/bootstrap-log.js",
        "src/apps/wps/js/bootstrap-complete.js",
        "src/apps/wps/js/ribbon.js",
        "src/apps/wps/host-runtime.js",
        "src/apps/wps/host_runtime/quick_styles.js",
        "src/apps/wps/host_runtime/native_formatter.js",
        "src/apps/wps/host_runtime/native_formatter_loader.js",
        "src/apps/wps/host_runtime/native_letterhead.js",
        "src/apps/wps/taskpane.js",
        "src/apps/wps/format-config.js",
        "src/apps/wps/format-settings.js"
    )
    foreach ($javaScriptFile in $javaScriptFiles) {
        & node --check $javaScriptFile
        if ($LASTEXITCODE) { throw "WPS_JAVASCRIPT_CHECK_FAILED: $javaScriptFile" }
    }

    & node --test "tests/wps/run-node-tests.mjs"
    if ($LASTEXITCODE) { throw "WPS_JAVASCRIPT_RUNTIME_TESTS_FAILED" }

    if (-not (Test-Path -LiteralPath "src/apps/wps/index.html" -PathType Leaf)) {
        throw "WPS_ROOT_INDEX_MISSING"
    }
    Get-Content -LiteralPath "src/apps/wps/index.html" -Raw | Out-Null

    [xml](Get-Content -LiteralPath "src/apps/wps/manifest.xml" -Raw -Encoding UTF8) | Out-Null
    [xml](Get-Content -LiteralPath "src/apps/wps/ribbon.xml" -Raw -Encoding UTF8) | Out-Null
    & $python -m json.tool "src/apps/wps/package.json" | Out-Null
    if ($LASTEXITCODE) { throw "WPS_PACKAGE_JSON_INVALID" }
    & $python -m json.tool "src/apps/wps/package-lock.json" | Out-Null
    if ($LASTEXITCODE) { throw "WPS_PACKAGE_LOCK_JSON_INVALID" }

    Write-Output "WPS_APP_GATE_PASS"
} finally {
    Pop-Location
}
