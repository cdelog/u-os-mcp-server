# SPDX-FileCopyrightText: 2026 Christopher Deloglos
#
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    Install a built u-OS MCP Server bundle to a runtime location outside the repo.

.DESCRIPTION
    The repository holds source and build staging only. The runnable server lives
    at an external prefix (default C:\Tools\uos-mcp-server) so that a running MCP
    server never holds locks on files the next build has to delete.

    Source of the deploy is either:
      - dist\standalone\  (default -- whatever build.ps1 last assembled), or
      - dist\uos-mcp-server-v<version>-standalone-win64.zip  (with -FromZip),
        which is the exact artifact shipped to others.

    The existing target is moved aside, the new bundle copied in, then verified by
    importing the server's three dependencies with the bundled interpreter. If the
    copy or the verification fails, the previous install is put back.

.PARAMETER Target
    Directory to install into. Default: C:\Tools\uos-mcp-server

.PARAMETER FromZip
    Deploy from the release zip in dist\ instead of the dist\standalone\ folder.

.PARAMETER Force
    Proceed even if a process appears to be running out of the target directory.

.EXAMPLE
    .\deploy.ps1
    Install dist\standalone\ to C:\Tools\uos-mcp-server.

.EXAMPLE
    .\deploy.ps1 -FromZip
    Install from the release zip, exactly as an external user would receive it.

.EXAMPLE
    .\deploy.ps1 -Target "D:\Tools\uos-mcp-server"
#>

param(
    [string]$Target = "C:\Tools\uos-mcp-server",
    [switch]$FromZip,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$scriptDir = $PSScriptRoot
$distDir = Join-Path $scriptDir "dist"
$stageDir = Join-Path $distDir "standalone"

Write-Host "=== u-OS MCP Server deploy ===" -ForegroundColor Cyan
Write-Host ""

# --- Step 1: Work out and validate the source ---
Write-Host "[1/5] Resolving source..." -ForegroundColor Yellow

$tempExtract = $null
if ($FromZip) {
    $zip = Get-ChildItem (Join-Path $distDir "uos-mcp-server-v*-standalone-win64.zip") -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $zip) {
        Write-Error "No release zip in dist\. Run .\build.ps1 -Version <x.y.z> first."
        exit 1
    }
    $tempExtract = Join-Path $env:TEMP "uos-mcp-deploy-$PID"
    New-Item -ItemType Directory -Path $tempExtract -Force | Out-Null
    Write-Host "      Extracting $($zip.Name)..."
    Expand-Archive -LiteralPath $zip.FullName -DestinationPath $tempExtract -Force
    $source = $tempExtract
} else {
    $source = $stageDir
}

if (-not (Test-Path (Join-Path $source "uos_mcp_server.py"))) {
    Write-Error "No uos_mcp_server.py in '$source'. Run .\build.ps1 -Version <x.y.z> first."
    exit 1
}
if (-not (Test-Path (Join-Path $source "python\python.exe"))) {
    Write-Error "No bundled runtime in '$source\python\'. Run .\build.ps1 -Version <x.y.z> first."
    exit 1
}
$srcSize = [math]::Round(((Get-ChildItem $source -Recurse -File | Measure-Object -Property Length -Sum).Sum)/1MB, 1)
Write-Host "      Source: $source ($srcSize MB)"

# --- Step 2: Refuse to clobber a running server ---
Write-Host "[2/5] Checking target is not in use..." -ForegroundColor Yellow

$running = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($Target, [StringComparison]::OrdinalIgnoreCase) }
if ($running) {
    Write-Host "      In use by:" -ForegroundColor Red
    $running | ForEach-Object { Write-Host "        PID $($_.ProcessId)  $($_.ExecutablePath)" -ForegroundColor Red }
    if (-not $Force) {
        Write-Error "Target is in use. Disable the u-OS MCP server in your client, then retry (or pass -Force)."
        exit 1
    }
    Write-Host "      -Force given, continuing anyway." -ForegroundColor Yellow
} else {
    Write-Host "      Not in use."
}

# --- Step 3: Move the old install aside, copy the new one in ---
Write-Host "[3/5] Installing to $Target..." -ForegroundColor Yellow

$backup = $null
if (Test-Path $Target) {
    $backup = "$Target-previous-$PID"
    try {
        Move-Item -LiteralPath $Target -Destination $backup -ErrorAction Stop
        Write-Host "      Previous install moved aside."
    } catch {
        Write-Error "Cannot move '$Target' aside: $($_.Exception.Message). Close anything using it and retry."
        exit 1
    }
}

try {
    New-Item -ItemType Directory -Path $Target -Force | Out-Null
    Copy-Item -Path (Join-Path $source "*") -Destination $Target -Recurse -Force -ErrorAction Stop
    # __pycache__ from the build host is noise; the runtime regenerates it.
    Get-ChildItem -Path $Target -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
} catch {
    Write-Host "      Copy failed, rolling back..." -ForegroundColor Red
    Remove-Item -Recurse -Force $Target -ErrorAction SilentlyContinue
    if ($backup) { Move-Item -LiteralPath $backup -Destination $Target -ErrorAction SilentlyContinue }
    Write-Error "Deploy failed: $($_.Exception.Message)"
    exit 1
}

# --- Step 4: Verify the deployed copy actually runs ---
Write-Host "[4/5] Verifying deployed bundle..." -ForegroundColor Yellow

function Restore-Previous {
    param([string]$Reason)
    Write-Host "      $Reason -- rolling back..." -ForegroundColor Red
    Remove-Item -Recurse -Force $Target -ErrorAction SilentlyContinue
    if ($backup) { Move-Item -LiteralPath $backup -Destination $Target -ErrorAction SilentlyContinue }
}

$deployedPython = Join-Path $Target "python\python.exe"
# Python warnings go to stderr, and under "Stop" Windows PowerShell treats any native
# stderr line as a terminating error. Judge the probe by its exact stdout marker.
$ErrorActionPreference = "Continue"
$check = & $deployedPython -c "from mcp.server.mcpserver import MCPServer; import httpx; import asyncssh; import pypdf; print('OK')" 2>&1
$ErrorActionPreference = "Stop"
if (-not ($check -cmatch '^OK$')) {
    Restore-Previous "Dependency imports failed"
    Write-Error "Deployed bundle failed verification: $check"
    exit 1
}
Write-Host "      Imports verified with the bundled interpreter."

# The shim is what clients actually launch, so prove it works from the deployed
# path rather than trusting that it was fine at build time. Dummy credentials on
# an unroutable address: no device is contacted.
$shim = Join-Path $Target "uos-mcp-server.exe"
if (Test-Path $shim) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $shim
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.EnvironmentVariables["UOS_BASE_URL"] = "https://127.0.0.1:9"
    $psi.EnvironmentVariables["UOS_CLIENT_ID"] = "deploy-verify"
    $psi.EnvironmentVariables["UOS_CLIENT_SECRET"] = "deploy-verify"

    $proc = [System.Diagnostics.Process]::Start($psi)
    $proc.StandardInput.WriteLine('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"deploy-verify","version":"1.0"}}}')
    $proc.StandardInput.Close()
    $stdout = $proc.StandardOutput.ReadToEnd()
    $stderr = $proc.StandardError.ReadToEnd()
    if (-not $proc.WaitForExit(60000)) { $proc.Kill() }

    if ($stdout -notmatch '"serverInfo"') {
        Restore-Previous "Launcher shim did not answer MCP initialize"
        Write-Error "Shim verification failed.`nstdout: $stdout`nstderr: $stderr"
        exit 1
    }
    Write-Host "      Launcher shim answered MCP initialize."
} else {
    Write-Host "      NOTE: no uos-mcp-server.exe in this bundle. Rebuild to get the" -ForegroundColor Yellow
    Write-Host "            single-path launcher; falling back to python.exe + args." -ForegroundColor Yellow
}

# --- Step 5: Clean up ---
Write-Host "[5/5] Cleaning up..." -ForegroundColor Yellow
if ($backup) { Remove-Item -Recurse -Force $backup -ErrorAction SilentlyContinue }
if ($tempExtract) { Remove-Item -Recurse -Force $tempExtract -ErrorAction SilentlyContinue }

$finalSize = [math]::Round(((Get-ChildItem $Target -Recurse -File | Measure-Object -Property Length -Sum).Sum)/1MB, 1)
$serverVersion = $null
$versionMatch = Select-String -LiteralPath (Join-Path $Target "uos_mcp_server.py") `
    -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
if ($versionMatch) { $serverVersion = $versionMatch.Matches[0].Groups[1].Value }

Write-Host ""
Write-Host "=== Deploy complete ===" -ForegroundColor Green
Write-Host "  Location: $Target ($finalSize MB)"
if ($serverVersion) { Write-Host "  Version:  $serverVersion" }
Write-Host ""
$escaped = $Target -replace '\\', '\\'
Write-Host "MCP config for this install:"
Write-Host ""
if (Test-Path $shim) {
    Write-Host "  `"command`": `"$escaped\\uos-mcp-server.exe`""
    Write-Host ""
    Write-Host "  No `"args`" needed. Fallback form if a client rejects the exe:"
    Write-Host "    `"command`": `"$escaped\\python\\python.exe`","
    Write-Host "    `"args`": [`"-E`", `"-s`", `"-u`", `"$escaped\\uos_mcp_server.py`"]"
} else {
    Write-Host "  `"command`": `"$escaped\\python\\python.exe`","
    Write-Host "  `"args`": [`"-E`", `"-s`", `"-u`", `"$escaped\\uos_mcp_server.py`"]"
}
Write-Host ""
Write-Host "Re-enable the u-OS MCP server in your client to pick this up."
