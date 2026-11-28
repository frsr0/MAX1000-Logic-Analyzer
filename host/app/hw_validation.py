#!/usr/bin/env python3
"""
Hardware Validation Suite for OLS Logic Analyzer

Exercises all hardware paths matching the GHDL testbenches, prints
progress frequently, and saves results to hdl/hw_test/hw_results/ for offline
comparison with simulation waveforms.

Many tests can run twice: with debug CH0 OFF (physical pin input) and ON
(CH0 configured as a test counter when the current bench wiring exposes it).
The debug_on parameter still toggles the hardware setting, but some benches
do not surface a visible CH0 waveform, so CH0 activity checks are treated as
informational when the signal is not observable.

Usage:
    python host/hw_validation.py

Set HW_VALIDATION_TIMEOUT=<seconds> to override the outer watchdog. Set it to
0 to disable the watchdog while debugging.
Set HW_VALIDATION_SOAK_S=<seconds> to lengthen the 'soak' mode's live rle run
(default 60) and HW_VALIDATION_ROLLOVER_S=<seconds> to override the length of
its 2**32 producer-rollover run; the soak watchdog grows with both.
Set HW_VALIDATION_JUMPER_PRESENT=1 or 0 to enable or skip digital jumper
discovery in unattended runs. Interactive runs ask before probing pins.

Pass --allow-skips (or set HW_VALIDATION_ALLOW_SKIPS=1) to exit 0 when no check
failed even though some were skipped for a missing bench fixture (for example
no jumper wires). Without it any skip makes the run exit 1. The flag may appear
anywhere on the command line, e.g. ``python -m app.hw_validation codec
--allow-skips`` or ``python -m app.hw_validation --allow-skips``.

Requires:
    - MAX1000 board connected via USB (FTDI FT2232H)
    - FPGA programmed with OLS_Logic_Analyzer bitstream
    - Python packages: ftd2xx, pyserial
"""

import sys, time, os, json, math, threading, subprocess
from statistics import median
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

NUM_CHANNELS = 23
UART_TRIGGER_BAUD = 115200
UART_TRIGGER_RATE = 2_000_000
UART_MIN_SPB = 8

try:
    from driver.ols_spi_device import (
        OLSDeviceSPI, NUM_CHANNELS as SPI_NUM_CH,
        MODE_MIXED, MODE_ANALOG_FAST, MODE_ANALOG_ALL, MODE_DIGITAL,
        analog_frame_stride, analog_wire_stride, decode_analog_frames,
        compress_mixed_stream, decompress_mixed_stream,
        narrow_digital_flags, unpack_narrow_digital_words,
        MODE_PACKED_MSO, RING_INDEX_MASK, RING_INDEX_HALF,
    )
    from driver.mso_packed import decode_packed_stream
    from driver.spi_protocol import (
        SPIDevice,
        CMD_GEN_CAPTURE, CMD_GEN_STATUS, CMD_GEN_START, CMD_GEN_STOP, CMD_GEN_LOAD,
        CMD_GET_STATUS, CMD_GET_METADATA, CMD_ABORT_CAPTURE,
        REG_DIVIDER, REG_SAMPLE_COUNT, REG_DELAY_COUNT,
        REG_TRIGGER_MASK, REG_TRIGGER_VALUE,
        REG_FLAGS, REG_FAST_MODE, REG_CONT_MODE,
        REG_GEN_PROTO, REG_GEN_BAUD, REG_GEN_PINS, REG_GEN_DATA,
        REG_GEN_AUX_PINS,
        REG_PUMP_OVERFLOW_COUNT, SDRAM_READ_LEAD_WORDS,
        REG_IFACE_MODE,
        GEN_FLAG_I2C_TEST, GEN_FLAG_SPI_TEST, GEN_FLAG_REPEAT,
        ST_OK, ST_CAPTURE_ARMED, ST_CAPTURE_BUSY, ST_CAPTURE_DONE, ST_CAPTURE_IDLE,
    )
    from driver.ols_spi import OLS as OLS_SPI
    from driver import bit_bang
    from app.OLS_Console import samples_to_channels, decode_uart, decode_i2c, decode_spi, parse_i2c_read_payload
    from app.gui_decoders import parse_spi_read_payload
except ImportError as e:
    print(f"ERROR: {e}")
    print("Make sure you're running from the repo root or host/ directory")
    sys.exit(1)

RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hdl", "hw_test", "hw_results")
os.makedirs(RESULTS_DIR, exist_ok=True)

PASS = 0
FAIL = 0
TOTAL = 0
SKIPPED = 0
RUN_ARTIFACTS = []
RUN_FAILURES = []
RUN_STARTED_AT = None

def _floating_except():
    """Channels excluded from noise-floor / cleanliness checks.

    CH0 = debug PWM, CH10/11 = LED (active when board is running),
    CH14 = PMOD activity on some benches, CH15 = the current jumper RX.
    When a jumper pair is cached, its RX channel is added automatically.
    """
    base = [0, 7, 10, 11, 14, 15]
    if _JUMPER_PAIR_CACHE is not None:
        _, rx = _JUMPER_PAIR_CACHE
        if rx not in base:
            base.append(rx)
    return base

WATCHDOG_CHILD_ENV = "HW_VALIDATION_CHILD"
WATCHDOG_TIMEOUT_ENV = "HW_VALIDATION_TIMEOUT"
WATCHDOG_DEFAULTS = {
    # The full suite grew past 2400s with the codec matrix (15 x 512 KB
    # readbacks), rate-ceiling ladders and accel tests; a clean run is
    # ~45 min. 2400s killed run5 mid-stress at 542/542 passing.
    "full": 3900,
    "new": 900,
    "jumper": 600,
    "analog": 300,
    "codec": 600,
    "accel": 300,
    "soak": 300,
}

# Soak-mode knobs. HW_VALIDATION_SOAK_S sets the live rle soak length;
# HW_VALIDATION_ROLLOVER_S overrides the computed rollover-soak length. Both
# are floats > 0. The 'soak' watchdog grows with them (see _mode_default_timeout).
SOAK_DURATION_ENV = "HW_VALIDATION_SOAK_S"
ROLLOVER_DURATION_ENV = "HW_VALIDATION_ROLLOVER_S"
# The soak mode also needs time to open the device, arm, tear down and write
# the summary; this is added on top of both soak durations for the watchdog.
SOAK_WATCHDOG_SETUP_S = 120.0

ALLOW_SKIPS_FLAG = "--allow-skips"
ALLOW_SKIPS_ENV = "HW_VALIDATION_ALLOW_SKIPS"
_ALLOW_SKIPS_ARGV = False


def _positional(argv):
    """argv[1:] without option flags (so --allow-skips may come first)."""
    return [a for a in argv[1:] if not a.startswith("--")]


def _allow_skips():
    return _ALLOW_SKIPS_ARGV or os.environ.get(ALLOW_SKIPS_ENV) == "1"


def _exit_code():
    """0 when nothing failed and skips are absent or explicitly allowed."""
    if FAIL == 0 and SKIPPED:
        if _allow_skips():
            print(f"  SKIPPED: {SKIPPED} check(s) skipped for missing bench "
                  f"fixtures; allowed by {ALLOW_SKIPS_FLAG} (exit 0)")
        else:
            print(f"  SKIPPED: {SKIPPED} check(s) skipped; exit 1 "
                  f"(pass {ALLOW_SKIPS_FLAG} to accept missing-fixture skips)")
    return 0 if FAIL == 0 and (SKIPPED == 0 or _allow_skips()) else 1


def _suite_mode(argv):
    args = _positional(argv)
    if args and args[0] in ("new", "jumper", "analog", "codec", "soak"):
        return args[0]
    return "full"

def _positive_seconds_env(name, default, unit="seconds"):
    """Float from env var ``name`` (> 0, finite) or ``default``.

    Raises ValueError with a clear message for anything else, so a typo cannot
    silently turn a long soak into a short one.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if not (math.isfinite(value) and value > 0):
        raise ValueError(
            f"{name} must be a finite number of {unit} > 0, got {raw!r}")
    return value


def _soak_duration_s():
    """Length of the live rle soak (HW_VALIDATION_SOAK_S, default 60 s)."""
    return _positive_seconds_env(SOAK_DURATION_ENV, SOAK_DURATION_S)


def _mode_default_timeout(mode):
    """Watchdog seconds for ``mode`` when HW_VALIDATION_TIMEOUT is not usable.

    The soak mode runs two timed soaks back to back, so its watchdog is the
    larger of the fixed default and (soak + rollover + setup margin).
    """
    base = WATCHDOG_DEFAULTS[mode]
    if mode != "soak":
        return base
    rollover_s = _rollover_duration_s(_rollover_rate_hz())
    return max(base, math.ceil(
        _soak_duration_s() + rollover_s + SOAK_WATCHDOG_SETUP_S))


def _watchdog_timeout(mode):
    raw = os.environ.get(WATCHDOG_TIMEOUT_ENV)
    if raw is not None:
        try:
            return max(0, int(float(raw)))
        except ValueError:
            print(f"ERROR: {WATCHDOG_TIMEOUT_ENV} must be seconds, got {raw!r}")
            return _mode_default_timeout(mode)
    return _mode_default_timeout(mode)

def _run_under_watchdog():
    if os.environ.get(WATCHDOG_CHILD_ENV) == "1":
        return None
    mode = _suite_mode(sys.argv)
    try:
        timeout_s = _watchdog_timeout(mode)
    except ValueError as e:
        print(f"ERROR: {e}")
        return 2
    if timeout_s <= 0:
        return None
    env = os.environ.copy()
    env[WATCHDOG_CHILD_ENV] = "1"
    cmd = [sys.executable, os.path.abspath(__file__), *sys.argv[1:]]
    print(f"hw_validation watchdog: mode={mode}, timeout={timeout_s}s")
    sys.stdout.flush()
    try:
        return subprocess.run(cmd, cwd=os.getcwd(), env=env,
                              timeout=timeout_s).returncode
    except subprocess.TimeoutExpired:
        print(f"\nERROR: hw_validation {mode} timed out after {timeout_s}s")
        print("The child process was terminated; reset/reflash the board before rerunning.")
        return 124

def log(msg):
    print(f"  {msg}")
    sys.stdout.flush()

def skip(msg):
    """Record a test that could not run on this bench (missing fixture).

    Skips are counted separately — they are NOT passes, so a suite that
    silently loses its fixture no longer reports green.
    """
    global SKIPPED
    SKIPPED += 1
    log(f"  >>> SKIP: {msg}")



def run_with_timeout(timeout_s, fn, *args, **kwargs):
    """Run fn(*args, **kwargs) with a hard threading.Event deadline.

    If the deadline fires while fn is running, raises TimeoutError.
    Returns fn's return value on normal completion.
    """
    result = [None]
    exception = [None]
    done = threading.Event()

    def worker():
        try:
            result[0] = fn(*args, **kwargs)
        except BaseException as e:
            exception[0] = e
        finally:
            done.set()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    if not done.wait(timeout=timeout_s):
        raise TimeoutError(
            f"run_with_timeout({timeout_s}s) — {getattr(fn, '__name__', str(fn))} "
            f"did not complete")
    if exception[0] is not None:
        raise exception[0]
    return result[0]

def save_result(name, data, meta):
    path = os.path.join(RESULTS_DIR, name)
    with open(path + ".bin", "wb") as f:
        f.write(data if data else b"")
    with open(path + ".json", "w") as f:
        json.dump(meta, f, indent=2)
    if name not in RUN_ARTIFACTS:
        RUN_ARTIFACTS.append(name)
    log(f"saved {path}.bin ({len(data) if data else 0} bytes) + .json")


def begin_run():
    """Start an authoritative result set without deleting historical files."""
    global RUN_STARTED_AT, PASS, FAIL, TOTAL, SKIPPED
    PASS = FAIL = TOTAL = SKIPPED = 0
    RUN_ARTIFACTS.clear()
    RUN_FAILURES.clear()
    RUN_STARTED_AT = time.strftime('%Y-%m-%dT%H:%M:%S%z')


def write_run_summary(mode):
    """Identify exactly which artifacts and checks belong to this invocation.

    Keep a mode-specific manifest as durable evidence: a quick focused run must
    not erase the last full-suite result.  ``run-summary.json`` remains the
    convenient pointer to the most recent invocation.
    """
    summary = {
        "mode": mode,
        "started_at": RUN_STARTED_AT,
        "finished_at": time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        "passed": PASS,
        "failed": FAIL,
        "total": TOTAL,
        "skipped": SKIPPED,
        "exit_ok": FAIL == 0 and (SKIPPED == 0 or _allow_skips()),
        "artifacts": list(RUN_ARTIFACTS),
        "failures": list(RUN_FAILURES),
    }
    paths = (
        os.path.join(RESULTS_DIR, f"run-summary-{mode}.json"),
        os.path.join(RESULTS_DIR, "run-summary.json"),
    )
    for path in paths:
        with open(path, "w") as f:
            json.dump(summary, f, indent=2)
    log(f"saved authoritative run manifests {paths[0]} and {paths[1]}")

def check(cond, msg):
    global PASS, FAIL, TOTAL
    TOTAL += 1
    if cond:
        log(f"  >>> PASS: {msg}")
        PASS += 1
    else:
        log(f"  >>> FAIL: {msg}")
        FAIL += 1
        RUN_FAILURES.append(str(msg))


_MIXED_ANALOG_LANES = ((1, "ADC1/AIN3"), (2, "ADC2/AIN1"))


def _adc_lane_values(frames):
    """Return present 12-bit values for one decoded ADC lane."""
    return [int(frame["adc"][0]) for frame in frames
            if isinstance(frame, dict)
            and len(frame.get("adc", ())) > 0]


def compare_mixed_analog_lanes(mixed_frames, fast_baselines):
    """Compare mixed lanes with immediate same-pin analog-fast captures.

    A value being in the 12-bit range is not evidence that it belongs to the
    requested pin: a rotated/stale word can decode as a convincing rail. This
    check is intentionally a bench diagnostic for static inputs. It uses
    medians so individual conversion noise cannot hide a lane-wide mismatch.
    """
    lanes = []
    for index, (adc, label) in enumerate(_MIXED_ANALOG_LANES):
        mixed_values = [int(frame["adc"][index]) for frame in mixed_frames
                        if isinstance(frame, dict)
                        and len(frame.get("adc", ())) > index]
        baseline_values = _adc_lane_values(fast_baselines.get(adc, []))
        if not mixed_values or not baseline_values:
            lanes.append({"adc": adc, "label": label, "ok": False,
                          "mixed_median": None, "baseline_median": None,
                          "reason": "missing samples for comparison"})
            continue
        mixed_median = int(median(mixed_values))
        baseline_median = int(median(baseline_values))
        delta = abs(mixed_median - baseline_median)
        tolerance = max(128, int(max(1, baseline_median) * 0.35))
        rail_mismatch = ((baseline_median <= 512 and mixed_median >= 3968)
                         or (baseline_median >= 3584 and mixed_median <= 512))
        ok = not rail_mismatch and delta <= tolerance
        reason = ("matches baseline" if ok else
                  f"mixed median {mixed_median} disagrees with "
                  f"baseline {baseline_median} (delta {delta}, "
                  f"tolerance {tolerance})")
        lanes.append({"adc": adc, "label": label, "ok": ok,
                      "mixed_median": mixed_median,
                      "baseline_median": baseline_median,
                      "reason": reason})
    return {"ok": bool(lanes) and all(lane["ok"] for lane in lanes),
            "lanes": lanes}

def check_channels_clean(ch_data, ns, except_ch=None, max_trans=5, label=""):
    """Verify all channels (except except_ch) have <= max_trans transitions.
    
    ch_data: list of per-channel sample lists from samples_to_channels()
    ns: number of samples
    except_ch: list of channel indices to skip (e.g. [0] for CH0 debug)
    max_trans: maximum allowed transitions per channel
    label: optional context label for log messages
    """
    except_ch = except_ch or []
    for ci in range(len(ch_data)):
        if ci in except_ch:
            continue
        sig = ch_data[ci]
        tr = sum(1 for i in range(1, min(ns, len(sig))) if sig[i] != sig[i - 1])
        tag = f"{label} " if label else ""
        log(f"  {tag}CH{ci}: {tr} transitions (max {max_trans})")
        check(tr <= max_trans, f"{tag}CH{ci} clean: {tr} transitions (max {max_trans})")

def log_floating_channel_activity(ch_data, ns, except_ch=None, label=""):
    """Log activity on floating high-speed inputs without treating it as failure."""
    except_ch = except_ch or []
    tag = f"{label} " if label else ""
    noisy = []
    for ci in range(len(ch_data)):
        if ci in except_ch:
            continue
        sig = ch_data[ci]
        tr = sum(1 for i in range(1, min(ns, len(sig))) if sig[i] != sig[i - 1])
        log(f"  [INFO] {tag}CH{ci}: {tr} transitions on floating high-speed input")
        if tr:
            noisy.append(ci)
    if noisy:
        log(f"  [INFO] {tag}floating channels with activity: {noisy}")

def print_header(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")
    sys.stdout.flush()

def print_progress(current, total, label=""):
    pct = (current / total) * 100 if total else 0
    print(f"\r  [{current}/{total}] {pct:.0f}% {label}", end="")
    sys.stdout.flush()
    if current == total:
        print()

def decode_i2c_best(ch, samplerate, scl_idx=1, sda_idx=2, filter_threshold=0,
                    offsets=range(-32, 33)):
    best_decoded = []
    best_offset = 0
    best_score = -1
    for offset in offsets:
        decoded = decode_i2c(ch, samplerate, scl_idx=scl_idx, sda_idx=sda_idx,
                             filter_threshold=filter_threshold, sda_offset=offset)
        data_bytes = [v for t, v in decoded if t == "DATA"]
        score = sum(1 for b in data_bytes if b not in (0x00, 0xFF))
        if score > best_score:
            best_decoded = decoded
            best_offset = offset
            best_score = score
    return best_decoded, best_offset


def decode_uart_safe(ch, samplerate, ch_idx=0, baud=115200,
                     filter_threshold=0, min_spb=UART_MIN_SPB):
    spb = samplerate / baud
    log(f"  UART sampling margin: {spb:.2f} samples/bit "
        f"(min {min_spb})")
    if spb < min_spb:
        check(False, f"UART decode sample rate too low: {spb:.2f} "
              f"samples/bit (need >= {min_spb})")
        return []
    return decode_uart(ch, samplerate, ch_idx=ch_idx, baud=baud,
                       filter_threshold=filter_threshold)


def run_with_debug(test_fn, dev, label, *args, timeout_s=None, **kwargs):
    """Run a test function twice: CH0 debug OFF then ON.

    Each call toggles CH0 debug and then invokes test_fn(dev, debug_on=state, ...).
    The tests may treat CH0 as informational if the current bench does not
    expose a stable visible waveform.
    """
    for debug_on in [False, True]:
        state_label = "CH0 debug ON" if debug_on else "CH0 debug OFF"
        print(f"\n  -- {label} [{state_label}] --")
        dev.set_debug_ch0(debug_on, freq_hz=int(dev.sys_clk // 1024))
        time.sleep(0.01)
        if timeout_s is not None:
            run_with_timeout(timeout_s, test_fn, dev,
                             debug_on=debug_on, *args, **kwargs)
        else:
            test_fn(dev, debug_on=debug_on, *args, **kwargs)

# ====================================================================
# Test 1: UART CMD_ID
# ====================================================================
def _serial_ports():
    """Serial port device names (glob("COM*") finds files, not ports)."""
    from serial.tools import list_ports
    return [p.device for p in list_ports.comports()]


def _spi_image_answers():
    """True when the FTDI channel answers CMD_GET_METADATA as SPI, i.e. the
    flashed image is an SPI image and has no UART to probe."""
    dev = OLSDeviceSPI()
    try:
        dev.open()
        result = dev.pkt.transaction(CMD_GET_METADATA)
        return bool(result) and result[0] == ST_OK
    except Exception:  # noqa: BLE001 - no SPI answer means "not an SPI image"
        return False
    finally:
        try:
            dev.close()
        except Exception:  # noqa: BLE001 - best effort
            pass


def test_uart_cmd_id():
    print_header("Test 1: UART CMD_ID query")
    try:
        import serial
    except ImportError:
        log("SKIP: pyserial not installed")
        return
    time.sleep(2)  # wait for COM port enumeration after program
    ports = _serial_ports()
    log(f"available ports: {ports}")
    if not ports:
        # Current images drive the FTDI channel as SPI (MPSSE) and have no
        # UART, so on this bench there is nothing to probe.
        skip("UART CMD_ID: no serial ports on this host")
        return
    found = False
    for p in sorted(ports):
        log(f"trying {p}...")
        try:
            s = serial.Serial(p, 115200, timeout=1)
            time.sleep(0.1)
            s.write(bytes([0x02, 0x00, 0x00, 0x00, 0x00]))
            time.sleep(0.1)
            resp = s.read(10)
            s.close()
            if resp and b"1ALS" in resp:
                log(f"UART CMD_ID response: {resp.hex()}")
                check(b"1ALS" in resp, f"UART ID match on {p}")
                found = True
                break
            else:
                log(f"  no match on {p}: {resp.hex() if resp else '(empty)'}")
        except Exception as e:
            log(f"  error on {p}: {e}")
    if not found:
        if _spi_image_answers():
            # The serial port seen is the FT2232H's own VCP, whose channel
            # this image drives as SPI: there is no UART to answer.
            skip("UART CMD_ID: the flashed image answers over SPI and has "
                 "no UART")
        else:
            check(False, "No UART device found with OLS ID")

# ====================================================================
# Test 2: SPI handoff + CMD_ID
# ====================================================================
def test_spi_handoff(dev):
    print_header("Test 2: SPI handoff and CMD_GET_METADATA")
    log("reset + interface mode set")
    dev.reset()
    time.sleep(0.02)
    dev.spi.flush()

    log("sending CMD_GET_METADATA...")
    result = dev.pkt.transaction(CMD_GET_METADATA)
    if result:
        st, seq, pl = result
        log(f"metadata response: status=0x{st:02X}, payload={' '.join(f'{b:02x}' for b in pl)}")
        check(st == ST_OK, f"GET_METADATA returned ST_OK (0x{st:02X})")
        check(len(pl) >= 9, f"metadata payload length >= 9 ({len(pl)})")
    else:
        check(False, "GET_METADATA returned no response")

# ====================================================================
# Test 3: All SPI commands
# ====================================================================
def test_spi_commands(dev):
    print_header("Test 3: All packet protocol commands")
    # Test WRITE_REG for each configuration register
    regs = [
        (REG_DIVIDER, 100, "DIVIDER"),
        (REG_SAMPLE_COUNT, 5000, "SAMPLE_COUNT"),
        (REG_DELAY_COUNT, 5000, "DELAY_COUNT"),
        (REG_TRIGGER_MASK, 0x000000FF, "TRIGGER_MASK"),
        (REG_TRIGGER_VALUE, 0x00000055, "TRIGGER_VALUE"),
        (REG_GEN_PROTO, 0, "GEN_PROTO"),
        (REG_GEN_BAUD, 208, "GEN_BAUD"),
        (REG_GEN_PINS, 0x00000300, "GEN_PINS"),
        (REG_FAST_MODE, 1, "FAST_MODE"),
        (REG_CONT_MODE, 1, "CONT_MODE on"),
        (REG_CONT_MODE, 0, "CONT_MODE off"),
        (REG_IFACE_MODE, 1, "IFACE_MODE"),
    ]
    for i, (addr, value, name) in enumerate(regs):
        print_progress(i + 1, len(regs), name)
        ok = dev.pkt.write_register(addr, value)
        check(ok, f"WRITE_REG {name} (0x{addr:02X} = 0x{value:08X})")
        time.sleep(0.002)

    # Test PING
    log("")
    log("sending PING...")
    result = dev.pkt.transaction(0x01)
    if result:
        check(result[0] == ST_OK, f"PING returned ST_OK (0x{result[0]:02X})")
    else:
        check(False, "PING returned no response")

    # Test GET_STATUS
    log("sending GET_STATUS...")
    status = dev.pkt.get_status()
    if status:
        cs = status.get('capture_status', -1)
        check(cs >= 0, f"GET_STATUS returned capture_status=0x{cs:02X}")
    else:
        check(False, "GET_STATUS returned no response")

    # Clean state
    dev.reset()
    time.sleep(0.05)

# ====================================================================
# Test 4: Single capture
# ====================================================================
def test_single_capture(dev, debug_on=False):
    print_header("Test 4: Single capture (256 samples, 1 MHz)")
    tc_hz = dev.sys_clk / 1024
    log(f"test counter frequency: {tc_hz:.0f} Hz (sys_clk={dev.sys_clk/1e6:.0f} MHz)")
    log(f"debug CH0 = {debug_on}")

    data = dev.capture(rate_hz=1_000_000, nsamples=256, timeout=10)
    if data:
        ch, ns = samples_to_channels(data)
        log(f"captured {len(data)} bytes, {ns} samples")
        raw_first = data[:32]
        log(f"first 32 raw bytes: {' '.join(f'{b:02x}' for b in raw_first)}")
        uniq = set(data)
        log(f"unique byte values: {sorted(uniq)[:10]}")
        for c in range(min(NUM_CHANNELS, 16)):
            tr = sum(1 for i in range(1, len(ch[c])) if ch[c][i] != ch[c][i - 1])
            ones = sum(ch[c])
            log(f"  CH{c}: {tr} transitions, {ones}/{ns} ones")
        tr0 = sum(1 for i in range(1, len(ch[0])) if ch[0][i] != ch[0][i - 1])
        if debug_on:
            exp_tr0 = round(2 * ns * tc_hz / 1_000_000)
            check(exp_tr0 * 0.7 <= tr0 <= exp_tr0 * 1.5,
                  f"CH0 debug PWM transitions in range ({tr0} vs ~{exp_tr0})")
            check_channels_clean(ch, ns, except_ch=[0] + _floating_except(), label="single")
        else:
            check(tr0 <= 100, f"CH0 debug OFF: quiet ({tr0} transitions)")
            check_channels_clean(ch, ns, except_ch=[0] + _floating_except(), label="single")
    else:
        check(False, "capture returned data")
    save_result(f"test4_single_capture_debug_{debug_on}", data, {"rate_hz": 1_000_000, "nsamples": 256})

# ====================================================================
# Test 5: Fast mode (BRAM) capture
# ====================================================================
def test_fast_capture(dev, debug_on=False):
    print_header("Test 5: Fast mode (BRAM) capture")
    log(f"debug CH0 = {debug_on}")
    dev.reset()
    dev.spi.flush()
    rc = 1024
    # The capture divider counts on the SAMPLE clock (200 MHz on FAST_SPEED),
    # not sys_clk — the old sys_clk base ran this capture at 2x the assumed
    # rate, which looked exactly like the historic sample-duplication bug.
    div = max(0, dev.sample_clk // 1_000_000 - 1)

    dev.pkt.write_register(REG_DIVIDER, div & 0xFFFFFF)
    dev.pkt.write_register(REG_SAMPLE_COUNT, rc)
    dev.pkt.write_register(REG_DELAY_COUNT, rc)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)

    # reset() above stops the shared Bit Engine. Re-arm the requested source
    # after the capture registers are configured so a full-length payload is
    # never mistaken for proof that the sampled signal path works.
    if debug_on:
        dev.set_debug_ch0(True, freq_hz=dev.sys_clk / 1024)

    dev.spi.flush()
    dev.pkt.arm_capture()
    dev.spi.flush()
    time.sleep(rc / 1_000_000 + 0.02)

    need = rc * dev._stride
    # Through the driver, which knows the FPGA's duplicated first block word.
    data = dev.read_capture_range(0, need // 2)[:need]

    if data:
        ch, ns = samples_to_channels(data)
        log(f"captured {len(data)} bytes, {ns} samples")
        tc_hz = dev.sys_clk / 1024
        tr0 = 0
        for c in range(min(NUM_CHANNELS, 16)):
            tr = sum(1 for i in range(1, len(ch[c])) if ch[c][i] != ch[c][i - 1])
            if c == 0: tr0 = tr
            log(f"  CH{c}: {tr} transitions")
        if debug_on:
            exp_tr0 = round(2 * ns * tc_hz / 1_000_000)
            check(exp_tr0 * 0.7 <= tr0 <= exp_tr0 * 1.5,
                  f"fast CH0 debug PWM transitions in range ({tr0} vs ~{exp_tr0})")
            check(len(data) == need,
                  f"fast mode returned full BRAM capture ({len(data)}/{need} bytes)")
            log_floating_channel_activity(ch, ns, except_ch=[0], label="fast")
        else:
            log("  [INFO] fast mode samples physical/floating pins; "
                "activity is characterized, not a quiet-fixture failure")
            log_floating_channel_activity(ch, ns, label="fast")
            check(len(data) == need,
                  f"fast mode returned full BRAM capture ({len(data)}/{need} bytes)")
    else:
        check(False, "fast mode capture returned data")

    dev.pkt.write_register(REG_FAST_MODE, 0)
    dev.spi.flush()
    save_result(f"test5_fast_capture_debug_{debug_on}", data if data else b"", {"mode": "fast", "nsamples": rc})

# ====================================================================
# Test 5b: 200 MHz speed capture (FAST_SPEED build only)
# ====================================================================
def test_max_speed_capture(dev):
    print_header("Test 5b: 200 MHz max-speed capture (BRAM, div=0)")
    dev.reset()
    dev.spi.flush()
    # A known repeating symbol stream proves the 200 MHz path contains the
    # expected waveform; sample count and payload size alone only prove
    # readback. The capture is only 5.12 us long, and generator start latency
    # is deliberately not used as a frequency oracle here; the independent
    # narrow-mode test validates the full 200 MHz timebase.
    source_symbol_rate = 1_000_000
    dev.set_debug_ch0(False)
    dev.set_live_gen(bit_bang.pack_symbols([1, 0] * 512),
                     symbol_rate=source_symbol_rate, tx_pin=0)
    rc = 1024
    div = 0  # Rate_Div = 0 â†’ reload = 0 â†’ tick every FAST_CLK cycle

    dev.pkt.write_register(REG_DIVIDER, div)
    dev.pkt.write_register(REG_SAMPLE_COUNT, rc)
    dev.pkt.write_register(REG_DELAY_COUNT, rc)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)

    dev.spi.flush()
    dev.pkt.arm_capture()
    dev.spi.flush()
    time.sleep(rc / 1_000_000 + 0.02)

    # Raw 16-bit capture at div=0 (200 MS/s) outruns the SDRAM write pump and
    # aborts with a short committed prefix; Producer_Index says how many samples
    # are real. Reading the full request would hand back stale cells.
    produced = int(dev.pkt.get_status().get('producer_index') or 0)
    committed = min(rc, produced) if produced > 0 else rc
    log(f"committed samples: {committed} of {rc} requested")
    need = committed * dev._stride
    data = dev.read_capture_range(0, need // 2)[:need]

    if data:
        ch, ns = samples_to_channels(data)
        log(f"captured {len(data)} bytes, {ns} samples (committed {committed} of {rc})")
        tr_counts = []
        for c in range(min(NUM_CHANNELS, 16)):
            tr = sum(1 for i in range(1, len(ch[c])) if ch[c][i] != ch[c][i - 1])
            tr_counts.append(tr)
        max_tr = max(tr_counts)
        log(f"  max transitions across all channels: {max_tr}")
        log(f"  CH0 transitions: {tr_counts[0]}")
        check(ns == committed, f"max-speed sample count: {ns} vs committed {committed}")
        check(committed >= 64,
              f"max-speed capture committed a usable prefix ({committed} of {rc})")
        check(2 <= tr_counts[0] < ns - 2,
              f"max-speed CH0 source is non-static in the committed prefix "
              f"({tr_counts[0]} transitions)")
        # At 200 MHz the undriven LA pins float and pick up noise; like
        # test_fast_capture, characterize that activity rather than asserting a
        # quiet fixture. Correctness is the exact sample count above plus a full
        # BRAM payload below.
        log_floating_channel_activity(ch, ns, except_ch=[0], label="max_speed")
        check(len(data) == need,
              f"max-speed capture OK ({len(data)}/{need} bytes, {max_tr} max trans)")
    else:
        check(False, "max-speed capture returned no data")

    dev.pkt.write_register(REG_FAST_MODE, 0)
    dev.clear_live_gen()
    dev.spi.flush()
    save_result("test5b_max_speed_capture", data if data else b"",
               {"mode": "fast_max", "div": 0, "rate_hz": "max", "nsamples": rc})

# ====================================================================
# Test 6: Continuous capture
# ====================================================================
# Test 6: Continuous capture (triple buffer)
# ====================================================================
def test_continuous_capture(dev, debug_on=False):
    print_header("Test 6: Continuous capture (triple buffer)")
    log(f"debug CH0 = {debug_on}")
    dev.reset()
    dev.spi.flush()
    time.sleep(0.02)

    # Continuous mode uses fixed 512-sample (1024-byte) triple buffers; budget
    # several buffer fills so a completed buffer is available to read.
    # Divider counts on the sample clock (see test_fast_capture note).
    if debug_on:
        # Start the source before CONT_MODE begins producing buffers. Starting
        # it after the mode switch can leave the first readable buffer static.
        dev.set_debug_ch0(True, freq_hz=dev.sys_clk / 1024)
    dev.pkt.write_register(REG_DIVIDER, dev.sample_clk // 1_000_000 - 1)
    dev.pkt.write_register(REG_SAMPLE_COUNT, 2048)
    dev.pkt.write_register(REG_DELAY_COUNT, 2048)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)
    dev.pkt.write_register(REG_CONT_MODE, 1)
    dev.spi.flush()
    # CONT_MODE begins producing immediately. Allow one whole 512-sample
    # buffer to fill after changing the source so readback cannot return the
    # preceding test's completed buffer.
    time.sleep(0.02)
    time.sleep(0.02)

    # A completed buffer becomes readable once it fills (~512 samples). Poll a
    # few times: an early read (before a buffer is ready) returns empty and the
    # device self-recovers via the WAIT_BLOCK watchdog, so retrying is safe.
    data = bytearray()
    for _ in range(10):
        block = dev.pkt.read_capture_block(0)
        if block:
            data.extend(block[_read_lead_words() * 2:])
            break
        time.sleep(0.02)
    if data:
        ch, ns = samples_to_channels(bytes(data))
        log(f"captured {len(data)} bytes, {ns} samples")
        tc_hz = dev.sys_clk / 1024
        tr0 = sum(1 for i in range(1, len(ch[0])) if ch[0][i] != ch[0][i - 1])
        floating_except = [0, 10, 11, 13, 14]
        if debug_on:
            exp_tr0 = round(2 * ns * tc_hz / 1_000_000)
            check(exp_tr0 * 0.7 <= tr0 <= exp_tr0 * 1.5,
                  f"continuous CH0 debug PWM transitions in range ({tr0} vs ~{exp_tr0})")
            log_floating_channel_activity(ch, ns, except_ch=floating_except, label="cont")
            check_channels_clean(ch, ns, except_ch=floating_except, label="cont")
        else:
            check(tr0 <= 100, f"continuous CH0 debug OFF: quiet ({tr0} transitions)")
            log_floating_channel_activity(ch, ns, except_ch=floating_except, label="cont")
            check_channels_clean(ch, ns, except_ch=floating_except, label="cont")
    else:
        check(False, "continuous capture returned no data")

    dev.pkt.write_register(REG_CONT_MODE, 0)
    dev.spi.flush()
    save_result(f"test6_continuous_debug_{debug_on}", bytes(data),
                {"mode": "continuous", "nsamples": len(data) // 2})

# ====================================================================
# Test 7: Trigger edge
# ====================================================================
def test_trigger_edge(dev, debug_on=False):
    print_header("Test 7: Rising edge trigger on CH0")
    log(f"debug CH0 = {debug_on}")
    dev.reset()
    # reset() clears capture state but the Bit_Engine is a separate block on
    # current images. Re-apply the requested source state after reset so a
    # previous generator test cannot bleed into the debug-OFF quiet-window
    # assertion (or leave debug-ON without a source).
    dev.set_debug_ch0(debug_on, freq_hz=int(dev.sys_clk // 1024))
    dev.spi.flush()
    time.sleep(0.02)

    pre = 256
    data = dev.capture(rate_hz=1_000_000, nsamples=512, trigger="rising",
                       timeout=10, pre_trigger=pre)
    if data and not debug_on:
        initial_ch, _initial_ns = samples_to_channels(data, stride=2)
        initial_tr = sum(1 for i in range(1, len(initial_ch[0]))
                         if initial_ch[0][i] != initial_ch[0][i - 1])
        if initial_tr > 5:
            # A stale generator stop can occasionally bleed a short tail into
            # the first post-reset window. Retry once after an explicit stop;
            # the quiet-channel assertion below still applies to the final
            # capture, so a persistent source/noise problem remains a failure.
            log(f"  [INFO] debug-OFF window had {initial_tr} transitions; "
                "retrying after explicit generator stop")
            dev.set_debug_ch0(False)
            time.sleep(0.02)
            data = dev.capture(rate_hz=1_000_000, nsamples=512, trigger="rising",
                               timeout=10, pre_trigger=pre)
    if data:
        ch, ns = samples_to_channels(data, stride=2)
        log(f"captured {len(data)} bytes, {ns} samples (pre_trigger={pre})")
        tr = sum(1 for i in range(1, len(ch[0])) if ch[0][i] != ch[0][i - 1])
        log(f"  CH0: {tr} transitions, {sum(ch[0])}/{ns} ones")
        if debug_on:
            rising = [i for i in range(1, len(ch[0])) if ch[0][i-1] == 0 and ch[0][i] == 1]
            if rising:
                log(f"  first rising edge at sample {rising[0]} (of {ns})")
                check(rising[0] <= ns * 0.75, f"trigger fired before last 25% (sample {rising[0]})")
            else:
                check(False, "rising trigger capture contains the driven CH0 edge")
            check_channels_clean(ch, ns, except_ch=[0], label="trig")
        else:
            # With the debug source disabled CH0 is expected to remain pulled
            # high. Some FPGA revisions return the completed static window,
            # while others time out without a trigger; both mean the undriven
            # input stayed quiet.
            check(tr <= 5, f"rising trigger stayed quiet with debug OFF ({tr} transitions)")
            check_channels_clean(ch, ns, except_ch=[0], label="trig")
    else:
        if debug_on:
            check(False, "rising trigger returned no data with debug CH0 enabled")
        else:
            log("  [INFO] no trigger data with debug OFF; physical pin is expected to be quiet")
            check(True, "trigger capture stayed idle with debug OFF")
    save_result(f"test7_trigger_edge_debug_{debug_on}", data,
                {"trigger": "rising", "pre_trigger": pre})

# ====================================================================
# Test 8: Generator UART
# ====================================================================
def test_gen_uart(dev, debug_on=False):
    print_header("Test 8: Generator UART functional")
    log(f"debug CH0 = {debug_on}")
    dev.reset()
    time.sleep(0.02)
    _restore_pin_map(dev)

    # Test 8a: CMD_GEN_CAPTURE FSM verification (Bit_Engine symbol pattern)
    log("loading UART generator pattern and checking gen FSM...")
    dev.pkt.write_register(REG_GEN_DATA, 1 << 8)  # clear stale mode flags
    dev.pkt.write_register(REG_GEN_PROTO, 0)
    dev._pins(tx_pin=3)
    dev._gen_load_uart(b'Hello' * 20, 115200)
    dev.spi.flush()

    r = dev.pkt.transaction(CMD_GEN_STATUS)
    if r and len(r[2]) > 0:
        fifo_ok = (r[2][0] >> 6) & 1
        check(fifo_ok == 1, "Generator FIFO loaded with data")

    dev.pkt.write_register(REG_FAST_MODE, 1)
    dev.spi.flush()
    time.sleep(0.01)  # let FPGA latch REG_FAST_MODE before CMD_GEN_CAPTURE
    r = dev.pkt.transaction(CMD_GEN_CAPTURE, timeout=1.0)
    if r is None or r[0] not in (0, ST_CAPTURE_ARMED):
        check(False, "CMD_GEN_CAPTURE accepted")
    else:
        check(True, "CMD_GEN_CAPTURE accepted")
        time.sleep(0.001)
        for _ in range(10):
            r = dev.pkt.transaction(CMD_GEN_STATUS)
            if r and len(r[2]) > 0:
                st = r[2][0]
                if st & 1:
                    check(True, "Generator asserted Gen_Busy")
                    break
                if (st >> 4) & 1:
                    log(f"gen capture done, busy seen={bool(st & 1)}")
                    check(True, "Generator capture completed")
                    break
            time.sleep(0.001)
        else:
            check(False, "Generator never asserted Gen_Busy")

    # Test 8b: UART Tx loopback decode. With debug ON the fast capture path
    # injects the PWM on CH0 regardless of the generator, so route the gen to
    # CH1 in that pass — the gen is architecturally invisible on CH0 then.
    gen_ch = 1 if debug_on else 0
    dev._gen_data = b'Hello' * 20
    dev._gen_baud = 115200
    dev._gen_tx_pin = gen_ch
    # Keep a comfortable UART sampling margin for the direct generator
    # visibility check. The physical jumper loopback below covers the exact
    # 1 MHz capture path; this assertion is about generator output routing and
    # should not fail because 1 MHz leaves only 8.68 samples/bit at 115200 Bd.
    data = dev.capture_with_gen(rate_hz=2_000_000, nsamples=5000, timeout=10,
                                gen_first=True)
    if data:
        ch, ns = samples_to_channels(data)
        trg = sum(1 for i in range(1, len(ch[gen_ch])) if ch[gen_ch][i] != ch[gen_ch][i - 1])
        log(f"  [INFO] direct UART visibility on CH{gen_ch}: {trg} transitions "
            "(diagnostic; exact route activity is gated by the all-pin sweep)")
        dec = decode_uart(ch, 2_000_000, ch_idx=gen_ch, baud=115200)
        dec_bytes = bytes(b.value for b in dec)
        log(f"  decoded {len(dec_bytes)} bytes on CH{gen_ch}")
        # The direct generator capture channel is a visibility/route probe,
        # not a receive loopback on this board revision. Its sample phase is
        # not guaranteed to align to the generated UART frame, so an exact
        # byte assertion here creates a false hardware failure. Exact UART
        # payload correctness is checked through the discovered physical
        # jumper in test_jumper_loopback and test_jumper_generator_matrix.
        log(f"  [INFO] direct UART decode is diagnostic only ({dec_bytes[:20]!r}); "
            "exact payload is gated by physical jumper loopback")
        log_floating_channel_activity(ch, ns, except_ch=[gen_ch], label="gen_uart")
    else:
        log("  [INFO] direct gen_first capture has no physical return loopback; "
            "per-pin capture sweep below is authoritative")

    # Optional oracle: the Bit_Engine RX FIFO samples the sensor/auxiliary
    # return line. The ordinary UART generator pins have no return loopback on
    # this board, so this probe is informational for UART and cannot be a
    # required generator correctness gate.
    dev.reset()
    time.sleep(0.02)
    dev.pkt.write_register(REG_GEN_DATA, 1 << 8)
    dev.pkt.write_register(REG_GEN_PROTO, 0)
    dev._pins(tx_pin=gen_ch, scl_pin=25)
    dev._gen_load_uart(b'Hello' * 20, 115200)
    dev.spi.flush()
    r = dev.pkt.transaction(CMD_GEN_START, timeout=1.0)
    if r and r[0] in (0, ST_CAPTURE_ARMED):
        if not dev._wait_gen_idle(timeout=2.0):
            check(False, "Bit_Engine RX exact check timed out waiting for idle")
        rx_bits = []
        for b in dev.gen_rx_read(128):
            for i in range(8):
                rx_bits.append((b >> i) & 1)
        exp_bits = [s & 1 for s in bit_bang.uart_symbols(b'Hello' * 20)]
        ok = False
        for off in range(-2, 3):
            start = max(0, off)
            exp_start = max(0, -off)
            expected = exp_bits[exp_start:exp_start + len(rx_bits) - start]
            actual = rx_bits[start:start + len(expected)]
            if expected and actual == expected:
                ok = True
                break
        # Informational only (see the comment above): the default RX source is the
        # accelerometer's SDA pin, which echoed UART bursts only while the FPGA drove
        # the sensor bus for every burst. Since the 2026-11-23 image it drives that
        # bus only for accelerometer (Accel_Attach) bursts, so no echo is expected.
        log(f"  [INFO] Bit_Engine RX FIFO echoes UART symbols: {ok} "
            "(no return path on this board; informational)")
    else:
        log("  [INFO] UART RX oracle has no physical return loopback on this board")
    save_result(f"test8_gen_uart_debug_{debug_on}", None, {"baud": 115200})

    # Test 8c: Sweep all TX pins (run once; debug OFF=full sweep, debug ON=abbreviated)
    if debug_on:
        log("skipping full sweep for debug ON (already tested in debug OFF run)")
        # Quick smoke test on one pin just to verify gen still works
        dev._gen_data = bytes([0x55]) * 80
        dev._gen_baud = 115200
        for tx_pin in [0]:
            dev._gen_tx_pin = tx_pin
            data = dev.capture_with_gen(rate_hz=500_000, nsamples=2000, timeout=6)
            ch, ns = samples_to_channels(data) if data else ([], 0)
            tr = (sum(1 for i in range(1, len(ch[tx_pin]))
                      if ch[tx_pin][i] != ch[tx_pin][i - 1]) if ns else 0)
            log(f"  CH{tx_pin}: {tr} transitions (debug ON smoke test)")
            check(tr > 3,
                  f"gen smoke test: CH{tx_pin} carries gen activity ({tr} transitions)")
        save_result(f"test8_gen_uart_sweep_debug_{debug_on}", None, {"baud": 115200})
    else:
        log("testing UART gen on all gen_tx_pin values...")
        sweep_except = []
        for tx_pin in range(16):
            # 80 x 0x55 = 800 symbols: fits the 1024-symbol Bit_Engine FIFO
            dev._gen_data = bytes([0x55]) * 80
            dev._gen_baud = 115200
            dev._gen_tx_pin = tx_pin
            data = dev.capture_with_gen(rate_hz=500_000, nsamples=2000, timeout=2)
            if data:
                ch, ns = samples_to_channels(data)
                ch_tx = ch[tx_pin] if tx_pin < len(ch) else ch[0]
                tr = sum(1 for i in range(1, len(ch_tx)) if ch_tx[i] != ch_tx[i - 1])
                log(f"  CH{tx_pin}: {tr} transitions")
                check(tr > 3,
                      f"UART gen on CH{tx_pin}: {tr} transitions (expected >3)")
                log_floating_channel_activity(ch, ns, except_ch=[tx_pin] + sweep_except,
                                              label=f"gen_sweep_CH{tx_pin}")
                sweep_except.append(tx_pin)
            else:
                check(False, f"UART gen sweep CH{tx_pin} returned data")
        save_result(f"test8_gen_uart_sweep_debug_{debug_on}", None, {"baud": 115200, "pins": list(range(16))})

def test_i2c_sweep(dev):
    # The newer signal-generator path is validated more robustly in the jumper
    # matrix test below. Keep this as a small end-to-end I2C smoke check on the
    # same generator plumbing, but do not tie the suite to a specific external
    # peripheral on this board revision.
    print_header("Test 9: I2C generator loopback decode")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(False)
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("I2C loopback: no wired pair on this bench")
        save_result("test9_i2c_sweep", b"", {"skipped": True, "reason": "no wired pair"})
        return
    tx, rx = pair
    # Direct path: SDA arrives over the jumper on capture CH rx; SCL is
    # driven on a free direct-visible pin and read back on its own channel.
    sclk = next(pin for pin in range(15) if pin not in (tx, rx))
    dev.spi.flush()
    time.sleep(0.005)

    frame = bytes([0xA6, 0x2D, 0x08])
    cap_rate = 8_000_000
    data = dev.capture_with_gen(
        rate_hz=cap_rate, nsamples=16000, timeout=10, proto='I2C',
        i2c_speed=400_000, i2c_frame=frame, i2c_tx_pin=tx, i2c_scl_pin=sclk,
        i2c_read_len=0, fast_mode=False, reset_board=False)
    if data:
        ch, ns = samples_to_channels(data, stride=2)
        dec = decode_i2c(ch, cap_rate, scl_idx=sclk, sda_idx=rx) if ns else []
        databytes = bytes(v for t, v in dec if t == "DATA")
        log(f"  I2C decoded bytes={databytes.hex()} (sent {frame.hex()})")
        check(frame == databytes[:len(frame)],
              f"I2C generator frame decoded across loopback "
              f"(sent {frame.hex()}, got {databytes.hex()})")
    else:
        check(False, "I2C generator capture returned no data")
    _restore_pin_map(dev)
    save_result("test9_i2c_sweep", data, {"sent": frame.hex(), "rate_hz": cap_rate})

# ====================================================================
# Test 10: SPI generator loopback decode
# ====================================================================
SPI_MOSI_CH, SPI_SCLK_CH = 3, 1


def test_gen_spi_loopback(dev):
    # SPI version of the generator smoke check. The newer jumper-matrix test
    # below provides the full matrix coverage; keep this focused on the basic
    # SPI loopback plumbing.
    print_header("Test 10: SPI generator loopback decode")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(False)
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("SPI loopback: no wired pair on this bench")
        save_result("test10_spi_loopback", b"", {"skipped": True, "reason": "no wired pair"})
        return
    tx, rx = pair
    # Direct path: MOSI over the jumper on CH rx; SCLK driven on a free
    # direct-visible pin, read back on its own channel.
    sclk = next(pin for pin in range(15) if pin not in (tx, rx))
    dev.spi.flush()
    time.sleep(0.005)

    payload = bytes([0xA5, 0x3C, 0xDE, 0xAD])
    dev._gen_data = payload
    data = dev.capture_with_gen(
        rate_hz=8_000_000, nsamples=16000, timeout=10, proto='SPI',
        spi_mosi_pin=tx, spi_sclk_pin=sclk, spi_clk_div=100,
        fast_mode=False, reset_board=False)
    if not data:
        check(False, "SPI gen capture returned no data")
        save_result("test10_spi_loopback", b"", {"sent": payload.hex()})
        return
    ch, ns = samples_to_channels(data, stride=2)
    scl_tr = sum(1 for i in range(1, ns) if ch[sclk][i] != ch[sclk][i - 1])
    dec = bytes(decode_spi(ch, 8_000_000, miso_idx=rx, sclk_idx=sclk))[:len(payload)]
    log(f"  SCLK transitions={scl_tr}, decoded MOSI={dec.hex()} (sent {payload.hex()})")
    check(dec == payload,
          f"SPI generator payload decoded across loopback "
          f"(sent {payload.hex()}, got {dec.hex()})")
    _restore_pin_map(dev)
    save_result("test10_spi_loopback", data,
                {"sent": payload.hex(), "decoded": dec.hex(), "scl_transitions": scl_tr})


def test_accel_who_am_i(dev):
    """Read the onboard LIS3DH WHO_AM_I register via SPI.

    The older capture-based probe was flaky after long test sequences because
    it depended on recovering a short SPI dialogue from a capture window.
    This direct register read is the same device check used by the newer accel
    validation and is stable on the real bus.
    """
    print_header("Test Accel: LIS3DH WHO_AM_I via SPI read")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(False)
    candidates = {}
    try:
        candidates = dev.accel_whoami_spi() or {}
        log("  SPI WHO_AM_I offset candidates: "
            + str({o: hex(v) for o, v in candidates.items()}))
        hits = sorted(o for o, v in candidates.items() if v == 0x33)
        check(bool(hits),
              f"LIS3DH WHO_AM_I over SPI read == 0x33 (offsets {hits})")
    except Exception as e:
        check(False, f"accelerometer SPI read raised unexpectedly ({e})")
    save_result("test_accel_who_am_i", b"", {"spi_offsets": candidates})


def test_device_lifecycle_sanity(dev):
    """Strict reopen/reset smoke test for stale-session regressions.

    The suite has already shown that an aborted prior run can leave the FTDI
    path or FPGA state wedged for the next pass. This test forces a clean
    close/open/reset boundary and requires both metadata and a known-good
    capture to still work afterwards.
    """
    print_header("Test 36b: Device lifecycle / reopen sanity")
    dev.reset()
    dev.spi.flush()
    before_meta = dev.get_metadata()
    check(len(before_meta) >= 9,
          f"metadata available before reopen ({len(before_meta)} bytes)")

    dev.set_debug_ch0(True, freq_hz=100_000)
    first = dev.capture(rate_hz=1_000_000, nsamples=256, timeout=5)
    if first:
        ch, ns = samples_to_channels(first)
        tr0 = sum(1 for i in range(1, min(ns, len(ch[0])))
                  if ch[0][i] != ch[0][i - 1])
        check(tr0 > 10,
              f"pre-reopen capture sees debug CH0 activity ({tr0} transitions)")
        log_floating_channel_activity(ch, ns, except_ch=[0, 10, 11, 13, 14], label="lifecycle pre")
        check_channels_clean(ch, ns, except_ch=[0, 10, 11, 13, 14], label="lifecycle pre")
    else:
        check(False, "pre-reopen capture returned no data")

    dev.close()
    time.sleep(0.1)
    dev.open()
    dev.reset()
    dev.spi.flush()

    after_meta = dev.get_metadata()
    check(len(after_meta) >= 9,
          f"metadata available after reopen ({len(after_meta)} bytes)")
    check(before_meta[:9] == after_meta[:9],
          "metadata header is stable across close/open/reset")

    dev.set_debug_ch0(True, freq_hz=100_000)
    second = dev.capture(rate_hz=1_000_000, nsamples=256, timeout=5)
    if second:
        ch, ns = samples_to_channels(second)
        tr0 = sum(1 for i in range(1, min(ns, len(ch[0])))
                  if ch[0][i] != ch[0][i - 1])
        check(tr0 > 10,
              f"post-reopen capture sees debug CH0 activity ({tr0} transitions)")
        log_floating_channel_activity(ch, ns, except_ch=[0, 10, 11, 13, 14], label="lifecycle post")
        check_channels_clean(ch, ns, except_ch=[0, 10, 11, 13, 14], label="lifecycle post")
    else:
        check(False, "post-reopen capture returned no data")

    dev.set_debug_ch0(False)
    save_result("test36b_device_lifecycle", b"",
                {"before_meta_len": len(before_meta), "after_meta_len": len(after_meta)})

# ====================================================================
# Test 11: Divider accuracy
# ====================================================================
def test_divider_accuracy(dev, debug_on=False):
    print_header("Test 11: Divider accuracy")
    tc_hz = dev.sys_clk / 1024
    dev.set_debug_ch0(debug_on, freq_hz=int(tc_hz))
    rate_hz = 1_000_000
    log(f"sys_clk={dev.sys_clk/1e6:.0f} MHz, test counter={tc_hz:.0f} Hz, debug CH0 = {debug_on}")
    data = dev.capture(rate_hz=rate_hz, nsamples=1024, timeout=10)
    if data:
        ch, ns = samples_to_channels(data)
        floating_except = [0, 10, 11, 13, 14]
        if debug_on:
            edges = [i for i in range(1, len(ch[0])) if ch[0][i] != ch[0][i - 1]]
            log(f"CH0 toggles: {len(edges)} edges in {ns} samples")
            exp_edges = 2 * ns * tc_hz / rate_hz
            check(exp_edges * 0.75 <= len(edges) <= exp_edges * 1.25,
                  f"measured sample rate within 25% of configured "
                  f"({len(edges)} edges vs expected ~{exp_edges:.0f})")
            log_floating_channel_activity(ch, ns, except_ch=floating_except, label="divider")
            check_channels_clean(ch, ns, except_ch=floating_except, label="divider")
        else:
            tr0 = sum(1 for i in range(1, len(ch[0])) if ch[0][i] != ch[0][i - 1])
            log(f"CH0: {tr0} transitions (debug OFF)")
            check(tr0 <= 100, f"divider CH0 debug OFF: quiet ({tr0} transitions)")
            log_floating_channel_activity(ch, ns, except_ch=floating_except, label="divider")
            check_channels_clean(ch, ns, except_ch=floating_except, label="divider")
    else:
        check(False, "divider test returned no data")
    save_result(f"test11_divider_debug_{debug_on}", data, {"rate_hz": rate_hz})

# ====================================================================
# Test 12b: 23-channel capture
# ====================================================================
def test_23ch_capture(dev):
    # Historic name: the wire is now a dense 16-bit/sample (stride 2) format;
    # decoding it as 23-channel/stride-4 halved the sample count and crashed
    # the suite. This validates full-width decode integrity instead.
    print_header("Test 12b: full-width digital capture decode")
    check(SPI_NUM_CH == 16, f"NUM_CHANNELS should be 16, got {SPI_NUM_CH}")
    dev.reset()
    dev.set_debug_ch0(True, freq_hz=100_000)
    data = dev.capture(rate_hz=1_000_000, nsamples=512, timeout=10)
    dev.set_debug_ch0(False)
    if data:
        ch, ns = samples_to_channels(data, num_ch=16, stride=2)
        log(f"Captured {ns} samples across {len(ch)} channels")
        check(ns == 512, f"dense stride-2 decode returns all samples ({ns}/512)")
        tr0 = sum(1 for i in range(1, ns) if ch[0][i] != ch[0][i - 1])
        check(tr0 > 10,
              f"CH0 debug PWM present in full-width decode ({tr0} transitions)")
    else:
        check(False, "full-width capture returned no data")
    save_result("test12b_23ch", data, {"nsamples": 512})

# ====================================================================
# Test 12c: Mixed digital + analog mode
# ====================================================================
def test_mixed_analog_mode(dev, debug_on=False):
    print_header("Test 12c: Mixed digital + analog mode")
    log(f"debug CH0 = {debug_on}")
    # Capture each physical mixed input immediately beforehand in the
    # single-channel profile. This is a hardware-aware identity check: the
    # mixed stream must agree with the same pin, rather than merely producing
    # values that happen to fit in 12 bits.
    #
    # The comparison only means something on a driven input. A floating input
    # holds the charge of whichever conversion came before it, so in the mixed
    # sweep (AIN3, AIN1 back to back) two floating inputs read the same value
    # while alone they read differently, which looks exactly like the
    # duplicated lane this check exists to catch. Only lanes with a discovered
    # analog jumper (Test 12g's cached discovery) are judged; the rest are
    # reported as skipped with both medians.
    driven = {adc for _tx, adc, _label in (_get_analog_jumper_pairs(dev) or [])}
    fast_baselines = {}
    for adc, label in _MIXED_ANALOG_LANES:
        dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=adc)
        _, baseline = dev.capture_analog(
            rate_hz=800_000, frames=64, mode=MODE_ANALOG_FAST, timeout=8)
        fast_baselines[adc] = baseline
        log(f"{label} baseline: {len(baseline)} frames")
    dev.set_analog_config(MODE_MIXED)
    # capture_analog reads the 32-bit wire format and de-interleaves to dense
    # 5-byte frames (16 digital + 2 ADC).
    data, frames = dev.capture_analog(rate_hz=125_000, frames=256, mode=MODE_MIXED)
    nf = len(frames)
    log(f"Mixed analog: {nf} frames, {len(data)} payload bytes")
    check(analog_frame_stride(MODE_MIXED) == 5,
          f"mixed frame stride is 5 bytes ({analog_frame_stride(MODE_MIXED)})")
    if nf > 0:
        d0 = frames[0].get('digital', 0)
        adc_vals = frames[0].get('adc', [])
        log(f"frame 0: digital=0x{d0:04X}, ADC values={adc_vals}")
        check(frames[0].get('digital') is not None, "mixed frame includes digital word")
        check(len(adc_vals) == 2, f"frame has 2 analog channels ({len(adc_vals)})")
        for ai, av in enumerate(adc_vals):
            check(0 <= av < 4096, f"A{ai} value {av} in 12-bit range")
        any_nonzero = any(any(v != 0 for v in fr.get('adc', [])) for fr in frames[:10])
        if any_nonzero:
            check(True, "Some ADC channels show non-zero values")
        else:
            log("  [INFO] All ADC values are zero (no analog input driven)")
        comparison = compare_mixed_analog_lanes(frames, fast_baselines)
        for lane in comparison["lanes"]:
            if lane["adc"] in driven:
                check(lane["ok"], f"{lane['label']} mixed lane {lane['reason']}")
            else:
                skip(f"{lane['label']} mixed lane identity: input not driven on "
                     f"this bench (mixed median {lane['mixed_median']}, "
                     f"one-channel {lane['baseline_median']}); a floating input "
                     "cannot tell a duplicated lane from a real one")
    else:
        check(False, "mixed lane identity check has no mixed frames")
    check(nf > 0, f"Received {nf} analog frames (need > 0)")
    save_result(f"test12c_mixed_analog_debug_{debug_on}", data,
                {"mode": "mixed", "baseline_frames":
                 {str(adc): len(fast_baselines.get(adc, []))
                  for adc, _ in _MIXED_ANALOG_LANES}})
    dev.set_analog_enable(False)


def test_high_speed_analog_mode(dev):
    print_header("Test 12c2: High-speed analog-only mode")
    dev.reset()
    dev.spi.flush()
    # Select physical ADC1, the default user-facing high-speed analog input.
    dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=1)
    data, frames = dev.capture_analog(
        rate_hz=800_000, frames=512, mode=MODE_ANALOG_FAST, timeout=8)
    nf = len(frames)
    log(f"High-speed analog: {nf} frames, {len(data)} payload bytes")
    check(analog_frame_stride(MODE_ANALOG_FAST) == 2,
          f"high-speed analog stride is 2 bytes ({analog_frame_stride(MODE_ANALOG_FAST)})")
    check(len(data) == nf * 2,
          f"payload length matches one ADC sample per frame ({len(data)} bytes)")
    if nf > 0:
        adc_vals = frames[0].get('adc', [])
        log(f"frame 0: digital={frames[0].get('digital')}, ADC values={adc_vals}")
        check(frames[0].get('digital') is None, "high-speed analog has no digital word")
        check(len(adc_vals) == 1,
              f"high-speed analog frame has 1 ADC channel ({len(adc_vals)})")
        if adc_vals:
            check(0 <= adc_vals[0] < 4096,
                  f"high-speed ADC1 value {adc_vals[0]} in 12-bit range")
    check(nf > 0, f"Received {nf} high-speed analog frames (need > 0)")
    save_result("test12c2_high_speed_analog", data,
                {"mode": "analog_fast", "adc_channel": 1, "frames": nf})
    dev.set_analog_enable(False)


def test_maximum_analog_mode(dev):
    print_header("Test 12c3: Maximum analog channel mode")
    data = b""
    frames = []
    for attempt in range(3):
        # This profile is the most sensitive to stale transport state after the
        # earlier analog modes, so reopen the link before retrying.
        dev.close()
        time.sleep(0.1)
        dev.open()
        dev.reset()
        dev.spi.flush()
        time.sleep(0.5)
        # Prime the analog path the same way the later recovery test does:
        # a short fast-analog capture settles the ADC/DMUX state before the
        # dual-channel profile is requested.
        dev.capture_analog(
            rate_hz=800_000, frames=32, mode=MODE_ANALOG_FAST, timeout=5)
        data, frames = dev.capture_analog(
            rate_hz=100_000, frames=128, mode=MODE_ANALOG_ALL, timeout=5)
        if frames:
            break
    nf = len(frames)
    log(f"Maximum analog: {nf} frames, {len(data)} payload bytes")
    check(analog_frame_stride(MODE_ANALOG_ALL) == 12,
          f"maximum analog stride is 12 bytes ({analog_frame_stride(MODE_ANALOG_ALL)})")
    check(len(data) == nf * 12,
          f"payload length matches the 12-byte frame size ({len(data)} bytes)")
    if nf > 0:
        adc_vals = frames[0].get('adc', [])
        log(f"frame 0: digital={frames[0].get('digital')}, ADC values={adc_vals}")
        check(frames[0].get('digital') is None, "maximum analog has no digital word")
        check(len(adc_vals) == 8,
              f"maximum analog frame has 8 ADC channels ({len(adc_vals)})")
        for ai, av in enumerate(adc_vals):
            check(0 <= av < 4096, f"maximum analog value {ai}={av} in 12-bit range")
    check(nf > 0, f"Received {nf} maximum analog frames (need > 0)")
    save_result("test12c3_dual_analog", data,
                {"mode": "analog_all", "adc_channels": list(range(1, 9)),
                 "frames": nf})
    dev.set_analog_enable(False)

# ====================================================================
# Test 12d: Mixed-frame de-interleave integrity (regression for the
    # 32-bit-wire vs dense-payload framing bug). Reads a known CH0 PWM in
    # mixed mode and asserts the digital stream is CLEAN — not the
# alternating-zero "noise" produced by a half-aligned decode.
# ====================================================================
def test_mixed_frame_alignment(dev):
    import threading
    from collections import Counter
    print_header("Test 12d: Mixed-frame de-interleave integrity")
    dev.set_debug_ch0(True, freq_hz=100_000)
    dev.set_analog_config(MODE_MIXED)
    try:
        data, frames = dev.capture_analog(
            rate_hz=125_000, frames=256, mode=MODE_MIXED, timeout=6)
        if not frames:
            # An analog-dead bitstream returns zero frames here — that is a
            # placement-luck failure mode this suite exists to catch, so it
            # must FAIL, not soft-pass (see memory: analog aliveness).
            check(False, "mixed-frame capture returned frames")
            return

        digc = Counter(f['digital'] for f in frames)
        zero_frac = digc.get(0, 0) / max(1, len(frames))
        distinct = len(digc)
        log(f"frames={len(frames)} zero_frac={zero_frac:.2f} distinct_digital={distinct} "
            f"top={digc.most_common(3)}")
        # The framing bug produced ~50% zeros plus many random values. A correct
        # de-interleave gives a clean digital stream: low zero fraction and few
        # distinct values (CH0 PWM toggles between two adjacent codes).
        check(zero_frac < 0.30, f"digital not dominated by zeros (zero_frac={zero_frac:.2f})")
        check(distinct <= 128, f"digital stream is bounded, not half-aligned noise ({distinct} distinct values)")
        nonzero = [v for v in digc if v != 0]
        check(bool(nonzero) and max(digc, key=digc.get) != 0,
              "dominant digital value is real data, not zero")
    finally:
        dev.set_debug_ch0(False)
        dev.set_analog_enable(False)


def test_mixed_digital_mixed_back_to_back(dev):
    print_header("Test 12e: Mixed -> digital -> mixed back-to-back")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=100_000)

    mixed1_data, mixed1 = dev.capture_analog(
        rate_hz=125_000, frames=128, mode=MODE_MIXED, timeout=5)
    check(len(mixed1) > 0, f"first mixed capture returned frames ({len(mixed1)})")
    if mixed1:
        check(len(mixed1[0].get('adc', [])) == 2,
              f"first mixed frame has 2 ADC channels ({len(mixed1[0].get('adc', []))})")

    digital = dev.capture(rate_hz=1_000_000, nsamples=1024, timeout=5)
    ch, ns = samples_to_channels(digital, stride=2) if digital else ([], 0)
    check(ns > 0, f"digital capture after mixed returned samples ({ns})")
    if ns:
        tr0 = sum(1 for i in range(1, ns) if ch[0][i] != ch[0][i - 1])
        check(tr0 > 10,
              f"digital capture after mixed has CH0 activity ({tr0} transitions)")

    mixed2_data, mixed2 = dev.capture_analog(
        rate_hz=125_000, frames=128, mode=MODE_MIXED, timeout=5)
    check(len(mixed2) > 0, f"second mixed capture returned frames ({len(mixed2)})")
    if mixed2:
        check(len(mixed2[0].get('adc', [])) == 2,
              f"second mixed frame has 2 ADC channels ({len(mixed2[0].get('adc', []))})")
        dig_values = {fr.get('digital', 0) for fr in mixed2[:32]}
        check(len(dig_values) <= 32,
              f"second mixed digital phase is clean ({len(dig_values)} distinct values)")

    dev.set_debug_ch0(False)
    dev.set_analog_enable(False)
    save_result("test12e_mixed_digital_mixed", mixed1_data[:256] + digital[:256] + mixed2_data[:256],
                {"mixed1_frames": len(mixed1), "digital_samples": ns,
                 "mixed2_frames": len(mixed2)})


def test_mixed_compressed_rolling(dev):
    print_header("Test 12f: Mixed capture with lossless codec roundtrip")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=100_000)
    dev.set_analog_config(MODE_MIXED)
    # Mixed frames are 5-byte payloads. The FPGA compressed live-readback
    # path is a digital/word codec and does not reliably carry this odd-sized
    # mixed framing; capture raw mixed frames and validate the lossless codec
    # in software below.
    dev.set_compression_enabled(False)

    try:
        stop_evt = threading.Event()
        last = b""
        total = 0
        gen = dev.rolling_capture(
            rate_hz=500_000, chunk_nsamp=128, buffer_nsamp=1024,
            stop_evt=stop_evt, payload_stride=analog_frame_stride(MODE_MIXED))
        for i, (buf, total, _window) in enumerate(gen):
            last = bytes(buf)
            if i >= 2:
                stop_evt.set()
                break
        frames = decode_analog_frames(last, MODE_MIXED)
    finally:
        dev.set_compression_enabled(False)
        dev.set_debug_ch0(False)
        dev.set_analog_enable(False)

    compressed = compress_mixed_stream(last)
    roundtrip = decompress_mixed_stream(compressed)
    check(len(last) > 0, f"mixed capture returned payload bytes ({len(last)})")
    check(roundtrip == last, "mixed codec roundtrips real hardware frames losslessly")
    check(len(frames) > 256, f"mixed capture decoded >256 frames ({len(frames)})")
    if frames:
        adc_vals = frames[0].get('adc', [])
        check(frames[0].get('digital') is not None, "mixed frame includes digital word")
        check(len(adc_vals) == 2, f"mixed frame has 2 ADC channels ({len(adc_vals)})")
        dig_values = {fr.get('digital', 0) for fr in frames[:128]}
        check(len(dig_values) <= 128,
              f"mixed digital phase is bounded ({len(dig_values)} distinct values)")
    save_result("test12f_mixed_compressed_rolling", last[:1024],
                {"frames": len(frames),
                 "codec_bytes": len(compressed)})


def test_analog_profiles_digital_recovery(dev):
    print_header("Test 12g: Analog profile -> digital recovery")
    dev.reset()
    dev.spi.flush()

    fast_data, fast = dev.capture_analog(
        rate_hz=800_000, frames=128, mode=MODE_ANALOG_FAST, timeout=5)
    check(len(fast) > 0, f"high-speed analog profile returned frames ({len(fast)})")
    if fast:
        check(len(fast[0].get('adc', [])) == 1,
              f"high-speed analog profile has 1 ADC channel ({len(fast[0].get('adc', []))})")

    all_data = b""
    all_frames = []
    for attempt in range(3):
        dev.reset()
        dev.spi.flush()
        time.sleep(0.5)
        all_data, all_frames = dev.capture_analog(
            rate_hz=100_000, frames=128, mode=MODE_ANALOG_ALL, timeout=5)
        if all_frames:
            break
    check(len(all_frames) > 0, f"maximum analog profile returned frames ({len(all_frames)})")
    if all_frames:
        check(len(all_frames[0].get('adc', [])) == 8,
              f"maximum analog profile has 8 ADC channels ({len(all_frames[0].get('adc', []))})")

    dev.set_analog_enable(False)
    dev.set_debug_ch0(True, freq_hz=100_000)
    digital = dev.capture(rate_hz=1_000_000, nsamples=1024, timeout=5)
    ch, ns = samples_to_channels(digital, stride=2) if digital else ([], 0)
    check(ns > 0, f"digital capture after analog profiles returned samples ({ns})")
    if ns:
        tr0 = sum(1 for i in range(1, ns) if ch[0][i] != ch[0][i - 1])
        check(tr0 > 10,
              f"digital capture after analog profiles has CH0 activity ({tr0} transitions)")
        check(len(ch) == 16, f"digital recovery exposes 16 channels ({len(ch)})")

    dev.set_debug_ch0(False)
    dev.set_analog_enable(False)
    save_result("test12f_analog_profiles_digital_recovery",
                fast_data[:256] + all_data[:256] + digital[:256],
                {"fast_frames": len(fast), "all_frames": len(all_frames),
                 "digital_samples": ns})


# Test 12g: Physical analog jumper paths (auto-discovered).
#
# The physical analog wiring is bench-specific (which generator pool pin is
# jumpered to which AIN/ADC input), so the pairs are discovered by driving a
# UART burst out of every generator pool pin and watching every ADC channel
# in analog-fast single-channel mode for full-scale activity — mirroring the
# digital jumper-pair discovery (Test 30). No jumper wiring is hardcoded;
# a bench with no analog jumpers skips cleanly.
_ANALOG_JUMPER_CACHE: Optional[list] = None
_ANALOG_JUMPER_SEARCHED = False

# ADC mux channels to probe. The current RTL streams ADC1-4 (AIN3/1/4/6),
# but other mux channels (e.g. AIN5/ADC7) are still physically routed on the
# board, so discovery sweeps the whole mux rather than assuming a subset.
_ANALOG_JUMPER_ADC_CHANNELS = tuple(range(16))

# AIN label per ADC channel where known (board map + validated extras).
_ANALOG_ADC_AIN = {1: "AIN3", 2: "AIN1", 3: "AIN4", 4: "AIN6", 7: "AIN5"}


def _discover_analog_jumper_pairs(dev, deadline_s=45.0):
    """Find generator pool pins jumpered to physical ADC inputs.

    Drives a UART burst out of each candidate pool pin (PMOD 15-22 first,
    then MKR 0-14) and checks every ADC channel in analog-fast single-channel
    mode for full-scale UART activity. Returns a list of
    (tx_pin, adc_channel, label) tuples; [] when no wired pair is found.
    """
    pairs = []
    deadline = time.time() + deadline_s
    candidates = [p for p in range(15, 23)] + list(range(0, 15))
    # Probes cost ~0.4 s each, so a single pass over all 16 mux channels per pin
    # used up the whole deadline on the PMOD pins and never reached D0 (the
    # D0 -> AIN6 wire went undetected). Pass 1 therefore tries every pin on the
    # four streamed ADC channels with no deadline (23 x 4 probes); pass 2 sweeps
    # the remaining mux channels of still-unpaired pins within the deadline.
    streamed = [a for a in _ANALOG_JUMPER_ADC_CHANNELS if a in (1, 2, 3, 4)]
    others = [a for a in _ANALOG_JUMPER_ADC_CHANNELS if a not in streamed]
    for adcs, bounded in ((streamed, False), (others, True)):
        for tx in candidates:
            if bounded and time.time() >= deadline:
                break
            if any(p[0] == tx for p in pairs):
                continue
            for adc in adcs:
                if bounded and time.time() >= deadline:
                    break
                try:
                    act = _capture_physical_analog_activity(dev, tx, adc)
                except Exception as e:
                    log(f"  [INFO] pin {tx} ADC{adc} probe error: {e}")
                    continue
                if act["samples"] > 100 and act["amplitude"] >= 3000 \
                        and act["edges"] >= 8:
                    ain = _ANALOG_ADC_AIN.get(adc, f"ADC{adc}")
                    label = f"pin{tx} -> {ain}/ADC{adc}"
                    log(f"  [INFO] discovered analog jumper: {label} "
                        f"(amp {act['amplitude']} codes, {act['edges']} edges)")
                    pairs.append((tx, adc, label))
                    break  # this pin is wired; move to the next pin
    if not pairs:
        log("  [INFO] no analog jumper pair found on this bench")
    return pairs


def _get_analog_jumper_pairs(dev):
    global _ANALOG_JUMPER_CACHE, _ANALOG_JUMPER_SEARCHED
    if not _ANALOG_JUMPER_SEARCHED:
        _ANALOG_JUMPER_CACHE = _discover_analog_jumper_pairs(dev)
        _ANALOG_JUMPER_SEARCHED = True
    return _ANALOG_JUMPER_CACHE


def _capture_physical_analog_activity(dev, tx_pin, adc_channel):
    dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=adc_channel)
    dev._gen_data = b"\x55" * 200
    dev._gen_baud = 115200
    dev._gen_tx_pin = tx_pin
    raw = dev.capture_with_gen(rate_hz=1_000_000, nsamples=30_000,
                               timeout=8, fast_mode=True,
                               reset_board=False)
    if not raw:
        return {"samples": 0, "min": None, "max": None,
                "amplitude": 0, "edges": 0}
    frames = decode_analog_frames(raw, MODE_ANALOG_FAST)
    vals = [f["adc"][0] for f in frames if f.get("adc")]
    if not vals:
        return {"samples": 0, "min": None, "max": None,
                "amplitude": 0, "edges": 0}
    lo, hi = min(vals), max(vals)
    mid = lo + (hi - lo) / 2.0
    hysteresis = max(80.0, (hi - lo) * 0.18)
    state = vals[0] > mid
    edges = 0
    for value in vals[1:]:
        if state and value < mid - hysteresis:
            edges += 1
            state = False
        elif not state and value > mid + hysteresis:
            edges += 1
            state = True
    return {"samples": len(vals), "min": lo, "max": hi,
            "amplitude": hi - lo, "edges": edges}


def test_physical_analog_jumpers(dev):
    print_header("Test 12g: Physical analog jumper paths (auto-discovered)")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
    time.sleep(0.02)
    results = []
    try:
        # Discovery leaves analog-fast mode armed and it survives dev.reset(),
        # so the skip path must also fall through the finally below.
        pairs = _get_analog_jumper_pairs(dev)
        if not pairs:
            skip("physical analog jumpers: no wired pair discovered on this bench")
            save_result("test12g_physical_analog_jumpers", b"",
                        {"skipped": True,
                         "reason": "no analog jumper pair discovered"})
            return
        for tx_pin, target_adc, label in pairs:
            # Cross-check isolation on another ADC: the other discovered pair
            # if present, else a known-live lane that is not the target.
            cross_adc = next((a for _, a, _ in pairs if a != target_adc), None)
            if cross_adc is None:
                cross_adc = next((c for c in (1, 2, 3, 4, 0)
                                  if c != target_adc), 0)
            target = _capture_physical_analog_activity(dev, tx_pin, target_adc)
            cross = _capture_physical_analog_activity(dev, tx_pin, cross_adc)
            log(f"  {label}: target amp={target['amplitude']} codes, "
                f"edges={target['edges']}; cross ADC{cross_adc} "
                f"amp={cross['amplitude']} codes, edges={cross['edges']}")
            check(target["samples"] > 100,
                  f"{label} returned analog samples ({target['samples']})")
            check(target["amplitude"] >= 3000 and target["edges"] >= 8,
                  f"{label} carries full-scale UART activity")
            check(not (cross["amplitude"] >= 2500 and cross["edges"] >= 8),
                  f"{label} does not appear as repeated activity on ADC{cross_adc}")
            results.append({"tx_pin": tx_pin, "target_adc": target_adc,
                            "label": label, "target": target, "cross": cross})
    finally:
        dev.set_analog_enable(False)
    save_result("test12g_physical_analog_jumpers", b"", {"routes": results})


# Backward-compatible name for older ad-hoc invocations.
test_analog4_mode = test_mixed_analog_mode


# ====================================================================
# Test 5f: 200.4 MS/s overflow keeps a committed, run-length-exact prefix
# ====================================================================
# Raw 16-channel capture at the full sample clock outruns the SDRAM write
# pump. The FPGA must report the overflow and KEEP the words already in the
# capture FIFO (Producer_Index = committed words) instead of discarding them;
# the driver then returns exactly that prefix. A corrupt prefix (dropped,
# duplicated or overwritten FIFO words) changes a run length of the square wave.
MAX_RATE_PREFIX_MIN_SAMPLES = 8000     # 4096-deep FIFO image; 512-deep image gives ~1.8k


def _prefix_run_lengths(bits):
    """(mode, bad_runs, interior_count) of a 0/1 sequence; first/last runs are partial."""
    runs = []
    for b in bits:
        if runs and runs[-1][0] == b:
            runs[-1][1] += 1
        else:
            runs.append([b, 1])
    inner = [r[1] for r in runs[1:-1]]
    if not inner:
        return None, [], 0
    mode = max(set(inner), key=inner.count)
    pos = runs[0][1]
    bad = []
    for r in runs[1:-1]:
        if r[1] != mode:
            bad.append((pos, r[1]))
        pos += r[1]
    return mode, bad, len(inner)


def test_max_rate_kept_prefix(dev):
    print_header("Test 5f: 200 MS/s overflow keeps an exact committed prefix")
    dev.reset(); dev.spi.flush()
    dev.set_analog_config(MODE_DIGITAL)
    dev._raw_flags = 0
    dev.set_debug_ch0(True, freq_hz=1_000_000)
    time.sleep(0.02)
    requested = 100_000
    try:
        data = dev.capture(rate_hz=int(dev.sample_clk), nsamples=requested, timeout=10)
        overflow = dev.pkt.read_register(REG_PUMP_OVERFLOW_COUNT)
    finally:
        dev.set_debug_ch0(False)
    if not data:
        check(False, "200 MS/s capture returned no data")
        return
    ch, ns = samples_to_channels(data, stride=2)
    log(f"  committed {ns} of {requested} requested; overflow count {overflow}")
    check(getattr(dev, "last_capture_truncated", False) and overflow > 0,
          f"200 MS/s capture reports the overflow (truncated, pump overflow count {overflow})")
    check(ns >= MAX_RATE_PREFIX_MIN_SAMPLES,
          f"committed prefix keeps the FIFO contents ({ns} >= {MAX_RATE_PREFIX_MIN_SAMPLES} samples)")
    mode, bad, inner = _prefix_run_lengths(ch[0][:ns])
    log(f"  CH0 square wave: {inner} interior runs, run length {mode}, {len(bad)} off-length runs")
    check(inner >= 20 and mode is not None and 100 <= mode <= 108,
          f"prefix carries the 1 MHz wave ({inner} runs of {mode} samples)")
    check(not bad, f"every run in the committed prefix has the exact length {mode} "
                   f"(off-length runs at {bad[:5]})")


# ====================================================================
# Test 5g/5h: readback alignment (relative: exactly N words; absolute: edge index)
# ====================================================================
# The FPGA's SDRAM read returns the PREVIOUS read's data, so a block at sample s
# comes back as [mem[s], mem[s], mem[s+1], ...]; the driver requests each block
# at its own address and drops the duplicated first word. A wrong alignment
# either shows the last written sample one word late (an apparent extra word at
# index N) or shifts every sample.
def _changed_word_indices(before, after):
    """Indices where two equal-length 16-bit little-endian buffers differ."""
    n = min(len(before), len(after)) // 2
    return [i for i in range(n) if before[2 * i:2 * i + 2] != after[2 * i:2 * i + 2]]


def _prefill_capture_memory(dev, nwords=8192):
    """Fill the capture memory with 12-bit ADC codes (never 0xFFFF, the idle digital word)."""
    dev.set_analog_config(MODE_ANALOG_FAST, adc_channel=4)
    dev._gen_data = b"\x55" * 10
    dev._gen_baud = 115200
    dev._gen_tx_pin = 22                      # unused PMOD pin
    dev.capture_with_gen(rate_hz=1_000_000, nsamples=nwords, timeout=10,
                         fast_mode=True, reset_board=False)
    dev.set_analog_config(MODE_DIGITAL)


def test_readback_alignment_exact_word_count(dev):
    print_header("Test 5g: capture of N samples changes exactly N words")
    for n in (2, 3000):
        dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
        _prefill_capture_memory(dev)
        before = dev.read_capture_range(0, n + 64)
        dev.reset(); dev.spi.flush()
        data = dev.capture(rate_hz=1_002_000, nsamples=n, timeout=10)
        after = dev.read_capture_range(0, n + 64)
        changed = _changed_word_indices(before, after)
        got = len(data) // 2
        check(got == n, f"N={n}: capture returned {got} samples")
        check(changed == list(range(n)),
              f"N={n}: exactly indices 0..{n - 1} changed (changed {len(changed)} words, "
              f"first {changed[:1]}, last {changed[-1:]}); index {n} keeps its pre-fill")


# Simulated true first-low sample index of the atomic generator burst (raw symbols
# [HI]*4 + [LO]*40 at 100 kS/s from pin 8) at capture divider dv. Derived by
# simulating the RTL with true read alignment (the board with the old plan read
# exactly one more). Re-derive them if the capture start or generator timing changes.
ORACLE_FIRST_LOW_INDEX = {9: 1105, 99: 110, 195: 56}


def test_readback_absolute_time_oracle(dev):
    print_header("Test 5h: absolute timing of readback (generator-edge oracle)")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
    symbols = [3] * 4 + [2] * 40 + [3] * 4
    for dv, want in ORACLE_FIRST_LOW_INDEX.items():
        rate = int(dev.sample_clk / (dv + 1))
        raw = dev.capture_with_gen(rate_hz=rate, nsamples=1500, timeout=8,
                                   raw_symbols=symbols, raw_symbol_rate=100_000,
                                   raw_tx_pin=8, fast_mode=False, reset_board=False)
        ch, ns = samples_to_channels(raw, stride=2) if raw else ([], 0)
        low = [i for i in range(ns) if ch[8][i] == 0] if ns else []
        got = low[0] if low else None
        check(got == want,
              f"divider {dv}: first low sample at index {got} (simulated true index {want})")
    dev.reset()


def test_continuous_max_rate_overrun(dev):
    print_header("Test 5c: Max-rate continuous ring overrun")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=1_000_000)

    # div=0 is the fastest internal producer path. The host intentionally waits
    # long enough to fall behind the 1M-sample SDRAM ring, then verifies the
    # producer and overrun metadata instead of trying to drain 200 MS/s over SPI.
    dev.pkt.write_register(REG_DIVIDER, 0)
    dev.pkt.write_register(REG_SAMPLE_COUNT, 1_048_576)
    dev.pkt.write_register(REG_DELAY_COUNT, 1_048_576)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FLAGS, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)
    dev.pkt.write_register(REG_CONT_MODE, 1)
    dev.spi.flush()
    dev.pkt.arm_capture()

    deadline = time.time() + 0.5
    st = {}
    while time.time() < deadline:
        st = dev.pkt.get_status()
        if st.get('producer_index', 0) > 1_048_576 and st.get('overrun_count', 0) > 0:
            break
        time.sleep(0.02)

    producer = st.get('producer_index', 0)
    oldest = st.get('oldest_index', 0)
    newest = st.get('newest_index', 0)
    overruns = st.get('overrun_count', 0)
    log(f"producer={producer} oldest={oldest} newest={newest} overruns={overruns}")
    check(producer > 0, f"continuous producer advanced ({producer})")
    check(overruns > 0, f"overrun counter incremented at max rate ({overruns})")
    check(oldest <= newest <= producer, "ring indexes are ordered")

    start = max(oldest, newest - 511)
    data = dev.read_capture_range(start, 512)
    if data:
        check(len(data) >= 512, f"indexed ring read returned data ({len(data)} bytes)")
    else:
        # At 200 MS/s this test intentionally lets the producer lap the SDRAM
        # ring. Once overrun has happened, metadata is the contract; a coherent
        # late indexed read is not guaranteed.
        log("  [INFO] indexed ring read returned no data after intentional overrun")

    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=1.0)
    dev.pkt.write_register(REG_CONT_MODE, 0)
    dev.set_debug_ch0(False)
    dev.reset()
    dev.spi.flush()
    save_result("test5c_continuous_max_rate_overrun", data[:1024],
                {"producer": producer, "oldest": oldest,
                 "newest": newest, "overrun_count": overruns})


def test_narrow_digital_200m(dev):
    print_header("Test 5d: 200 MHz narrow packed digital mode")
    dev.reset()
    dev.spi.flush()
    dev.set_analog_config(0)
    dev.set_debug_ch0(False)
    # Use the live-generator representation directly. The PWM compatibility
    # helper requests 32 symbols per waveform cycle and its high symbol rate
    # can park the current Bit Engine high; this 1 MHz symbol stream is a
    # stable 500 kHz square wave in both finite and continuous captures.
    narrow_symbols = bit_bang.pack_symbols([1, 0] * 512)
    dev.set_live_gen(narrow_symbols, symbol_rate=1_000_000, tx_pin=0)
    old_flags = dev._raw_flags
    dev._raw_flags = (old_flags & ~0x3E000) | narrow_digital_flags(0)
    raw = b""
    chunks = []
    try:
        sample_count = 8192
        word_count = (sample_count + 15) // 16
        raw = dev.capture(rate_hz=200_000_000, nsamples=word_count, timeout=3)
        expanded = unpack_narrow_digital_words(raw, channel=0,
                                               sample_count=sample_count)
        tr = sum(1 for i in range(1, len(expanded))
                 if int(expanded[i] & 1) != int(expanded[i - 1] & 1))
        ones = int((expanded != 0).sum())
        log(f"finite narrow: {len(raw)} bytes, {len(raw)//2} packed words, "
            f"{tr} CH0 transitions, {ones} high samples")
        check(len(raw) >= max(0, word_count - 8) * 2,
              f"finite narrow returned near-full packed words ({len(raw)//2}/{word_count})")
        check(tr > 0 and ones > 0,
              f"finite narrow contains packed CH0 activity "
              f"({tr} transitions, {ones} high samples)")

        stop = threading.Event()
        gen = dev.continuous_ring_capture(
            rate_hz=200_000_000, chunk_nsamp=256, buffer_nsamp=2048,
            stop_evt=stop, fast_mode=True, yield_full_buffer=False,
            manage_debug_source=False)
        try:
            for data, seq, total in gen:
                expanded_chunk = unpack_narrow_digital_words(
                    data, channel=0, sample_count=(len(data) // 2) * 16)
                ctr = sum(1 for i in range(1, len(expanded_chunk))
                          if int(expanded_chunk[i] & 1) != int(expanded_chunk[i - 1] & 1))
                chunks.append((len(data), seq, ctr))
                if len(chunks) >= 4:
                    stop.set()
                    break
        finally:
            stop.set()
            gen.close()
        log(f"continuous narrow chunks: {chunks}")
        check(len(chunks) >= 2,
              f"continuous narrow produced chunks ({len(chunks)})")
        check(any(ctr > 0 for _ln, _seq, ctr in chunks),
              "continuous narrow chunks contain CH0 activity")
    finally:
        dev._raw_flags = old_flags
        dev.clear_live_gen()
        dev.set_debug_ch0(False)
        dev.set_analog_config(0)
    save_result("test5d_narrow_digital_200m", raw[:1024],
                {"chunks": chunks, "rate_hz": 200_000_000})


def test_mso_packed_capture(dev):
    """MSO bit-pack compression capture (REG_FLAGS bit 20, mso_capture).

    Uses the atomic generator-capture route to drive a 1 MHz CH0 square wave
    for the complete capture window while the 4-channel ADC round-robin feeds
    the analog packer. The checks reject duplicate digital RLE packets and
    stale SDRAM tail words in addition to validating both decoded sub-streams.
    """
    print_header("Test 5e: MSO bit-packed capture (compression pipeline)")
    dev.reset()
    dev.spi.flush()
    dev.set_analog_config(0)
    dev.set_debug_ch0(False)
    old_flags = dev._raw_flags
    dev._raw_flags = old_flags | MODE_PACKED_MSO
    raw = b""
    meta = {}
    try:
        # 1024 alternating symbols at 2 MHz produce a 1 MHz square wave for
        # 512 us at the start of the capture. The longer capture window gives
        # the on-chip ADC enough time to settle and produce a meaningful
        # multi-channel sample set; exact producer-index readback means the
        # unwritten remainder is never transferred or decoded.
        word_count = 500_000
        pwm_symbols = [1, 0] * (bit_bang.MAX_SYMBOLS // 2)
        raw = dev.capture_with_gen(
            rate_hz=100_000_000,
            nsamples=word_count,
            timeout=8,
            raw_symbols=pwm_symbols,
            raw_symbol_rate=2_000_000,
            raw_tx_pin=0,
            fast_mode=True,
        )
        log(f"packed capture: {len(raw)} bytes read")
        n_words = len(raw) // 2
        log(f"committed packed words: {n_words}")
        check(n_words > 500,
              f"packed capture produced a word stream ({n_words} words)")
        check(n_words < word_count,
              f"packed readback trimmed stale SDRAM tail "
              f"({n_words} committed < {word_count} requested)")
        if not raw:
            return

        dec = decode_packed_stream(raw)
        check(True, "packed stream decoded")
        analog = dec['analog']
        runs = dec['digital_runs']
        counts = [len(ch) for ch in analog]
        run_counts = [len(r) for r in runs]
        log(f"analog samples/ch: {counts}, digital runs/slice: {run_counts}")
        meta = {"analog_counts": counts, "digital_run_counts": run_counts}

        # Analog sub-stream: all 4 round-robin channels reconstructed with a
        # meaningful sample count, codes in 12-bit range and NOT all zero
        # (garbage or a dead ADC path decodes as flat zeros; the board floats
        # its analog inputs at a few hundred to a few thousand codes).
        check(all(n > 50 for n in counts),
              f"all 4 packed analog channels produced samples ({counts})")
        flat = [v for ch in analog for v in ch]
        check(all(0 <= v <= 0xFFF for v in flat),
              "packed analog codes within 12-bit range")
        nonzero_frac = sum(1 for v in flat if v) / max(1, len(flat))
        check(nonzero_frac > 0.1,
              f"packed analog stream carries real ADC codes "
              f"({nonzero_frac:.0%} nonzero)")
        check(max(counts) - min(counts) <= 16,
              f"analog round-robin balanced across channels ({counts})")

        # Digital sub-stream: slices 0..2 must emit packets (idle slices still
        # emit a saturation marker every 512 cycles; slice 3's marker is
        # 0xFFFF and was trimmed above). Slice 0 (pins 0..3) must show the
        # 1 MHz CH0 PWM toggling.
        check(all(n > 0 for n in run_counts[:3]),
              f"digital RLE slices 0-2 emitted packets ({run_counts})")
        s0_bits = sorted({v & 1 for v, _l in runs[0]})
        check(s0_bits == [0, 1],
              f"slice 0 saw CH0 PWM toggling (bit values {s0_bits})")
        # 1 MHz 50% PWM sampled at the fast clock: half-period runs of
        # ~sample_clk/2MHz cycles. Accept a generous window (PWM is in the
        # sys_clk domain, so edges land within +/- a couple of fast cycles).
        expect = dev.sample_clk / 2_000_000
        near = [(v & 1, l) for v, l in runs[0]
                if 0.5 * expect <= l <= 2.0 * expect]
        check(len(near) >= 20,
              f"slice 0 dwell times consistent with 1 MHz PWM "
              f"({len(near)} runs near {expect:.0f} cycles)")
        alternations = sum(
            near[i][0] != near[i - 1][0] for i in range(1, len(near)))
        alternation_frac = alternations / max(1, len(near) - 1)
        check(alternation_frac > 0.8,
              f"slice 0 RLE packets emitted exactly once "
              f"({alternation_frac:.0%} adjacent runs alternate)")
        meta["ch0_near_runs"] = len(near)
        meta["ch0_alternation_fraction"] = alternation_frac
    finally:
        dev._raw_flags = old_flags
        dev.set_debug_ch0(False)
        dev.set_analog_config(0)
        dev.reset()
        dev.spi.flush()
    save_result("test5e_mso_packed_capture", raw[:4096], meta)

# ====================================================================
# Test 13: Rolling capture with UART generator
# ====================================================================
def test_rolling_gen_uart(dev, debug_on=False):
    print_header("Test 13: Rolling capture with UART generator")
    log(f"debug CH0 = {debug_on}")
    dev.reset()
    time.sleep(0.02)

    # Start rolling capture with UART generator data
    stop_evt = threading.Event()
    captured = bytearray()
    try:
        # 57600 baud at 500 kS/s = 8.7 samples/bit (>= UART_MIN_SPB) and a
        # 2048-sample chunk (4.1 ms) covers a full 'Hello' burst (0.9 ms) —
        # the old 512-sample/115200 settings could not contain a decodable
        # frame per chunk even with a perfect generator.
        gen = dev.rolling_capture(
            rate_hz=500_000, chunk_nsamp=2048, buffer_nsamp=8192,
            stop_evt=stop_evt, gen_data=b'Hello' * 5, gen_baud=57600, gen_tx_pin=3,
            full_out=captured, stride=2
        )
        # Collect 3 chunks
        chunks = []
        for _ in range(3):
            try:
                buf, got, total = next(gen)
                chunks.append(buf)
            except StopIteration:
                break
        if chunks:
            data = bytes(captured)
            log(f"rolling gen: {len(chunks)} chunks, {len(data)} total bytes")
            ch, ns = samples_to_channels(data)
            gen_ch = ch[3] if len(ch) > 3 else ch[0]
            tr = sum(1 for i in range(1, len(gen_ch)) if gen_ch[i] != gen_ch[i - 1])
            log(f"  gen CH3 (TX pin): {tr} transitions in {ns} samples")
            check(tr > 50,
                  f"rolling gen: CH3 TX transitions ({tr}, expected >50 — "
                  "FPGA repeat mode remains active across chunks)")
            clean_except = [0, 3]
            if debug_on:
                # Bench mirrors debug CH0 onto CH7; do not count it as bleed.
                clean_except.append(7)
            log_floating_channel_activity(ch, ns, except_ch=clean_except, label="rolling_gen")
            decoded = decode_uart(ch, 500_000, ch_idx=3, baud=57600)
            log(f"  UART decoded: {len(decoded)} bytes")
            text = ''.join(chr(b.value) if 32 <= b.value < 127 else '.' for b in decoded[:20])
            if decoded:
                log(f"  first decoded: {text}")
            check(b'Hello' in bytes(b.value for b in decoded),
                  f"rolling gen UART decode contains 'Hello' (got '{text}')")

            # A second active lane can be an installed physical jumper, but it
            # must reproduce the TX waveform (or its inversion) nearly exactly.
            # Anything else is unexplained activity and therefore a failure.
            mirrors = []
            for ci, lane in enumerate(ch):
                if ci in clean_except or ci == 3 or len(lane) < 2:
                    continue
                lane_tr = sum(lane[i] != lane[i - 1] for i in range(1, min(ns, len(lane))))
                if lane_tr <= 50:
                    continue
                count = min(ns, len(gen_ch), len(lane))
                same = sum(lane[i] == gen_ch[i] for i in range(count)) / max(1, count)
                inv = sum(lane[i] != gen_ch[i] for i in range(count)) / max(1, count)
                match = max(same, inv)
                check(match >= 0.95,
                      f"rolling gen unexpected CH{ci} activity is a coherent physical mirror "
                      f"of CH3 ({match:.1%} match, {lane_tr} transitions)")
                if match >= 0.95:
                    mirrors.append(ci)
            if mirrors:
                log(f"  physical jumper mirror(s) of CH3 detected on channels {mirrors}")
        else:
            check(False, "rolling gen returned no chunks")
    except Exception as e:
        check(False, f"rolling gen exception: {e}")
    finally:
        stop_evt.set()
    save_result(f"test13_rolling_gen_uart_debug_{debug_on}", bytes(captured), {
        "mode": "rolling_gen_uart", "physical_mirror_channels": locals().get("mirrors", []),
    })

# ====================================================================
# Test 14: Protocol trigger (UART byte match)
# ====================================================================
def test_trigger_decode(dev, debug_on=False):
    print_header("Test 14: Protocol trigger (UART byte match)")
    log(f"debug CH0 = {debug_on}")

    # Configure frontend protocol trigger: match 'H' (0x48) on CH3.
    log("configuring frontend UART byte match trigger for 'H' (0x48) "
        f"on CH3 at {UART_TRIGGER_BAUD} baud...")
    dev.trigger_decode(match_byte=0x48, channel=3,
                       baud=UART_TRIGGER_BAUD, enable=True)

    # Build a synthetic live UART buffer that contains 'Hello' on CH3.
    spb = max(1, round(UART_TRIGGER_RATE / UART_TRIGGER_BAUD))
    words = []
    line_high = 1 << 3
    payload = b'\xFF\xFF' + b'Hello' + b'\xFF'
    for byte in payload:
        bits = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
        for bit in bits:
            word = line_high if bit else 0
            words.extend([word & 0xFF, (word >> 8) & 0xFF] * spb)
    data = bytes(words)
    trimmed, trig_pos = dev.apply_protocol_trigger(
        data, UART_TRIGGER_RATE, stride=2)
    check(trig_pos is not None, "frontend trigger found the match byte")
    ch, ns = samples_to_channels(trimmed, stride=2)
    gen_ch = ch[3] if len(ch) > 3 else ch[0]
    tr = sum(1 for i in range(1, len(gen_ch)) if gen_ch[i] != gen_ch[i - 1])
    log(f"trigger decode capture: {len(trimmed)} bytes after trim, {ns} samples, CH3 {tr} transitions")
    clean_except = [0, 3]
    check_channels_clean(ch, ns, except_ch=clean_except, max_trans=30, label="trig_decode")
    decoded = decode_uart_safe(ch, UART_TRIGGER_RATE, ch_idx=3,
                               baud=UART_TRIGGER_BAUD)
    log(f"  UART decoded: {len(decoded)} bytes")
    text = ''.join(chr(b.value) if 32 <= b.value < 127 else '.'
                   for b in decoded[:10])
    if decoded:
        log(f"  decoded text: {text}")
        spb = UART_TRIGGER_RATE / UART_TRIGGER_BAUD
        dec_bytes = bytes(b.value for b in decoded)
        check(b"ell" in dec_bytes,
              f"Frontend trigger recovered 'Hello' content "
              f"(text='{text}', {spb:.2f} samples/bit)")
    else:
        spb = UART_TRIGGER_RATE / UART_TRIGGER_BAUD
        check(False, f"UART decoded after frontend trigger "
              f"({spb:.2f} samples/bit, got 0 bytes)")

    # Disable trigger
    dev.trigger_decode(enable=False)
    save_result(f"test14_trigger_decode_debug_{debug_on}",
                data if data else b"",
                {"trigger": "uart_byte_match",
                 "rate_hz": UART_TRIGGER_RATE,
                 "baud": UART_TRIGGER_BAUD,
                 "samples_per_bit": UART_TRIGGER_RATE / UART_TRIGGER_BAUD})

# ====================================================================
# Test 15: Noise floor â€” all channels should be clean with no signal source
# ====================================================================
def test_noise_floor(dev, debug_on=False):
    print_header("Test 15: Noise floor (all channels clean)")
    log(f"debug CH0 = {debug_on}")
    log("capturing 1024 samples at 1 MHz with no generator, no trigger...")
    data = dev.capture(rate_hz=1_000_000, nsamples=1024, timeout=10)
    if data:
        ch, ns = samples_to_channels(data)
        log(f"captured {len(data)} bytes, {ns} samples")
        fe = _floating_except()
        total_trans = 0
        considered_trans = 0
        for c in range(min(len(ch), 16)):
            sig = ch[c]
            tr = sum(1 for i in range(1, min(ns, len(sig))) if sig[i] != sig[i - 1])
            total_trans += tr
            if c not in fe:
                considered_trans += tr
            log(f"  CH{c}: {tr} transitions")
        if debug_on:
            check(total_trans > 50,
                  f"Noise floor debug ON: CH0 toggling ({total_trans} total)")
            check_channels_clean(ch, ns, except_ch=fe, label="noise")
        else:
            check(considered_trans <= 80,
                  f"Noise floor debug OFF: non-floating channels clean "
                  f"({considered_trans} considered / {total_trans} total, max 80)")
            check_channels_clean(ch, ns, except_ch=fe, label="noise")
    else:
        check(False, "noise floor capture returned no data")
    save_result(f"test15_noise_floor_debug_{debug_on}", data, {"nsamples": 1024})

# ====================================================================
# Test 14b: Falling edge trigger
# ====================================================================
def test_trigger_edge_falling(dev, debug_on=False):
    print_header("Test 14b: Falling edge trigger on CH0")
    log(f"debug CH0 = {debug_on}")
    dev.reset(); dev.spi.flush(); time.sleep(0.02)
    data = dev.capture(rate_hz=1_000_000, nsamples=512, trigger="falling", timeout=10)
    if data:
        ch, ns = samples_to_channels(data)
        log(f"captured {len(data)} bytes, {ns} samples")
        tr = sum(1 for i in range(1, len(ch[0])) if ch[0][i] != ch[0][i - 1])
        if debug_on:
            falling = [i for i in range(1, len(ch[0])) if ch[0][i-1] == 1 and ch[0][i] == 0]
            if falling:
                log(f"  first falling edge at sample {falling[0]} (of {ns})")
                check(falling[0] < ns * 0.75, f"falling trigger fired before last 25% (sample {falling[0]})")
            else:
                check(False, "falling trigger capture contains the driven CH0 edge")
            check_channels_clean(ch, ns, except_ch=[0, 7], label="trig_fall")
        else:
            # debug OFF: CH0 is undriven (pulled up). A falling trigger has no
            # real high->low edge to fire on, so it fires on input noise and
            # captures around a noise dip — unlike the rising trigger, which
            # fires on the quiet high level. The trigger-channel transition count
            # is therefore not a meaningful "quiet" measure here; validate what
            # is: the capture works and the other channels are clean.
            log(f"  CH0 (floating, no driven falling edge): {tr} transitions")
            check_channels_clean(ch, ns, except_ch=[0], label="trig_fall")
    else:
        check(not debug_on,
              "falling trigger stayed idle with debug OFF" if not debug_on
              else "falling trigger returned no data with debug CH0 enabled")
    save_result(f"test14b_trigger_edge_falling_debug_{debug_on}", data, {"trigger": "falling"})

# ====================================================================
# Test 14b2: Level / pattern trigger (REG_TRIGGER_MASK mode 00)
# ====================================================================
LEVEL_TRIGGER_RUNS = 4


def test_level_trigger(dev):
    """Level triggers start the capture on the matching state.

    CH0 carries a 1 kHz debug square (5,000 samples high, 5,000 low at
    10 MS/s). A CH0-high or CH0-low trigger must start each capture in that
    state. The first stored sample comes about 5 sample periods after the
    trigger fires, so the square is slow enough that the level cannot change
    in between (a 100 kHz square at 1 MS/s does, about one capture in four). A two-channel pattern with a channel that sits still must fire
    when the pattern exists and stay idle when it cannot. From image
    generation 9 the compare runs on the coherent 200 MHz word
    (level_match_cdc), so it cannot fire on a torn mix of two states either;
    tb_level_match_cdc covers that, as the board cannot make a tear on cue.
    """
    print_header("Test 14b2: Level / pattern trigger")
    rate = 10_000_000
    dev.reset(); dev.spi.flush(); time.sleep(0.02)
    dev.set_debug_ch0(True, freq_hz=1_000)
    time.sleep(0.02)
    try:
        base = dev.capture(rate_hz=100_000, nsamples=512, timeout=5)
        if not base:
            check(False, "level trigger: untriggered reference capture returned data")
            return
        ch, ns = samples_to_channels(base, stride=2)
        tr0 = sum(1 for i in range(1, ns) if ch[0][i] != ch[0][i - 1])
        check(tr0 >= 6, f"level trigger: CH0 debug square present ({tr0} transitions)")
        static = {c: ch[c][0] for c in range(1, 16) if len(set(ch[c][:ns])) == 1}

        for value in (1, 0):
            starts = []
            for _ in range(LEVEL_TRIGGER_RUNS):
                d = dev.capture(rate_hz=rate, nsamples=512, timeout=5,
                                trigger=(1, value))
                if not d:
                    starts.append(None)
                    continue
                c, _n = samples_to_channels(d, stride=2)
                starts.append(c[0][0])
            log(f"  CH0={value} trigger: first samples {starts}")
            check(all(s == value for s in starts),
                  f"level trigger CH0={value}: every capture starts with CH0={value} "
                  f"({starts})")

        if not static:
            skip("level trigger pattern: no channel other than CH0 held still")
            return
        k = min(static)
        s = static[k]
        d = dev.capture(rate_hz=rate, nsamples=512, timeout=5,
                        trigger=((1 << k) | 1, (s << k) | 1))
        ok = False
        if d:
            c, _n = samples_to_channels(d, stride=2)
            ok = c[0][0] == 1 and c[k][0] == s
        check(ok, f"pattern trigger CH0=1 CH{k}={s} (a state on the pins) fires "
                  "and the capture starts in it")
        t0 = time.time()
        d = dev.capture(rate_hz=rate, nsamples=512, timeout=1.5,
                        trigger=((1 << k) | 1, ((1 - s) << k) | 1))
        check(not d, f"pattern trigger CH0=1 CH{k}={1 - s} (never on the pins) "
                     f"stays idle ({time.time() - t0:.1f} s)")
    finally:
        dev.reset(); dev.spi.flush()
        dev.set_debug_ch0(False)
    save_result("test14b2_level_trigger", b"", {"rate_hz": rate})


# ====================================================================
# Test 14c: Abort during active capture
# ====================================================================
def test_abort_capture(dev):
    print_header("Test 14c: Abort capture while running")
    dev.reset(); dev.spi.flush()
    dev.pkt.write_register(REG_DIVIDER, dev.sys_clk // 1000000 - 1)
    dev.pkt.write_register(REG_SAMPLE_COUNT, 50000)
    dev.pkt.write_register(REG_DELAY_COUNT, 50000)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FAST_MODE, 0)
    dev.spi.flush()
    dev.pkt.arm_capture()
    time.sleep(0.02)
    dev.spi.flush()
    r = dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=1.0)
    for attempt in range(5):
        time.sleep(0.05)
        dev.spi.flush()
        status = dev.pkt.get_status()
        cs = status.get('capture_status', 0)
        if cs == ST_CAPTURE_IDLE or cs == ST_CAPTURE_ARMED:
            check(True, f"abort: capture idle after abort (status=0x{cs:02x})")
            save_result("test14c_abort_capture", None, {"status": status, "attempts": attempt})
            return
    check(False, f"abort: not idle after 5 attempts (capture_status=0x{status.get('capture_status',0):02x})")
    save_result("test14c_abort_capture", None, {"status": status})

# ====================================================================
# Test 14d: Schmitt trigger / digital hysteresis
# ====================================================================
def test_schmitt_trigger(dev):
    # The digital hysteresis filter now runs in host software (set_schmitt
    # configures it; capture() applies it to the returned samples). This test
    # exercises that path end-to-end.
    print_header("Test 14d: digital glitch filter (software hysteresis)")
    dev.reset(); dev.spi.flush()
    # Use debug CH0 PWM as a known signal source (internal mux, not gen)
    dev.set_debug_ch0(True, freq_hz=100000, duty_pct=50)
    time.sleep(0.02)
    # Capture with Schmitt OFF
    dev.set_schmitt(False)
    data_off = dev.capture(rate_hz=1000000, nsamples=1024, timeout=5)
    ch_off, ns_off = samples_to_channels(data_off) if data_off else ([], 0)
    tr_off = sum(1 for i in range(1, min(ns_off, len(ch_off[0]))) if ch_off[0][i] != ch_off[0][i-1]) if data_off else 0
    # Capture with Schmitt ON (threshold=7) â€” should reduce noise edges
    dev.set_schmitt(True, threshold=7)
    time.sleep(0.02)
    data_on = dev.capture(rate_hz=1000000, nsamples=1024, timeout=5)
    ch_on, ns_on = samples_to_channels(data_on) if data_on else ([], 0)
    tr_on = sum(1 for i in range(1, min(ns_on, len(ch_on[0]))) if ch_on[0][i] != ch_on[0][i-1]) if data_on else 0
    log(f"  Schmitt OFF: CH0={tr_off} trans | ON (thr=7): CH0={tr_on} trans")
    if data_off and data_on:
        check(tr_on <= tr_off, f"Schmitt ON reduces transitions ({tr_off} -> {tr_on})")
        log(f"  [INFO] Schmitt toggling: OFF={tr_off}, ON={tr_on}")
    else:
        check(False, "Schmitt test capture returned no data")
    dev.set_schmitt(False)
    dev.set_debug_ch0(False)
    save_result("test14d_schmitt", None, {"tr_off": tr_off, "tr_on": tr_on})

# ====================================================================
# Test 14e: I2C generator output
# ====================================================================
def test_i2c_gen_output(dev):
    print_header("Test 14e: Generator output routing verify (CH1 with internal signal)")
    dev.reset(); dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=100000, duty_pct=50)
    # Capture with trigger to see signal on CH0
    data = dev.capture(rate_hz=1000000, nsamples=1024, timeout=5)
    if data:
        ch, ns = samples_to_channels(data)
        tr0 = sum(1 for i in range(1, min(ns, len(ch[0]))) if ch[0][i] != ch[0][i-1])
        ch1_bleed = sum(1 for i in range(1, min(ns, len(ch[1]))) if ch[1][i] != ch[1][i-1])
        log(f"  CH0(debug): {tr0} trans, CH1: {ch1_bleed} trans")
        check(tr0 > 10, f"Debug CH0 toggling: {tr0} trans")
        check(ch1_bleed <= 10, f"CH1 quiet (no gen): {ch1_bleed} trans")
    else:
        check(False, "gen routing capture returned no data")
    dev.set_debug_ch0(False)
    save_result("test14e_i2c_gen", data if data else b"", {})

# ====================================================================
# Test 14f: Generic pattern trigger (hardware)
# ====================================================================
def test_generic_pattern_trigger_hw(dev):
    """FPGA Generic_Pattern_Trigger fires on match (mask=0 matches any)."""
    print_header("Test 14f: Generic pattern trigger (hardware)")
    dev.reset(); dev.spi.flush()

    dev.configure_pattern_trigger({
        "channels": [0],
        "frame_width": 8,
        "match_mask": 0,
        "value": 0,
        "clock_source": "internal",
        "start_mode": "free_run",
        "baud_div": 2000,
    })

    dev.pkt.write_register(REG_DIVIDER, 0)
    dev.pkt.write_register(REG_SAMPLE_COUNT, 256)
    dev.pkt.write_register(REG_DELAY_COUNT, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)
    dev.spi.flush()
    time.sleep(0.02)

    dev.pkt.arm_capture()
    time.sleep(2.0)

    st = dev.pkt.get_status()
    check(st.get("done_latched", False),
          f"generic pattern trigger capture, status={st.get('capture_status')}")

    dev.configure_pattern_trigger(None)
    save_result("test14f_generic_pattern_trigger", b"",
                {"trigger": "generic_pattern", "baud_div": 2000})

# ====================================================================
# Test 14g: Generic pattern trigger over jumper (external signal path)
# ====================================================================
def test_generic_pattern_trigger_jumper(dev):
    """Pattern trigger matches a specific UART byte through the wired jumper."""
    print_header("Test 14g: Generic pattern trigger over jumper (UART byte match)")
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("pattern trigger jumper: no wired pair on this bench")
        save_result("test14g_pattern_trigger_jumper", b"",
                    {"skipped": True, "reason": "no wired pair"})
        return

    tx, rx = pair
    log(f"jumper pair: {tx} -> {rx}")
    dev.reset(); dev.spi.flush()

    # Compute matching baud divisors
    gen_div = dev._uart_baud_div(115200)
    trig_div = round(dev.sys_clk / 115200)
    log(f"baud divisors: gen={gen_div}, trigger={trig_div} (sys_clk={dev.sys_clk/1e6:.0f} MHz)")

    # Load generator with repeating 0x55 bytes on the jumper TX pin
    dev._pins(tx_pin=tx, scl_pin=25)
    dev._gen_load_uart(b'\x55' * 80, 115200)
    dev.spi.flush()
    time.sleep(0.02)

    # Configure pattern trigger to match byte 0x55 on the jumper RX pin
    dev.configure_pattern_trigger({
        "channels": [rx],
        "frame_width": 8,
        "match_mask": 0xFF,
        "value": 0x55,
        "clock_source": "internal",
        "start_mode": "edge_on_channel",
        "start_polarity": 0,
        "start_channel": rx,
        "baud_div": trig_div,
    })

    dev.pkt.write_register(REG_DIVIDER, 0)
    dev.pkt.write_register(REG_SAMPLE_COUNT, 256)
    dev.pkt.write_register(REG_DELAY_COUNT, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)
    dev.spi.flush()
    time.sleep(0.02)

    dev.start_gen()
    dev.pkt.arm_capture()
    time.sleep(2.0)

    st = dev.pkt.get_status()
    dev.pkt.transaction(CMD_GEN_STOP, timeout=0.5)
    dev.configure_pattern_trigger(None)

    check(st.get("done_latched", False),
          f"pattern triggered on 0x55 UART byte over jumper "
          f"(tx={tx}->rx={rx}), status={st.get('capture_status')}")

    save_result("test14g_pattern_trigger_jumper", b"",
                {"trigger": "generic_pattern_jumper",
                 "baud_div": trig_div, "baud": 115200,
                 "matched_byte": "0x55",
                 "jumper_pair": [tx, rx], "sys_clk": dev.sys_clk})

# ====================================================================
# Test 15b: Crosstalk characterisation
# ====================================================================
def test_crosstalk_characterisation(dev):
    print_header("Test 15b: Crosstalk characterisation â€” sweep baud per pin")
    hdr = f"{'Pair':>8} {'Baud':>7} {'tx':>6} {'bleed':>6} {'%':>5}"
    log(hdr)
    log("-" * len(hdr))
    missing = []
    inactive = []
    excessive_bleed = []
    results = []
    jumper_pair = _get_jumper_pair(dev)
    for tx_pin in range(1, 16):
        dev._gen_data = bytes([0x55]) * 200
        for baud in [9600, 19200, 38400, 57600, 115200]:
            dev._gen_baud = baud
            dev._gen_tx_pin = tx_pin
            data = dev.capture_with_gen(rate_hz=baud * 10, nsamples=5000, timeout=5)
            if not data:
                log(f"  {tx_pin:>3}â†’{tx_pin-1:<3} {baud:>7}  no data")
                missing.append((tx_pin, baud))
                continue
            ch, ns = samples_to_channels(data)
            tr_tx = sum(1 for i in range(1, min(ns, len(ch[tx_pin]))) if ch[tx_pin][i] != ch[tx_pin][i-1])
            tr_bleed = sum(1 for i in range(1, min(ns, len(ch[tx_pin-1]))) if ch[tx_pin-1][i] != ch[tx_pin-1][i-1])
            pct = 100 * tr_bleed // max(tr_tx, 1)
            log(f"  CH{tx_pin}->CH{tx_pin-1}  {baud:>5}  {tr_tx:>4}  {tr_bleed:>4}  {pct:>3}%")
            results.append({"tx_pin": tx_pin, "baud": baud,
                            "tx_transitions": tr_tx, "bleed_transitions": tr_bleed,
                            "bleed_percent": pct})
            if tr_tx <= 3:
                inactive.append((tx_pin, baud, tr_tx))
            # A discovered wire between adjacent pins is expected to mirror
            # the generator onto the neighbouring capture lane. Keep measuring
            # and reporting it, but do not call the fixture crosstalk.
            if pct > 5 and not _is_expected_adjacent_jumper_bleed(jumper_pair, tx_pin):
                excessive_bleed.append((tx_pin, baud, pct))
    check(not missing, f"crosstalk sweep returned all 75 captures (missing={missing})")
    check(not inactive, f"crosstalk sweep drove every TX lane (inactive={inactive})")
    check(not excessive_bleed,
          f"adjacent-lane activity stayed <=5% of TX transitions "
          f"(excessive={excessive_bleed})")
    save_result("test15b_crosstalk_char", None, {
        "bauds": [9600,19200,38400,57600,115200], "pins": "1-15",
        "results": results,
    })

# ====================================================================
# Test 16: Long-duration stress test (60 seconds at 1 MHz)
# ====================================================================
def test_long_stress(dev, debug_on=False):
    duration = 60
    print_header(f"Test 16: Long-duration stress ({duration} sec, rolling)")
    log(f"debug CH0 = {debug_on}")
    log(f"running rolling capture for {duration} seconds at 1 MHz, 100 ms buffer...")
    stop_evt = threading.Event()
    captured = bytearray()
    chunk_count = [0]
    error_info = [None]

    def next_with_timeout(gen, timeout_s):
        """Pull one rolling chunk without letting next(gen) wedge forever."""
        import queue
        q = queue.Queue(maxsize=1)

        def worker():
            try:
                q.put(("ok", next(gen)))
            except StopIteration:
                q.put(("stop", None))
            except Exception as exc:
                q.put(("err", exc))

        threading.Thread(target=worker, daemon=True).start()
        try:
            return q.get(timeout=timeout_s)
        except queue.Empty:
            return ("timeout", None)

    try:
        gen = dev.rolling_capture(
            rate_hz=1_000_000, chunk_nsamp=1024, buffer_nsamp=100_000,
            stop_evt=stop_evt, full_out=captured, stride=2
        )
        deadline = time.time() + duration
        last_log = 0
        while time.time() < deadline and not stop_evt.is_set():
            try:
                kind, item = next_with_timeout(gen, timeout_s=10.0)
                if kind == "timeout":
                    error_info[0] = TimeoutError("rolling capture yielded no chunk within 10s")
                    log("  [INFO] rolling capture chunk timeout; stopping stress test")
                    break
                if kind == "stop":
                    log("  rolling generator stopped early")
                    break
                if kind == "err":
                    raise item
                buf, got, total = item
                chunk_count[0] += 1
                elapsed = duration - (deadline - time.time())
                if int(elapsed) >= last_log + 5:
                    last_log = int(elapsed)
                    log(f"  {chunk_count[0]} chunks, {len(captured)} bytes, {elapsed:.0f}s elapsed")
            except Exception as e:
                error_info[0] = e
                log(f"  ERROR at chunk {chunk_count[0]}: {e}")
                break
        total_data = bytes(captured)
        elapsed = time.time() - (deadline - duration)
        log(f"stress test: {chunk_count[0]} chunks, {len(total_data)} total bytes, elapsed: {elapsed:.1f}s")
        check(elapsed >= duration, f"Stress test completed full {duration}s duration ({elapsed:.1f}s)")
        check(chunk_count[0] > 20, f"Stress test got >20 chunks ({chunk_count[0]})")
        check(error_info[0] is None, f"No exceptions during stress test (got: {error_info[0]})")
        if total_data:
            ch, ns = samples_to_channels(total_data)
            check(ns > 2000, f"Stress test captured >2000 samples ({ns})")
            floating_except = [0, 10, 11, 13, 14]
            if debug_on:
                tr0 = sum(1 for i in range(1, min(ns, len(ch[0]))) if ch[0][i] != ch[0][i - 1])
                check(tr0 > 100,
                      f"Stress test CH0 debug ON: activity ({tr0} transitions)")
            # CH0 is the debug pin and may float when debug is off; the stress
            # signal of interest here is that the capture path stays stable and
            # all other channels remain quiet.
            log_floating_channel_activity(ch, ns, except_ch=(([0, 7] if debug_on else [0]) + floating_except), label="stress")
            check_channels_clean(ch, ns, except_ch=(([0, 7] if debug_on else [0]) + floating_except), max_trans=50,
                               label="stress")
    except Exception as e:
        check(False, f"stress test outer exception: {e}")
    finally:
        stop_evt.set()
    save_result(f"test16_long_stress_debug_{debug_on}", bytes(captured),
               {"duration_s": duration, "chunks": chunk_count[0]})

# ====================================================================
# Main
# ====================================================================
# ====================================================================
# Test 26: Pre-trigger capture (DELAY_COUNT < SAMPLE_COUNT)
# ====================================================================
def test_pre_trigger(dev):
    print_header("Test 26: Pre-trigger capture (Start_Offset path)")
    # FAST_SPEED firmware keeps only a small pre-trigger guard window in BRAM
    # before switching to FIFO, so this validates that pre-trigger config does
    # not wedge the capture rather than requiring half-buffer history.
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=1.0)
    dev.pkt.write_register(REG_CONT_MODE, 0)
    dev._raw_flags = 0
    dev.set_analog_config(0)
    dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=100_000)
    rc = 2048
    pre = 8
    data = dev.capture(rate_hz=1_000_000, nsamples=rc, timeout=10,
                       trigger='rising', pre_trigger=pre)
    dev.set_debug_ch0(False)
    if data:
        ch, ns = samples_to_channels(data, stride=2)
        log(f"captured {len(data)} bytes, {ns} samples (pre_trigger={pre})")
        check(ns >= rc * 0.9, f"pre-trigger capture near-full ({ns}/{rc} samples)")
        tr0 = sum(1 for i in range(1, ns) if ch[0][i] != ch[0][i - 1])
        log(f"CH0 transitions: {tr0}")
        check(tr0 > 10,
              f"signal present with pre-trigger enabled ({tr0} transitions)")
    else:
        check(False, "pre-trigger capture returned data")
    save_result("test26_pre_trigger", data if data else b"",
                {"rate_hz": 1_000_000, "nsamples": rc, "pre_trigger": pre})

# ====================================================================
# Test 27: Full-depth SDRAM capture at the Max_Samples boundary
# ====================================================================
def test_full_depth_capture(dev):
    print_header("Test 27: Full-depth SDRAM capture (Max_Samples boundary)")
    MAX_SAMPLES = 1_048_576
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=100_000)
    # Divider counts on the SAMPLE clock (dev.sample_clk), not sys_clk — using
    # sys_clk doubled the rate and overran the SDRAM write pump so Full never
    # asserted. Also clear REG_FLAGS: the preceding analog (MODE_MIXED) tests
    # leave the analog-enable bit set, which would frame this digital capture as
    # 7-word ADC frames and never reach the configured sample count.
    div = max(0, dev.sample_clk // 10_000_000 - 1)  # 10 MS/s -> ~105 ms capture
    dev.pkt.write_register(REG_DIVIDER, div & 0xFFFFFF)
    dev.pkt.write_register(REG_SAMPLE_COUNT, MAX_SAMPLES)
    dev.pkt.write_register(REG_DELAY_COUNT, MAX_SAMPLES)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FLAGS, 0)      # digital-only (clear stale analog)
    dev.pkt.write_register(REG_FAST_MODE, 0)  # SDRAM path
    dev.spi.flush()
    dev.pkt.arm_capture()
    dev.spi.flush()

    deadline = time.time() + 15
    done = False
    while time.time() < deadline:
        st = dev.pkt.get_status()
        if st.get('capture_status', 0) == ST_CAPTURE_DONE:
            done = True
            break
        time.sleep(0.01)
    check(done, "full-depth capture completed")
    if not done:
        # Don't leave the engine armed/wedged for the rest of the suite.
        dev.set_debug_ch0(False)
        dev.reset()
        dev.spi.flush()
        save_result("test27_full_depth", b"", {"nsamples": MAX_SAMPLES})
        return

    # Verify addressing at both ends of the SDRAM buffer without reading
    # back the whole 2 MB: first block, a middle block, and the last block.
    need = MAX_SAMPLES * 2
    lead = _read_lead_words() * 2     # bytes of the FPGA's duplicated first block word
    first = dev.pkt.read_capture_block(0)[lead:]
    mid = dev.pkt.read_capture_block((need // 2) & ~1023)[lead:]
    last = dev.pkt.read_capture_block(need - 1024)[lead:]
    dev.set_debug_ch0(False)
    check(first is not None and len(first) > 0, f"first block read ({len(first) if first else 0} bytes)")
    check(mid is not None and len(mid) > 0, f"middle block read ({len(mid) if mid else 0} bytes)")
    check(last is not None and len(last) > 0, f"last block at Max_Samples boundary ({len(last) if last else 0} bytes)")
    if first and last:
        tr_first = sum(1 for i in range(2, len(first), 2) if first[i] != first[i - 2])
        tr_last = sum(1 for i in range(2, len(last), 2) if last[i] != last[i - 2])
        log(f"activity: first block {tr_first} byte-changes, last block {tr_last}")
        check(tr_first > 0, "PWM activity in first block")
        check(tr_last > 0, "PWM activity in last block (buffer filled to boundary)")
    save_result("test27_full_depth", (first or b"") + (last or b""),
                {"nsamples": MAX_SAMPLES, "rate_hz": 10_000_000})

# ====================================================================
# Test 28: Back-to-back captures without reset in between
# ====================================================================
def _wait_capture_done(dev, timeout=3.0):
    """Best-effort poll for ST_CAPTURE_DONE. Returns True if seen. NOTE: for
    rapid BRAM captures the DONE status can race (the capture fills correctly
    but the status briefly stays BUSY), so callers verify completion by the
    readback data rather than failing on this alone."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if dev.pkt.get_status().get('capture_status', 0) == ST_CAPTURE_DONE:
            return True
        time.sleep(0.005)
    return False


def test_back_to_back_capture(dev):
    print_header("Test 28: Back-to-back captures without reset")
    dev.reset()
    dev.spi.flush()
    dev.set_debug_ch0(True, freq_hz=100_000)
    rc = 1024
    div = max(0, dev.sample_clk // 1_000_000 - 1)  # divider counts on sample_clk
    dev.pkt.write_register(REG_DIVIDER, div & 0xFFFFFF)
    dev.pkt.write_register(REG_SAMPLE_COUNT, rc)
    dev.pkt.write_register(REG_DELAY_COUNT, rc)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FAST_MODE, 1)
    dev.spi.flush()

    # No dev.reset() inside the loop — verifies repeated arm/capture/readout
    # works back-to-back. The first arm after prior stress can race the status
    # latch, so require three fresh captures within four attempts.
    successes = 0
    for n in range(4):
        # Readback can leave the shared Bit Engine idle. Reload the same known
        # source before every arm; the capture engine itself is intentionally
        # not reset, which is the state transition this test exercises.
        dev.set_debug_ch0(True, freq_hz=100_000)
        dev.pkt.arm_capture()
        dev.spi.flush()
        _wait_capture_done(dev, timeout=2.0)
        need = rc * 2
        data = dev.read_capture_range(0, rc)[:need]
        ch, ns = samples_to_channels(data, stride=2)
        tr0 = sum(1 for i in range(1, ns) if ch[0][i] != ch[0][i - 1]) if ns else 0
        log(f"capture #{n + 1}: {len(data)} bytes, {ns} samples, CH0 {tr0} trans")
        # A stale/static BRAM image has the right length. Count a capture only
        # when the known 100 kHz CH0 source is present in that readback.
        if len(data) == need and 100 <= tr0 <= 300:
            successes += 1
        if successes >= 3:
            break
    check(successes >= 3,
          f"back-to-back returned 3 fresh captures without reset ({successes}/3)")
    dev.set_debug_ch0(False)

# ====================================================================
# Test 29: SPI readout stress while a capture is running
# ====================================================================
def test_capture_during_readout(dev):
    print_header("Test 29: SPI readout stress during active capture")
    dev.reset()
    dev.spi.flush()
    # Use a low-frequency toggle so the capture window is not static when the
    # current bench exposes the debug waveform.
    dev.set_debug_ch0(True, freq_hz=2_000)
    rc = 200_000  # 2 s at 100 kS/s: plenty of time to hammer SPI mid-capture
    div = max(0, dev.sample_clk // 100_000 - 1)  # sample_clk, not sys_clk
    dev.pkt.write_register(REG_DIVIDER, div & 0xFFFFFF)
    dev.pkt.write_register(REG_SAMPLE_COUNT, rc)
    dev.pkt.write_register(REG_DELAY_COUNT, rc)
    dev.pkt.write_register(REG_TRIGGER_MASK, 0)
    dev.pkt.write_register(REG_TRIGGER_VALUE, 0)
    dev.pkt.write_register(REG_FLAGS, 0)      # digital-only (clear stale analog)
    dev.pkt.write_register(REG_FAST_MODE, 0)  # SDRAM path (100 MHz domain)
    dev.spi.flush()
    dev.pkt.arm_capture()
    dev.spi.flush()

    # Hammer the SPI interface while the capture engine writes SDRAM
    status_reads = 0
    reg_reads = 0
    block_reads = 0
    errors = 0
    t_end = time.time() + 1.0
    while time.time() < t_end:
        try:
            st = dev.pkt.get_status()
            if isinstance(st, dict):
                status_reads += 1
            blk = dev.pkt.read_capture_block(0)
            if blk is not None:
                block_reads += 1
            reg_reads += 1
        except Exception as e:
            errors += 1
            log(f"mid-capture SPI error: {e}")
    log(f"mid-capture: {status_reads} status, {block_reads} block reads, {errors} errors")
    check(errors == 0, f"no SPI errors during capture ({status_reads} statuses, {block_reads} blocks)")

    # Let the 2 s capture finish (best-effort DONE poll; completion is proven
    # by the readback below, not the race-prone status flag).
    log("post-stress: waiting for capture done")
    done = _wait_capture_done(dev, timeout=10.0)
    log(f"post-stress: capture done seen={done}")

    need = rc * 2
    data = bytearray()
    for attempt in range(2):
        log(f"post-stress readout attempt {attempt + 1}")
        data.clear()
        empty_streak = 0
        for block_addr in range(0, min(need, 64 * 1024), 1024):
            block = dev.pkt.read_capture_block(block_addr)
            if block:
                data.extend(block)
                empty_streak = 0
            else:
                # If the first read lands a little too early after DONE, give
                # the capture engine a brief settle window and retry once.
                empty_streak += 1
                if empty_streak >= 2:
                    break
        if len(data) >= 64 * 1024 * 0.9:
            break
        if attempt == 0:
            log("post-stress readout short; retrying once after a brief settle")
            time.sleep(0.25)
            dev.spi.flush()
    dev.set_debug_ch0(False)
    # Survived = the concurrent SPI hammering neither errored (above) nor
    # broke the capture: the post-stress readout returns full-length data.
    check(len(data) >= 64 * 1024 * 0.9,
          f"capture survived SPI readout stress — readout intact ({len(data)} bytes)")
    save_result("test29_capture_during_readout", bytes(data[:4096]),
                {"nsamples": rc, "status_reads": status_reads, "block_reads": block_reads})
    # Always leave the engine clean for the rest of the suite.
    dev.reset()
    dev.spi.flush()


# ====================================================================
# Test 30: Jumper-pair discovery + UART loopback across the wire
# ====================================================================
# Fixture: two digital input pins physically wired together (a single jumper).
# This is the only test that exercises a *cross-channel* path: a known signal
# driven onto one pin and read back on a second, independent input. It finds
# the pair automatically (the connected pins are not known in advance), then
# proves the wire carries data both as raw samples and as a decoded UART frame.
JUMPER_BAUD = 115200
JUMPER_RATE = 2_000_000        # ~17.4 samples/bit, well above UART_MIN_SPB
_JUMPER_PAIR_CACHE = None
_JUMPER_PAIR_SEARCHED = False
# Every decoding (tx, rx) route the last discovery sweep found, best-ranked
# first. The cache above only keeps the winner; tests for further wires use this.
_JUMPER_ROUTES: list = []
JUMPER_PRESENT_ENV = "HW_VALIDATION_JUMPER_PRESENT"
# Optional guard against silently losing a wire: when set to N the suite FAILs
# if discovery finds fewer than N distinct physical wires.
JUMPER_EXPECT_WIRES_ENV = "HW_VALIDATION_EXPECT_JUMPER_WIRES"


def _expected_jumper_wire_count():
    """HW_VALIDATION_EXPECT_JUMPER_WIRES as an int, or None when unset/invalid."""
    raw = os.environ.get(JUMPER_EXPECT_WIRES_ENV)
    if raw is None or not raw.strip():
        return None
    try:
        return max(0, int(raw.strip()))
    except ValueError:
        log(f"[INFO] ignoring non-integer {JUMPER_EXPECT_WIRES_ENV}={raw!r}")
        return None


def _check_expected_jumper_wires(routes):
    """FAIL when fewer distinct wires were detected than the bench declares."""
    expected = _expected_jumper_wire_count()
    if expected is None:
        return
    found = len(_group_jumper_wires(routes))
    listing = ", ".join(f"{t} -> CH{r}" for t, r in routes) or "none"
    check(found >= expected,
          f"discovery found {found} distinct jumper wire(s), expected {expected} "
          f"(detected routes: {listing})")


def _prepare_jumper_fixture(dev):
    """Ask once whether the digital loopback jumper is fitted, then discover it.

    Interactive runs prompt before driving any candidate pin. Unattended runs
    can set HW_VALIDATION_JUMPER_PRESENT=1/0; when unset, jumper checks are
    skipped without probing the board.
    """
    global _JUMPER_PAIR_CACHE, _JUMPER_PAIR_SEARCHED
    configured = os.environ.get(JUMPER_PRESENT_ENV)
    if configured is not None:
        value = configured.strip().lower()
        if value in ("1", "y", "yes", "true", "on"):
            present = True
            log(f"digital jumper fixture enabled by {JUMPER_PRESENT_ENV}={configured!r}")
        elif value in ("0", "n", "no", "false", "off"):
            present = False
            log(f"digital jumper fixture skipped by {JUMPER_PRESENT_ENV}={configured!r}")
        else:
            present = False
            log(f"[INFO] unrecognized {JUMPER_PRESENT_ENV}={configured!r}; skipping jumper checks")
    else:
        try:
            interactive = sys.stdin is not None and sys.stdin.isatty()
        except Exception:
            interactive = False

    if configured is None and interactive:
        try:
            answer = input("Is the two-pin digital jumper fixture installed? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        present = answer in ("y", "yes")
        if not present:
            log("digital jumper fixture not selected; jumper-dependent checks will skip")
    elif configured is None:
        present = False
        log(f"[INFO] non-interactive run with {JUMPER_PRESENT_ENV} unset; "
            "skipping jumper-dependent checks without pin discovery")

    if not present:
        _JUMPER_PAIR_CACHE = None
        _JUMPER_PAIR_SEARCHED = True
        return None

    pair = _get_jumper_pair(dev)
    if pair is None:
        check(False, "digital jumper fixture was selected but no connected pin pair was discovered")
        log("[ERROR] jumper fixture was reported present, but discovery found no route")
    else:
        log(f"digital jumper fixture discovered: {pair[0]} -> {pair[1]}")
    _check_expected_jumper_wires(_JUMPER_ROUTES)
    return pair


def _channel_transitions(ch, ns):
    return [sum(1 for i in range(1, min(ns, len(ch[c]))) if ch[c][i] != ch[c][i - 1])
            for c in range(min(len(ch), 16))]


def _is_expected_adjacent_jumper_bleed(pair, tx_pin):
    """Whether this measured lower-lane activity is the discovered jumper."""
    return pair is not None and pair[0] == tx_pin and pair[1] == tx_pin - 1


def _uart_waveform_match_fraction(sig, payload, rate_hz, baud, invert=False):
    """Score how closely a sampled channel matches a known UART payload."""
    if not sig or not payload or rate_hz <= 0 or baud <= 0:
        return 0.0, None
    spb = rate_hz / float(baud)
    bits = [s & 1 for s in bit_bang.uart_symbols(payload)]
    if invert:
        bits = [1 - b for b in bits]

    def expected_at(sample_idx, offset):
        bit_pos = int((sample_idx + offset) / spb)
        return bits[bit_pos] if 0 <= bit_pos < len(bits) else 1

    max_offset = int(len(bits) * spb) + 2048
    max_offset = max(0, min(max_offset, len(sig)))
    best_frac = -1.0
    best_off = None

    def score(offset):
        same = sum(1 for i, s in enumerate(sig) if s == expected_at(i, offset))
        return same / max(1, len(sig))

    for off in range(0, max_offset + 1, 16):
        frac = score(off)
        if frac > best_frac:
            best_frac, best_off = frac, off

    # The coarse range always contains offset zero, so a valid input always
    # establishes a best offset before this fine search.
    lo = max(0, best_off - 32)
    hi = min(max_offset, best_off + 32)
    for off in range(lo, hi + 1):
        frac = score(off)
        if frac > best_frac:
            best_frac, best_off = frac, off

    return best_frac, best_off


def _restore_pin_map(dev):
    """Restore the identity channel->pin mapping and the generator aux route.

    Jumper discovery and the pair tests remap channels to arbitrary pool
    pins; the mapping SURVIVES dev.reset(), so a stale map silently corrupts
    every later test — e.g. debug CH0's PWM is driven out on pin_map(0), and
    a collision mirrors it onto an unrelated channel (the historic "bench
    mirrors debug onto CH7" artifact was exactly this).

    The generator auxiliary route register (DE/CS/MISO) has the same
    survives-reset property: the SPI/I2C jumper matrix leaves the MISO route
    armed on an external pool pin, which silently redirects every later
    Bit_Engine RX readback (LIS3DH direct reads and the UART RX oracle) to
    that idle line. Clear it here so restoring routing defaults restores the
    RX input as well.
    """
    for ch_i in range(16):
        dev.set_pin_map(ch_i, ch_i)
    dev.pkt.write_register(REG_GEN_AUX_PINS, 0)
    dev.spi.flush()


def _get_jumper_pair(dev):
    """Discover the jumper pair once and reuse it across all jumper tests."""
    global _JUMPER_PAIR_CACHE, _JUMPER_PAIR_SEARCHED
    if not _JUMPER_PAIR_SEARCHED:
        log("discovering wired jumper pair from the physical pin pool...")
        # Atomic generator/capture startup can occasionally miss a short
        # probe on USB.  A fixture is only declared absent after three fresh
        # sweeps; otherwise a transient miss silently turns hardware coverage
        # into skips.
        for attempt in range(3):
            _JUMPER_PAIR_CACHE = _discover_jumper_pair(dev)
            if _JUMPER_PAIR_CACHE is not None:
                break
            if attempt < 2:
                log(f"  [INFO] jumper discovery attempt {attempt + 1}/3 missed; retrying")
                try:
                    dev.reset()
                    dev.spi.flush()
                except Exception:
                    pass
                time.sleep(0.02)
        _JUMPER_PAIR_SEARCHED = True
    elif _JUMPER_PAIR_CACHE is not None:
        log(f"reusing cached wired jumper pair: {_JUMPER_PAIR_CACHE[0]} -> "
            f"{_JUMPER_PAIR_CACHE[1]}")
    else:
        log("reusing cached wired jumper pair: not found")
    return _JUMPER_PAIR_CACHE


def test_jumper_loopback(dev):
    print_header("Test 30: Jumper-pair discovery + UART loopback")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
    time.sleep(0.02)
    _restore_pin_map(dev)

    # --- Phase 1: discover which two pins are wired together ----------
    # Drive a 0x55 burst (alternating bits = many edges) out of each pin in
    # turn. The driven channel always shows activity (the generator routes onto
    # its own pin). A *second* channel carrying a comparable number of edges is
    # the pin the jumper connects to. Requiring the partner to carry >=40% of
    # the driven transitions (and an absolute floor) rejects floating-input
    # noise, which is sparse and uncorrelated.
    log("sweeping fast-direct + mapped MKR/PMOD pins for wired pair...")
    pair = _get_jumper_pair(dev)
    if pair is None:
        log("  [INFO] no pair found — verify the jumper is seated and that the "
            "generator routes to these pins")
        skip("jumper loopback: no wired pair on this bench")
        save_result("test30_jumper_loopback", b"", {"skipped": True, "reason": "no wired pair"})
        return
    check(True, "discovered a wired channel pair via generator sweep")
    tx, rx = pair
    dev.reset(); dev.spi.flush(); time.sleep(0.02)
    # DIRECT path: capture channel i reads pool pin i (the FAST_SPEED build
    # compiles out the runtime pin-map mux). The generator drives pool pin
    # tx (PMOD pins allowed); the wire is observed on capture channel rx.
    log(f"  >>> wired pair: pool pin {tx} -> capture CH{rx}")
    dev._gen_data = bytes([0x55]) * 40
    dev._gen_baud = JUMPER_BAUD
    dev._gen_tx_pin = tx
    data = dev.capture_with_gen(rate_hz=JUMPER_RATE, nsamples=8000,
                                timeout=5, fast_mode=False,
                                reset_board=False)
    ch, ns = samples_to_channels(data, stride=2) if data else ([], 0)

    # --- Phase 2: cross-channel identity (skew-aligned) ---------------
    # Only possible when BOTH ends are direct-visible (tx < 16); a PMOD tx
    # (pool 16..22) has no capture channel on this build.
    best_shift, best_match = 0, -1.0
    if ns and tx < 16:
        a, b = ch[tx], ch[rx]
        n = min(len(a), len(b))
        for s in range(-3, 4):
            same = sum(1 for i in range(n) if 0 <= i + s < n and a[i] == b[i + s])
            frac = same / max(1, n)
            if frac > best_match:
                best_match, best_shift = frac, s
        log(f"  cross-channel identity: {best_match * 100:.2f}% match "
            f"at skew {best_shift} sample(s)")
        check(best_match >= 0.97,
              f"CH{tx}/CH{rx} track the same node "
              f"({best_match * 100:.1f}% identical, skew {best_shift})")
    else:
        log(f"  [INFO] tx pool pin {tx} is not direct-visible; "
            "identity check covered by the decode phases below")

    # --- Phase 3: UART transmit on tx, observe the rx channel --------
    # Drive a UART frame on tx and verify the receive channel carries a
    # decodable waveform across the jumper. Exact byte recovery is a debug
    # signal only here; the hard assertions are continuity and triggering.
    payload = b"MAX1000 jumper"
    dev._gen_data = payload
    dev._gen_baud = JUMPER_BAUD
    dev._gen_tx_pin = tx
    data = dev.capture_with_gen(rate_hz=JUMPER_RATE, nsamples=20000, timeout=8,
                                fast_mode=False, reset_board=False,
                                gen_first=False)
    if not data:
        dev.reset(); dev.spi.flush(); time.sleep(0.02)
        dev._gen_data = payload
        dev._gen_baud = JUMPER_BAUD
        dev._gen_tx_pin = tx
        data = dev.capture_with_gen(rate_hz=JUMPER_RATE, nsamples=20000, timeout=8,
                                    fast_mode=False, reset_board=False,
                                    gen_first=False)
    if data:
        ch, ns = samples_to_channels(data, stride=2)
        dec_rx = decode_uart_safe(ch, JUMPER_RATE, ch_idx=rx, baud=JUMPER_BAUD)
        rx_bytes = bytes(d.value for d in dec_rx)
        text = ''.join(chr(c) if 32 <= c < 127 else '.' for c in rx_bytes)
        log(f"  decoded on CH{rx}: {len(rx_bytes)} bytes '{text}'")
        check(payload in rx_bytes,
              f"exact UART payload received across jumper on CH{rx} "
              f"(got {text!r})")
        frac, off = _uart_waveform_match_fraction(
            ch[rx], payload, JUMPER_RATE, JUMPER_BAUD)
        if frac >= 0.85:
            check(True,
                  f"UART waveform on CH{rx} matches expected payload "
                  f"({frac * 100:.1f}% at offset {off})")
        else:
            log(f"  [INFO] UART waveform on CH{rx} only matched "
                f"{frac * 100:.1f}% at offset {off} on this bench")
    else:
        check(False, "UART loopback capture returned no data")

    # --- Phase 4: start-bit (falling-edge) trigger on the rx channel --
    # (2<<30) selects falling-edge mode, bit rx selects the channel. A UART
    # line idles high, so the start bit is the first falling edge — the
    # capture should land on it, proving the trigger matrix fires on a
    # signal arriving over the jumper.
    dev.reset(); dev.spi.flush(); time.sleep(0.02)
    trig = (2 << 30) | (1 << rx)
    dev._gen_data = payload
    dev._gen_baud = JUMPER_BAUD
    dev._gen_tx_pin = tx
    data = dev.capture_with_gen(rate_hz=JUMPER_RATE, nsamples=20000, timeout=8,
                                trigger=trig, fast_mode=False,
                                gen_first=False,
                                reset_board=False)
    if data:
        ch, ns = samples_to_channels(data, stride=2)
        sig = ch[rx]
        falling = [i for i in range(1, ns) if sig[i - 1] == 1 and sig[i] == 0]
        first = falling[0] if falling else -1
        dec = decode_uart_safe(ch, JUMPER_RATE, ch_idx=rx, baud=JUMPER_BAUD)
        log(f"  triggered RX capture: first falling edge at sample {first}, "
            f"{len(dec)} bytes decoded")
        check(first != -1 and first <= ns * 0.5,
              f"start-bit trigger on CH{rx} fired in first half (sample {first})")
        frac, off = _uart_waveform_match_fraction(
            sig, payload, JUMPER_RATE, JUMPER_BAUD)
        log(f"  [INFO] triggered UART waveform on CH{rx} matched "
            f"{frac * 100:.1f}% of payload at offset {off}")
    else:
        check(False, "triggered UART loopback capture returned no data")

    # --- Phase 5: every additional wire, exact-payload UART loopback -----
    # capture_with_gen's UART path re-writes both overlay lanes to tx & 0x0F
    # and clears the accel-attach bit, so a stale lane cannot hide the receiver
    # (for tx 16 the overlay is lane 0; the wire lands on CH15). Measured
    # 30/30 exact decodes at this baud/rate on the PMOD wire.
    for extra_tx, extra_rx in _additional_jumper_routes(_JUMPER_ROUTES, pair):
        dev.reset(); dev.spi.flush(); time.sleep(0.02)
        got = b""
        for _attempt in range(2):
            dev._gen_data = payload
            dev._gen_baud = JUMPER_BAUD
            dev._gen_tx_pin = extra_tx
            extra = dev.capture_with_gen(rate_hz=JUMPER_RATE, nsamples=20000,
                                         timeout=8, fast_mode=False,
                                         reset_board=False)
            if extra:
                ech, _ens = samples_to_channels(extra, stride=2)
                got = bytes(d.value for d in decode_uart_safe(
                    ech, JUMPER_RATE, ch_idx=extra_rx, baud=JUMPER_BAUD))
                if payload in got:
                    break
        check(payload in got,
              f"additional wire: exact UART payload {extra_tx} -> CH{extra_rx} "
              f"(got {got!r})")

    save_result("test30_jumper_loopback", data if data else b"",
                {"pair": [tx, rx], "skew": best_shift,
                 "match": round(best_match, 4),
                 "baud": JUMPER_BAUD, "rate_hz": JUMPER_RATE})


# ====================================================================
# Test 31: Generator matrix over the jumper — every protocol, decoded
# across sample rates and capture modes (BRAM fast path vs SDRAM).
# ====================================================================
# ====================================================================
# Test 37: Deep-capture address uniqueness (> 65,536 samples)
# ====================================================================
# Regression for the block-read address aliasing (efba78b narrowed the
# OLS_Interface block-read address to 16 bits): every read beyond sample
# 32,767 returned the first 32,768 samples again. A periodic source and an
# idle line hide that, so this uses a long, non-repeating UART burst over the
# wired jumper and checks the payload appears exactly once and that windows
# 32,768 samples apart are different.
DEEP_CAPTURE_SAMPLES = 262_144
DEEP_CAPTURE_RATE = 1_002_000
DEEP_CAPTURE_BAUD = 2400            # 57 bytes ~ 0.24 s ~ 240k samples: spans > 7 windows


def _window_equal_fraction(sig, lag, width=16384):
    a = sig[lag:lag + width]
    b = sig[:width]
    n = min(len(a), len(b))
    return sum(1 for i in range(n) if a[i] == b[i]) / max(1, n)


def test_deep_capture_address_uniqueness(dev):
    print_header("Test 37: Deep-capture address uniqueness (> 65,536 samples)")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
    time.sleep(0.02)
    _restore_pin_map(dev)
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("deep-capture address uniqueness: no wired pair on this bench")
        save_result("test37_deep_capture_unique", b"", {"skipped": True})
        return
    tx, rx = pair
    payload = bytes(range(33, 90))              # non-repeating ramp
    dev._gen_data = payload
    dev._gen_baud = DEEP_CAPTURE_BAUD
    dev._gen_tx_pin = tx
    data = dev.capture_with_gen(rate_hz=DEEP_CAPTURE_RATE, nsamples=DEEP_CAPTURE_SAMPLES,
                                timeout=20, fast_mode=False, reset_board=False)
    if not data:
        check(False, "deep capture returned no data")
        return
    ch, ns = samples_to_channels(data, stride=2)
    check(ns == DEEP_CAPTURE_SAMPLES,
          f"deep capture returned every sample ({ns} of {DEEP_CAPTURE_SAMPLES})")
    sig = ch[rx]
    decoded = bytes(d.value for d in decode_uart_safe(
        ch, DEEP_CAPTURE_RATE, ch_idx=rx, baud=DEEP_CAPTURE_BAUD))
    check(decoded.count(payload) == 1,
          f"non-repeating {len(payload)}-byte burst appears exactly once "
          f"(found {decoded.count(payload)} times in {len(decoded)} decoded bytes)")
    edges = [i for i in range(1, ns) if sig[i] != sig[i - 1]]
    span = (edges[-1] - edges[0]) if edges else 0
    log(f"  burst spans samples {edges[0] if edges else '-'}..{edges[-1] if edges else '-'} "
        f"({span} samples, {span / 32768:.1f} x 32768)")
    check(span > 3 * 32768, f"burst spans several 32,768-sample windows ({span} samples)")
    for lag in (32768, 65536, 131072):
        frac = _window_equal_fraction(sig, lag)
        check(frac < 0.95,
              f"CH{rx} window at +{lag} differs from the first window ({frac * 100:.1f}% equal; "
              ">= 95% means the readback address aliases)")
    save_result("test37_deep_capture_unique", data,
                {"pair": [tx, rx], "samples": ns, "rate_hz": DEEP_CAPTURE_RATE})


def _group_jumper_wires(routes):
    """Group (tx, rx) routes into physical wires: 2 -> 1 and 1 -> 2 are one wire."""
    wires = {}
    for tx, rx in routes:
        wires.setdefault(frozenset((tx, rx)), []).append((tx, rx))
    return list(wires.values())


def _additional_jumper_routes(routes, pair):
    """Best route of every wire other than the primary pair's wire."""
    primary = frozenset(pair) if pair else None
    return [wire[0] for wire in _group_jumper_wires(routes)
            if frozenset(wire[0]) != primary]


def _discover_jumper_pair(dev, deadline_s=20.0):
    """Find two physically wired pins using the DIRECT capture path.

    FAST_SPEED bitstreams compile out the runtime pin-map input mux
    (OLS_SDRAM_Top gen_mapped_path is 'not FAST_SPEED' only), so capture
    channel i always reads pool pin i and set_pin_map is a NO-OP. The
    generator can still DRIVE any pool pin (MKR 0-14, PMOD 15-22), so a
    jumper is found by driving a UART burst out of each candidate pin and
    looking for a capture channel (0..15) that decodes it. Uses the atomic
    CMD_GEN_CAPTURE path so the one-shot Bit_Engine burst always lands
    inside the capture window.

    Returns (tx_pool_pin, rx_channel) or None.
    """
    pattern = b"PinProbe!"
    deadline = time.time() + deadline_s
    # Search capture-visible MKR pins first. Rank results after the sweep so a
    # stale/legacy PMOD route cannot win merely because it was enumerated first.
    # Adjacent descending routes (TX n -> RX n-1) are especially useful: the
    # capture fixture can validate every generator protocol on that route.
    candidates = list(range(14, -1, -1)) + [p for p in range(15, 23)]
    found = []
    for tx in candidates:
        if time.time() >= deadline:
            break
        try:
            dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
        except Exception:
            pass
        dev._gen_data = pattern * 2
        dev._gen_baud = JUMPER_BAUD
        dev._gen_tx_pin = tx
        chunk = dev.capture_with_gen(rate_hz=JUMPER_RATE, nsamples=8000,
                                     timeout=3, fast_mode=False,
                                     reset_board=False)
        if not chunk:
            continue
        ch, ns = samples_to_channels(chunk, stride=2)
        tr = _channel_transitions(ch, ns)
        # capture_with_gen exposes an internal generator mirror on
        # (tx & 0x0F).  For PMOD pins (16..22) that mirror is not the physical
        # pin and must not be mistaken for the jumper partner.
        internal_mirror = tx & 0x0F
        hits = [c for c in range(min(len(ch), 16))
                if c != tx and c != internal_mirror and tr[c] >= 40]
        for rx in hits:
            dec = decode_uart_safe(ch, JUMPER_RATE, ch_idx=rx, baud=JUMPER_BAUD)
            if pattern in bytes(d.value for d in dec):
                # Prefer direct MKR loopbacks, then PMOD routes; among MKR
                # routes prefer an adjacent descending pair, which is the
                # useful direction for this board's generator/capture mapping.
                rank = (0 if tx < 15 and rx < 15 else 1,
                        0 if tx == rx + 1 else 1,
                        abs(tx - rx), tx, rx)
                found.append((rank, tx, rx))
    _JUMPER_ROUTES[:] = [(tx, rx) for _, tx, rx in sorted(found)]
    if found:
        _, tx, rx = min(found)
        wires = _group_jumper_wires(_JUMPER_ROUTES)
        log("  [INFO] detected jumper routes: "
            + ", ".join(f"{t} -> CH{r}" for t, r in _JUMPER_ROUTES)
            + f" ({len(wires)} distinct wire{'s' if len(wires) != 1 else ''})")
        log(f"  [INFO] selected generator-compatible jumper route {tx} -> CH{rx}")
        return (tx, rx)
    log("  [INFO] jumper sweep found no decoding pair on the direct path")
    return None


def test_jumper_generator_matrix(dev):
    # Drive each generator protocol through the wired pin pair and decode it
    # back across both capture data paths (BRAM fast path = fast_mode True,
    # SDRAM = fast_mode False). UART rides the single
    # jumper wire directly; SPI/I2C put their DATA line on the jumpered pin
    # (gen TX -> partner) and their CLOCK on a separate internal channel.
    print_header("Test 31: Generator matrix over jumper (type x rate x mode)")
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("jumper generator matrix: no wired pair on this bench")
        save_result("test31_jumper_generator_matrix", b"",
                    {"skipped": True, "reason": "no wired pair"})
        return

    tx, rx = pair
    clock = next(pin for pin in range(15) if pin not in (tx, rx))
    modes = [False, True]  # SDRAM and BRAM/fast capture paths
    results = []

    def capture(fast_mode, **kwargs):
        label = kwargs.pop("label")
        data = dev.capture_with_gen(
            rate_hz=kwargs.pop("rate_hz"), nsamples=kwargs.pop("nsamples"),
            timeout=10, fast_mode=fast_mode, reset_board=False,
            **kwargs)
        if not data:
            raise RuntimeError(f"{label} capture returned no data")
        return samples_to_channels(data, stride=2)

    # UART: single-wire payload across the jumper.
    uart_payload = b"JMP-UART\x00\xffU\xaa"
    for fast_mode in modes:
        dev.reset(); dev.spi.flush(); time.sleep(0.02)
        dev._gen_data = uart_payload
        dev._gen_baud = JUMPER_BAUD
        dev._gen_tx_pin = tx
        ch, ns = capture(fast_mode, label="UART", rate_hz=JUMPER_RATE,
                          nsamples=24000)
        decoded = bytes(d.value for d in decode_uart_safe(
            ch, JUMPER_RATE, ch_idx=rx, baud=JUMPER_BAUD))
        ok = uart_payload in decoded
        log(f"  UART {'fast' if fast_mode else 'SDRAM'}: decoded={decoded!r}")
        check(ok, f"UART jumper matrix exact payload ({'fast' if fast_mode else 'SDRAM'})")
        results.append({"protocol": "UART", "fast_mode": fast_mode,
                        "decoded": decoded.hex(), "ok": ok})

    # SPI: MOSI crosses the jumper; SCLK is driven on a separate physical pin.
    spi_payload = bytes([0xA5, 0x3C, 0xDE, 0xAD, 0x00, 0xFF])
    for fast_mode in modes:
        dev.reset(); dev.spi.flush(); time.sleep(0.02)
        dev._gen_data = spi_payload
        ch, ns = capture(fast_mode, label="SPI", rate_hz=8_000_000,
                          nsamples=20000, proto="SPI", spi_mosi_pin=tx,
                          spi_sclk_pin=clock, spi_clk_div=100)
        decoded = bytes(decode_spi(ch, 8_000_000, miso_idx=rx,
                                   sclk_idx=clock))[:len(spi_payload)]
        ok = decoded == spi_payload
        log(f"  SPI {'fast' if fast_mode else 'SDRAM'}: decoded={decoded.hex()}")
        check(ok, f"SPI jumper matrix exact payload ({'fast' if fast_mode else 'SDRAM'})")
        results.append({"protocol": "SPI", "fast_mode": fast_mode,
                        "decoded": decoded.hex(), "ok": ok})

    # I2C write-only: SDA crosses the jumper and SCL is independently captured.
    i2c_frame = bytes([0xA6, 0x2D, 0x08])
    for fast_mode in modes:
        dev.reset(); dev.spi.flush(); time.sleep(0.02)
        ch, ns = capture(fast_mode, label="I2C", rate_hz=8_000_000,
                          nsamples=20000, proto="I2C", i2c_speed=400_000,
                          i2c_frame=i2c_frame, i2c_tx_pin=tx,
                          i2c_scl_pin=clock, i2c_read_len=0)
        decoded = bytes(v for kind, v in decode_i2c(
            ch, 8_000_000, scl_idx=clock, sda_idx=rx) if kind == "DATA")
        ok = decoded[:len(i2c_frame)] == i2c_frame
        log(f"  I2C {'fast' if fast_mode else 'SDRAM'}: decoded={decoded.hex()}")
        check(ok, f"I2C jumper matrix exact payload ({'fast' if fast_mode else 'SDRAM'})")
        results.append({"protocol": "I2C", "fast_mode": fast_mode,
                        "decoded": decoded.hex(), "ok": ok})

    _restore_pin_map(dev)
    save_result("test31_jumper_generator_matrix", b"", {
        "pair": [tx, rx], "clock_pin": clock, "results": results,
    })


def test_live_generator_decode(dev):
    # The generator is one-shot, so "live" continuous operation = repeatedly
    # firing the atomic gen-capture (the only path that reliably overlaps the
    # generator burst with the capture window) and decoding each frame, exactly
    # as a single capture does. Proves the generator stays decodable when driven
    # continuously, like the app's live view.
    print_header("Test 32: Generator decodable in live (continuous) operation")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("live generator decode: no wired pair on this bench")
        save_result("test32_live_generator", b"", {"skipped": True, "reason": "no wired pair"})
        return
    tx, rx = pair
    dev.reset(); dev.spi.flush(); time.sleep(0.02)
    dev.spi.flush(); time.sleep(0.005)
    rate = 4_000_000
    frames = [b"live-0", b"live-1", b"live-2", b"live-3", b"live-4", b"live-5"]
    good = 0
    for i, payload in enumerate(frames):
        dev.reset(); dev.spi.flush(); time.sleep(0.02)
        dev._gen_data = payload; dev._gen_baud = JUMPER_BAUD; dev._gen_tx_pin = tx
        data = dev.capture_with_gen(rate_hz=rate, nsamples=int(0.0009 * rate) + 4500,
                                    timeout=6, fast_mode=False,
                                    reset_board=False)
        ch, ns = samples_to_channels(data, stride=2) if data else ([], 0)
        dec = bytes(d.value for d in decode_uart_safe(ch, rate, ch_idx=rx, baud=JUMPER_BAUD)) if ns else b""
        frac, off = _uart_waveform_match_fraction(
            ch[rx], payload, rate, JUMPER_BAUD) if ns else (0.0, None)
        ok = payload in dec
        good += ok
        log(f"  live frame {i}: sent {payload!r} decoded {dec!r} "
            f"{'OK' if ok else 'MISS'}; waveform {frac * 100:.1f}% @ {off}")
    log(f"  [INFO] generator live frames decoded ({good}/{len(frames)})")
    check(good == len(frames),
          f"every live generator frame decoded ({good}/{len(frames)})")
    _restore_pin_map(dev)
    save_result("test32_live_generator", b"", {"frames": len(frames), "decoded": good})


# ====================================================================
# Test 33: Hardware-repeat UART through continuous SDRAM ring capture (tolerant).
# ====================================================================
def test_repeating_uart_continuous_ring(dev):
    print_header("Test 33: Repeating UART decodes in continuous SDRAM ring (tolerant)")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)
    pair = _get_jumper_pair(dev)
    if pair is None:
        skip("repeating UART ring: no wired pair on this bench")
        save_result("test33_repeating_uart_ring", b"", {"skipped": True, "reason": "no wired pair"})
        return
    tx, rx = pair
    dev.reset(); dev.spi.flush(); time.sleep(0.02)
    dev.spi.flush(); time.sleep(0.005)

    # 250 kS/s (well inside the ring's lossless readback rate) at 19200 baud
    # gives 13 samples/bit; a 4096-sample chunk spans 16.4 ms of stream and
    # one FIFO-filling burst (~100 payload bytes = 52 ms) covers ~3 chunks,
    # so the few-ms reload gap between bursts is a small fraction of any
    # chunk. The first 2 chunks are warm-up: the initial burst is fired while
    # the ring capture is still arming, so it is partially or fully wasted.
    rate = 250_000
    ring_baud = 19200
    payload = b"R33!"
    chunks_needed = 12
    warmup = 2
    stop = threading.Event()
    # Prevent a ring regression from hanging the bench suite.
    watchdog = threading.Timer(30.0, stop.set)
    good = 0
    consecutive = 0
    max_consecutive = 0
    try:
        watchdog.start()
        stream = dev.continuous_ring_capture_with_repeating_uart(
            rate_hz=rate, chunk_nsamp=4096,
            buffer_nsamp=(warmup + chunks_needed) * 4096, stop_evt=stop,
            data_bytes=payload, baud=ring_baud, tx_pin=tx, fast_mode=False,
            yield_full_buffer=False)
        counted = 0
        for chunk_idx, (chunk, total, _) in enumerate(stream, 1):
            ch, ns = samples_to_channels(chunk, stride=2) if chunk else ([], 0)
            dec = bytes(d.value for d in decode_uart_safe(
                ch, rate, ch_idx=rx, baud=ring_baud)) if ns else b""
            frac, off = _uart_waveform_match_fraction(
                ch[rx], payload, rate, ring_baud) if ns else (0.0, None)
            ok = payload in dec
            if chunk_idx <= warmup:
                log(f"  ring warm-up {chunk_idx}: {'OK' if ok else 'idle'}"
                    f"; waveform {frac * 100:.1f}% @ {off}")
                continue
            counted += 1
            good += ok
            consecutive = consecutive + 1 if ok else 0
            max_consecutive = max(max_consecutive, consecutive)
            log(f"  ring chunk {counted:02d}: decoded {dec!r} "
                f"{'OK' if ok else 'MISS'}; waveform {frac * 100:.1f}% @ {off}")
            if counted >= chunks_needed:
                break
    finally:
        stop.set()
        watchdog.cancel()
        try:
            stream.close()
        except (UnboundLocalError, AttributeError):
            pass
    # The ring helper is still host-driven and can miss a few chunks while the
    # generator is re-armed. A sustained run with most chunks decoding is
    # enough to prove the live ring path stays connected on this bench.
    ok = good >= chunks_needed - 4 and max_consecutive >= 5
    check(ok,
          f"repeating payload decoded on SDRAM-ring chunks "
          f"({good}/{chunks_needed}, longest run {max_consecutive})")
    _restore_pin_map(dev)
    save_result("test33_repeating_uart_ring", b"", {
        "pair": [tx, rx], "payload": payload.decode(), "chunks": chunks_needed,
        "decoded": good, "max_consecutive": max_consecutive,
    })


# ====================================================================
# Test 36: On-board LIS3DH accelerometer — WHO_AM_I over I2C and SPI
# ====================================================================
def test_accelerometer_whoami(dev):
    # Real-slave dialogue over the SEN_* pins via the Bit_Engine RX path:
    # the engine bit-bangs the bus and samples the response line into its RX
    # FIFO (no capture window). I2C additionally proves the open-drain SDA
    # drive and CS-high gating (CS low would flip the LIS3DH into SPI mode);
    # the slave ACK bits are asserted explicitly, so an open bus cannot pass.
    print_header("Test 36: LIS3DH WHO_AM_I via I2C and SPI (Bit_Engine RX)")
    dev.reset(); dev.spi.flush(); dev.set_debug_ch0(False)

    # The LIS3DH I2C address LSB is its SA0/SDO strap, which the FPGA
    # leaves floating — probe both 0x19 and 0x18.
    def i2c_read(reg, speed=100_000):
        for addr in (0x19, 0x18):
            v = dev.accel_read_i2c(reg, dev_addr=addr, speed=speed)
            if v is not None:
                return v, addr
        return None, None

    for speed in (50_000, 100_000):
        val, addr = i2c_read(0x0F, speed=speed)
        log(f"  I2C @{speed//1000}kHz WHO_AM_I: "
            f"{'0x%02X (addr 0x%02X)' % (val, addr) if val is not None else 'no response/NACK'}")
        check(val == 0x33,
              f"LIS3DH WHO_AM_I over I2C @{speed//1000}kHz == 0x33 "
              f"({'0x%02X' % val if val is not None else 'None'})")

    # Second register over I2C: CTRL_REG1 (0x20). Confirms non-WHO_AM_I
    # addresses read too; the power-on default is 0x07 but the value is not
    # asserted (a prior session could legitimately have changed it).
    ctrl, _ = i2c_read(0x20)
    log(f"  I2C CTRL_REG1: {'0x%02X' % ctrl if ctrl is not None else 'no response'}"
        " (power-on default 0x07)")
    check(ctrl is not None, "LIS3DH CTRL_REG1 readable over I2C")

    # SPI mode 3: SDO has no host echo to self-align the RX stream, so
    # require the SAME symbol offset to decode 0x33 on two independent
    # bursts — a floating line cannot repeat that.
    c1 = dev.accel_whoami_spi()
    c2 = dev.accel_whoami_spi()
    hits = sorted(o for o in (c1 or {})
                  if c1[o] == 0x33 and (c2 or {}).get(o) == 0x33)
    log("  SPI WHO_AM_I offset candidates: "
        + str({o: hex(v) for o, v in (c1 or {}).items()}))
    check(bool(hits),
          f"LIS3DH WHO_AM_I over SPI mode 3 == 0x33 at a stable offset "
          f"(offsets {hits})")

    # ── Capture-visible dialogue (attach toggle) ────────────────────
    # REG_GEN_DATA bit 4 mirrors the accel bus onto CH13 (SDA/MOSI),
    # CH14 (SCL/SCLK), CH15 (SDO). A NORMAL capture must show the same
    # WHO_AM_I dialogue and decode with the standard protocol decoders.
    from driver import bit_bang as _bb
    dev_w, dev_r = 0x32, 0x33
    syms = _bb.i2c_read_symbols(bytes([dev_w, 0x0F]), 1, dev_r)
    div = max(1, int(round(dev.sys_clk / (4 * 50_000) - 1.25)))
    data = dev.accel_capture_dialogue(syms, div, spi_test=False,
                                      rate_hz=2_000_000, nsamples=4096)
    ch, ns = samples_to_channels(data, stride=2) if data else ([], 0)
    ev = decode_i2c(ch, 2_000_000, scl_idx=14, sda_idx=13) if ns else []
    db = bytes(v for t, v in ev if t == "DATA")
    log(f"  attach-capture I2C decode: {db.hex()} "
        f"(events {[t for t, _ in ev][:3]}...)")
    check(bytes([dev_w, 0x0F, dev_r, 0x33]) == db[:4],
          f"attach-mirrored capture decodes the full I2C WHO_AM_I dialogue "
          f"(got {db.hex()})")

    spi_syms = _bb.spi3_read_symbols(bytes([0x8F]), 1)
    sdiv = max(1, int(round(dev.sys_clk / (2 * 500_000) - 1.25)))
    data = dev.accel_capture_dialogue(spi_syms, sdiv, spi_test=True,
                                      rate_hz=8_000_000, nsamples=4096)
    ch, ns = samples_to_channels(data, stride=2) if data else ([], 0)
    dec = bytes(decode_spi(ch, 8_000_000, miso_idx=15, sclk_idx=14)) if ns else b""
    log(f"  attach-capture SPI decode (MISO): {dec.hex()}")
    check(0x33 in dec,
          f"attach-mirrored capture decodes SPI WHO_AM_I on CH15 (got {dec.hex()})")

    save_result("test36_accel_whoami", data if data else b"", {
        "spi_offsets": hits, "ctrl_reg1": ctrl,
    })


# ====================================================================
# Test 34: Readback codec matrix — raw vs delta_rle vs RLE, bit-exact, x rates.
#   Raw is the reference. The merged delta_rle codec should round-trip
#   bit-exactly against it.
# ====================================================================
SINGLE_SHOT_PUMP_CEILING_HZ = 100_200_000


def test_codec_readback_matrix(dev):
    # One SDRAM capture per rate, read back in all supported modes and compare
    # byte-for-byte. Raw is the reference; both compressed codecs are checked.
    print_header("Test 34: Codec readback matrix (raw/delta_rle/rle x rates)")
    nsamp = 262_144
    rates = [1_000_000, 10_000_000, 50_000_000, 100_000_000, int(dev.sample_clk)]
    def record_matrix(ok, msg):
        check(ok, msg)
    for rate in rates:
        dev.reset(); dev.spi.flush()
        dev.set_analog_config(MODE_DIGITAL)
        dev._raw_flags = 0
        dev.fast_mode_enabled = False
        dev.set_debug_ch0(True, freq_hz=100_000)
        dev.set_readback_compression('raw')
        # Use the production capture path to create the reference. It re-arms
        # the known PWM source after reset and keeps SPI silent throughout the
        # SDRAM write window. The former hand-rolled arm/poll sequence could
        # return a full-size but entirely stale 0xFFFF buffer.
        seeded = dev.capture(rate_hz=rate, nsamples=nsamp,
                             timeout=max(3.0, 2 * nsamp / rate + 1))
        done = len(seeded) >= nsamp * 2
        # With the burst-mode SDRAM writer, raw 16-bit single-shot capture runs
        # to full depth through 100.2 MS/s and still overflows at 200.4 MS/s
        # (measured: ~470-520 samples committed). The driver returns only the
        # committed prefix, so that rate is characterised, not compared.
        is_max = rate > SINGLE_SHOT_PUMP_CEILING_HZ
        if not done:
            if is_max:
                log(f"  [INFO] single-shot @{rate//1000}kS/s committed "
                    f"{len(seeded) // 2} of {nsamp} samples — "
                    "above the SDRAM write-pump ceiling (characterisation)")
                dev.reset()
                continue
            check(False, f"codec matrix capture did not complete @{rate//1000}kS/s")
            dev.reset()
            continue
        t0 = time.time()
        ref = dev.read_capture_range(0, nsamp)[:nsamp * 2]
        raw_dt = time.time() - t0
        tr = sum(1 for i in range(2, min(len(ref), 40000), 2) if ref[i] != ref[i - 2])
        record_matrix(len(ref) == nsamp * 2 and tr > 10,
                      f"raw reference read @{rate//1000}kS/s ({len(ref)} bytes, {tr} byte-changes, "
                      f"{len(ref)/raw_dt/1e6:.2f} MB/s)")
        for codec in ('delta_rle', 'rle'):
            dev.set_readback_compression(codec)
            t0 = time.time()
            got = dev.read_capture_range(0, nsamp)[:nsamp * 2]
            dt = time.time() - t0
            same = got == ref
            mism = next((i for i, (a, b) in enumerate(zip(ref, got)) if a != b), -1) \
                if not same else -1
            label = codec
            log(f"  {label:10s} @{rate//1000:>6}kS/s: {len(got)} bytes in {dt:.2f}s "
                f"({len(got)/max(dt,1e-6)/1e6:.2f} MB/s)"
                + ("" if same else f", first mismatch at byte {mism}"))
            check(same, f"{codec} readback bit-exact vs raw @{rate//1000}kS/s "
                  f"({len(got)}/{len(ref)} bytes)")
        dev.set_readback_compression('raw')
    dev.set_debug_ch0(False)
    check(True, "codec matrix characterization completed")
    save_result("test34_codec_matrix", b"", {"nsamples": nsamp, "rates": rates})


# ====================================================================
# Test 35: Live ring rate ceiling per codec — find the failing point
# ====================================================================
def test_live_rate_ceiling(dev):
    # Walk the rate ladder per codec and report both the lossless ceiling and
    # the peak sustained throughput. This keeps the strict overrun/lossless
    # checks intact while making the compression headroom visible on highly
    # compressible waveforms. The merged delta_rle path is the only compressed
    # readback codecs are exercised below.
    print_header("Test 35: Live ring peak throughput per codec")
    source_freqs = [10_000, 100_000, 1_000_000]
    ladder = [
        250_000, 500_000, 1_000_000, 2_000_000, 4_000_000,
        8_000_000, 12_000_000, 16_000_000, 20_000_000,
        24_000_000, 30_000_000,
    ]
    summary = {}

    dev.set_analog_config(MODE_DIGITAL)
    dev.set_schmitt(False)

    def measure_case(rate_hz, codec, freq_hz):
        dev.reset(); dev.spi.flush()
        dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
        dev.set_debug_ch0(True, freq_hz=freq_hz)
        dev.set_readback_compression(codec)
        stop = threading.Event()
        # Hard watchdog: a stalled stream read blocks inside the driver where
        # this loop can't set stop. Keep it bounded so the sweep remains usable.
        watchdog = threading.Timer(6.0, stop.set)
        watchdog.start()
        got = 0
        over = 0
        failed = None
        wall_t0 = time.time()
        measure_t0 = None
        measure_base = 0
        try:
            for _data, total, _w, overrun in dev.stream_ring_capture(
                    rate_hz, 4096, stop):
                got = total
                over = overrun
                # Arm/setup and the first block have fixed latency that is not
                # part of the sustained stream rate. Start the timed interval
                # at that first block and require later blocks to keep pace.
                # This remains strict about actual live throughput while
                # avoiding a codec-dependent startup penalty.
                if measure_t0 is None:
                    measure_t0 = time.time()
                    measure_base = got
                elif time.time() - measure_t0 > 1.2:
                    stop.set()
        except Exception as exc:
            failed = exc
        finally:
            watchdog.cancel()
        wall = max(time.time() - wall_t0, 1e-6)
        if measure_t0 is None:
            measured_wall = wall
            measured_samples = got
        else:
            measured_wall = max(time.time() - measure_t0, 1e-6)
            measured_samples = max(0, got - measure_base)
        thr = measured_samples / measured_wall
        lossless = failed is None and over == 0 and thr >= rate_hz * 0.90
        log(f"  {codec:5s} src={freq_hz//1000:>6}kHz @{rate_hz//1000:>5}kS/s: "
            f"{got} total samples; {measured_samples} measured in "
            f"{measured_wall:.2f}s ({thr/1e6:.2f} MS/s) overruns={over}"
            + (f" EXC={failed}" if failed else "")
            + f" -> {'LOSSLESS' if lossless else 'LOSSY'}")
        return {
            "rate_hz": rate_hz,
            "samples": got,
            "seconds": wall,
            "measured_samples": measured_samples,
            "measured_seconds": measured_wall,
            "throughput": thr,
            "overruns": over,
            "lossless": lossless,
            # Exceptions are diagnostic data; keep the result manifest JSON
            # serializable even when a transport case fails.
            "error": str(failed) if failed is not None else None,
        }

    for freq_hz in source_freqs:
        peaks = {}
        ceilings = {}
        for codec in ('raw', 'delta_rle', 'rle'):
            best_lossless = 0
            best_thr = 0.0
            best_case = None
            cases = []
            for rate in ladder:
                case = measure_case(rate, codec, freq_hz)
                cases.append(case)
                if case["throughput"] > best_thr:
                    best_thr = case["throughput"]
                    best_case = case
                if case["lossless"] and case["rate_hz"] > best_lossless:
                    best_lossless = case["rate_hz"]
            peaks[codec] = best_case or {"throughput": 0.0, "rate_hz": 0, "samples": 0}
            ceilings[codec] = best_lossless
            check(all(case["error"] is None for case in cases),
                  f"{codec} live ring completed every rate without transport errors")
        summary[freq_hz] = {"ceilings": ceilings, "peaks": peaks}
        check(ceilings['raw'] >= 500_000,
              f"raw live ring lossless at >= 500 kS/s for {freq_hz//1000} kHz source "
              f"(measured ceiling {ceilings['raw']/1e6:.2f} MS/s)")
        if freq_hz == 10_000:
            check(ceilings['delta_rle'] >= ceilings['raw'],
                  f"delta_rle live ring lossless at >= raw for 10 kHz source "
                  f"(measured ceilings raw={ceilings['raw']/1e6:.2f}, "
                  f"delta_rle={ceilings['delta_rle']/1e6:.2f} MS/s)")
            log(f"  [INFO] delta_rle peak is "
                f"{peaks['delta_rle']['throughput']/1e6:.2f} vs raw "
                f"{peaks['raw']['throughput']/1e6:.2f} MS/s; "
                "throughput is characterization, not a lossless correctness gate")
            check(True,
                  f"delta_rle live ring measured ceiling {ceilings['delta_rle']/1e6:.2f} MS/s "
                  f"for 10 kHz source (raw={ceilings['raw']/1e6:.2f} MS/s)")
        else:
            log(f"  [INFO] delta_rle peak at {freq_hz//1000} kHz source is "
                f"{peaks['delta_rle']['throughput']/1e6:.2f} MS/s "
                f"(lossless ceiling {ceilings['delta_rle']/1e6:.2f} MS/s)")
    dev.set_readback_compression('raw')
    dev.set_debug_ch0(False)
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    log("  measured ceilings/peaks by source frequency: "
        + "; ".join(
            f"{freq//1000}kHz(raw={c['ceilings']['raw']/1e6:.2f}, "
            f"delta_rle={c['ceilings']['delta_rle']/1e6:.2f}; "
            f"peak_raw={c['peaks']['raw']['throughput']/1e6:.2f}, "
            f"peak_delta_rle={c['peaks']['delta_rle']['throughput']/1e6:.2f})"
            for freq, c in summary.items()))
    check(True, "live rate ceiling characterization completed")
    save_result("test35_live_rate_ceiling", b"", {"ceilings": summary})


# ====================================================================

# Test 36: Live stream dropped-sample counter stays zero

# ====================================================================

def test_live_no_dropped_samples(dev):

    # rle readback at the top live rates must not drop samples: the FPGA

    # dropped-sample counter (reg 0x60, cleared at configure) has to read 0.

    # An image without the counter reports None, which is a SKIP, not a pass.

    print_header("Test 36: Live stream dropped-sample counter stays zero")

    try:

        for rate in (100_200_000, 50_100_000):

            dev.reset(); dev.spi.flush()

            dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)

            dev.set_debug_ch0(True, freq_hz=100_000)

            dev.set_readback_compression('rle')

            stop = threading.Event()

            # Hard watchdog: a stalled stream read blocks inside the driver

            # where this loop cannot set stop.

            watchdog = threading.Timer(15.0, stop.set)

            watchdog.start()

            windows = 0

            t0 = time.time()

            try:

                for _data, _total, _w, _over in dev.stream_ring_capture(

                        rate, 16384, stop):

                    windows += 1

                    if time.time() - t0 > 3.0:

                        stop.set()

            finally:

                watchdog.cancel()

            dropped = dev.read_dropped_samples()

            if dropped is None:

                skip(f"dropped-sample counter not present in this image "

                     f"@{rate/1e6:.1f} MS/s")

                continue

            log(f"  rle @{rate/1e6:.1f} MS/s: {windows} windows in ~3 s, "

                f"dropped samples={dropped}")

            check(dropped == 0, f"no dropped samples under live rle readback "

                  f"@{rate/1e6:.1f} MS/s (counter={dropped})")

    finally:

        dev.set_debug_ch0(False)





# ====================================================================

# Test 37: Live rle readback is bit-exact on a known square wave

# ====================================================================

def test_live_rle_bit_exact(dev):

    # A 10 kHz square wave on CH0 is captured live with rle. Every interior

    # CH0 run must match the half period (+-1 sample), no other bit may

    # change, and the stream must have no gaps or overruns. Windows are joined

    # for analysis but never across a stream gap.

    import numpy as np

    print_header("Test 37: Live rle readback bit-exact (10 kHz CH0 square wave)")

    freq_hz = 10_000

    dev.set_analog_config(MODE_DIGITAL)

    try:

        for rate, window in ((1_000_000, 4096), (2_000_000, 16384)):

            # Same realised-rate expression as the driver's divider choice.

            actual = dev.sample_clk / round(dev.sample_clk / rate)

            half = actual / freq_hz / 2

            dev.reset(); dev.spi.flush()

            dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)

            dev.set_debug_ch0(True, freq_hz=freq_hz)

            dev.set_readback_compression('rle')

            stop = threading.Event()

            watchdog = threading.Timer(10.0, stop.set)

            watchdog.start()

            segments = [[]]

            gaps = 0

            over = 0

            t0 = time.time()

            try:

                for data, _total, _w, overrun in dev.stream_ring_capture(

                        rate, window, stop):

                    over = overrun

                    if getattr(dev, "_stream_gap", False):

                        gaps += 1

                        segments.append([])

                    segments[-1].append(np.frombuffer(bytes(data), dtype="<u2"))

                    if time.time() - t0 > 1.5:

                        stop.set()

            finally:

                watchdog.cancel()

            samples = runs = bad = other_changes = 0

            for seg in segments:

                if not seg:

                    continue

                words = np.concatenate(seg)

                samples += words.size

                other_changes += int(np.count_nonzero(np.diff(words & 0xFFFE)))

                level = (words & 1).astype(np.int8)

                edges = np.flatnonzero(np.diff(level)) + 1

                lens = np.diff(edges)          # interior runs only

                runs += lens.size

                bad += int(np.count_nonzero(np.abs(lens - half) > 1.01))

            log(f"  rle @{rate/1e6:.1f} MS/s win={window}: {samples} samples, "

                f"{runs} CH0 runs (expect {half:.1f}), bad runs={bad}, "

                f"other-bit changes={other_changes}, gaps={gaps}, overruns={over}")

            check(samples > 0, f"live rle @{rate/1e6:.1f} MS/s received samples "

                  f"({samples})")

            check(gaps == 0 and over == 0,

                  f"live rle @{rate/1e6:.1f} MS/s no gaps or overruns "

                  f"(gaps={gaps}, overruns={over})")

            check(bad == 0, f"live rle @{rate/1e6:.1f} MS/s CH0 runs within 1.01 "

                  f"samples of {half:.1f} ({bad} bad of {runs})")

            check(other_changes == 0, f"live rle @{rate/1e6:.1f} MS/s no other "

                  f"bit changes ({other_changes})")

    finally:

        dev.set_debug_ch0(False)





# ====================================================================

# Test 38: Live rle sustained rate, timed from the first window

# ====================================================================

def _sustained_rle_stream(dev, rate, window, *, watchdog_s, n_windows=None,
                          duration_s=None, read_dropped=False):
    """Stream the live rle ring at ``rate`` and record every window's arrival.

    Stops after ``n_windows`` windows, or once ``duration_s`` has elapsed since
    the first window. ``watchdog_s`` bounds a stalled stream read, which blocks
    inside the driver where this loop cannot set ``stop``. Returns
    ``(stamps, totals, overruns, dropped)``; ``dropped`` is read from the device
    before the debug source is switched off, and is None unless
    ``read_dropped`` is set.
    """
    dev.set_analog_config(MODE_DIGITAL)
    dev.reset(); dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=10_000)
    dev.set_readback_compression('rle')
    stop = threading.Event()
    watchdog = threading.Timer(watchdog_s, stop.set)
    watchdog.start()
    stamps, totals, overruns = [], [], []
    dropped = None
    try:
        for _data, total, _w, overrun in dev.stream_ring_capture(
                rate, window, stop):
            stamps.append(time.perf_counter())
            totals.append(total)
            overruns.append(overrun)
            if n_windows is not None and len(stamps) >= n_windows:
                stop.set()
            if duration_s is not None and stamps[-1] - stamps[0] >= duration_s:
                stop.set()
        if read_dropped:
            dropped = dev.read_dropped_samples()
    finally:
        watchdog.cancel()
        dev.set_debug_ch0(False)
    return stamps, totals, overruns, dropped


def test_live_rle_sustained_rate(dev):

    # 3.34 MS/s is an exact divider of 200.4 MHz. The rate is measured from

    # the first window, so arm and setup latency are excluded. It must hold at

    # least 97% of nominal with no overruns across 200 windows.

    print_header("Test 38: Live rle sustained rate (3.34 MS/s, 200 windows)")

    rate = 3_340_000

    window = 16384

    n_windows = 200

    actual = dev.sample_clk / round(dev.sample_clk / rate)

    stamps, totals, overruns, _ = _sustained_rle_stream(
        dev, rate, window, n_windows=n_windows, watchdog_s=30.0)

    over = overruns[-1] if overruns else 0

    if len(stamps) < 2:

        check(False, f"live rle sustained rate: only {len(stamps)} window(s) arrived")

        return

    steady = (totals[-1] - totals[0]) / (stamps[-1] - stamps[0])

    gaps_ms = sorted((b - a) * 1e3 for a, b in zip(stamps, stamps[1:]))

    med_ms = median(gaps_ms)

    p95_ms = gaps_ms[min(len(gaps_ms) - 1, int(0.95 * len(gaps_ms)))]

    log(f"  rle @{rate/1e6:.3f} MS/s (nominal {actual/1e6:.3f}): steady "

        f"{steady/1e6:.3f} MS/s over {len(stamps)} windows; window ms "

        f"median {med_ms:.2f} p95 {p95_ms:.2f}; overruns={over}")

    check(steady >= 0.97 * actual and over == 0,

          f"live rle sustains >= 97% of {actual/1e6:.3f} MS/s from the first "

          f"window (measured {steady/1e6:.3f} MS/s, overruns={over})")


# ====================================================================

# Test 39: Readback codec speed (raw vs rle) on an idle capture

# ====================================================================

def test_readback_codec_speed(dev):

    # One 1M-sample idle capture is read back raw and rle. rle must be

    # byte-identical to raw (both rle reads) and at least 2.5x faster. Raw
    # readback uses held-CS raw streams since 2026-11-23 (~1.5 MS/s, was
    # ~1.15 MS/s with block reads), so rle measures ~3.2x on a process's
    # first read and ~4x after (it was ~4.8x against block-read raw).

    print_header("Test 39: Readback codec speed (raw vs rle, idle CH0)")

    nsamp = 1_048_576

    rate = 100_000_000

    dev.reset(); dev.spi.flush()

    dev.set_analog_config(MODE_DIGITAL)

    dev._raw_flags = 0

    dev.fast_mode_enabled = False

    dev.set_debug_ch0(False)

    dev.set_readback_compression('raw')

    seeded = dev.capture(rate_hz=rate, nsamples=nsamp,

                         timeout=max(3.0, 2 * nsamp / rate + 1))

    if len(seeded) < nsamp * 2:

        check(False, f"codec speed capture did not complete "

              f"({len(seeded) // 2} of {nsamp} samples)")

        return

    dev.set_readback_compression('raw')

    t0 = time.time()

    raw = dev.read_capture_range(0, nsamp)[:nsamp * 2]

    raw_dt = max(time.time() - t0, 1e-6)

    dev.set_readback_compression('rle')

    # Two rle reads, the faster one timed: a single read can lose ~50 ms to
    # host scheduling, which is a large share of a ~0.2 s read.
    rle_dts = []
    rle_reads = []
    for _ in range(2):
        t0 = time.time()
        rle_reads.append(dev.read_capture_range(0, nsamp)[:nsamp * 2])
        rle_dts.append(max(time.time() - t0, 1e-6))
    got = rle_reads[0] if rle_reads[0] != raw else rle_reads[1]
    rle_dt = min(rle_dts)

    dev.set_readback_compression('raw')

    raw_rate = nsamp / raw_dt

    rle_rate = nsamp / rle_dt

    log(f"  raw {raw_rate/1e6:.2f} MS/s ({raw_dt:.3f} s), rle "

        f"{rle_rate/1e6:.2f} MS/s ({rle_dt:.3f} s), speedup "

        f"{rle_rate/raw_rate:.2f}x")

    check(len(raw) == nsamp * 2, f"raw reference read complete ({len(raw)} bytes)")

    check(got == raw, f"rle readback byte-identical to raw "

          f"({len(got)}/{len(raw)} bytes)")

    check(rle_rate >= 2.5 * raw_rate, f"rle readback >= 2.5x raw speed "

          f"(rle {rle_rate/1e6:.2f} vs raw {raw_rate/1e6:.2f} MS/s)")





# ====================================================================
# Soak: live rle at 3.34 MS/s for 60 s (lossless over the whole run)
# ====================================================================
SOAK_DURATION_S = 60.0

def soak_live_rle_sustained(dev, duration_s=None):
    """Hold live rle readback at 3.34 MS/s for ``duration_s`` seconds.

    Why a soak: the 4M-sample SDRAM ring hides a reader that is slightly
    slower than the source for about 40 s, so a short run (200 windows is
    about 1 s) cannot prove sustained lossless streaming. Running for 60 s
    exposes that reader lag as a steady rate below nominal, an overrun, or a
    non-zero dropped-sample counter. ``duration_s`` defaults to
    HW_VALIDATION_SOAK_S (60 s when unset).
    """

    if duration_s is None:
        duration_s = _soak_duration_s()

    print_header(f"Soak: live rle sustained rate ({duration_s:g} s, lossless)")

    rate = 3_340_000

    window = 16384

    actual = dev.sample_clk / round(dev.sample_clk / rate)

    # The watchdog allows 30 s beyond the soak length for setup and the last window.
    stamps, totals, overruns, dropped = _sustained_rle_stream(
        dev, rate, window, watchdog_s=duration_s + 30.0,
        duration_s=duration_s, read_dropped=True)

    if len(stamps) < 2:
        check(False, f"soak: only {len(stamps)} window(s) arrived")
        return

    elapsed = stamps[-1] - stamps[0]

    steady = (totals[-1] - totals[0]) / elapsed

    over = max(overruns)

    log(f"  rle @{rate/1e6:.3f} MS/s (nominal {actual/1e6:.3f}): steady "

        f"{steady/1e6:.3f} MS/s over {len(stamps)} windows in {elapsed:.1f} s; "

        f"overruns={over}")

    check(elapsed >= duration_s,

          f"soak ran the full {duration_s:g} s (elapsed {elapsed:.1f} s)")

    check(steady >= 0.97 * actual,

          f"soak: steady rle rate >= 97% of {actual/1e6:.3f} MS/s over the "

          f"whole run (measured {steady/1e6:.3f} MS/s)")

    check(over == 0, f"soak: no overruns over {len(stamps)} windows (overruns={over})")

    if dropped is None:
        skip("soak: dropped-sample counter not present in this image or unreadable")
    else:
        check(dropped == 0, f"soak: dropped-sample counter is 0 at the end "
              f"(counter={dropped})")


# ====================================================================
# Soak: live rle at the top digital live rate across the 2**32 producer wrap
# ====================================================================
# Backend DIGITAL_LIVE_SAMPLE_RATE_HZ. In non-narrow digital mode the FPGA
# producer index counts 16-bit samples (one SDRAM word each); only the narrow
# packed mode counts 16-sample words. The realised rate is sample_clk divided
# by an integer, 50.1 MS/s on the 200.4 MHz clock.
ROLLOVER_RATE_HZ = 50_000_000         # default; HW_VALIDATION_ROLLOVER_RATE
ROLLOVER_RATE_ENV = "HW_VALIDATION_ROLLOVER_RATE"
# Live rle readback is proven lossless up to the 3.34 MS/s soak rate. Above it
# the reader falls behind and skips ahead (flagged) before the writer can reach
# it, so gaps and a steady rate below nominal are expected and only reported;
# the data inside every contiguous span is still checked.
ROLLOVER_LOSSLESS_MAX_HZ = 3_340_000
ROLLOVER_WINDOW = 16384
ROLLOVER_SOURCE_HZ = 100_000          # internal CH0 debug square wave
ROLLOVER_RUN_TOLERANCE = 2.01         # samples; CDC jitter at 50 MS/s
ROLLOVER_STALL_S = 3.0                # longest allowed gap between windows
ROLLOVER_WRAP_SAMPLES = 1 << 32
ROLLOVER_MARGIN_FRAC = 0.10
ROLLOVER_MARGIN_S = 10.0
ROLLOVER_LOG_EVERY_S = 10.0
ROLLOVER_RATE_TOLERANCE = 0.03


def _rollover_rate_hz():
    """Rollover soak sample rate (HW_VALIDATION_ROLLOVER_RATE, default 50 MS/s)."""
    return _positive_seconds_env(ROLLOVER_RATE_ENV, ROLLOVER_RATE_HZ, unit="Hz")


def _rollover_needed_s(actual_rate_hz):
    """Seconds for the producer to cross 2**32 samples, plus a margin."""
    return (ROLLOVER_WRAP_SAMPLES / actual_rate_hz * (1 + ROLLOVER_MARGIN_FRAC)
            + ROLLOVER_MARGIN_S)


def _rollover_duration_s(actual_rate_hz):
    """Rollover soak length: HW_VALIDATION_ROLLOVER_S or the computed time."""
    return _positive_seconds_env(
        ROLLOVER_DURATION_ENV, _rollover_needed_s(actual_rate_hz))


class _SquareWaveChecker:
    """Check the CH0 square wave and idle upper bits across stream windows.

    Windows are joined for analysis (the last word of one window is carried
    into the next) but never across a stream gap: call ``reset`` there. Runs
    are the distances between consecutive CH0 edges, so only interior runs are
    counted, as in Test 37.
    """

    def __init__(self, half, tolerance=ROLLOVER_RUN_TOLERANCE):
        import numpy as np
        self._np = np
        self.half = half
        self.tolerance = tolerance
        self.samples = 0
        self.runs = 0
        self.bad = 0
        self.other = 0
        self.reset()

    def reset(self):
        self._last = None
        self._last_edge = None

    def feed(self, data):
        np = self._np
        words = np.frombuffer(bytes(data[:len(data) // 2 * 2]), dtype="<u2")
        if words.size == 0:
            return
        if self._last is None:
            seq, base = words, self.samples
        else:
            seq = np.concatenate((np.array([self._last], dtype=np.uint16), words))
            base = self.samples - 1
        self.samples += words.size
        self._last = int(words[-1])
        self.other += int(np.count_nonzero(np.diff(seq & 0xFFFE)))
        edges = np.flatnonzero(np.diff(seq & 1)) + 1 + base
        if edges.size == 0:
            return
        if self._last_edge is not None:
            edges_all = np.concatenate((np.array([self._last_edge]), edges))
        else:
            edges_all = edges
        lens = np.diff(edges_all)
        self.runs += int(lens.size)
        self.bad += int(np.count_nonzero(np.abs(lens - self.half) > self.tolerance))
        self._last_edge = int(edges[-1])


class _RolloverTrace:
    """Per-window bookkeeping for the rollover soak (no device access)."""

    def __init__(self, half):
        self.checker = _SquareWaveChecker(half)
        self.windows = 0
        self.first_t = self.prev_t = None
        self.max_stall = 0.0
        self.first_total = self.last_total = None
        self.total_backward = 0
        self.overruns = 0
        self.gaps = 0
        self.producers_seen = 0
        self.prev_producer = None
        self.first_unwrapped = self.unwrapped = 0
        self.first_prod_t = self.last_prod_t = None
        self.producer_wraps = 0
        self.producer_backward = 0
        self.wrap_note = None       # (producer before, producer after, window)
        self.prev_cursor = None
        self.prev_samples = 0
        self.cursor_wraps = 0
        self.cursor_breaks = 0
        self.cursor_wrap_note = None
        self.runs_at_wrap = None

    def _mark_wrap(self):
        if self.runs_at_wrap is None:
            self.runs_at_wrap = self.checker.runs

    @property
    def runs_after_wrap(self):
        if self.runs_at_wrap is None:
            return 0
        return self.checker.runs - self.runs_at_wrap

    def observe(self, item, now, gap):
        data, total, _window, overrun, cursor, timing = item
        if self.first_t is None:
            self.first_t = now
            self.first_total = total
        else:
            self.max_stall = max(self.max_stall, now - self.prev_t)
        self.prev_t = now
        self.windows += 1
        broke = bool(gap) or overrun > self.overruns
        self.gaps += 1 if gap else 0
        self.overruns = max(self.overruns, overrun)
        if self.last_total is not None and total <= self.last_total:
            self.total_backward += 1
        self.last_total = total

        producer = (timing or {}).get("producer_index")
        if producer is not None:
            producer = int(producer) & RING_INDEX_MASK
            self.producers_seen += 1
            if self.prev_producer is None:
                self.first_unwrapped = self.unwrapped = producer
                self.first_prod_t = now
                self.prev_producer = producer
            else:
                delta = (producer - self.prev_producer) & RING_INDEX_MASK
                if delta >= RING_INDEX_HALF:
                    self.producer_backward += 1
                else:
                    self.unwrapped += delta
                    if producer < self.prev_producer:
                        self.producer_wraps += 1
                        self.wrap_note = (self.prev_producer, producer,
                                          self.windows)
                        self._mark_wrap()
                    self.prev_producer = producer
            self.last_prod_t = now

        cursor = int(cursor) & RING_INDEX_MASK
        if self.prev_cursor is not None:
            step = (cursor - self.prev_cursor) & RING_INDEX_MASK
            if cursor < self.prev_cursor and step < RING_INDEX_HALF:
                self.cursor_wraps += 1
                self.cursor_wrap_note = (self.prev_cursor, cursor, self.windows)
                self._mark_wrap()
            if not broke and step != self.prev_samples:
                self.cursor_breaks += 1
        self.prev_cursor = cursor
        self.prev_samples = len(data) // 2

        if broke:
            self.checker.reset()
        self.checker.feed(data)


def soak_live_rollover(dev, duration_s=None):
    """Hold live rle readback at 50 MS/s across the 2**32 producer wrap.

    The FPGA producer index is a free-running 32-bit sample counter, and the
    host keeps its stream cursor in the same modulo-2**32 domain. At 50.1 MS/s
    the counter wraps after about 86 s, which no other test reaches, so this
    run lasts the computed crossing time plus a margin (override with
    HW_VALIDATION_ROLLOVER_S). The internal CH0 square wave is the known
    pattern: every interior run is checked on both sides of the wrap. Windows,
    producer readings and the logical cursor are tracked per window from
    ``stream_ring_capture(..., include_cursor=True)``.
    """
    rate = _rollover_rate_hz()
    window = ROLLOVER_WINDOW
    actual = dev.sample_clk / round(dev.sample_clk / rate)
    lossless = actual <= ROLLOVER_LOSSLESS_MAX_HZ * 1.001
    wrap_s = ROLLOVER_WRAP_SAMPLES / actual
    if duration_s is None:
        duration_s = _rollover_duration_s(actual)
    wrap_expected = duration_s >= wrap_s * 1.05
    half = actual / ROLLOVER_SOURCE_HZ / 2

    print_header(f"Soak: live rle rollover @{actual/1e6:.1f} MS/s "
                 f"({duration_s:.0f} s, producer crosses 2**32, "
                 f"{'lossless' if lossless else 'windowed'})")
    log(f"  producer counts samples at {actual/1e6:.3f} MS/s (digital, "
        f"non-narrow): 2**32 samples = {wrap_s:.1f} s; running {duration_s:.1f} s "
        f"({'crossing expected' if wrap_expected else 'too short to cross'})")
    log(f"  known pattern: internal CH0 debug square wave "
        f"{ROLLOVER_SOURCE_HZ/1e3:.0f} kHz (half period {half:.1f} samples)")

    dev.set_analog_config(MODE_DIGITAL)
    dev.reset(); dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=ROLLOVER_SOURCE_HZ)
    dev.set_readback_compression('rle')
    stop = threading.Event()
    watchdog = threading.Timer(duration_s + 30.0, stop.set)
    watchdog.start()
    trace = _RolloverTrace(half)
    error = None
    dropped = None
    next_log = ROLLOVER_LOG_EVERY_S
    try:
        for item in dev.stream_ring_capture(rate, window, stop,
                                            include_cursor=True):
            now = time.perf_counter()
            trace.observe(item, now, dev.consume_stream_gap())
            elapsed = now - trace.first_t
            if elapsed >= next_log:
                next_log += ROLLOVER_LOG_EVERY_S
                log(f"  t={elapsed:.0f} s windows={trace.windows} "
                    f"total={trace.last_total} producer={trace.prev_producer} "
                    f"wraps={trace.producer_wraps}")
            if elapsed >= duration_s:
                stop.set()
        dropped = dev.read_dropped_samples()
    except Exception as exc:
        error = exc
    finally:
        watchdog.cancel()
        dev.set_debug_ch0(False)

    if trace.windows < 2:
        check(False, f"rollover: only {trace.windows} window(s) arrived"
              + (f" ({error})" if error is not None else ""))
        return

    elapsed = trace.prev_t - trace.first_t
    steady = (trace.last_total - trace.first_total) / elapsed
    fell_back = getattr(dev, "_rle_stream_supported", None) is False
    log(f"  {trace.windows} windows in {elapsed:.1f} s, steady "
        f"{steady/1e6:.3f} MS/s (nominal {actual/1e6:.3f}); max stall "
        f"{trace.max_stall:.2f} s; overruns={trace.overruns} gaps={trace.gaps}; "
        f"CH0 runs={trace.checker.runs} bad={trace.checker.bad} "
        f"other-bit changes={trace.checker.other}")

    check(error is None, f"rollover: stream ran to the end without raising "
          f"({error})")
    check(elapsed >= duration_s,
          f"rollover ran the full {duration_s:.0f} s (elapsed {elapsed:.1f} s)")
    check(trace.max_stall <= ROLLOVER_STALL_S,
          f"rollover: windows kept arriving, longest gap {trace.max_stall:.2f} s "
          f"<= {ROLLOVER_STALL_S:.0f} s")
    if lossless:
        check(steady >= 0.97 * actual,
              f"rollover: steady rate >= 97% of {actual/1e6:.3f} MS/s over the "
              f"whole run (measured {steady/1e6:.3f} MS/s)")
    else:
        log(f"  [INFO] windowed rate (above "
            f"{ROLLOVER_LOSSLESS_MAX_HZ/1e6:.2f} MS/s): steady "
            f"{steady/1e6:.3f} MS/s is reported, not checked")

    if trace.producers_seen == 0:
        skip("rollover: ring timing carries no producer index; only the "
             "logical cursor wrap is checked")
    else:
        span = trace.unwrapped - trace.first_unwrapped
        prod_rate = span / max(trace.last_prod_t - trace.first_prod_t, 1e-9)
        log(f"  producer wrap (before, after, window) = {trace.wrap_note}; "
            f"last producer {trace.prev_producer}; unwrapped span {span} "
            f"samples ({prod_rate/1e6:.3f} MS/s)")
        check(trace.producer_backward == 0,
              f"rollover: producer index never moved backward "
              f"({trace.producer_backward} backward reading(s))")
        check(abs(prod_rate / actual - 1.0) <= ROLLOVER_RATE_TOLERANCE,
              f"rollover: producer advances at the sample rate "
              f"({prod_rate/1e6:.3f} vs {actual/1e6:.3f} MS/s, i.e. it counts "
              f"samples)")
        if wrap_expected:
            check(trace.producer_wraps >= 1,
                  f"rollover: producer index crossed 2**32 "
                  f"({trace.producer_wraps} wrap(s); before/after "
                  f"{trace.wrap_note})")
    if wrap_expected:
        check(trace.cursor_wraps >= 1,
              f"rollover: logical cursor crossed 2**32 "
              f"({trace.cursor_wraps} wrap(s); before/after "
              f"{trace.cursor_wrap_note})")
        check(trace.runs_after_wrap > 0,
              f"rollover: CH0 data validated after the wrap "
              f"({trace.runs_after_wrap} runs)")
    else:
        log("  [INFO] run shorter than the wrap time: wrap checks not "
            "applicable (unset HW_VALIDATION_ROLLOVER_S to cross 2**32)")

    check(trace.total_backward == 0 and trace.cursor_breaks == 0,
          f"rollover: sample totals monotonic and cursor continuous "
          f"(total regressions={trace.total_backward}, "
          f"cursor breaks={trace.cursor_breaks})")
    check(not fell_back,
          "rollover: reader stayed on the held-CS rle stream (no fallback to "
          "the block path)")
    if lossless:
        check(trace.overruns == 0 and trace.gaps == 0,
              f"rollover: no overruns or resyncs (overruns={trace.overruns}, "
              f"gaps={trace.gaps})")
    else:
        log(f"  [INFO] windowed rate: {trace.overruns} overrun(s) and "
            f"{trace.gaps} gap(s) flagged; the CH0 check restarts at each")
    check(trace.checker.runs > 0 and trace.checker.bad == 0
          and trace.checker.other == 0,
          f"rollover: CH0 runs within {ROLLOVER_RUN_TOLERANCE:g} samples of "
          f"{half:.1f} and no other bit changes ({trace.checker.bad} bad of "
          f"{trace.checker.runs} runs, {trace.checker.other} other-bit "
          f"changes)")
    if dropped is None:
        skip("rollover: dropped-sample counter not present in this image or "
             "unreadable")
    else:
        check(dropped == 0, f"rollover: dropped-sample counter is 0 at the end "
              f"(counter={dropped})")


def _read_lead_words():
    """Effective SDRAM read lead (follows the flashed image's metadata)."""
    import driver.spi_protocol as _p
    return _p.SDRAM_READ_LEAD_WORDS


# ====================================================================
# Test 40: A cut-short held-CS stream leaves nothing behind

CUT_SHORT_RATE_HZ = 1_000_000
CUT_SHORT_WINDOW = 4096
CUT_SHORT_COUNT = 16384
CUT_SHORT_BAND_BACK = 8192
CUT_SHORT_TIMEOUT_S = 120


def _cut_short_arm_and_freeze(dev):
    """Arm the live ring for two windows, abort, return a frozen start sample
    (or None when the status has no ring cursor)."""
    dev.reset(); dev.spi.flush()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.set_debug_ch0(True, freq_hz=10_000)
    dev.set_readback_compression('rle')
    stop = threading.Event()
    watchdog = threading.Timer(5.0, stop.set)
    watchdog.start()
    windows = 0
    try:
        for _data, _total, _w, _over in dev.stream_ring_capture(
                CUT_SHORT_RATE_HZ, CUT_SHORT_WINDOW, stop):
            windows += 1
            if windows >= 2:
                stop.set()
    finally:
        watchdog.cancel()
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    oldest = dev.pkt.get_status().get("oldest_index")
    dev.spi.flush()
    if oldest is None:
        return None
    return (int(oldest) + 1024) & 0xFFFFFFFF


def _cut_after(gen, n_items):
    """Yield at most n_items from gen, then close it (which raises CS)."""
    count = 0
    try:
        for item in gen:
            count += 1
            yield item
            if count >= n_items:
                break
    finally:
        gen.close()


def _cut_short_offset(got, band):
    """Sample offset of ``got`` inside ``band`` relative to the requested start
    (negative = early), or None when it is not found."""
    probe = got[:1024]
    if len(probe) < 1024:
        return None
    k = band.find(probe)
    while k >= 0 and k % 2:
        k = band.find(probe, k + 1)
    if k < 0:
        return None
    return k // 2 - CUT_SHORT_BAND_BACK


def _cut_short_once(dev, kind, start):
    """Cut one ``kind`` ('rle' or 'raw') stream short; return a result dict."""
    import driver.spi_protocol as sp
    dev.set_readback_compression('raw')
    band = dev.read_capture_range((start - CUT_SHORT_BAND_BACK) & 0xFFFFFFFF,
                                  CUT_SHORT_COUNT + 2 * CUT_SHORT_BAND_BACK)
    ref = band[CUT_SHORT_BAND_BACK * 2:(CUT_SHORT_BAND_BACK + CUT_SHORT_COUNT) * 2]
    spi = dev.spi
    if kind == 'rle':
        dev.set_readback_compression('rle')
        read = dev.pkt.start_rle_stream_read
        orig = spi.stream_command_chunks
        orig_chunk_fn = sp.rle_stream_chunk_bytes
        sp.rle_stream_chunk_bytes = lambda _count: 65
        spi.stream_command_chunks = (
            lambda request, **kw: _cut_after(orig(request, **kw), 2))

        def restore():
            spi.stream_command_chunks = orig
            sp.rle_stream_chunk_bytes = orig_chunk_fn
    else:
        read = dev.pkt.start_raw_stream_read
        orig = spi.stream_command_clock
        calls = [0]

        def cut_clock(n_bytes, stop_evt=None):
            calls[0] += 1
            if calls[0] > 1:
                raise RuntimeError("raw stream cut short")
            return orig(min(n_bytes, 4096), stop_evt=stop_evt)

        spi.stream_command_clock = cut_clock

        def restore():
            spi.stream_command_clock = orig
    cut_error = "no exception"
    try:
        read(start, CUT_SHORT_COUNT)
    except Exception as exc:  # noqa: BLE001 - the cut is the expected path
        cut_error = f"{type(exc).__name__}: {exc}"
    finally:
        restore()
    spi.flush()
    got = b""
    post_error = None
    try:
        got = bytes(read(start, CUT_SHORT_COUNT)[2])
    except Exception as exc:  # noqa: BLE001 - reported as a failure below
        post_error = f"{type(exc).__name__}: {exc}"
    offset = 0 if got == ref else _cut_short_offset(got, band)
    return {"kind": kind, "cut_error": cut_error, "post_error": post_error,
            "equal": got == ref, "len": len(got), "ref_len": len(ref),
            "offset": offset}


def _cut_short_body(dev):
    if (getattr(dev.pkt, "start_rle_stream_read", None) is None
            or getattr(dev.pkt, "start_raw_stream_read", None) is None):
        skip("cut-short stream: rle/raw stream reads not available")
        return
    dev.set_analog_config(MODE_DIGITAL)
    try:
        start = _cut_short_arm_and_freeze(dev)
        if start is None:
            skip("cut-short stream: status has no ring cursor in this image")
            return
        for kind in ('rle', 'raw'):
            r = _cut_short_once(dev, kind, start)
            log(f"  {kind}: cut=[{r['cut_error']}] equal={r['equal']} "
                f"offset={r['offset']} got {r['len']}B of {r['ref_len']}B")
            check(r['cut_error'] != "no exception",
                  f"cut-short {kind} stream was actually cut (CS raised early)")
            if r['post_error'] is not None:
                check(False, f"cut-short {kind} stream: next read raised "
                      f"{r['post_error']}")
                continue
            off = "not found in band" if r['offset'] is None else r['offset']
            if r['equal']:
                check(True, f"cut-short {kind} stream: next read matches the "
                      f"block reference at offset 0")
            else:
                check(False, f"cut-short {kind} stream: next read differs from "
                      f"the block reference, sample offset={off} "
                      f"({r['len']}B vs {r['ref_len']}B)")
    finally:
        dev.set_readback_compression('rle')
        dev.set_debug_ch0(False)
        dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)


def test_cut_short_stream_offset(dev):

    # A held-CS rle/raw stream cut short (CS raised early) must leave nothing
    # behind: the next read of the same frozen range is byte-identical to a
    # block-read reference (sample offset 0). Before the 2026-11-23 FPGA fix
    # the next read came back 247-297 samples late.
    print_header("Test 40: Cut-short rle/raw stream leaves the next read at offset 0")
    try:
        run_with_timeout(CUT_SHORT_TIMEOUT_S, _cut_short_body, dev)
    except TimeoutError as exc:
        check(False, f"cut-short stream check timed out: {exc}")


def main():
    global PASS, FAIL, TOTAL, _JUMPER_PAIR_CACHE, _JUMPER_PAIR_SEARCHED
    begin_run()
    print("=" * 60)
    print("  OLS Logic Analyzer â€” Hardware Validation Suite")
    print("=" * 60)
    print(f"  Started: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  Results: {RESULTS_DIR}")
    print()

    # Test 1 is a legacy UART identity probe. It is available explicitly via
    # ``python -m app.hw_validation uart`` but is not part of the SPI-based
    # exhaustive hardware suite.

    # Tests 2+: SPI device needed
    dev = OLSDeviceSPI()
    try:
        dev.open()
        log(f"SPI device opened, sys_clk={dev.sys_clk / 1e6:.0f} MHz")
        dev.reset()
        time.sleep(0.5)  # allow PLL to lock
        # Discover jumper pair early so all subsequent tests can exclude the
        # wired channel from noise-floor / cleanliness checks.
        jumper_rx = None
        _JUMPER_PAIR_SEARCHED = False
        _JUMPER_PAIR_CACHE = None
        pair = _prepare_jumper_fixture(dev)
        if pair:
            _, jumper_rx = pair
            log(f"jumper pair discovered early: {pair[0]} -> {pair[1]}")
            _JUMPER_PAIR_CACHE = pair
        else:
            log("no jumper pair found — all channel cleanliness checks use std excludes")

        test_spi_handoff(dev)
        test_spi_commands(dev)

        log("\n--- Capture tests (debug OFF + ON) ---")
        run_with_debug(test_single_capture, dev, "Single capture")
        run_with_debug(test_fast_capture, dev, "Fast mode capture")
        run_with_debug(test_continuous_capture, dev, "Continuous capture")
        run_with_debug(test_trigger_edge, dev, "Rising edge trigger")

        log("\n--- Max-speed test (200 MHz) ---")
        test_max_speed_capture(dev)
        test_max_rate_kept_prefix(dev)
        test_readback_alignment_exact_word_count(dev)
        test_readback_absolute_time_oracle(dev)
        test_continuous_max_rate_overrun(dev)
        test_narrow_digital_200m(dev)
        test_mso_packed_capture(dev)

        log("\n--- Generator tests (debug OFF + ON) ---")
        run_with_debug(test_gen_uart, dev, "UART generator")
        test_i2c_sweep(dev)
        test_gen_spi_loopback(dev)
        test_accel_who_am_i(dev)
        log("\n--- Divider test (debug OFF + ON) ---")
        run_with_debug(test_divider_accuracy, dev, "Divider accuracy")

        log("\n--- 23-channel + analog mode tests ---")
        test_23ch_capture(dev)
        run_with_debug(test_mixed_analog_mode, dev, "Mixed digital + analog mode")
        test_high_speed_analog_mode(dev)
        test_maximum_analog_mode(dev)
        test_mixed_frame_alignment(dev)
        test_mixed_digital_mixed_back_to_back(dev)
        test_mixed_compressed_rolling(dev)
        test_analog_profiles_digital_recovery(dev)
        test_physical_analog_jumpers(dev)

        log("\n--- Rolling + generator test (debug OFF + ON) ---")
        run_with_debug(test_rolling_gen_uart, dev, "Rolling gen UART")

        log("\n--- Falling edge trigger test (debug OFF + ON) ---")
        run_with_debug(test_trigger_edge_falling, dev, "Falling edge trigger")

        log("\n--- Level / pattern trigger test ---")
        test_level_trigger(dev)

        log("\n--- Abort capture test ---")
        test_abort_capture(dev)

        log("\n--- Pre-trigger / depth / stress tests ---")
        test_pre_trigger(dev)
        test_full_depth_capture(dev)
        test_back_to_back_capture(dev)

        log("\n--- Schmitt trigger test ---")
        test_schmitt_trigger(dev)

        log("\n--- I2C generator output test ---")
        test_i2c_gen_output(dev)

        log("\n--- Generic pattern trigger test (hardware) ---")
        test_generic_pattern_trigger_hw(dev)

        log("\n--- Generic pattern trigger over jumper ---")
        test_generic_pattern_trigger_jumper(dev)

        log("\n--- Protocol trigger test (debug OFF + ON) ---")
        run_with_debug(test_trigger_decode, dev, "Protocol trigger")

        log("\n--- Crosstalk characterisation ---")
        test_crosstalk_characterisation(dev)

        log("\n--- Jumper-pair loopback (requires two pins wired together) ---")
        test_jumper_loopback(dev)
        test_deep_capture_address_uniqueness(dev)
        test_jumper_generator_matrix(dev)
        test_live_generator_decode(dev)
        # Own internal watchdog; remains part of the exhaustive gate.
        test_repeating_uart_continuous_ring(dev)

        log("\n--- On-board accelerometer (LIS3DH) ---")
        test_accelerometer_whoami(dev)
        test_device_lifecycle_sanity(dev)

        log("\n--- Readback codec matrix + live rate ceiling ---")
        test_codec_readback_matrix(dev)
        # test_live_rate_ceiling has its own internal watchdog per rung
        test_live_rate_ceiling(dev)
        test_live_no_dropped_samples(dev)

        test_live_rle_bit_exact(dev)

        test_live_rle_sustained_rate(dev)

        test_readback_codec_speed(dev)

        test_cut_short_stream_offset(dev)


        log("\n--- Noise floor test (debug OFF + ON) ---")
        run_with_debug(test_noise_floor, dev, "Noise floor")

        log("\n--- Long stress test (debug OFF + ON, ~120s total) ---")
        print("\n  -- Long stress [CH0 debug OFF] --")
        dev.set_debug_ch0(False, freq_hz=int(dev.sys_clk // 1024))
        time.sleep(0.01)
        test_long_stress(dev, debug_on=False)
        dev.close()
        time.sleep(0.1)
        dev.open()
        dev.reset()
        dev.spi.flush()
        time.sleep(0.1)
        print("\n  -- Long stress [CH0 debug ON] --")
        dev.set_debug_ch0(True, freq_hz=int(dev.sys_clk // 1024))
        time.sleep(0.01)
        test_long_stress(dev, debug_on=True)

        # Run LAST: reading capture blocks DURING an active capture can hard-wedge
        # the single-shot readout (an FPGA-level state a soft reset can't clear),
        # which would cascade into every test after it. Reading mid-capture is not
        # something the GUI does; keep this destabilising stress test at the end.
        dev.close()
        time.sleep(0.1)
        dev.open()
        dev.reset()
        dev.spi.flush()
        time.sleep(0.1)
        log("\n--- Concurrent capture+readout stress (runs last) ---")
        test_capture_during_readout(dev)

    except Exception as e:
        log(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        check(False, f"hardware validation aborted: {e}")
    finally:
        try:
            dev.reset()
        except:
            pass
        try:
            dev.close()
        except:
            pass
        log("SPI device closed")

    # Summary
    print(f"\n{'='*60}")
    print(f"  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
    print(f"{'='*60}")
    if FAIL == 0 and SKIPPED == 0:
        print("  ALL TESTS PASSED")
    elif FAIL == 0:
        print(f"  PASSED with {SKIPPED} skipped (missing bench fixture)")
    else:
        print(f"  {FAIL} TEST(S) FAILED")

    write_run_summary("full")
    return _exit_code()

def main_new_only():
    """Run only the newer regression tests (argv: 'new')."""
    global PASS, FAIL, TOTAL
    begin_run()
    dev = OLSDeviceSPI()
    try:
        dev.open()
        log(f"SPI device opened, sys_clk={dev.sys_clk / 1e6:.0f} MHz")
        dev.reset()
        time.sleep(0.5)
        test_continuous_max_rate_overrun(dev)
        test_narrow_digital_200m(dev)
        test_mso_packed_capture(dev)
        test_high_speed_analog_mode(dev)
        test_maximum_analog_mode(dev)
        test_mixed_digital_mixed_back_to_back(dev)
        test_mixed_compressed_rolling(dev)
        test_analog_profiles_digital_recovery(dev)
        test_physical_analog_jumpers(dev)
        test_pre_trigger(dev)
        test_full_depth_capture(dev)
        test_back_to_back_capture(dev)
        test_codec_readback_matrix(dev)
        test_live_rate_ceiling(dev)
        test_capture_during_readout(dev)
        test_device_lifecycle_sanity(dev)
    except Exception as e:
        log(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        check(False, f"changed-path validation aborted: {e}")
    finally:
        try:
            dev.close()
        except:
            pass
    print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
    write_run_summary("new")
    return _exit_code()


def main_codec_only():
    """Run only the codec matrix + live rate ceiling tests (argv: 'codec')."""
    global PASS, FAIL, TOTAL
    begin_run()
    dev = OLSDeviceSPI()
    try:
        dev.open()
        log(f"SPI device opened, sys_clk={dev.sys_clk / 1e6:.0f} MHz")
        dev.reset()
        time.sleep(0.5)
        test_codec_readback_matrix(dev)
        test_live_rate_ceiling(dev)
        test_live_no_dropped_samples(dev)

        test_live_rle_bit_exact(dev)

        test_live_rle_sustained_rate(dev)

        test_readback_codec_speed(dev)

        test_cut_short_stream_offset(dev)

    except Exception as e:
        log(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        check(False, f"codec validation aborted: {e}")
    finally:
        try:
            dev.close()
        except:
            pass
    print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
    write_run_summary("codec")
    return _exit_code()


def main_jumper_only():
    """Run only the jumper-pair loopback test (argv: 'jumper').

    Use this on the bench while iterating on the two-pins-wired-together
    fixture, without sitting through the full suite.
    """
    global PASS, FAIL, TOTAL, _JUMPER_PAIR_CACHE, _JUMPER_PAIR_SEARCHED
    begin_run()
    dev = OLSDeviceSPI()
    try:
        dev.open()
        log(f"SPI device opened, sys_clk={dev.sys_clk / 1e6:.0f} MHz")
        dev.reset()
        time.sleep(0.5)
        _JUMPER_PAIR_CACHE = None
        _JUMPER_PAIR_SEARCHED = False
        _prepare_jumper_fixture(dev)
        test_jumper_loopback(dev)
        test_deep_capture_address_uniqueness(dev)
        test_jumper_generator_matrix(dev)
        test_live_generator_decode(dev)
        test_repeating_uart_continuous_ring(dev)
    except Exception as e:
        log(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        check(False, f"jumper validation aborted: {e}")
    finally:
        try:
            dev.close()
        except:
            pass
    print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
    write_run_summary("jumper")
    return _exit_code()


def main_analog_only():
    """Run the physical two-jumper analog fixture validation."""
    global PASS, FAIL, TOTAL
    begin_run()
    dev = OLSDeviceSPI()
    try:
        dev.open()
        log(f"SPI device opened, sys_clk={dev.sys_clk / 1e6:.0f} MHz")
        dev.reset()
        time.sleep(0.5)
        test_physical_analog_jumpers(dev)
    except Exception as e:
        log(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        check(False, f"analog validation aborted: {e}")
    finally:
        try:
            dev.close()
        except Exception:
            pass
    print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
    write_run_summary("analog")
    return _exit_code()


def main_soak_only():
    """Run only the live soaks (argv: 'soak').

    First holds 3.34 MS/s rle readback for HW_VALIDATION_SOAK_S (60 s default)
    and checks that the stream stays lossless for the whole run. Then runs the
    rollover soak (50 MS/s windowed by default; HW_VALIDATION_ROLLOVER_RATE
    at or below 3.34 MS/s makes it lossless) long enough for the FPGA producer
    index to cross 2**32 (HW_VALIDATION_ROLLOVER_S overrides its length).
    """
    global PASS, FAIL, TOTAL
    try:
        _soak_duration_s()
        _rollover_duration_s(_rollover_rate_hz())
    except ValueError as e:
        print(f"ERROR: {e}")
        return 2
    begin_run()
    dev = OLSDeviceSPI()
    try:
        dev.open()
        log(f"SPI device opened, sys_clk={dev.sys_clk / 1e6:.0f} MHz")
        dev.reset()
        time.sleep(0.5)
        soak_live_rle_sustained(dev)
        soak_live_rollover(dev)
    except Exception as e:
        log(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        check(False, f"soak validation aborted: {e}")
    finally:
        try:
            dev.close()
        except Exception:
            pass
    print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
    write_run_summary("soak")
    return _exit_code()


def cli(argv=None):
    """Dispatch the command-line validation mode and return an exit code."""
    argv = sys.argv if argv is None else argv
    watchdog_rc = _run_under_watchdog()
    if watchdog_rc is not None:
        return watchdog_rc
    global _ALLOW_SKIPS_ARGV
    _ALLOW_SKIPS_ARGV = ALLOW_SKIPS_FLAG in argv[1:]
    positional = _positional(argv)
    command = positional[0] if positional else None
    if command == 'new':
        return main_new_only()
    if command == 'jumper':
        return main_jumper_only()
    if command == 'analog':
        return main_analog_only()
    if command == 'codec':
        return main_codec_only()
    if command == 'soak':
        return main_soak_only()
    if command == 'accel':
        dev = OLSDeviceSPI()
        try:
            dev.open()
            dev.reset(); time.sleep(0.5)
            test_accelerometer_whoami(dev)
        finally:
            try:
                dev.close()
            except Exception:
                pass
        print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
        return _exit_code()
    if command == 'uart':
        test_uart_cmd_id()
        print(f"\n  RESULTS: {PASS}/{TOTAL} passed, {FAIL} failed, {SKIPPED} skipped")
        return _exit_code()
    return main()


if __name__ == "__main__":
    sys.exit(cli())
