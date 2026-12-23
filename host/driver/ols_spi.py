"""
OLS Logic Analyzer - SPI Host Library
Fixed MPSSE driver: batched writes, 0x87, correct init, drain.
"""
import threading
import time
from collections import deque
from queue import Empty, Full, Queue

try:
    from driver.spi_protocol import LinkReadError
except ModuleNotFoundError as exc:
    # Old diagnostics (hdl/hw_test/diag_gen_*.py, host/debug/debug_i2c_direct.py)
    # import this file as a top-level module from inside host/driver, where
    # the `driver` package does not exist. Any other import failure inside
    # spi_protocol is a real error and must surface as itself.
    if exc.name != "driver":
        raise
    from spi_protocol import LinkReadError

# ftd2xx wraps the native FTDI D2XX library and is only needed to talk to real
# hardware. Import it lazily so the module (and the pure helpers that pull it in
# transitively) can be imported in CI / on machines without the driver.
ft = None


def _require_ftd2xx():
    """Import ftd2xx on first hardware use; raise a clear error if missing."""
    global ft
    if ft is None:
        import ftd2xx as _ft
        ft = _ft
    return ft

CMD_RESET           = 0x00
CMD_ARM             = 0x01
CMD_ARM2            = 0x02
CMD_SPI_STATUS      = 0x03
CMD_LEGACY_STATUS   = 0x04
CMD_SET_SAMPLE_CNT  = 0x84
CMD_SET_DIVIDER     = 0x80
CMD_SET_TRIGGER_MASK = 0xC0
CMD_SET_TRIGGER_VAL = 0xC1
CMD_FAST_MODE       = 0xA8
CMD_CONTINUOUS      = 0xAA
CMD_CH_MODE         = 0xAE

CMD_GEN_LOAD   = 0xA0
CMD_GEN_STRT   = 0xA1
CMD_GEN_BAUD   = 0xA2
CMD_GEN_BLK    = 0xA3
CMD_GEN_PROTO  = 0xA4
CMD_GEN_PINS   = 0xA6
CMD_I2C_TEST   = 0xA7

PIN_DIR     = 0x0B   # CLK(0), MOSI(1), CS(3) outputs only; BDBUS4-7 inputs
GPIO_CS_HI  = 0x08
GPIO_CS_LO  = 0x00
SLEEP_TICK  = 0.003
READ_CHUNK  = 16384
# Held-CS live streams are speculative: if the FPGA does not produce bytes,
# their read must yield quickly so the caller can tear down and use its bounded
# fallback.  Ordinary packet reads retain the longer 0.5 s transport timeout.
STREAM_CHUNK_READ_TIMEOUT_S = 0.050
# Keep a small bounded run-ahead in the FTDI transport. This lets the physical
# reader maintain a continuous SPI clock through short Python/WebSocket
# scheduling stalls without making the browser queue or decoder backlog grow.
STREAM_PIPELINE_DEPTH = 32
# Keep each writer submission to one quantum. The pipeline watermark is
# expressed in individual quanta, so batching two commands can overshoot the
# bounded handoff queue before the reader has drained the first response.
STREAM_COMMAND_BATCH_DEPTH = 1

# Queued streams: CS stays high between two transactions for as long as these
# repeated pin writes take. One clock-in command carries at most 64 KiB.
QUEUED_CS_HIGH_REPEATS = 4
QUEUED_STREAM_MAX_BYTES = 65_536


class OLS:
    """FTDI MPSSE SPI host for OLS Logic Analyzer.

    All MPSSE commands are batched into a single write() per transaction
    to avoid USB frame splitting that breaks the MPSSE pipeline.
    """
    def __init__(self, channel=1, speed_hz=12000000):
        self.channel = channel
        self.speed_hz = speed_hz
        self.dev = None
        self._stream_open = False
        self._pending_reader = None

    # ── Low-level helpers ────────────────────────────────────────────

    def _drain(self, timeout=0.2):
        """Drain pending response bytes without ever blocking on FT_Read.

        FT_Read waits for the *requested* byte count; a partial FPGA response
        (desynced MPSSE pipe after a wedged/aborted transfer) makes it block
        for the full read timeout — with ftd2xx's default 0 ms that is
        forever, freezing every SPI command and hanging the app. Poll the
        queue with a deadline instead and only read what is available.

        Raises RuntimeError while an earlier stream reader is still stuck in
        a device read; every transfer drains first, so none reads beside it.
        """
        if not self.dev:
            return
        # A previous streaming read that timed out may still be touching the
        # device; let it finish before we drain reads behind its back.
        reader = self._pending_reader
        if reader is not None:
            reader.join(timeout)
            if reader.is_alive():
                # It is past its own deadline, stuck in a device read. Every
                # transaction drains first, so refusing here keeps them all
                # (fallback paths included) from reading beside it and
                # splitting the queue's bytes. The next drain tries again.
                raise RuntimeError("SPI stream read did not finish; "
                                   "previous reader still running")
            self._pending_reader = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            q = self.dev.getQueueStatus()
            if not isinstance(q, int) or q <= 0:
                break
            try:
                chunk = self.dev.read(q)
            except Exception:
                break
            if not isinstance(chunk, (bytes, bytearray)) or not chunk:
                break

    def _read_n(self, n, timeout=0.5, relaxed=False):
        # relaxed: more requests wait in the chip, so sleeping costs no wire
        # time and leaves the processor to the rest of the program.
        raw = b''
        deadline = time.time() + timeout
        while len(raw) < n and time.time() < deadline:
            q = self.dev.getQueueStatus()
            if not isinstance(q, int):
                break
            if q > 0:
                try:
                    chunk = self.dev.read(min(q, n - len(raw)))
                except Exception as exc:
                    # Bytes the FTDI clocked in may be lost, so a short
                    # result here would be misaligned, not merely late (a
                    # timeout's late bytes stay queued in order). Fail loudly.
                    raise LinkReadError(
                        f"FTDI read failed after {len(raw)} of {n} bytes") from exc
                if isinstance(chunk, (bytes, bytearray)):
                    raw += bytes(chunk)
                    continue
            elif relaxed or not raw:
                time.sleep(0.0003)
        return raw

    def _read_all(self, timeout=0.5):
        raw = b''
        deadline = time.time() + timeout
        while time.time() < deadline:
            q = self.dev.getQueueStatus()
            if not isinstance(q, int):
                break
            if q > 0:
                chunk = self.dev.read(q)
                if not isinstance(chunk, (bytes, bytearray)):
                    break
                raw += chunk
            elif raw:
                break
            else:
                time.sleep(0.001)
        return raw

    # ── Device lifecycle ─────────────────────────────────────────────

    def open(self):
        """Open FTDI Channel B, enter MPSSE mode, configure SPI."""
        ft = _require_ftd2xx()
        n = ft.createDeviceInfoList()

        def _score_device(idx: int) -> tuple[int, int]:
            """Prefer the physical MPSSE channel even if enumeration order shifts."""
            try:
                d = ft.open(idx)
                info = d.getDeviceInfo()
                d.close()
            except Exception:
                return (0, idx)
            desc = info.get("description", b"")
            serial = info.get("serial", b"")
            if isinstance(desc, bytes):
                desc = desc.decode(errors="replace")
            if isinstance(serial, bytes):
                serial = serial.decode(errors="replace")
            desc = str(desc)
            serial = str(serial)
            score = 0
            if desc.endswith("B"):
                score += 100
            if "SPI" in desc:
                score += 50
            if serial.endswith("B"):
                score += 25
            if idx == self.channel:
                score += 10
            return (score, idx)

        def _is_jtag_endpoint(serial, desc) -> bool:
            """True when the endpoint positively identifies as FTDI channel A.

            On FT2232-based boards channel A carries JTAG; clocking SPI into it
            silently yields no responses for every command, so it must never be
            used as a fallback when channel B is busy.
            """
            if isinstance(serial, bytes):
                serial = serial.decode(errors="replace")
            if isinstance(desc, bytes):
                desc = desc.decode(errors="replace")
            return str(serial).endswith("A") or str(desc).endswith(" A")

        def _reject_if_jtag(d):
            """Close and reject an opened handle that turns out to be channel A."""
            try:
                info = d.getDeviceInfo()
            except Exception:
                return d
            if _is_jtag_endpoint(info.get("serial", b""), info.get("description", b"")):
                try:
                    d.close()
                except Exception:
                    pass
                return None
            return d

        def _serial_candidates() -> list[bytes]:
            """Prefer explicit serial-number opens so we can target channel B."""
            serials = []
            try:
                listed = ft.listDevices()
            except Exception:
                listed = None
            if isinstance(listed, (list, tuple)):
                for entry in listed:
                    if isinstance(entry, bytes):
                        serial = entry
                    elif isinstance(entry, str):
                        serial = entry.encode()
                    else:
                        continue
                    if serial not in serials:
                        serials.append(serial)
            return sorted(serials, key=lambda s: (not s.endswith(b"B"), s))

        # Try the explicit serial-number path first: this is the most reliable
        # way to land on the Channel B MPSSE endpoint when Windows enumerates
        # both FTDI interfaces.
        last_exc = None
        d = None
        for serial in _serial_candidates():
            if _is_jtag_endpoint(serial, b""):
                continue
            for attempt in range(3):
                try:
                    d = ft.openEx(serial, update=False)
                    break
                except Exception as exc:
                    last_exc = exc
                    d = None
                    time.sleep(0.05)
            if d is not None:
                d = _reject_if_jtag(d)
            if d is not None:
                break

        if d is None:
            # Fall back to index probing if serial-based opens are unavailable.
            candidates = [i for _, i in sorted((_score_device(i) for i in range(n)),
                                               reverse=True)]
            if self.channel in candidates:
                candidates.remove(self.channel)
                candidates.insert(0, self.channel)
            for idx in candidates:
                for attempt in range(3):
                    try:
                        d = ft.open(idx)
                        break
                    except Exception as exc:
                        last_exc = exc
                        d = None
                        time.sleep(0.05)
                if d is not None:
                    d = _reject_if_jtag(d)
                if d is not None:
                    break

        if d is None:
            for attempt in range(3):
                try:
                    d = ft.open(self.channel)
                    break
                except Exception as exc:
                    last_exc = exc
                    d = None
                    time.sleep(0.05)
            if d is not None:
                d = _reject_if_jtag(d)
        if d is None:
            raise RuntimeError(
                "SPI channel (FTDI channel B) could not be opened — it may be "
                "held by another process (backend server, UI, or a stale test "
                "run). The JTAG channel A is never used as a fallback."
            ) from last_exc

        d.setBitMode(0xFF, 0); time.sleep(0.05)
        d.setBitMode(0xFF, 2); time.sleep(0.1)
        # Bound every FT_Read/FT_Write: with the ftd2xx default 0 ms timeout a
        # partial FPGA response blocks forever (live-mode hang when the FPGA
        # desyncs mid-capture). The protocol layer's own deadlines then govern.
        try:
            d.setTimeouts(500, 500)
        except Exception:
            pass
        try:
            d.setLatencyTimer(1)
        except:
            pass
        try:
            d.setUSBParameters(65536, 65536)
        except:
            pass
        d.purge()
        time.sleep(SLEEP_TICK)
        q = d.getQueueStatus()
        if q:
            d.read(q)

        # Correct init sequence batched in one write
        div = max(0, 60_000_000 // (2 * self.speed_hz) - 1)
        d.write(bytes([
            0x4B, 0x01,                           # 4-pin mode
            0x85,                                 # disable loopback
            0x8A,                                 # disable clock /5 (60 MHz base)
            0x86, div & 0xFF, (div >> 8) & 0xFF,  # clock divisor
            0x80, GPIO_CS_HI, PIN_DIR,            # GPIO init (CS high)
        ]))
        # Drain stale data — GPIO readback arrives asynchronously
        time.sleep(0.010)
        q = d.getQueueStatus()
        if q:
            d.read(q)
        time.sleep(SLEEP_TICK)
        q = d.getQueueStatus()
        if q:
            d.read(q)

        self.dev = d

    def close(self):
        if self.dev:
            try:
                self._stream_open = False
                self.dev.setBitMode(0xFF, 0)
                self.dev.close()
            except:
                pass
            self.dev = None

    def set_speed(self, speed_hz):
        """Change the MPSSE clock while no CS-held stream is active."""
        if self.dev is None:
            raise RuntimeError("SPI device is not open")
        speed = max(1, int(speed_hz))
        div = max(0, 60_000_000 // (2 * speed) - 1)
        self.dev.write(bytes([
            0x86, div & 0xFF, (div >> 8) & 0xFF, 0x87,
        ]))
        self.speed_hz = speed

    # ── SPI transaction methods ──────────────────────────────────────

    def _xfer(self, data, read_len=None):
        """Full-duplex SPI: batched write + 0x87, return read bytes.

        Sends GPIO CS-low + 0x11(data) + 0x87 + GPIO CS-high + 0x87
        in one write() call. Polls getQueueStatus for response.
        """
        if read_len is None:
            read_len = len(data)
        total = max(len(data), read_len)
        if read_len > len(data):
            data = data + bytes([0x00] * (read_len - len(data)))
        buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])           # CS low
        buf += bytes([0x11, (total - 1) & 0xFF, ((total - 1) >> 8) & 0xFF])
        buf += data
        buf += bytes([0x87])                                # flush
        buf += bytes([0x80, GPIO_CS_HI, PIN_DIR])          # CS high
        buf += bytes([0x87])                                # flush
        self._drain()
        self.dev.write(buf)
        resp = self._read_n(total)
        return resp[:read_len]

    def _xfer_cmd(self, cmd, data=None):
        """6-byte command xfer. Returns [preamble, b0, b1, b2, b3].

        Format: [0x11, cmd, d0, d1, d2, d3]

          Byte 0 (0x11) is a no-op padding byte (CMD_XON, bit7=0 → single-byte,
          resets to idle).  Byte 1 (cmd) sets Thread38=4 with Thread44=0, so
          saved_command latches the correct cmd byte.  Bytes 2-5 accumulate
          cleanly into data(7:0..31:24) with no shift.
        """
        if data is None:
            data = b'\x11\x11\x11\x11'  # NOP padding
        payload = bytes([0x11, cmd]) + data[:4]
        n = len(payload)  # 6
        for retry in range(3):
            self._drain()
            buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
            buf += bytes([0x31, n - 1, 0x00])
            buf += payload
            buf += bytes([0x87])
            buf += bytes([0x80, GPIO_CS_HI, PIN_DIR])
            buf += bytes([0x87])
            self.dev.write(buf)
            r = self._read_all(timeout=0.050)
            if len(r) >= 5:
                last5 = r[-5:]
                if last5 != b'\xff\xff\xff\xff\xff':
                    return last5
            self._drain()
            time.sleep(SLEEP_TICK)
        return b''

    def _xfer_write_bulk(self, data):
        """Bulk write: send bytes via 0x11 + 0x87. Returns response bytes."""
        if not data:
            return b''
        n = len(data)
        last_error = None
        for retry in range(3):
            self._drain()
            buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
            buf += bytes([0x11, (n - 1) & 0xFF, ((n - 1) >> 8) & 0xFF])
            buf += data
            buf += bytes([0x87])
            buf += bytes([0x80, GPIO_CS_HI, PIN_DIR])
            buf += bytes([0x87])
            self.dev.write(buf)
            try:
                r = self._read_n(n)
            except LinkReadError as exc:
                # A failed read gets the same drain-and-resend as an empty
                # one; only the last attempt's error reaches the caller.
                last_error = exc
                r = b''
            else:
                last_error = None
            if r and r != b'\xff' * n:
                return r
            self._drain()
            time.sleep(SLEEP_TICK)
        if last_error is not None:
            raise last_error
        return self._read_all()

    def _xfer_read_only(self, nbytes):
        """Read nbytes using 0x31 + 0x11 (NOP) so MOSI stays driven high,
        avoiding 0x00 (CMD_RESET) on the FPGA SPI slave.

        0x20 would float MOSI low → 0x00 → resets the capture engine mid-readout.
        """
        if nbytes == 0:
            return b''
        self._drain()
        buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
        # Send NOP (0x11) bytes while clocking in MISO — 0x31 returns data inline.
        remaining = nbytes
        chunk = READ_CHUNK
        while remaining > 0:
            n = min(chunk, remaining)
            buf += bytes([0x31, (n - 1) & 0xFF, ((n - 1) >> 8) & 0xFF])
            buf += bytes([0x11] * n)
            remaining -= n
        buf += bytes([0x87])
        buf += bytes([0x80, GPIO_CS_HI, PIN_DIR])
        buf += bytes([0x87])
        self.dev.write(buf)
        return self._read_n(nbytes)

    # ── Public API for OLSDeviceSPI ──────────────────────────────────

    def tx(self, cmd, data=None):
        """5-byte SPI command. Returns [preamble, b0, b1, b2, b3]."""
        r = self._xfer_cmd(cmd, data)
        return r if r else b''

    def tx_bytes(self, data, read_len=None):
        """Full-duplex SPI using 0x31 (MSB-first write+read)."""
        if not self.dev:
            return b''
        if read_len is None:
            read_len = len(data)
        total = max(len(data), read_len)
        payload = bytes(data)
        payload += bytes([0xFF] * (total - len(data)))  # padding for read
        self._drain()
        buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
        buf += bytes([0x31, (total - 1) & 0xFF, ((total - 1) >> 8) & 0xFF])
        buf += payload
        buf += bytes([0x87])
        buf += bytes([0x80, GPIO_CS_HI, PIN_DIR])
        buf += bytes([0x87])
        self.dev.write(buf)
        resp = self._read_n(total)
        return resp[:read_len] if resp else b''

    def tx_read(self, n):
        """Standalone read: send 0xFF, capture MISO (bit-reversed)."""
        return self.tx_bytes(bytes([0xFF] * n), read_len=n)

    def bulk_write(self, data):
        """Send arbitrary-length bytes via SPI."""
        self._xfer_write_bulk(data)

    def flush(self):
        """Discard stale FIFO data."""
        self._drain()

    def reset(self):
        self.tx(CMD_RESET)
        self.flush()

    def arm(self):
        # Use 0x11 (CMD_XON, no-op) padding — 0x00 would be CMD_RESET and clear Run_OLS
        self.tx(CMD_ARM, b'\x11\x11\x11\x11')
        self.flush()

    def set_sample_count(self, n):
        lo = n & 0xFF; hi = (n >> 8) & 0xFF
        self.tx(CMD_SET_SAMPLE_CNT, bytes([lo, hi, 0, 0]))

    def set_divider(self, n):
        lo = n & 0xFF; hi = (n >> 8) & 0xFF; ext = (n >> 16) & 0xFF
        self.tx(CMD_SET_DIVIDER, bytes([lo, hi, ext, 0]))

    def set_trigger_mask(self, m):
        self.tx(CMD_SET_TRIGGER_MASK, bytes([(m >> (8 * i)) & 0xFF for i in range(4)]))

    def set_trigger_value(self, v):
        self.tx(CMD_SET_TRIGGER_VAL, bytes([(v >> (8 * i)) & 0xFF for i in range(4)]))

    def set_fast_mode(self, enable=True):
        self.tx(CMD_FAST_MODE, bytes([1 if enable else 0, 0, 0, 0]))

    def set_continuous(self, enable=True):
        # FPGA reads data(0) = bit 0 of first byte (OLS_Interface.vhd:934)
        self.tx(CMD_CONTINUOUS, bytes([1 if enable else 0, 0, 0, 0]))

    def set_ch_mode(self, mode_4ch=False):
        # FPGA reads data(0) = bit 0 of first byte (OLS_Interface.vhd:965)
        self.tx(CMD_CH_MODE, bytes([1 if mode_4ch else 0, 0, 0, 0]))

    def chained_read(self, nbytes):
        """Read nbytes via 0x31 + NOPs. Returns data bytes (no preamble).
        The response layout from the FTDI is:
          [GPIO_readback, MISO_0(preamble), MISO_1..MISO_N(TX_Data)]
        We skip GPIO_readback and preamble, returning just TX_Data.
        """
        if not self.dev or nbytes == 0:
            return b''
        want = nbytes + 2
        r = self._xfer_read_only(want)
        if len(r) > 2:
            return r[2:2 + nbytes]
        return b''

    # ── Convenience ──────────────────────────────────────────────────

    def capture_single(self, nsamples=256, divider=1):
        self.reset()
        self.arm()
        self.set_sample_count(nsamples)
        self.set_divider(divider)
        self.set_trigger_mask(0xFF)
        self.set_trigger_value(0xFF)
        self.set_fast_mode(True)
        self.arm()
        time.sleep(0.01)
        return self.chained_read(nsamples * 4)

    def capture_rolling(self, nsamples=256, divider=1):
        self.reset()
        self.arm()
        self.set_sample_count(nsamples)
        self.set_divider(divider)
        self.set_trigger_mask(0xFF)
        self.set_trigger_value(0xFF)
        self.set_fast_mode(True)
        self.set_continuous(True)
        return self.chained_read(nsamples * 4)

    def stream_read(self, n_bytes, stop_evt=None):
        """Read n_bytes of raw SPI data with CS held low.

        Single MPSSE batch: CS low → 0x31 read commands → CS high.
        Uses _read_n (getQueueStatus-based) to drain the response.
        Multiple 0x31 commands are used when n_bytes > 65536
        (max per MPSSE read command).
        """
        if n_bytes == 0:
            return b''
        self._drain()
        if stop_evt is not None and stop_evt.is_set():
            return b''
        MAX_PER_CMD = 65536
        buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
        remaining = n_bytes
        while remaining > 0:
            n = min(MAX_PER_CMD, remaining)
            buf += bytes([0x31, (n - 1) & 0xFF, ((n - 1) >> 8) & 0xFF])
            buf += bytes([0x11] * n)
            remaining -= n
        buf += bytes([0x87, 0x80, GPIO_CS_HI, PIN_DIR, 0x87])
        self.dev.write(buf)
        return self._read_n(n_bytes)

    def stream_command(self, request, n_bytes, ack_pad=96, stop_evt=None):
        """Send a stream-start packet and read raw stream bytes under one CS.

        The FPGA enters raw streaming immediately after the packet ack is
        shifted out. Keeping CS low for the request, ack clocks, and sample
        clocks avoids aborting STREAM_TX with host-side ack polling.
        """
        if n_bytes == 0:
            return b''
        if stop_evt is not None and stop_evt.is_set():
            return b''
        request = bytes(request)
        self._drain()
        read_len = len(request) + int(ack_pad) + n_bytes
        buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
        payload = request + bytes([0xFF] * int(ack_pad)) + bytes([0x11] * n_bytes)
        remaining = len(payload)
        pos = 0
        MAX_PER_CMD = 65536
        while remaining > 0:
            n = min(MAX_PER_CMD, remaining)
            buf += bytes([0x31, (n - 1) & 0xFF, ((n - 1) >> 8) & 0xFF])
            buf += payload[pos:pos + n]
            pos += n
            remaining -= n
        buf += bytes([0x87, 0x80, GPIO_CS_HI, PIN_DIR, 0x87])
        self.dev.write(buf)
        return self._read_n(read_len, timeout=max(0.5, n_bytes / max(self.speed_hz / 8, 1) + 0.5))

    @staticmethod
    def _mpsse_clock_out(payload):
        """Wrap a byte payload in 0x31 (clock-out-and-in) MPSSE commands."""
        out = bytearray()
        remaining = len(payload)
        pos = 0
        MAX_PER_CMD = 65536
        while remaining > 0:
            n = min(MAX_PER_CMD, remaining)
            out += bytes([0x31, (n - 1) & 0xFF, ((n - 1) >> 8) & 0xFF])
            out += payload[pos:pos + n]
            pos += n
            remaining -= n
        return bytes(out)

    def stream_command_begin(self, request, stop_evt=None):
        """Open a held-CS stream transaction and clock the request bytes."""
        if stop_evt is not None and stop_evt.is_set():
            return b""
        request = bytes(request)
        self._drain()
        self.dev.write(
            bytes([0x80, GPIO_CS_LO, PIN_DIR])
            + self._mpsse_clock_out(request)
            + bytes([0x87])
        )
        self._stream_open = True
        return self._read_n(
            len(request),
            timeout=max(0.5, len(request) / max(self.speed_hz / 8, 1) + 0.5),
        )

    def stream_command_clock(self, n_bytes, stop_evt=None):
        """Clock exactly ``n_bytes`` dummy bytes under an open held-CS stream."""
        if n_bytes <= 0:
            return b""
        if stop_evt is not None and stop_evt.is_set():
            return b""
        self.dev.write(
            self._mpsse_clock_out(bytes([0x11] * n_bytes))
            + bytes([0x87])
        )
        return self._read_n(
            n_bytes,
            timeout=max(0.5, n_bytes / max(self.speed_hz / 8, 1) + 0.5),
        )

    def stream_command_end(self):
        """Raise CS for a previously opened held-CS stream transaction."""
        if not self._stream_open:
            return
        self.dev.write(bytes([0x87, 0x80, GPIO_CS_HI, PIN_DIR, 0x87]))
        self._stream_open = False

    def stream_commands_queued(self, commands, ack_pad=96, stop_evt=None, depth=3):
        """Yield the whole reply of each ``(request, n_bytes)`` in turn.

        Each command is one CS-framed transaction that clocks ``n_bytes`` after
        the request and its pad. Up to ``depth`` of them wait in the FTDI chip,
        so the wire goes from one straight to the next while the caller is
        still busy with an earlier reply. The body is clocked in only (0x20),
        which keeps the queued writes small. When the caller stops early, or
        ``stop_evt`` fires, the replies already on their way are read and
        dropped.
        """
        self._drain()
        commands = iter(commands)
        queued: deque[int] = deque()
        cs_lo = bytes([0x80, GPIO_CS_LO, PIN_DIR])
        cs_hi = bytes([0x80, GPIO_CS_HI, PIN_DIR]) * QUEUED_CS_HIGH_REPEATS

        def refill():
            while len(queued) < depth and not (
                    stop_evt is not None and stop_evt.is_set()):
                command = next(commands, None)
                if command is None:
                    return
                request, n_bytes = command
                n_bytes = max(1, min(int(n_bytes), QUEUED_STREAM_MAX_BYTES))
                prefix = bytes(request) + b"\xff" * int(ack_pad)
                self.dev.write(
                    cs_lo + self._mpsse_clock_out(prefix)
                    + bytes([0x20, (n_bytes - 1) & 0xFF, (n_bytes - 1) >> 8])
                    + cs_hi + b"\x87")
                queued.append(len(prefix) + n_bytes)

        def read_next():
            n = queued.popleft()
            return n, self._read_n(n, timeout=STREAM_CHUNK_READ_TIMEOUT_S
                                   + n * (depth + 1) / max(self.speed_hz / 8, 1),
                                   relaxed=bool(queued))

        try:
            refill()
            while queued:
                n, reply = read_next()
                if len(reply) < n:
                    raise LinkReadError(
                        f"queued stream reply cut short: {len(reply)} of {n} bytes")
                refill()
                yield reply
        finally:
            try:
                while queued:
                    read_next()
            except LinkReadError:
                queued.clear()   # the link is already failing; _drain() is next

    def stream_command_chunks(self, request, ack_pad=96, chunk_bytes=4096,
                              stop_evt=None, overlap_io=False,
                              merge_first_chunk=False):
        """Yield stream bytes from one CS-held request+stream transaction.

        Unlike :meth:`stream_command`, which clocks a fixed ``n_bytes``, this
        holds CS low and keeps clocking fresh ``0x11`` chunks until the caller
        stops iterating (breaks the loop / calls ``close()``) or ``stop_evt``
        fires, then raises CS. This lets a variable-length compressed stream be
        read only until the caller has decoded enough samples, without
        over-clocking incompressible-or-not data to a fixed worst-case budget.

        The first yielded item is the ``request + ack_pad`` region (which
        carries the packet ack); every later item is a ``chunk_bytes`` read of
        stream data. CS is raised in a ``finally`` so an early ``break`` still
        closes the transaction cleanly.

        ``merge_first_chunk`` (non-overlap path only; ignored when
        ``overlap_io`` is True) folds the first ``chunk_bytes`` clock into the
        opening write and reads ``prefix + chunk`` with one ``_read_n``. The
        consumer still sees the same two items, prefix then chunk, but the
        first window pays one USB round trip instead of two. A short merged
        read is yielded exactly as a short prefix or chunk read would be: the
        prefix slice, then the (possibly short or empty) remainder.
        """
        request = bytes(request)
        ack_pad = int(ack_pad)
        chunk_bytes = max(1, int(chunk_bytes))
        if stop_evt is not None and stop_evt.is_set():
            return
        self._drain()
        prefix = request + bytes([0xFF] * ack_pad)
        merged = bool(merge_first_chunk) and not overlap_io
        opened = False
        try:
            head = (bytes([0x80, GPIO_CS_LO, PIN_DIR])
                    + self._mpsse_clock_out(prefix))
            if merged:
                self.dev.write(head
                               + self._mpsse_clock_out(bytes([0x11] * chunk_bytes))
                               + bytes([0x87]))
            else:
                self.dev.write(head + bytes([0x87]))
            opened = True
            self._stream_open = True
            if merged:
                total = len(prefix) + chunk_bytes
                buf = self._read_n(
                    total,
                    timeout=max(
                        STREAM_CHUNK_READ_TIMEOUT_S,
                        total / max(self.speed_hz / 8, 1)
                        + STREAM_CHUNK_READ_TIMEOUT_S))
                yield buf[:len(prefix)]
                yield buf[len(prefix):]
            else:
                yield self._read_n(
                    len(prefix),
                    timeout=max(
                        STREAM_CHUNK_READ_TIMEOUT_S,
                        len(prefix) / max(self.speed_hz / 8, 1)
                        + STREAM_CHUNK_READ_TIMEOUT_S))
            if not overlap_io:
                while True:
                    if stop_evt is not None and stop_evt.is_set():
                        break
                    self.dev.write(
                        self._mpsse_clock_out(bytes([0x11] * chunk_bytes))
                        + bytes([0x87]))
                    yield self._read_n(
                        chunk_bytes,
                        timeout=max(
                            STREAM_CHUNK_READ_TIMEOUT_S,
                            chunk_bytes / max(self.speed_hz / 8, 1)
                            + STREAM_CHUNK_READ_TIMEOUT_S))
            else:
                # Read a complete FTDI receive quantum in one call. On
                # Windows/D2XX, several small reads can each pay an ~8 ms USB
                # completion delay even while the receive queue is populated.
                # A single write/read loop therefore leaves the FPGA FIFO
                # exposed to an occasional scheduling gap. Keep a reader
                # draining FTDI while a writer maintains exactly two bounded
                # transfers in flight. This is overlap, not an unbounded
                # producer queue: the writer cannot get ahead of the reader,
                # and the handoff queue remains finite if the caller pauses.
                stream_cmd = (self._mpsse_clock_out(
                    bytes([0x11] * chunk_bytes)) + bytes([0x87]))
                stream_batch = stream_cmd * STREAM_COMMAND_BATCH_DEPTH
                chunks: Queue[bytes] = Queue(maxsize=STREAM_PIPELINE_DEPTH)
                pipeline_stop = threading.Event()
                pipeline_error: list[BaseException] = []
                pipeline_condition = threading.Condition()
                submitted = 0
                received = 0
                # Keep exactly two quanta either submitted to FTDI or already
                # drained into the bounded handoff. The explicit batch-size
                # check below prevents a writer wake-up from overshooting this
                # watermark by an entire USB command batch.
                pipeline_inflight_limit = STREAM_PIPELINE_DEPTH
                read_timeout = max(
                    STREAM_CHUNK_READ_TIMEOUT_S,
                    chunk_bytes / max(self.speed_hz / 8, 1)
                    + STREAM_CHUNK_READ_TIMEOUT_S)

                def stop_pipeline(exc: BaseException | None = None) -> None:
                    if exc is not None and not pipeline_error:
                        pipeline_error.append(exc)
                    pipeline_stop.set()
                    with pipeline_condition:
                        pipeline_condition.notify_all()

                def write_pipeline() -> None:
                    nonlocal submitted
                    try:
                        while not pipeline_stop.is_set():
                            with pipeline_condition:
                                while (submitted - received
                                       + STREAM_COMMAND_BATCH_DEPTH
                                       > pipeline_inflight_limit
                                       and not pipeline_stop.is_set()):
                                    pipeline_condition.wait(0.005)
                                if pipeline_stop.is_set():
                                    return
                                # Account for every wire quantum before the
                                # write. The exact <= watermark is important:
                                # a queued batch clocks the FPGA even before
                                # the reader has drained its first byte.
                                submitted += STREAM_COMMAND_BATCH_DEPTH
                            self.dev.write(stream_batch)
                    except BaseException as exc:
                        stop_pipeline(exc)

                def read_pipeline() -> None:
                    nonlocal received
                    try:
                        while not pipeline_stop.is_set():
                            with pipeline_condition:
                                while (received >= submitted
                                       and not pipeline_stop.is_set()):
                                    pipeline_condition.wait(0.005)
                                if pipeline_stop.is_set():
                                    return
                            chunk = self._read_n(
                                chunk_bytes, timeout=read_timeout)
                            if len(chunk) != chunk_bytes:
                                raise RuntimeError(
                                    "continuous live stream short FTDI read "
                                    f"{len(chunk)} of {chunk_bytes} bytes")
                            with pipeline_condition:
                                received += 1
                                pipeline_condition.notify_all()
                            while not pipeline_stop.is_set():
                                try:
                                    chunks.put(chunk, timeout=0.002)
                                    break
                                except Full:
                                    # The handoff queue is deliberately
                                    # bounded, but a slow consumer must not
                                    # turn a temporary scheduling pause into a
                                    # transport fault. The writer watermark is
                                    # based on bytes already drained from FTDI,
                                    # so this wait cannot grow the wire queue.
                                    continue
                            if pipeline_stop.is_set():
                                return
                    except BaseException as exc:
                        stop_pipeline(exc)

                writer = threading.Thread(
                    target=write_pipeline, daemon=True,
                    name="ols-live-ftdi-writer")
                reader = threading.Thread(
                    target=read_pipeline, daemon=True,
                    name="ols-live-ftdi-reader")
                writer.start()
                reader.start()
                try:
                    while not (stop_evt is not None and stop_evt.is_set()):
                        if pipeline_error:
                            raise pipeline_error[0]
                        try:
                            yield chunks.get(timeout=0.005)
                        except Empty:
                            if pipeline_error:
                                raise pipeline_error[0]
                            if not reader.is_alive():
                                break
                finally:
                    stop_pipeline()
                    reader.join(read_timeout + 0.25)
                    writer.join(read_timeout + 0.25)
                if pipeline_error and not (
                        stop_evt is not None and stop_evt.is_set()):
                    raise pipeline_error[0]
        finally:
            if opened:
                self.stream_command_end()

    def stream_payload(self, payload, stop_evt=None):
        """Clock an arbitrary payload under one CS-held transaction.

        The response is drained by a reader thread concurrently with the
        write: for payloads larger than the FTDI RX buffering (~64 KB) a
        write-then-read sequence stalls the MPSSE mid-transaction once the
        RX side backs up, which crippled batched block readback.
        """
        payload = bytes(payload)
        if not payload:
            return b""
        if stop_evt is not None and stop_evt.is_set():
            return b""
        self._drain()          # refuses while an earlier reader is stuck
        buf = bytes([0x80, GPIO_CS_LO, PIN_DIR])
        remaining = len(payload)
        pos = 0
        MAX_PER_CMD = 65536
        while remaining > 0:
            n = min(MAX_PER_CMD, remaining)
            buf += bytes([0x31, (n - 1) & 0xFF, ((n - 1) >> 8) & 0xFF])
            buf += payload[pos:pos + n]
            pos += n
            remaining -= n
        buf += bytes([0x87, 0x80, GPIO_CS_HI, PIN_DIR, 0x87])
        timeout = max(0.5, len(payload) / max(self.speed_hz / 8, 1) + 0.5)
        result = []
        error = []

        def read_reply():
            # An exception would otherwise die with this thread and the
            # caller would see b'' -- the silent short read _read_n raises
            # to prevent. Hand it to the caller instead.
            try:
                result.append(self._read_n(len(payload), timeout=timeout))
            except BaseException as exc:
                error.append(exc)

        reader = threading.Thread(target=read_reply, daemon=True)
        self._pending_reader = reader
        reader.start()
        try:
            self.dev.write(buf)
        except BaseException:
            # The reader is already polling the queue. Wait out its deadline
            # so the next transaction does not read beside it; if it is stuck
            # in a device read, keep it pending so the next call refuses.
            reader.join(timeout + 1.0)
            if not reader.is_alive():
                self._pending_reader = None
            raise
        reader.join(timeout + 1.0)
        if reader.is_alive():
            # The reader stops at its own deadline, so this means the device
            # stopped answering mid-read. Do not hand back a partial result
            # while that thread may still be consuming bytes behind the next
            # transaction.
            raise RuntimeError("SPI stream read did not finish; reader still running") \
                from (error[0] if error else None)
        self._pending_reader = None
        if error:
            raise error[0]
        return result[0] if result else b''
