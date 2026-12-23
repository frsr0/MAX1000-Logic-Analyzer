param(
    [switch]$NoFlash,
    [switch]$Flash,
    # Elide the MSO bit-pack capture pipeline (FAST_RAW_BUILD=true). Default is
    # the full mixed-signal build with mso_capture included.
    [switch]$RawOnly,
    # Keep the old direct PLL c4 forward instead of the DDIO clock forward.
    [switch]$LegacyClkForward,
    # Current seed under Quartus 25.1: 13 (image generation 14, 2026-12-22: a
    # divider write changes the rate of a running capture). Flashed and
    # verified. 5 of 15 seeds swept closed (13 +0.118, 11 +0.084, 4 +0.082,
    # 9 +0.082, 2 +0.029); seed 13 slow-85C setup slack sys_clk +0.632,
    # fast_clk +0.118, sdram_core_clk +0.506, 7,565 LEs (94%).
    # Before that, generation 13 used seed 3 (2026-12-22: configuration
    # registers read back from block RAM). 6 of 12 seeds swept closed (3 +0.257, 4 +0.145, 12 +0.124,
    # 8 +0.116, 2 +0.092, 11 +0.045); seed 3 slow-85C setup slack sys_clk
    # +0.605, fast_clk +0.350, sdram_core_clk +0.257, 7,566 LEs (94%).
    # Before that, generation 12 used seed 2 (image generation
    # 12, 2026-12-16: a finish clear wins over a same-cycle TX write, and
    # REG_GEN_DATA reads Finish back). 3 of 9 seeds swept closed (2 +0.068,
    # 8 +0.061, 7 +0.018); seed 2 slow-85C setup slack sys_clk +0.353,
    # fast_clk +0.085, sdram_core_clk +0.068, 7,692 LEs.
    # Before that, generation 11 used seed 4 (image generation
    # 11, 2026-12-14: a repeating Bit_Engine pattern can finish its pass before
    # stopping). 4 of 9 seeds swept closed (4, 11, 6, 8); seed 4 slow-85C setup
    # slack sys_clk +0.546, fast_clk +0.277, sdram_core_clk +0.193, 7,690 LEs.
    # Before that, generation 10 used seed 3 (image generation
    # 10, 2026-11-28: code-review fixes in spi_packet_rx, Bit_Engine,
    # capture_compressor and spi_packet_tx). 2 of 7 seeds swept closed
    # (3 +0.143, 8 +0.017); seed 3 slow-85C setup slack sys_clk +0.308,
    # fast_clk +0.143, sdram_core_clk +0.344, 7,736 LEs (96%). Seeds 2
    # (-0.007) and 5 (-0.016) were next.
    # Before that, generation 9 used seed 5 (image generation
    # 9, 2026-11-28: the level trigger compares the coherent fast_clk word in
    # level_match_cdc). 2 of 15 seeds swept closed (5 +0.108, 7 +0.037);
    # seed 5 slow-85C setup slack sys_clk +0.108, fast_clk +0.169,
    # sdram_core_clk +0.147, 7,668 LEs (95%). Seeds 8 (-0.05) and 2 (-0.046)
    # were next; most misses were on sdram_core_clk.
    # Before that, generation 8 used seed 4 (image generation
    # 8, 2026-11-28: packed analog deltas wrap modulo 4096 and REG_FLAGS bit 7
    # sweeps two packed lanes). 1 of 3 seeds swept closed; seed 4 slow-85C
    # setup slack sys_clk +0.600, fast_clk +0.174, sdram_core_clk +0.360,
    # 7,769 LEs (96%). Seeds 8 (-0.165) and 9 (-0.561) missed on fast_clk.
    # Before that, generation 7 used seed 8 (image generation
    # 7, 2026-11-27: the ADC converts back to back at 992 kS/s and REG_FLAGS
    # bits 31:24 decimate analog frames). 2 of 3 seeds swept closed (8, 9);
    # seed 8 slow-85C setup slack sys_clk +0.418, fast_clk +0.350,
    # sdram_core_clk +0.148; seed 9 +0.057. Seed 4 missed (-0.185).
    # Before that, generation 6 used seed 4 (image generation
    # 6, 2026-11-27: REG_FLAGS bit 23 drops the packed digital packets so
    # four-channel analog Live streams). 2 of 4 seeds swept closed (4, 9);
    # seed 4 slow-85C setup slack sys_clk +0.159, fast_clk +0.098,
    # sdram_core_clk +0.307; seed 9 +0.031. Seeds 8 and 2 missed.
    # Before that, generation 5 used seed 8 (image generation
    # 5, 2026-11-27: narrow mode packs 1/2/4/8 channels). Best of 14 seeds
    # swept with seed_sweep_parallel.ps1 (stopped at target); 3 closed (8, 9,
    # 4) and every seed fit at 95% LEs. Slow-85C setup slack sys_clk +0.152,
    # fast_clk +0.189, sdram_core_clk +0.312; next best seed 9 +0.133. The
    # failing seeds missed on the analog packer and live FIFO, not the new
    # narrow lane selector (+0.097 on seed 6).
    # Before that, generation 4 used seed 6 (best of seeds
    # 1-40 swept with seed_sweep_parallel.ps1 after the 2026-11-26 block-RAM
    # pass; 21 of 40 closed and every seed fit. Sweep slow-85C setup slack
    # sys_clk +0.631, fast_clk +0.395, sdram_core_clk +0.464; next best seed
    # 29 +0.348, seed 27 +0.345). The second area pass closed 19 of 55
    # (seed 24, +0.300), the first 21 of 55 (seed 55, +0.335); before them
    # only 3 of 55 closed (seed 7, +0.114) and 22 needed 505 LABs.
    # Physical synthesis combo OFF closed 5 of 20 (best +0.095) for ~45 LEs,
    # and OPTIMIZATION_TECHNIQUE AREA on the FLA changed nothing.
    # This is a dense, fitter-seed-sensitive build: at 99% occupancy every seed
    # gives a different slack mix, and some RTL changes need 505 of the 504
    # LABs, so re-sweep (seed_sweep_parallel.ps1) after any RTL or pin change.
    [int]$Seed = 13
)

# Every path below is relative to this script's folder (the wrapper and QSF are
# written into the cwd). Run from anywhere else, it used to compile a stale
# project at the repo root, so pin the cwd here. seed_sweep_parallel.ps1 runs a
# copy of this script from its own temp project folder, which this also covers.
Set-Location $PSScriptRoot

$FastRawBuild = if ($RawOnly) { 'true' } else { 'false' }
$UseDdioClkForward = if ($LegacyClkForward) { 'false' } else { 'true' }
$PhysicalSynthesisCombo = 'ON'


# Quartus install: env override, else the default install location.
# (18.1 Lite was removed from Intel's site; 25.1 Lite installs to
# C:\altera_lite\25.1std\quartus\bin64 on this machine.)
$QUARTUS_DIR = if ($env:QUARTUS_DIR) { $env:QUARTUS_DIR } else { "C:\altera_lite\25.1std\quartus\bin64" }
$QUARTUS = "$QUARTUS_DIR\quartus_sh.exe"
$PROGRAMMER = "$QUARTUS_DIR\quartus_pgm.exe"
$CSV = "pin_assignments.csv"
$WRAPPER = "OLS_Logic_Analyzer_wrapper.vhd"
$QSF = "OLS_Logic_Analyzer.qsf"
$QPF = "OLS_Logic_Analyzer.qpf"
$PROJECT = "OLS_Logic_Analyzer"

function Rename-Wrapper {
    param([string]$old, [string]$new)
    Rename-Item -Path $old -NewName $new -ErrorAction SilentlyContinue
}

# Parse pin_assignments.csv
$rows = Import-Csv $CSV
$pinMap = @{}  # baseSignal -> {pins, ios}
$ioMap = @{}   # baseSignal -> iostandard

foreach ($r in $rows) {
    $sig = $r.Signal
    $pin = $r.Pin
    $io = $r.'I/O Standard'

    # Split signal into base name and index
    if ($sig -match '^(.+?)_(\d+)$') {
        $base = $matches[1]
        $idx = [int]$matches[2]
        if (-not $pinMap.ContainsKey($base)) { $pinMap[$base] = @{} }
        $pinMap[$base][$idx] = $pin
        if ($io) { $ioMap[$base] = $io }
    } else {
        # Single-pin signal (CLK, UART_RX, etc.)
        if (-not $pinMap.ContainsKey($sig)) { $pinMap[$sig] = @{} }
        $pinMap[$sig][-1] = $pin
        if ($io) { $ioMap[$sig] = $io }
    }
}

# Build chip_pin attribute strings
$attrLines = @()
$attrLines += "    -- Quartus pin assignments"
# Declare attribute types first
$attrLines += "    attribute chip_pin : string;"
foreach ($base in ($pinMap.Keys | Sort-Object)) {
    if ($base -eq "GPIO" -or $base -eq "UART_RX" -or $base -eq "UART_TX") { continue }  # GPIO -> MKR_D + PMOD; UART pins are SPI aliases
    $pins = $pinMap[$base]
    if ($pins.Count -eq 1 -and $pins.ContainsKey(-1)) {
        $val = $pins[-1]
    } else {
        $ordered = $pins.GetEnumerator() | Sort-Object Name -Descending | ForEach-Object { $_.Value }
        $val = $ordered -join ","
    }
    $attrLines += "    attribute chip_pin of $base : signal is `"$val`";"
}
# FTDI Channel B shares the old UART-named pins: BDBUS0=SCK, BDBUS1=MOSI.
if ($pinMap.ContainsKey("UART_RX")) {
    $attrLines += "    attribute chip_pin of SPI_SCK : signal is `"$($pinMap["UART_RX"][-1])`";"
}
if ($pinMap.ContainsKey("UART_TX")) {
    $attrLines += "    attribute chip_pin of SPI_MOSI : signal is `"$($pinMap["UART_TX"][-1])`";"
}
# chip_pin lists follow the declared downto vector order (MSB first).
# MKR_D[3]/[4] must land on the physical H4/J1 pads.
$attrLines += "    attribute chip_pin of MKR_D : signal is `"G12,H13,H10,J10,K12,K11,J13,J12,L12,J2,J1,H4,H5,K10,H8`";"
$attrLines += "    attribute chip_pin of PMOD : signal is `"K1,K2,N2,N3,M1,M2,L3,M3`";"

# Build io_standard attributes (only for LED currently, but catch any with explicit standard)
$ioLines = @()
$hasIoStandard = $false
$wpuLines = @()
foreach ($base in ($ioMap.Keys | Sort-Object)) {
    $std = $ioMap[$base]
    if ($std -and $std -ne "3.3-V LVCMOS" -and $std -ne "3.3-V LVCMOS") {
        $ioLines += "    -- IO standard for $base"
        $hasIoStandard = $true
    }
}

# Build port map connections
$portMapLines = @()
$portMapLines += "        CLK => CLK,"
$portMapLines += "        SPI_CS => SPI_CS, SPI_SCK => SPI_SCK, SPI_MOSI => SPI_MOSI, SPI_MISO => SPI_MISO,"
$portMapLines += "        MKR_D => MKR_D, PMOD => PMOD, LED => LED,"
$portMapLines += "        sdram_addr => sdram_addr, sdram_ba => sdram_ba,"
$portMapLines += "        sdram_cas_n => sdram_cas_n, sdram_cke => sdram_cke,"
$portMapLines += "        sdram_cs_n => sdram_cs_n, sdram_dq => sdram_dq,"
$portMapLines += "        sdram_dqm => sdram_dqm, sdram_ras_n => sdram_ras_n,"
$portMapLines += "        sdram_we_n => sdram_we_n, sdram_clk => sdram_clk,"
$portMapLines += "        SEN_SDI => SEN_SDI, SEN_SPC => SEN_SPC,"
$portMapLines += "        SEN_CS => SEN_CS, SEN_SDO => SEN_SDO"

# Generate wrapper VHDL
$wrapperContent = @"
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;

entity OLS_Logic_Analyzer_wrapper is
port (
    CLK       : IN  STD_LOGIC;
    SPI_CS    : IN  STD_LOGIC := '1';
    SPI_SCK   : IN  STD_LOGIC := '0';
    SPI_MOSI  : IN  STD_LOGIC := '0';
    SPI_MISO  : OUT STD_LOGIC := 'Z';
    MKR_D     : INOUT STD_LOGIC_VECTOR(14 downto 0) := (others => 'Z');
    PMOD      : INOUT STD_LOGIC_VECTOR(7 downto 0) := (others => 'Z');
    sdram_addr  : OUT STD_LOGIC_VECTOR(11 downto 0);
    sdram_ba    : OUT STD_LOGIC_VECTOR(1 downto 0);
    sdram_cas_n : OUT STD_LOGIC;
    sdram_cke   : OUT STD_LOGIC;
    sdram_cs_n  : OUT STD_LOGIC;
    sdram_dq    : INOUT STD_LOGIC_VECTOR(15 downto 0);
    sdram_dqm   : OUT STD_LOGIC_VECTOR(1 downto 0);
    sdram_ras_n : OUT STD_LOGIC;
    sdram_we_n  : OUT STD_LOGIC;
    sdram_clk   : OUT STD_LOGIC;
    SEN_SDI     : INOUT STD_LOGIC;
    SEN_SPC     : INOUT STD_LOGIC;
    SEN_CS      : OUT   STD_LOGIC;
    SEN_SDO     : IN    STD_LOGIC;
    LED         : OUT STD_LOGIC_VECTOR(7 downto 0)
);
end OLS_Logic_Analyzer_wrapper;

architecture rtl of OLS_Logic_Analyzer_wrapper is
    -- Fast build: 100 MHz system clock, 200 MHz SDRAM/sample clock.
    constant FAST_SPEED : boolean := true;
    -- false = full mixed-signal build (mso_capture bit-pack pipeline included)
    constant FAST_RAW_BUILD : boolean := $FastRawBuild;
    -- true = DDIO forwarded SDRAM chip clock, false = legacy PLL c4 forward
    constant USE_DDIO_CLK_FORWARD : boolean := $UseDdioClkForward;
$($attrLines -join "`n")
$($ioLines -join "`n")
begin
    core : entity work.OLS_SDRAM_Top
    generic map (FAST_SPEED => FAST_SPEED, FAST_RAW_BUILD => FAST_RAW_BUILD, USE_DDIO_CLK_FORWARD => USE_DDIO_CLK_FORWARD)
    port map (
$($portMapLines -join "`n")
    );
end rtl;
"@

# Write wrapper
[System.IO.File]::WriteAllText(
    (Join-Path $PWD $WRAPPER),
    (($wrapperContent -replace "`r`n", "`n") + "`n"),
    [System.Text.Encoding]::ASCII
)
Write-Host "Updated $WRAPPER with pin assignments from $CSV"

# Ensure QPF exists
if (-not (Test-Path $QPF)) {
    $qpfContent = @"
# -------------------------------------------------------------------------- #
# Quartus Prime Project File
# -------------------------------------------------------------------------- #
QUARTUS_VERSION = "25.1"
DATE = "23:00:00  June 01, 2026"

# Revisions
PROJECT_REVISION = "OLS_Logic_Analyzer"
"@
    Set-Content -Path $QPF -Value $qpfContent -Encoding ASCII
}

# Generate QSF
$qsfLines = @(
    'set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files',
    'set_global_assignment -name MIN_CORE_JUNCTION_TEMP 0',
    'set_global_assignment -name MAX_CORE_JUNCTION_TEMP 85',
    'set_global_assignment -name ERROR_CHECK_FREQUENCY_DIVISOR 1',
    'set_global_assignment -name ENABLE_OCT_DONE OFF',
    'set_global_assignment -name USE_CONFIGURATION_DEVICE ON',
    'set_global_assignment -name CRC_ERROR_OPEN_DRAIN OFF',
    'set_global_assignment -name ENABLE_BOOT_SEL_PIN OFF',
    'set_global_assignment -name OUTPUT_IO_TIMING_NEAR_END_VMEAS "HALF VCCIO" -rise',
    'set_global_assignment -name OUTPUT_IO_TIMING_NEAR_END_VMEAS "HALF VCCIO" -fall',
    'set_global_assignment -name OUTPUT_IO_TIMING_FAR_END_VMEAS "HALF SIGNAL SWING" -rise',
    'set_global_assignment -name OUTPUT_IO_TIMING_FAR_END_VMEAS "HALF SIGNAL SWING" -fall',
    'set_global_assignment -name POWER_PRESET_COOLING_SOLUTION "23 MM HEAT SINK WITH 200 LFPM AIRFLOW"',
    'set_global_assignment -name POWER_BOARD_THERMAL_MODEL "NONE (CONSERVATIVE)"',
    'set_global_assignment -name LAST_QUARTUS_VERSION "25.1std.0 Lite Edition"',
    'set_global_assignment -name FAMILY "MAX 10"',
    'set_global_assignment -name DEVICE 10M08SAU169C8G',
    'set_global_assignment -name TOP_LEVEL_ENTITY OLS_Logic_Analyzer_wrapper',
    "set_global_assignment -name SEED $Seed",
    'set_global_assignment -name INTERNAL_FLASH_UPDATE_MODE "SINGLE IMAGE WITH ERAM"',
    'set_global_assignment -name OPTIMIZE_MULTI_CORNER_TIMING ON',
    '',
    '# Speed-mode fitter settings (active for 200 MHz FAST_SPEED build):',
    'set_global_assignment -name FITTER_EFFORT "STANDARD FIT"',
    '# AGGRESSIVE PERFORMANCE for the fitter-side timing push (BALANCED lost',
    '# ~1 ns on clk[1]); the per-entity AREA assignments below claw back the',
    '# synthesis area bloat in the 100 MHz command/readout domain (>1.1 ns',
    '# slack there) so the full mixed-signal build still fits.',
    'set_global_assignment -name OPTIMIZATION_MODE "BALANCED"',
    '# Physical synthesis is enabled for both profiles.  The full image now',
    '# fits after the live CDC queue and MSO packer counter were reduced, and',
    '# this is required to close the 200 MHz capture path.',
    "set_global_assignment -name PHYSICAL_SYNTHESIS_COMBO_LOGIC $PhysicalSynthesisCombo",
    'set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_DUPLICATION OFF',
    'set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_RETIMING OFF',
    '# Fast domains (200 MHz capture, 167 MHz SDRAM): keep the critical blocks',
    '# selective, but let the big FLA cone optimize for area to recover fit.',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE SPEED -entity Fast_Logic_Analyzer_SDRAM',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity SDRAM_Interface',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity SDRAM_Controller',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity OLS_Logic_Analyzer',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity OLS_SDRAM_Top',
    '# 100 MHz command/readout domain: synthesize for area.',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity OLS_Interface',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity Bit_Engine',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity LED_Controller',
    'set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA -entity ADC_Controller',
    '# Signal_Gen is instantiated only by the testbenches, never by the design,',
    '# so Quartus ignored its per-entity and per-instance OPTIMIZATION_TECHNIQUE',
    '# assignments (Warning 20014) on every compile. Dead lines removed.',
    'set_instance_assignment -name OPTIMIZATION_TECHNIQUE SPEED -to "|OLS_SDRAM_Top:core|OLS_Logic_Analyzer:SDRAM_Analyzer|Fast_Logic_Analyzer_SDRAM:Fast_Logic_Analyzer_SDRAM1"',
    '# Extra placement effort: at 99% LE the last ~20 ps of clk[2] slack is',
    '# placement noise; a 4x placement budget reliably buys it back.',
    'set_global_assignment -name PLACEMENT_EFFORT_MULTIPLIER 4',
    'set_global_assignment -name ROUTER_EFFORT_MULTIPLIER 16',
    '',
    'set_global_assignment -name VHDL_FILE ../rtl/OLS_SDRAM_Top.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/LED_Controller.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/OLS_Logic_Analyzer_SDRAM_Core.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/Fast_Logic_Analyzer_SDRAM.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/spi_protocol_pkg.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/spi_packet_rx.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/spi_packet_tx.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/OLS_Interface.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/SDRAM_Interface.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/SDRAM_Controller_Custom.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/SPI_Slave.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/rle_compressor.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/capture_compressor.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/delta_rle_compressor.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/delta_calc.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/level_match_cdc.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/analog_packer.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/digital_rle.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/mso_stream_mux.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/mso_capture.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/fast_capture_budget.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/fast_capture_elastic_buffer.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/ADC_Controller.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/Bit_Engine.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/Generic_Pattern_Trigger.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/Signal_Gen.vhd',
    'set_global_assignment -name VHDL_FILE ../rtl/SDRAM_PLL.vhd',
    'set_global_assignment -name VHDL_FILE OLS_Logic_Analyzer_wrapper.vhd',
    '',
    '# Clock constraints',
    'set_global_assignment -name SDC_FILE OLS_Logic_Analyzer.sdc',
    '',
    '# Altera Modular ADC II IP',
    'set_global_assignment -name QIP_FILE ../ip/MAX10_ADC/synthesis/MAX10_ADC.qip',
    'set_global_assignment -name SDC_FILE ../ip/MAX10_ADC/synthesis/submodules/altera_modular_adc_control.sdc',
    '',
    '# Weak pull-ups on all MKR digital inputs and sensor-bus pins',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[0]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[1]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[2]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[3]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[4]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[5]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[6]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[7]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[8]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[9]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[10]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[11]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[12]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[13]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to MKR_D[14]',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to SEN_SDI',
    'set_instance_assignment -name WEAK_PULL_UP_RESISTOR ON -to SEN_SPC'
)
[System.IO.File]::WriteAllText(
    (Join-Path $PWD $QSF),
    (($qsfLines -join "`n") + "`n"),
    [System.Text.Encoding]::ASCII
)
Write-Host "Generated $QSF with wrapper as top-level"

# Compile
Write-Host ""
Write-Host "=== Compiling ==="
if (-not (Test-Path $QUARTUS)) {
    Write-Host "ERROR: Quartus not found at $QUARTUS"
    Write-Host "Set QUARTUS_DIR to the Quartus bin64 folder or install Quartus Prime Lite 25.1"
    exit 1
}

# Always compile from a clean database. Quartus reuses db/ and incremental_db/
# from earlier compiles, and at 99% fill that changes placement: on 2026-11-23
# seed 1 built here on top of old databases closed at +0.026 ns, while the same
# seed from a clean copy (what seed_sweep_parallel.ps1 builds) closed at
# +0.047 ns with a byte-identical POF on every clean rebuild. Cleaning makes a
# sweep result exactly what this script ships.
foreach ($stale in @("db", "incremental_db")) {
    if (Test-Path $stale) { Remove-Item -Recurse -Force $stale }
}

# Compile using QSF assignments (physical synthesis enabled in QSF)
$output = & $QUARTUS --flow compile $PROJECT 2>&1
$compileOk = $LASTEXITCODE -eq 0

if ($compileOk) {
    Write-Host "Compilation: SUCCESS"
} else {
    Write-Host "Compilation: FAILED"
    Write-Host $output | Select-String -Pattern "Error"
    exit 1
}

# Require a complete, nonnegative timing summary from this compile before any
# image can be programmed.  A stale or missing report is a hard failure.
. (Join-Path $PSScriptRoot 'timing_gate.ps1')
$timingSummaryPath = Join-Path 'output_files' "$PROJECT.sta.summary"
try {
    Assert-QuartusTimingSummary -Path $timingSummaryPath
} catch {
    Write-Host "ERROR: $($_.Exception.Message)"
    exit 1
}

# A successful fit can still wire a descending vector backward. Catch that
# before programming hardware, using the fitter's actual pad assignments.
$pinReportPath = "output_files\$PROJECT.pin"
if (-not (Test-Path $pinReportPath)) {
    Write-Host "ERROR: Quartus did not produce $pinReportPath"
    exit 1
}
$pinReport = Get-Content $pinReportPath
$expectedPads = [ordered]@{
    'MKR_D[0]' = 'H8'
    'MKR_D[3]' = 'H4'
    'MKR_D[4]' = 'J1'
    'MKR_D[5]' = 'J2'
    'MKR_D[14]' = 'G12'
    'PMOD[0]' = 'M3'
    'PMOD[7]' = 'K1'
}
foreach ($signal in $expectedPads.Keys) {
    $pad = $expectedPads[$signal]
    $pattern = '^' + [regex]::Escape($signal) + '\s+:\s+' + $pad + '\s+:'
    if (-not ($pinReport | Select-String -Quiet -Pattern $pattern)) {
        Write-Host "ERROR: fitted $signal is not on physical pad $pad"
        exit 1
    }
}
Write-Host "Physical pin map: VERIFIED"

if ($Flash) {
    Write-Host ""
    Write-Host "=== Flashing ==="
    # Program the .pof (configuration flash) so the image persists across
    # power cycles. A .sof "P;" is only a volatile SRAM load on MAX 10.
    $pof = "output_files\$PROJECT.pof"
    if (Test-Path $pof) {
        $programmerOutput = & $PROGRAMMER -c 1 -m JTAG -o "P;$pof" 2>&1
        $programmerExitCode = $LASTEXITCODE
        if ($programmerExitCode -ne 0) {
            Write-Host "ERROR: Programmer failed with exit code $programmerExitCode"
            Write-Host $programmerOutput
            exit 1
        }
        $programmerOutput | Select-String "successful|Success"
        Write-Host "Flash: SUCCESS"
    } else {
        Write-Host "ERROR: $pof not found"
        exit 1
    }
}

Write-Host ""
Write-Host "Done."
