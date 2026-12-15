param(
    [switch]$SkipFrontend,
    [switch]$SkipBackend,
    [switch]$SkipDesktopInstall,
    [switch]$Installer,
    # Check the prerequisites only: report what is missing instead of
    # installing it.
    [switch]$NoInstall,
    # Build without the FTDI D2XX DLL when this machine has none. The app
    # then needs FTDI's driver on the machine it runs on (it usually does).
    [switch]$SkipFtdiDll
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Frontend = Join-Path $Root "frontend"
$Desktop = Join-Path $Root "desktop"
$Backend = Join-Path $Root "backend"
$BackendBuild = Join-Path $Desktop "build\backend"

# What the build needs, matching CI and frontend/package.json "engines".
$PythonMin = [version]"3.10.0"
$PythonWingetId = "Python.Python.3.12"
$NodeWingetId = "OpenJS.NodeJS.LTS"
$GitWingetId = "Git.Git"
$NodeRule = "Node.js 22.22.2+, 24.15+ or 26+"

function Run-Step {
    param([string]$Label, [scriptblock]$Step)
    Write-Host "`n==> $Label" -ForegroundColor Cyan
    & $Step
}

function Update-SessionPath {
    # Pick up what an installer just added to PATH without a new terminal.
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Get-PythonVersion {
    # Windows has a "python" alias that opens the Store when Python is not
    # installed, so run it rather than only looking it up.
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) { return $null }
    try {
        $v = & python -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
    } catch { return $null }
    if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
    return [version]("$v".Trim())
}

function Get-NodeVersion {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { return $null }
    try { $v = & node --version 2>$null } catch { return $null }
    if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
    return [version]("$v".Trim().TrimStart("v"))
}

function Test-NodeVersion {
    param([version]$Version)
    if (-not $Version) { return $false }
    return ($Version.Major -eq 22 -and $Version -ge [version]"22.22.2") -or
           ($Version.Major -eq 24 -and $Version -ge [version]"24.15.0") -or
           ($Version.Major -ge 26)
}

function Install-WithWinget {
    param([string]$Id, [string]$What, [string[]]$Extra = @())
    if ($NoInstall) {
        throw "$What is missing or too old. Install it, or run without -NoInstall to have this script install it."
    }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "$What is missing or too old, and winget is not available to install it. Install $What by hand, then run this again."
    }
    Write-Host "Installing $What with winget ($Id)..." -ForegroundColor Yellow
    # On an older copy installed by winget, install upgrades it in place.
    winget install --id $Id -e --source winget --accept-source-agreements --accept-package-agreements @Extra
    if ($LASTEXITCODE -ne 0) { throw "winget could not install $What (exit code $LASTEXITCODE)." }
    Update-SessionPath
}

function Find-FtdiDll {
    # FTDI's driver puts its 64-bit D2XX DLL in System32, as ftd2xx.dll (and
    # in some packages also as ftd2xx64.dll). Only an FTDI file with a valid
    # signature counts: FTDI's own, or Microsoft's hardware publisher's on the
    # WHQL package Windows Update installs.
    $system32 = Join-Path $env:SystemRoot "System32"
    foreach ($name in @("ftd2xx64.dll", "ftd2xx.dll")) {
        $path = Join-Path $system32 $name
        if (-not (Test-Path $path)) { continue }
        $sig = Get-AuthenticodeSignature $path
        $signer = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { "" }
        $company = (Get-Item $path).VersionInfo.CompanyName
        if ($sig.Status -eq "Valid" -and
            $company -match "Future Technology Devices" -and
            $signer -match "Future Technology Devices|Microsoft Windows Hardware Compatibility Publisher") {
            return $path
        }
        Write-Warning "$path is not a validly signed FTDI file (signature $($sig.Status), signer '$signer', company '$company'); not bundling it."
    }
    return $null
}

Run-Step "Checking build prerequisites" {
    $python = Get-PythonVersion
    if (-not $python -or $python -lt $PythonMin) {
        $found = if ($python) { "found $python" } else { "not found" }
        Write-Host "Python $PythonMin or newer is needed ($found)."
        Install-WithWinget $PythonWingetId "Python" @("--scope", "user", "--override",
            "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_pip=1")
        $python = Get-PythonVersion
        if (-not $python -or $python -lt $PythonMin) {
            throw "Python $PythonMin or newer is still not the 'python' on PATH ($python). Open a new terminal, or put the new Python first on PATH, then run this again."
        }
    }
    Write-Host "Python $python"

    $node = Get-NodeVersion
    if (-not (Test-NodeVersion $node) -or -not (Get-Command npm -ErrorAction SilentlyContinue)) {
        $found = if ($node) { "found $node" } else { "not found" }
        Write-Host "$NodeRule is needed ($found)."
        Install-WithWinget $NodeWingetId "Node.js"
        $node = Get-NodeVersion
        if (-not (Test-NodeVersion $node) -or -not (Get-Command npm -ErrorAction SilentlyContinue)) {
            throw "$NodeRule is still not the 'node' on PATH ($node). Open a new terminal, or remove the older Node.js, then run this again."
        }
    }
    Write-Host "Node.js $node, npm $(& npm --version)"

    # The backend bundle records the commit it was built from (app/build_info.py).
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Host "Git is needed to record which commit the app is built from (not found)."
        Install-WithWinget $GitWingetId "Git"
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
            throw "Git is still not on PATH. Open a new terminal, then run this again."
        }
    }
    $commit = & git -C $Root rev-parse --short HEAD 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $commit) {
        Write-Warning "$Root is not a git checkout: the app will report its commit as unknown."
    } else {
        $changes = & git -C $Root status --porcelain --untracked-files=no
        $state = if ($changes) { " (with uncommitted changes)" } else { "" }
        Write-Host "Building commit $commit$state"
    }

    $requirements = Join-Path $Desktop "requirements-build.txt"
    if ($NoInstall) {
        python -c "import fastapi, httpx, uvicorn, numpy, pydantic, qrcode, mcp, serial, ftd2xx, PyInstaller"
        if ($LASTEXITCODE -ne 0) {
            throw "Python build packages are missing. Run: python -m pip install -r desktop/requirements-build.txt"
        }
    } else {
        # A no-op when everything in it is already installed.
        python -m pip install --disable-pip-version-check -r $requirements
        if ($LASTEXITCODE -ne 0) { throw "pip could not install $requirements (exit code $LASTEXITCODE)." }
    }
    Write-Host "Python build packages ready"

    if (-not $SkipBackend) {
        $dll = Find-FtdiDll
        if ($dll) {
            $version = (Get-Item $dll).VersionInfo.FileVersion
            Write-Host "FTDI D2XX DLL $version ($dll) will be bundled"
            $env:OLS_FTD2XX_DLL = $dll
        } elseif ($SkipFtdiDll) {
            Write-Warning "No FTDI D2XX DLL on this machine: building without it (-SkipFtdiDll)."
            $env:OLS_FTD2XX_DLL = ""
        } else {
            throw ("No FTDI D2XX DLL on this machine to bundle. Plug the MAX1000 in once " +
                   "(Windows Update installs FTDI's driver), or install the D2XX driver from " +
                   "https://ftdichip.com/drivers/d2xx-drivers/, then run this again. " +
                   "To build without it, pass -SkipFtdiDll.")
        }
    }
}

if (-not $SkipFrontend) {
    Run-Step "Installing frontend dependencies" {
        Push-Location $Frontend
        try {
            npm ci
            if ($LASTEXITCODE -ne 0) { throw "npm ci failed in frontend (exit code $LASTEXITCODE)." }
        } finally { Pop-Location }
    }
    Run-Step "Building frontend" {
        Push-Location $Frontend
        try {
            npm run build
            if ($LASTEXITCODE -ne 0) { throw "The frontend build failed (exit code $LASTEXITCODE)." }
        } finally { Pop-Location }
    }
}

if (-not (Test-Path (Join-Path $Frontend "dist\index.html"))) {
    throw "frontend/dist/index.html is missing. Build the frontend first."
}

if (-not $SkipBackend) {
    New-Item -ItemType Directory -Force -Path $BackendBuild | Out-Null
    Run-Step "Bundling Python backend" {
        Push-Location $Root
        try {
            python -m PyInstaller --noconfirm --clean `
                --distpath $BackendBuild `
                --workpath (Join-Path $Desktop "build\pyinstaller") `
                (Join-Path $Backend "ols_backend.spec")
            if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit code $LASTEXITCODE)." }
        } finally { Pop-Location }
    }
}

if (-not (Test-Path (Join-Path $BackendBuild "ols-backend.exe"))) {
    throw "Backend bundle is missing: $BackendBuild\ols-backend.exe"
}

if (-not $SkipDesktopInstall) {
    Run-Step "Installing desktop packaging dependencies" {
        Push-Location $Desktop
        try {
            npm ci
            if ($LASTEXITCODE -ne 0) { throw "npm ci failed in desktop (exit code $LASTEXITCODE)." }
        } finally { Pop-Location }
    }
}

Run-Step "Creating Windows package" {
    Push-Location $Desktop
    try {
        if ($Installer) { npm run dist:installer }
        else { npm run dist }
        if ($LASTEXITCODE -ne 0) { throw "electron-builder failed (exit code $LASTEXITCODE)." }
    } finally { Pop-Location }
}

Write-Host "`nPackage created under $Desktop\dist" -ForegroundColor Green
