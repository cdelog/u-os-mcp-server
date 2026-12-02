# SPDX-FileCopyrightText: 2026 Christopher Deloglos
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    Build the standalone u-OS MCP Server bundle.

.DESCRIPTION
    Bumps the version across all files, downloads a portable Python runtime,
    installs dependencies, assembles the bundle folder, and produces a
    distributable zip in dist/.

    dist\standalone\ is build staging only -- never run the server from there.
    Use .\deploy.ps1 to install the bundle to its runtime location outside the
    repo (default C:\Tools\uos-mcp-server). Keeping the two apart is what stops a
    running MCP server from locking the files this script needs to delete.

    Prerequisites: uv (for pip install), 7z (for zip creation).
    Run from the repository root.

.EXAMPLE
    .\build.ps1 -Version "1.2.0"

.EXAMPLE
    .\build.ps1 -Version "1.2.0"; .\deploy.ps1
    Build, then install over the current runtime.
#>

param(
    [Parameter(Mandatory=$true)]
    [string]$Version,
    [string]$PythonVersion = "3.12.11",
    [string]$PythonRelease = "20250630"
)

$ErrorActionPreference = "Stop"
$scriptDir = $PSScriptRoot
$distDir = "$scriptDir\dist"
$bundleDir = "$distDir\standalone"
$tempDir = "$env:TEMP\uos-mcp-build-$PID"

Write-Host "=== u-OS MCP Server build v$Version ===" -ForegroundColor Cyan
Write-Host ""

# --- Prerequisites ---
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "uv is required. Install from https://docs.astral.sh/uv/getting-started/installation/"
    exit 1
}
if (-not (Get-Command 7z -ErrorAction SilentlyContinue)) {
    Write-Error "7z is required. Install 7-Zip from https://7-zip.org/"
    exit 1
}

# The launcher shim is built with the in-box .NET Framework compiler, which is
# present on every supported Windows install. Nothing to install.
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) {
    $csc = "$env:WINDIR\Microsoft.NET\Framework\v4.0.30319\csc.exe"
}
if (-not (Test-Path $csc)) {
    Write-Error "csc.exe (.NET Framework 4.x) not found. Needed to build the launcher shim."
    exit 1
}

# --- Step 0: Bump version in all files ---
Write-Host "[0/6] Bumping version to $Version..." -ForegroundColor Yellow

# pyproject.toml
# Anchored to the start of a line, because an unanchored 'version = "..."' also
# matches 'target-version = "py310"' under [tool.ruff] and silently rewrites it
# to a version number, which breaks every later ruff invocation.
$pyproject = "$scriptDir\pyproject.toml"
(Get-Content $pyproject -Raw) -replace '(?m)^version = "[^"]+"', "version = `"$Version`"" |
    Set-Content $pyproject -NoNewline

# README.md
$readme = "$scriptDir\README.md"
(Get-Content $readme -Raw) -replace 'u-OS MCP Server v[0-9]+\.[0-9]+\.[0-9]+', "u-OS MCP Server v$Version" |
    Set-Content $readme -NoNewline
(Get-Content $readme -Raw) -replace 'uos-mcp-server-v[0-9]+\.[0-9]+\.[0-9]+-standalone-win64\.zip', "uos-mcp-server-v$Version-standalone-win64.zip" |
    Set-Content $readme -NoNewline

# uos_mcp_server.py __version__
# This used to target a "Version X.Y.Z" string that does not exist anywhere in the
# file, so the bump silently did nothing while still being reported as done.
$serverPy = "$scriptDir\uos_mcp_server.py"
$serverPyText = Get-Content $serverPy -Raw
if ($serverPyText -notmatch '__version__\s*=\s*"[^"]+"') {
    Write-Error "No __version__ assignment found in uos_mcp_server.py. Add one before building."
    exit 1
}
$serverPyText -replace '__version__\s*=\s*"[^"]+"', "__version__ = `"$Version`"" |
    Set-Content $serverPy -NoNewline

# Remove old zip from dist/ (previous version)
Get-ChildItem "$distDir\uos-mcp-server-v*-standalone-win64.zip" -ErrorAction SilentlyContinue |
    Remove-Item -Force

Write-Host "      Version bumped in pyproject.toml, README.md, uos_mcp_server.py"

# --- Step 1: Download portable Python ---
$pythonUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PythonRelease/cpython-$PythonVersion%2B$PythonRelease-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
$tarball = "$tempDir\python.tar.gz"

# Clean previous build
if (Test-Path $bundleDir) {
    Write-Host "Cleaning previous build..."
    # Nothing should be running from dist\standalone\ -- the runtime lives at an
    # external prefix (see deploy.ps1). If a delete still fails, something is
    # running from the staging folder, which is the thing to fix.
    try {
        Remove-Item -Recurse -Force $bundleDir -ErrorAction Stop
    } catch {
        $backupName = "$bundleDir-old-$PID"
        Write-Host "      Some files are locked. Moving the old staging folder aside." -ForegroundColor Yellow
        Rename-Item $bundleDir $backupName -ErrorAction SilentlyContinue
        if (Test-Path $bundleDir) {
            Write-Error "Cannot clean dist\standalone\. Something is running from it -- check for a stray python.exe, then retry."
            exit 1
        }
        # Delete synchronously so we never orphan a multi-megabyte -old- folder.
        Remove-Item -Recurse -Force $backupName -ErrorAction SilentlyContinue
        if (Test-Path $backupName) {
            Write-Host "      NOTE: '$backupName' could not be removed. Delete it manually." -ForegroundColor Yellow
        }
    }
}
New-Item -ItemType Directory -Path $bundleDir -Force | Out-Null
New-Item -ItemType Directory -Path $tempDir -Force | Out-Null

Write-Host "[1/6] Downloading Python $PythonVersion..." -ForegroundColor Yellow
$ProgressPreference = 'SilentlyContinue'
Invoke-WebRequest -Uri $pythonUrl -OutFile $tarball -UseBasicParsing
$ProgressPreference = 'Continue'
Write-Host "      Downloaded: $([math]::Round((Get-Item $tarball).Length/1MB, 1)) MB"

# --- Step 2: Extract and trim ---
Write-Host "[2/6] Extracting and trimming runtime..." -ForegroundColor Yellow
tar -xzf $tarball -C $tempDir

$pyDir = "$tempDir\python"
$trimTargets = @(
    "$pyDir\tcl", "$pyDir\include", "$pyDir\libs",
    "$pyDir\Lib\test", "$pyDir\Lib\tkinter", "$pyDir\Lib\idlelib",
    "$pyDir\Lib\turtledemo", "$pyDir\Lib\lib2to3", "$pyDir\Lib\pydoc_data",
    "$pyDir\Lib\turtle.py", "$pyDir\Lib\antigravity.py", "$pyDir\Lib\this.py",
    "$pyDir\Lib\pydoc.py", "$pyDir\Lib\cgi.py", "$pyDir\Lib\cgitb.py",
    "$pyDir\DLLs\_tkinter.pyd", "$pyDir\DLLs\tcl86t.dll", "$pyDir\DLLs\tk86t.dll",
    "$pyDir\pythonw.exe"
)
foreach ($path in $trimTargets) {
    if (Test-Path $path) { Remove-Item -Recurse -Force $path }
}
Get-ChildItem -Recurse -Directory -Path $pyDir -Filter "__pycache__" | Remove-Item -Recurse -Force

$trimmedSize = [math]::Round(((Get-ChildItem $pyDir -Recurse -File | Measure-Object -Property Length -Sum).Sum)/1MB, 1)
Write-Host "      Trimmed runtime: $trimmedSize MB"

# --- Step 3: Install dependencies ---
Write-Host "[3/6] Installing dependencies..." -ForegroundColor Yellow
$env:UV_LINK_MODE = "copy"
$ErrorActionPreference = "Continue"
uv pip install --python "$pyDir\python.exe" "mcp[cli]>=1.0.0" "httpx>=0.27.0" "asyncssh>=2.14.0" "pypdf>=5.0.0" *>$null
if ($LASTEXITCODE -ne 0) {
    Write-Error "uv pip install failed"
    exit 1
}
$ErrorActionPreference = "Stop"

# Remove install-time-only packages from site-packages
$spDir = "$pyDir\Lib\site-packages"
@("pip", "pip-*.dist-info", "setuptools", "setuptools-*.dist-info",
  "_distutils_hack", "pkg_resources", "pygments", "Pygments-*.dist-info"
) | ForEach-Object {
    Get-ChildItem $spDir -Filter $_ -ErrorAction SilentlyContinue | ForEach-Object {
        Remove-Item -Recurse -Force $_.FullName
    }
}
Get-ChildItem -Recurse -Directory -Path $spDir -Filter "__pycache__" | Remove-Item -Recurse -Force

# Drop python\Scripts\ entirely. Every .exe in there is a console-script
# trampoline with the BUILD-TIME interpreter path baked in, so all of them are
# dead on arrival once the bundle is zipped and extracted elsewhere. Shipping
# them only invites someone to run one and get
# "uv trampoline failed to canonicalize script path". Nothing in the bundle
# needs them: the server is launched as python.exe uos_mcp_server.py.
if (Test-Path "$pyDir\Scripts") {
    Remove-Item -Recurse -Force "$pyDir\Scripts"
    Write-Host "      Removed python\Scripts\ (build-time-only trampolines)"
}

$finalSize = [math]::Round(((Get-ChildItem $pyDir -Recurse -File | Measure-Object -Property Length -Sum).Sum)/1MB, 1)
Write-Host "      Runtime + deps: $finalSize MB"

# --- Step 4: Assemble bundle ---
Write-Host "[4/6] Assembling bundle..." -ForegroundColor Yellow
Copy-Item -Recurse $pyDir "$bundleDir\python"
Copy-Item "$scriptDir\uos_mcp_server.py" $bundleDir
Copy-Item "$scriptDir\uos_nuance.py" $bundleDir
Copy-Item "$scriptDir\README.md" $bundleDir

# Steering is a convenience for clients that support it, not a dependency: the
# server carries the same nuance itself and attaches it to tool results. Generated
# from uos_nuance.py rather than hand-maintained, so the two cannot drift.
New-Item -ItemType Directory -Path "$bundleDir\steering" -Force | Out-Null
$steeringOut = "$bundleDir\steering\u-os-nuance.md"
$steeringMd = & "$bundleDir\python\python.exe" -E -s "$bundleDir\uos_nuance.py" | Out-String
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($steeringMd)) {
    Write-Error "Failed to render steering from uos_nuance.py"
    exit 1
}
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($steeringOut, $steeringMd, $utf8NoBom)
Write-Host "      Generated steering\u-os-nuance.md from uos_nuance.py"

Set-Content "$bundleDir\run.bat" @"
@echo off
:: u-OS MCP Server launcher (fallback -- prefer uos-mcp-server.exe)
:: -E -s isolate from any Python installed on the host, -u unbuffers the pipes.
"%~dp0python\python.exe" -E -s -u "%~dp0uos_mcp_server.py" %*
"@

# Native launcher shim. This is what MCP configs should point at: one path, no
# arguments, and it resolves the interpreter relative to itself so the bundle
# folder can be moved anywhere. See launcher\launcher.cs for the reasoning.
$shimExe = "$bundleDir\uos-mcp-server.exe"
$cscOutput = & $csc /nologo /optimize+ /target:exe /platform:anycpu "/out:$shimExe" "$scriptDir\launcher\launcher.cs" 2>&1
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $shimExe)) {
    Write-Error "Launcher shim failed to compile: $cscOutput"
    exit 1
}
Write-Host "      Built uos-mcp-server.exe ($([math]::Round((Get-Item $shimExe).Length/1KB, 1)) KB)"

# --- Step 5: Verify ---
Write-Host "[5/6] Verifying bundle..." -ForegroundColor Yellow
# The probes write warnings to stderr, such as cryptography's DSA deprecation warning
# when asyncssh imports. Under "Stop", Windows PowerShell turns any native stderr line
# into a terminating error, so a harmless warning failed the build. Judge each probe by
# its exact stdout marker instead.
$ErrorActionPreference = "Continue"
$testResult = & "$bundleDir\python\python.exe" -c "from mcp.server.mcpserver import MCPServer; import httpx; import asyncssh; import pypdf; print('OK')" 2>&1
if (-not ($testResult -cmatch '^OK$')) {
    Write-Error "Bundle verification failed: $testResult"
    exit 1
}
Write-Host "      Imports verified"

# The nuance set is advisory, so a malformed one fails quietly at runtime and
# simply stops shipping rules. Fail loudly here instead.
Push-Location $bundleDir
$nuanceProbe = @(
    "import uos_nuance as n",
    "e = n.load_entries()",
    "assert e, 'no nuance entries'",
    "assert n.version_matches('2.7.0', '>=2.3.0') is True",
    "assert n.version_matches('2.2.0', '>=2.3.0') is False",
    "assert n.version_matches(None, '>=2.3.0') is None",
    "assert n.select(['factory_reset'], '2.7.0')",
    "assert n.select(['app_deployment'], '2.7.0')",
    # Trigger names are not validated at runtime, so a typo makes an entry dead
    # with no error anywhere. The reverse check is deliberately absent: a declared
    # trigger with no entries yet is reserved, not broken.
    "assert all(t in n.TRIGGERS for x in e for t in x['triggers']), 'entry uses an unknown trigger'",
    # Model scoping. A model-scoped entry must not reach a device it does not
    # describe, and must still show when the model is unknown.
    "assert n.model_matches('UC20-M3000', ['UC20-M3000']) is True",
    "assert n.model_matches('UC20-WL2000-AC', ['UC20-M3000']) is False",
    "assert n.model_matches(None, ['UC20-M3000']) is None",
    "assert n.model_matches('UC20-WL2000-AC', None) is True",
    "wl = [x['id'] for x in n.select(['firmware_update'], '2.8.0', 'UC20-WL2000-AC')]",
    "assert 'uos-280-withdrawn-on-m3000-m4000' not in wl, 'M-series rule leaked to WL2000'",
    "m3 = [x['id'] for x in n.select(['firmware_update'], '2.8.0', 'UC20-M3000')]",
    "assert 'uos-280-withdrawn-on-m3000-m4000' in m3, 'M-series rule missing on M3000'",
    # Version scoping against a real device version, the case that shipped broken.
    "assert 'codesys-runtime-before-uos-280' not in wl, 'sub-2.8.0 rule matched a 2.8.0 device'",
    "assert 'downgrade-requires-factory-reset' in wl, 'downgrade blocker missing on 2.8.0'",
    "import sys; sys.stdout.write('NUANCE_OK %d' % len(e))"
) -join "; "
$nuanceResult = & "$bundleDir\python\python.exe" -E -s -c $nuanceProbe 2>&1
Pop-Location
if (-not ($nuanceResult -cmatch 'NUANCE_OK')) {
    Write-Error "Nuance set failed validation: $nuanceResult"
    exit 1
}
Write-Host "      Nuance set validated ($nuanceResult)"

# Version and model detection live in the server, not the nuance module, so they
# need their own probe. A bare "version" key pattern used to match HardwareVersion
# ahead of SoftwareVersion on the nameplate, which inverted every version-scoped
# entry. Pin the precedence here so it cannot regress silently again.
Push-Location $bundleDir
$detectProbe = @(
    "import os",
    "os.environ.setdefault('UOS_BASE_URL', 'https://127.0.0.1:9')",
    "os.environ.setdefault('UOS_CLIENT_ID', 'build-verify')",
    "os.environ.setdefault('UOS_CLIENT_SECRET', 'build-verify')",
    "import uos_mcp_server as s",
    # Nameplate order: HardwareVersion precedes SoftwareVersion.
    "np = {'ManufacturerProductType': 'UC20-WL2000-AC', 'HardwareVersion': '01.23.00', 'SoftwareVersion': '2.8.0'}",
    "assert s._find_version(np) == '2.8.0', 'hardware version won over firmware version'",
    "assert s._find_model(np) == 'UC20-WL2000-AC', 'model not detected'",
    "assert s._find_version({'firmware': {'version': '2.8.0'}}) == '2.8.0'",
    "assert s._find_version({'HardwareVersion': '01.23.00'}) is None, 'hardware version not denied'",
    "assert s._NATIVE_INSTALL_HINTS.search('apt-get install nginx')",
    "assert not s._NATIVE_INSTALL_HINTS.search('sudo journalctl -u uc-aom')",
    "import sys; sys.stdout.write('DETECT_OK')"
) -join "; "
$detectResult = & "$bundleDir\python\python.exe" -E -s -c $detectProbe 2>&1
Pop-Location
if (-not ($detectResult -cmatch 'DETECT_OK')) {
    Write-Error "Device detection failed validation: $detectResult"
    exit 1
}
Write-Host "      Version/model detection validated"
$ErrorActionPreference = "Stop"

# Drive the shim end to end: it must find its own interpreter, start the server,
# and answer an MCP initialize. Dummy credentials on an unroutable address, so
# no device is contacted. Catches a broken shim before the zip is cut.
$initRequest = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"build-verify","version":"1.0"}}}'

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $shimExe
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
foreach ($kv in @{
    UOS_BASE_URL      = "https://127.0.0.1:9"
    UOS_CLIENT_ID     = "build-verify"
    UOS_CLIENT_SECRET = "build-verify"
}.GetEnumerator()) {
    $psi.EnvironmentVariables[$kv.Key] = $kv.Value
}

$shimProc = [System.Diagnostics.Process]::Start($psi)
$shimProc.StandardInput.WriteLine($initRequest)
$shimProc.StandardInput.Close()
$shimStdout = $shimProc.StandardOutput.ReadToEnd()
$shimStderr = $shimProc.StandardError.ReadToEnd()
if (-not $shimProc.WaitForExit(60000)) {
    $shimProc.Kill()
    Write-Error "Launcher shim did not exit within 60s."
    exit 1
}

if ($shimStdout -notmatch '"serverInfo"') {
    Write-Error "Launcher shim did not answer MCP initialize.`nstdout: $shimStdout`nstderr: $shimStderr"
    exit 1
}
Write-Host "      Launcher shim answered MCP initialize"

# --- Step 6: Create zip ---
Write-Host "[6/6] Creating zip..." -ForegroundColor Yellow

# Verification imported uos_nuance, which left a __pycache__ next to it. Harmless
# at runtime, but the README tells users they may edit uos_nuance.py in a deployed
# install, and shipping a compiled copy of it alongside invites the question of
# which one is live. Drop the bundle-root caches before packing.
Get-ChildItem $bundleDir -Filter "__pycache__" -Directory -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

$zipName = "uos-mcp-server-v$Version-standalone-win64.zip"
$zipPath = "$distDir\$zipName"
if (Test-Path $zipPath) { Remove-Item $zipPath }
& 7z a -tzip -mx=7 $zipPath "$bundleDir\*" | Out-Null

$zipSize = [math]::Round((Get-Item $zipPath).Length/1MB, 1)

# Clean up temp
Remove-Item -Recurse -Force $tempDir -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "=== Build complete ===" -ForegroundColor Green
Write-Host "  Version: $Version"
Write-Host "  Staging: dist\standalone\ ($finalSize MB)  <- not runnable in place"
Write-Host "  Zip:     dist\$zipName ($zipSize MB)       <- the deliverable"
Write-Host ""
Write-Host "Files updated:"
Write-Host "  - pyproject.toml"
Write-Host "  - README.md"
Write-Host "  - uos_mcp_server.py"
Write-Host "  - dist\$zipName"
Write-Host ""
Write-Host "Client config for the deployed bundle (single path, no args):"
Write-Host ""
Write-Host '  "command": "C:\\Tools\\uos-mcp-server\\uos-mcp-server.exe"'
Write-Host ""
Write-Host "Next:"
Write-Host "  1. Update CHANGELOG.md for v$Version"
Write-Host "  2. Review the diff, then commit and push"
Write-Host "  3. .\deploy.ps1   to install this build as your local runtime"
