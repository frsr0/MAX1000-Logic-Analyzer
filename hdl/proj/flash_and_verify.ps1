<#
.SYNOPSIS
  Release gate: flash the POF, then run the board checks, stopping at the first failure.

.DESCRIPTION
  1. Prints the POF SHA-256.
  2. Programs the board with quartus_pgm (JTAG cable 1) and, with
     -ExpectedChecksum, checks the programming checksum quartus_pgm reports
     (the "Programmer checksum" the README records for each image).
  3. From host\: live_rle_cut_short_probe, hw_validation codec (x CodecRuns),
     then the full hw_validation with --allow-skips (unless -SkipFull).

  Only one process may hold the FTDI/JTAG at a time.

.EXAMPLE
  .\flash_and_verify.ps1 -ExpectedChecksum 0x01DF83A3
#>
param(
    [string]$Pof = "output_files\OLS_Logic_Analyzer.pof",
    [string]$ExpectedChecksum = "",
    [int]$CodecRuns = 3,
    [switch]$SkipFull,
    [int]$CutShortIterations = 6
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$results = New-Object System.Collections.ArrayList

function Add-Result($step, $result) {
    [void]$results.Add([pscustomobject]@{ Step = $step; Result = $result })
}

function Write-Summary {
    Write-Host ""
    Write-Host "==== flash_and_verify summary ===="
    $results | Format-Table -AutoSize | Out-String | Write-Host
}

function Stop-Gate($step, $why) {
    Add-Result $step $why
    Write-Summary
    Write-Host "FAILED at: $step ($why)"
    exit 1
}

function Invoke-Step($step, $exe, $argList) {
    Write-Host ""
    Write-Host ">>> $step"
    # The exit code decides the step. When this script's output is redirected
    # (e.g. run with *>&1), PS 5.1 turns a step's stderr warnings into error
    # records that "Stop" would throw on, failing a passing step.
    $ErrorActionPreference = "Continue"
    & $exe @argList
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) {
        Stop-Gate $step "FAIL (exit $code)"
    }
    Add-Result $step "PASS"
}

# 1. POF identity ----------------------------------------------------------
if (-not (Test-Path $Pof)) {
    Stop-Gate "locate POF" "FAIL (missing $Pof)"
}
$pofPath = (Resolve-Path $Pof).Path
$hash = (Get-FileHash -Algorithm SHA256 -Path $pofPath).Hash
Write-Host "POF:     $pofPath"
Write-Host "SHA-256: $hash"
Add-Result "pof sha256" $hash

# 2. Flash -----------------------------------------------------------------
if ($env:QUARTUS_DIR) {
    $pgm = Join-Path $env:QUARTUS_DIR "quartus_pgm.exe"
} else {
    $pgm = "C:\altera_lite\25.1std\quartus\bin64\quartus_pgm.exe"
}
if (-not (Test-Path $pgm)) {
    Stop-Gate "flash" "FAIL (quartus_pgm not found at $pgm)"
}
Write-Host ""
Write-Host ">>> flash"
# PS 5.1 turns merged native stderr into error records, which "Stop" would
# throw on; relax it for this call only.
$ErrorActionPreference = "Continue"
$pgmOut = & $pgm -c 1 -m JTAG -o "P;$pofPath" 2>&1 | ForEach-Object { "$_" }
$ErrorActionPreference = "Stop"
$pgmCode = $LASTEXITCODE
$pgmOut | Write-Host
# quartus_pgm names the POF's programming checksum in Info 213011 ("Using
# programming file ... with checksum 0x01DF83A3 ..."). That is the checksum the
# README records per image; the asm report's Checksum line is a different one.
$pgmChecksum = $null
foreach ($l in $pgmOut) {
    if ($l -match "with checksum (0x[0-9A-Fa-f]+)") { $pgmChecksum = $Matches[1]; break }
}
if ($pgmCode -ne 0) {
    Stop-Gate "flash" "FAIL (exit $pgmCode)"
}
Add-Result "flash" "PASS (programmer checksum $pgmChecksum)"
if ($ExpectedChecksum -ne "") {
    if ($null -eq $pgmChecksum) {
        Stop-Gate "checksum" "FAIL (quartus_pgm printed no checksum)"
    }
    if ($pgmChecksum.ToUpper() -ne $ExpectedChecksum.ToUpper()) {
        Stop-Gate "checksum" "FAIL (flashed $pgmChecksum != expected $ExpectedChecksum)"
    }
    Add-Result "checksum" "PASS ($pgmChecksum)"
}

# 3. Board checks, run from host\ -------------------------------------------
$hostDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..\host")).Path
Push-Location $hostDir
try {
    Invoke-Step "cut-short probe" "python" @("debug/live_rle_cut_short_probe.py", "--mode", "both", "--iterations", "$CutShortIterations")
    for ($i = 1; $i -le $CodecRuns; $i++) {
        Invoke-Step "codec run $i/$CodecRuns" "python" @("-m", "app.hw_validation", "codec")
    }
    if ($SkipFull) {
        Add-Result "full suite" "SKIPPED (-SkipFull)"
    } else {
        Invoke-Step "full suite" "python" @("-m", "app.hw_validation", "--allow-skips")
    }
} finally {
    Pop-Location
}

Write-Summary
Write-Host "ALL STEPS PASSED"
exit 0
