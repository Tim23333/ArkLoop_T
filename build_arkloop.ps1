# Build ArkLoop standalone exe (PyWebview + React).
# Usage: powershell -ExecutionPolicy Bypass -File build_arkloop.ps1
param(
    [switch]$BuildInstaller
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Keep all build caches and temporary files inside the project drive.
$buildCache = Join-Path $root '.build-cache'
$buildTemp = Join-Path $buildCache 'temp'
$packageRoot = Join-Path $buildCache 'package'
$packageDist = Join-Path $packageRoot 'dist'
$mainWork = Join-Path $buildCache 'work\arkloop'
$installerWork = Join-Path $buildCache 'work\dependency-installer'
$env:PYINSTALLER_CONFIG_DIR = Join-Path $buildCache 'pyinstaller'
$env:TEMP = $buildTemp
$env:TMP = $buildTemp
New-Item -ItemType Directory -Force -Path $buildTemp | Out-Null
New-Item -ItemType Directory -Force -Path $env:PYINSTALLER_CONFIG_DIR | Out-Null

$cacheFull = [System.IO.Path]::GetFullPath($buildCache).TrimEnd('\') + '\'
$packageFull = [System.IO.Path]::GetFullPath($packageRoot)
if (-not $packageFull.StartsWith($cacheFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to clean package staging path outside .build-cache: $packageFull"
}
if (Test-Path -LiteralPath $packageRoot) {
    Remove-Item -LiteralPath $packageRoot -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $packageDist | Out-Null

$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw ".venv not found at $py" }
$totalSteps = if ($BuildInstaller) { 5 } else { 4 }

$version = (Get-Content -LiteralPath (Join-Path $root 'ui\package.json') -Raw | ConvertFrom-Json).version
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Expected a numeric x.y.z release version.' }
& $py -c "from mcp.server.fastmcp import FastMCP"
if ($LASTEXITCODE -ne 0) { throw 'Install requirements-mcp.txt before packaging.' }

# 1. Build frontend
Write-Host "[1/$totalSteps] Building frontend (ui)..." -ForegroundColor Cyan
Push-Location (Join-Path $root 'ui')
try {
    if (-not (Test-Path 'node_modules')) {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
} finally {
    Pop-Location
}
if (-not (Test-Path (Join-Path $root 'ui\dist\index.html'))) {
    throw 'ui/dist/index.html missing after npm run build'
}

# 2. Ensure icon.ico exists (PyInstaller only accepts .ico on Windows)
Write-Host "[2/$totalSteps] Checking icon.ico..." -ForegroundColor Cyan
if (-not (Test-Path (Join-Path $root 'icon.ico'))) {
    throw 'icon.ico not found at project root; place a Windows .ico icon file there.'
}

# 3. Run PyInstaller
$mainStep = "[3/$totalSteps]"
Write-Host "$mainStep Building GPU-first ArkLoop..." -ForegroundColor Cyan
& $py -m PyInstaller arkloop.spec --clean --noconfirm --distpath $packageDist --workpath $mainWork
if ($LASTEXITCODE -ne 0) {
    throw "ArkLoop PyInstaller build failed with exit code $LASTEXITCODE."
}

$stagedDist = Join-Path $packageDist 'ArkLoop'
foreach ($name in 'ArkLoop.exe', 'ArkLoopMCP.exe', 'ArkLoopInputHelper.exe') {
    $binary = Get-Item -LiteralPath (Join-Path $stagedDist $name)
    if ($binary.VersionInfo.ProductVersion -ne $version) { throw "Unexpected version for $name" }
}
if (-not (Test-Path -LiteralPath (Join-Path $stagedDist 'ArkLoop-MCP.md'))) {
    throw 'MCP guide missing from package.'
}

& $py -B tools/check_mcp_package.py $stagedDist
if ($LASTEXITCODE -ne 0) { throw 'Packaged MCP smoke test failed.' }

if ($BuildInstaller) {
    # The installer contains pip, but never Torch itself. Build it only for an
    # installer release; ordinary app rebuilds leave the existing EXE intact.
    Write-Host "[4/$totalSteps] Building optional dependency installer..." -ForegroundColor Cyan
    & $py -m PyInstaller dependency_installer.spec --clean --noconfirm --distpath $packageDist --workpath $installerWork
    if ($LASTEXITCODE -ne 0) {
        throw "Dependency installer build failed with exit code $LASTEXITCODE."
    }
    $installerBuild = Join-Path $packageDist 'ArkLoopDependencyInstaller.exe'
    if (-not (Test-Path $installerBuild)) {
        throw 'Build finished but ArkLoopDependencyInstaller.exe not found.'
    }
    $stagedInstaller = Join-Path $stagedDist 'ArkLoopDependencyInstaller.exe'
    Copy-Item -LiteralPath $installerBuild -Destination $stagedInstaller -Force
    Remove-Item -LiteralPath $installerBuild -Force
}

# Deploy the staged package without deleting user-writable state. Replacing
# _internal removes stale bundled files while dependencies/, timelines/,
# config.json and logs/ survive upgrades.
$distDir = Join-Path $root 'dist\ArkLoop'
$runningPackageProcesses = @(
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.ExecutablePath -and
        [System.IO.Path]::GetFullPath((Split-Path -Parent $_.ExecutablePath)).TrimEnd('\') -eq
            [System.IO.Path]::GetFullPath($distDir).TrimEnd('\')
    }
)
if ($runningPackageProcesses.Count -gt 0) {
    $names = ($runningPackageProcesses | ForEach-Object { "$($_.Name) (PID $($_.ProcessId))" }) -join ', '
    throw "Close ArkLoop package processes before deployment: $names. Staged package: $stagedDist"
}

New-Item -ItemType Directory -Force -Path $distDir | Out-Null
$finalInternal = Join-Path $distDir '_internal'
if (Test-Path -LiteralPath $finalInternal) {
    Remove-Item -LiteralPath $finalInternal -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $stagedDist '_internal') -Destination $finalInternal -Recurse -Force
Get-ChildItem -LiteralPath $stagedDist -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $distDir $_.Name) -Force
}

# Seed user-writable files next to the EXE so first launch has defaults.
$cfgDst = Join-Path $distDir 'config.json'
if (-not (Test-Path $cfgDst)) {
    Copy-Item (Join-Path $root 'config.example.json') $cfgDst
}
New-Item -ItemType Directory -Force -Path (Join-Path $distDir 'timelines') | Out-Null
Get-ChildItem -LiteralPath (Join-Path $stagedDist 'timelines') -File -ErrorAction SilentlyContinue | ForEach-Object {
    $timelineOut = Join-Path (Join-Path $distDir 'timelines') $_.Name
    if (-not (Test-Path -LiteralPath $timelineOut)) {
        Copy-Item -LiteralPath $_.FullName -Destination $timelineOut
    }
}

# Auto-detect GPU by default. Preserve explicit CPU/GPU settings on upgrade.
# Build the GitHub release archive from this run's clean PyInstaller staging
# directory. Never archive dist\ArkLoop directly: that directory intentionally
# preserves local GPU dependencies, logs, config and timelines across rebuilds.
$archiveStep = if ($BuildInstaller) { 5 } else { 4 }
Write-Host "[$archiveStep/$totalSteps] Creating Windows release ZIP..." -ForegroundColor Cyan
$releaseStageParent = Join-Path $packageRoot 'release'
$releaseStage = Join-Path $releaseStageParent 'ArkLoop'
$releaseZip = Join-Path $root "dist\ArkLoop-v$version-Windows-x64.zip"

if (Test-Path -LiteralPath $releaseStageParent) {
    Remove-Item -LiteralPath $releaseStageParent -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $releaseStageParent | Out-Null
Copy-Item -LiteralPath $stagedDist -Destination $releaseStage -Recurse -Force

# Do not include local acceleration settings or external CUDA files.
$releaseDependencies = Join-Path $releaseStage 'dependencies'
if (Test-Path -LiteralPath $releaseDependencies) {
    Remove-Item -LiteralPath $releaseDependencies -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $root 'config.example.json') `
    -Destination (Join-Path $releaseStage 'config.json') -Force

if (Test-Path -LiteralPath $releaseZip) {
    Remove-Item -LiteralPath $releaseZip -Force
}
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$releaseStageParentFull = [System.IO.Path]::GetFullPath($releaseStageParent).TrimEnd('\') + '\'
$zipStream = [System.IO.File]::Open(
    $releaseZip,
    [System.IO.FileMode]::CreateNew,
    [System.IO.FileAccess]::Write,
    [System.IO.FileShare]::None
)
$zipArchive = [System.IO.Compression.ZipArchive]::new(
    $zipStream,
    [System.IO.Compression.ZipArchiveMode]::Create,
    $false
)
try {
    # Explicit directory entries preserve empty folders such as timelines/.
    Get-ChildItem -LiteralPath $releaseStageParent -Directory -Recurse | ForEach-Object {
        $relativePath = $_.FullName.Substring($releaseStageParentFull.Length).Replace('\', '/')
        $zipArchive.CreateEntry($relativePath.TrimEnd('/') + '/') | Out-Null
    }
    Get-ChildItem -LiteralPath $releaseStageParent -File -Recurse | ForEach-Object {
        $relativePath = $_.FullName.Substring($releaseStageParentFull.Length).Replace('\', '/')
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zipArchive,
            $_.FullName,
            $relativePath,
            [System.IO.Compression.CompressionLevel]::Optimal
        ) | Out-Null
    }
}
finally {
    $zipArchive.Dispose()
    $zipStream.Dispose()
}
if (-not (Test-Path -LiteralPath $releaseZip) -or (Get-Item -LiteralPath $releaseZip).Length -le 0) {
    throw 'Windows release ZIP was not created correctly.'
}

$digest = (Get-FileHash -LiteralPath $releaseZip -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$releaseZip.sha256" -Value "$digest  $(Split-Path -Leaf $releaseZip)" -Encoding ASCII
$out = Join-Path $distDir 'ArkLoop.exe'
$installerOut = Join-Path $distDir 'ArkLoopDependencyInstaller.exe'
Write-Host "Build OK: $out" -ForegroundColor Green
Write-Host "Windows release ZIP: $releaseZip" -ForegroundColor Green
Write-Host "Automatic GPU selection with CPU fallback. Existing user settings preserved." -ForegroundColor Green
if (Test-Path -LiteralPath $installerOut) {
    Write-Host "Dependency installer: $installerOut" -ForegroundColor Green
}
