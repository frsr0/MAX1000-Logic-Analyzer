"""
SPI packet protocol for OLS Logic Analyzer.

Packet format (host → FPGA):
  SYNC    2 bytes  0x55 0xAA
  CMD     1 byte
  SEQ     1 byte
  LEN     2 bytes  little-endian
  PAYLOAD N bytes
  CRC16   2 bytes  CRC-16-IBM over CMD..PAYLOAD

Response (FPGA → host):
  SYNC    2 bytes  0xAA 0x55
  STATUS  1 byte
  SEQ     1 byte  echo
  LEN     2 bytes  little-endian
  PAYLOAD N bytes
  CRC16   2 bytes
"""

import functools
import logging
import re
import struct
import threading
import time

import numpy as np

log = logging.getLogger(__name__)


class LinkReadError(IOError):
    """An FTDI read failed part-way, so bytes may have been lost and a short
    result would be misaligned. Raised by the transport (ols_spi._read_n);
    packet exchanges here treat it as a lost reply. Other OSErrors (a failed
    write, a vanished device) are not this and still reach the caller."""


# Report repeated link read failures at most this often (a failing link
# polled every 0.5 ms would otherwise log thousands of lines).
LINK_WARN_INTERVAL_S = 1.0

SYNC_REQ = bytes([0x55, 0xAA])
SYNC_RSP = bytes([0xAA, 0x55])
GEN_FIFO_DEPTH = 256

# Commands
CMD_PING              = 0x01
CMD_GET_STATUS        = 0x02
CMD_GET_METADATA      = 0x03
CMD_ARM_CAPTURE       = 0x10
CMD_ABORT_CAPTURE     = 0x11
CMD_READ_CAPTURE      = 0x12
CMD_START_STREAM      = 0x13
CMD_READ_STREAM_BLOCK = 0x14
CMD_ACK_CAPTURE_DONE  = 0x15
CMD_START_RAW_STREAM  = 0x16
CMD_START_LIVE_STREAM = 0x17
CMD_WRITE_REG         = 0x20
CMD_READ_REG          = 0x21
CMD_GEN_CONFIG        = 0x30
CMD_GEN_START         = 0x31
CMD_GEN_STOP          = 0x32
CMD_GEN_LOAD          = 0x33
CMD_GEN_CAPTURE       = 0x34
CMD_GEN_STATUS        = 0x35

# Register addresses
REG_DIVIDER       = 0x00
REG_SAMPLE_COUNT  = 0x01
REG_DELAY_COUNT   = 0x02
REG_TRIGGER_MASK  = 0x10
REG_TRIGGER_VALUE = 0x11
REG_PATTERN_CTRL  = 0x12
REG_PATTERN_CHANNELS = 0x13
REG_PATTERN_VALUE = 0x14
REG_PATTERN_MASK  = 0x15
REG_GEN_PINS          = 0x32
REG_FLAGS         = 0x20
REG_PATTERN_BAUD  = 0x16
REG_FAST_MODE     = 0x21
REG_CONT_MODE     = 0x22
REG_FLAGS_COMPRESS_MASK = 0xC0000
REG_FLAGS_COMPRESS_DELTA = 0x40000
REG_FLAGS_COMPRESS_RLE = 0x80000
REG_FLAGS_COMPRESS = REG_FLAGS_COMPRESS_DELTA  # historical enable alias
REG_GEN_PROTO     = 0x30
REG_GEN_BAUD      = 0x31
REG_GEN_PINS      = 0x32
REG_GEN_DATA      = 0x33
# Bit_Engine RX FIFO head: bits 7:0 = sample byte (8 line samples, one per
# generator symbol, LSB-first), bits 15:8 = FIFO fill count. Reading the
# register pops one byte.
REG_GEN_RX_DATA   = 0x34
REG_GEN_AUX_PINS  = 0x35
REG_GEN_CAPTURE_TX_CHAN  = 0x40
REG_GEN_CAPTURE_SCL_CHAN = 0x41
REG_GEN_CAPTURE_AUX      = 0x45
# REG_GEN_DATA mode-flag bit 4: mirror the accelerometer bus onto capture
# channels 13 (SDI/SDA) / 14 (SPC/SCL) / 15 (SDO) so a normal capture
# records the Bit_Engine <-> LIS3DH dialogue.
GEN_FLAG_ACCEL_ATTACH = 0x10
# 0x41, 0x42 formerly REG_SCHMITT_ENABLE/THRESHOLD — the digital glitch filter
# now runs in host software (see ols_spi_device.apply_glitch_filter); these
# register addresses are retired/reserved.
REG_CAPTURE_SEQ       = 0x50
REG_PRODUCER_INDEX    = 0x51
REG_OLDEST_INDEX      = 0x52
REG_NEWEST_INDEX      = 0x53
REG_OVERRUN_COUNT     = 0x54
REG_DONE_LATCHED      = 0x55
REG_PUMP_VALID_CYCLES    = 0x60
REG_PUMP_READY_CYCLES    = 0x61
REG_PUMP_ACCEPT_CYCLES   = 0x62
REG_PUMP_STALL_CYCLES    = 0x63
REG_PUMP_NODATA_CYCLES   = 0x64
REG_PUMP_OVERFLOW_COUNT  = 0x65
REG_STREAM_DEBUG0        = 0x66
REG_STREAM_DEBUG1        = 0x67
REG_IFACE_MODE    = 0xF0

# REG_GEN_DATA flag bits (written with upper byte non-zero to enter mode-config branch)
GEN_FLAG_I2C_TEST  = 0x01  # bit 0
GEN_FLAG_SPI_TEST  = 0x02  # bit 1
GEN_FLAG_REPEAT    = 0x04  # bit 2: replay the loaded Bit_Engine pattern forever
GEN_FLAG_RS485_PAIR = 0x08  # bit 3: UART TX on B, inverted TX on A/SCL pin
GEN_FLAG_FINISH    = 0x20  # bit 5: stop a repeating pattern at the end of its pass
GEN_FINISH_MIN_GENERATION = 11   # the first image with that bit
# First image where a REG_DIVIDER write changes the rate of a running capture.
RATE_CHANGE_MIN_GENERATION = 14

# Status codes
ST_OK            = 0x00
ST_BAD_CRC       = 0x01
ST_BAD_CMD       = 0x02
ST_BAD_LEN       = 0x03
ST_OVERSIZE      = 0x04
ST_BUSY          = 0x05
ST_CAPTURE_ARMED = 0x10
ST_CAPTURE_BUSY  = 0x11
ST_CAPTURE_DONE  = 0x12
ST_CAPTURE_IDLE  = 0x13
ST_STREAM_ACTIVE = 0x20
ST_GEN_BUSY      = 0x30

MAX_PAYLOAD = 4096
# The direct accelerometer stream is packed at four tagged wire bytes per
# eight source samples. Keep each receive quantum at 8 KiB: fixed-width
# decoding produces one bounded wire-quantum delivery, while the transport
# keeps only one additional command in flight. This reduces USB scheduling
# gaps without creating an unbounded live-history queue.
# Keep each held-CS quantum short enough that a Windows USB scheduling gap
# cannot consume the entire direct-FIFO headroom. The bounded overlap pipeline
# keeps the FTDI clock continuous between these quanta, so this is a wire
# scheduling boundary, not a decoder/history buffer.
DIRECT_LIVE_WIRE_CHUNK_BYTES = 4_096
BLOCK_SIZE  = 1024
MAX_RAW_STREAM_SAMPLES = 16384
# Raw stream clocking (precise path): ACK-hunt bytes clocked with the request,
# and the largest single sample transfer. 32 KB (a whole 16384-sample stream) stays
# under the FTDI's 64 KB USB buffers, so one write-then-read cannot stall.
RAW_STREAM_FIRST_HUNT_BYTES = 32
RAW_STREAM_CLOCK_BYTES = 32768


def packed_3bit_wire_bytes(sample_count: int) -> int:
    """Return bytes needed for ``sample_count`` densely packed 3-bit values."""
    count = max(0, int(sample_count))
    return (count * 3 + 7) // 8


# Stream start addresses are carried as 32-bit byte offsets on the wire.  The
# continuous producer index is also a modulo-32-bit counter, so arithmetic in
# the host must wrap before struct.pack rather than overflowing after a long
# 2 MHz run (roughly 36 minutes for a 32-bit sample cursor).
RING_BYTE_ADDRESS_MASK = 0xFFFFFFFF


def _ring_byte_address(start_sample: int) -> int:
    return (max(0, int(start_sample)) * 2) & RING_BYTE_ADDRESS_MASK


# SDRAM read alignment. The pre-fix FPGA image latched DQ before the chip drove
# the new word, so every read returned the previous read's data and a block at
# sample ``s`` came back [mem[s], mem[s], mem[s+1], ...]. Every host path
# compensated by requesting one extra leading word and dropping it. The read
# timing is fixed in RTL, so the current image returns true data and this is 0.
# The mechanism stays for older images. This constant is the default for a
# known-new image; OLSDeviceSPI.open() replaces it (here and in ols_spi_device)
# with the value derived from the image's CMD_GET_METADATA, see
# image_compensations(), so the host is correct against old AND new images.
SDRAM_READ_LEAD_WORDS = 0

# RLE stream tail guard. The held-CS raw stream pulses the compressor's flush
# for ONE cycle after the last sample is fed (OLS_Interface STATE 4), and
# rle_compressor honours flush only in state RUN. When the last sample starts a
# new run the compressor is still emitting the previous run, the pulse is lost,
# and the final single-sample run is never sent (only 0x0000 filler follows) -
# the stream then looks truncated by exactly one sample. Request this many extra
# samples and accept the window as soon as the wanted count is decoded; the
# lost run is always the last, single, extra sample. The RTL flush fix
# (image feature bit 2) makes this 0; image_compensations() selects 1 for an
# image without it. This constant is the default for a known-new image.
RLE_STREAM_TAIL_GUARD = 0

# CMD_GET_METADATA reply layout (bytes): 0..8 identification and sample clock,
# 9 generator/stream capability flags, 10 image feature flags, 11 image
# generation. Images before the version field return only 10 bytes.
META_FEATURE_FLAGS_INDEX = 10
META_IMAGE_GENERATION_INDEX = 11
IMAGE_FEATURE_TRUE_READ_DATA = 0x01      # SDRAM read data is true (read timing fix)
IMAGE_FEATURE_DROP_COUNTER = 0x02        # register 0x60 = dropped-sample counter
IMAGE_FEATURE_RLE_FLUSH_FIXED = 0x04     # RLE stream always sends the last run
IMAGE_FEATURE_CONTINUOUS_NO_HOST_LOSS = 0x08   # host reads do not drop samples
IMAGE_FEATURE_NARROW_NO_LOSS = 0x10      # narrow 200 MHz loses no samples
IMAGE_FEATURE_GEN_CAPTURE_UNLIMITED = 0x20   # generator capture has no 50 ms cap
IMAGE_FEATURE_DELTA_CHAINED = 0x40   # delta readback anchors are chained
IMAGE_FEATURE_NARROW_LANES = 0x80    # narrow packs 1/2/4/8 channels (gen 5)
REG_DROPPED_SAMPLES = 0x60               # REG_PUMP_VALID_CYCLES on this image


def image_features_from_metadata(meta):
    """(image_generation, feature_bits) from a metadata reply; (0, 0) if old."""
    meta = bytes(meta or b'')
    if len(meta) > META_IMAGE_GENERATION_INDEX:
        return meta[META_IMAGE_GENERATION_INDEX], meta[META_FEATURE_FLAGS_INDEX]
    return 0, 0


def image_compensations(meta):
    """(sdram_read_lead_words, rle_stream_tail_guard) for an image.

    An image that predates the read-timing fix (10-byte metadata, or feature
    bit 0 clear) returns the first word of every block twice: lead 1. An image
    without the RLE flush fix (bit 2 clear) can lose the last single-sample
    run: tail guard 1.
    """
    _generation, features = image_features_from_metadata(meta)
    lead = 0 if features & IMAGE_FEATURE_TRUE_READ_DATA else 1
    guard = 0 if features & IMAGE_FEATURE_RLE_FLUSH_FIXED else 1
    return lead, guard


def rle_stream_max_samples(meta) -> int:
    """RLE stream request cap (samples) for the image that produced ``meta``.

    An image that reports an image generation has the 16-bit RLE run counter;
    10-byte metadata (generation 0) may have the legacy 10-bit counter.
    """
    generation, _features = image_features_from_metadata(meta)
    if generation >= 1:
        return MAX_RAW_STREAM_SAMPLES
    return LEGACY_RLE_STREAM_SAMPLES


# RLE stream request cap, in samples. The cap follows the flashed image: every
# image that reports an image generation in CMD_GET_METADATA (12-byte metadata,
# generation >= 1) has a 16-bit RLE run counter, and a request is already
# bounded by MAX_RAW_STREAM_SAMPLES, so the counter cannot wrap. Only
# 10-byte-metadata images may have the old 10-bit counter (wrap at 1024); they
# get LEGACY_RLE_STREAM_SAMPLES. This is the default for a known-new image;
# OLSDeviceSPI.apply_image_metadata() sets it from rle_stream_max_samples().
MAX_RLE_STREAM_SAMPLES = 16384
LEGACY_RLE_STREAM_SAMPLES = 1023
MAX_RLE_STREAM_BYTES_PER_SAMPLE = 4
# A broken/unsupported RLE stream must not hold the accelerometer worker while
# it clocks filler forever.  The live path falls back to bounded raw bursts
# after this deadline; a healthy 448-sample window completes well inside it.
RLE_STREAM_TIMEOUT_S = 0.20
# Chunk size for the held-CS RLE stream read (stream_command_chunks). Compressed
# RLE windows are usually far shorter than the 4096-byte raw default, so a
# smaller chunk stops the read sooner and wastes less filler. Measured on
# hardware (peak live throughput, 10 kHz square wave): chunk 4096 gives
# 1.74 MS/s with 4096-sample windows and 4.11 MS/s with 16384-sample windows;
# chunk 1024 gives 2.32 and 4.19 MS/s; chunk 256 gives 2.25 and 3.41 MS/s.
# 1024 is the best of the three for the RLE stream path.
RLE_STREAM_CHUNK_BYTES = 1024
# Upper bound for the chunk of a long RLE stream; see rle_stream_chunk_bytes.
RLE_STREAM_CHUNK_BYTES_MAX = 8192


# A long RLE read is split into requests of the per-request cap and queued, so
# the wire never waits for the host between them. The FPGA encodes about
# 8.6 MS/s, so a quiet full request takes about 7,120 bytes of wire time (mostly
# filler). The budget follows what the last read used.
RLE_QUEUE_START_BYTES = 7424
# Queued raw requests: bytes clocked beyond the samples, for a later ack.
RAW_QUEUE_SLACK_BYTES = 64
RLE_QUEUE_MAX_BYTES = 65_536
# One (count, value) pair after any filler words. A count is never 0x0000.
_RLE_PAIR = re.compile(rb"(?:\x00\x00)*((?!\x00\x00)....)", re.DOTALL)


def decode_rle_reply(wire, sample_count):
    """``(samples, wire bytes used)`` of one RLE stream reply after its ack.

    Same format as SPIDevice._decode_rle_into, decoded without a Python step
    per word. Returns fewer than ``sample_count`` samples when the reply ends
    early; those it does return are good.
    """
    wire = bytes(wire[:len(wire) & ~1])
    # Before the first pair, skip words that cannot be a count.
    start = 0
    while start < len(wire):
        word = wire[start] | (wire[start + 1] << 8)
        if 0 < word <= sample_count:
            break
        start += 2
    # Only a few zero bytes can belong to the last pair; without the rest the
    # pattern never scans a long run of filler for a pair that is not there.
    body = wire[start:].rstrip(b"\x00")
    body = wire[start:start + len(body) + 4 + (len(body) & 1)]
    pairs = np.frombuffer(b"".join(_RLE_PAIR.findall(body)), "<u2").reshape(-1, 2)
    ends = np.cumsum(pairs[:, 0], dtype=np.int64)
    # Idle bytes after the last pair read as an impossible count.
    pairs = pairs[:np.searchsorted(ends, sample_count, side="right")]
    used = min(len(wire), len(wire.rstrip(b"\x00\xff")) + 4)
    return np.repeat(pairs[:, 1], pairs[:, 0]).tobytes(), used


def rle_stream_chunk_bytes(sample_count):
    """Chunk size for an RLE stream of ``sample_count`` source samples.

    Each chunk is one USB write-then-read round trip. The 1024-byte chunk was
    tuned for one 4096-sample window per request; with read-ahead a request
    is often 16384 samples, and on a busy signal 1024-byte chunks held live rle
    to ~1.95 MS/s where 8192-byte chunks reach ~4.66 MS/s (10 kHz source:
    ~4.8 -> ~5.2 MS/s). Short requests, such as the accelerometer's
    448-sample windows, keep the small chunk so they do not clock kilobytes
    of filler. Half the sample count, clamped to
    [RLE_STREAM_CHUNK_BYTES, RLE_STREAM_CHUNK_BYTES_MAX].
    """
    return max(RLE_STREAM_CHUNK_BYTES,
               min(RLE_STREAM_CHUNK_BYTES_MAX, int(sample_count) // 2))


# 256-entry lookup table for the reflected 0xA001 polynomial. The old
# bit-by-bit loop capped packet parsing at ~1 MB/s, which throttled batched
# block readback; the table is ~10x faster and crcmod's C extension (used
# when available) is faster still.
_CRC16_TABLE = []
for _b in range(256):
    _crc = _b
    for _ in range(8):
        _crc = (_crc >> 1) ^ 0xA001 if _crc & 1 else _crc >> 1
    _CRC16_TABLE.append(_crc)

try:
    import crcmod as _crcmod
    # Same algorithm: reflected poly 0xA001 (0x18005), xorOut 0.
    _crc16_fast = _crcmod.mkCrcFun(0x18005, initCrc=0xFFFF, rev=True, xorOut=0)
except Exception:
    _crc16_fast = None


def crc16(data: bytes, init: int = 0xFFFF) -> int:
    """CRC-16-IBM, reflected poly 0xA001 (init 0xFFFF = CRC-16/MODBUS)."""
    if _crc16_fast is not None and init == 0xFFFF:
        return _crc16_fast(bytes(data))
    crc = init
    tab = _CRC16_TABLE
    for b in data:
        crc = (crc >> 8) ^ tab[(crc ^ b) & 0xFF]
    return crc & 0xFFFF


def build_packet(cmd: int, seq: int, payload: bytes = b'') -> bytes:
    p = bytes([cmd, seq]) + struct.pack('<H', len(payload)) + payload
    c = crc16(p)
    return SYNC_REQ + p + struct.pack('<H', c)


def parse_response(data: bytes):
    """Parse a response packet from raw SPI bytes.
    Returns (status, seq, payload) or None if incomplete/bad.
    """
    if len(data) < 8:
        return None
    if data[:2] != SYNC_RSP:
        return None
    status = data[2]
    seq = data[3]
    length = struct.unpack('<H', data[4:6])[0]
    if length > MAX_PAYLOAD:
        return None
    total = 8 + length  # sync(2) + header(4) + payload + crc(2)
    if len(data) < total:
        return None
    payload = data[6:6 + length]
    resp_crc = struct.unpack('<H', data[6 + length:8 + length])[0]
    # CRC over STATUS + SEQ + LEN + PAYLOAD
    check = data[2:6 + length]
    if crc16(check) != resp_crc:
        return None
    return status, seq, payload


# One FTDI link, one conversation at a time. The packet layer is called from
# the capture thread and from API/status threads; two threads inside the link
# at once corrupt each other's frames (and race the helper reader thread of
# stream_payload: "cannot join thread before it is started"). Every public
# entry that talks to the link takes this re-entrant lock.
_LINK_LOCK = threading.RLock()


def _serialised(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with _LINK_LOCK:
            return method(self, *args, **kwargs)
    return wrapper


def _serialised_generator(method):
    """_serialised for a generator that holds CS low between its yields: the
    lock is held from the first next() until the generator finishes or is
    closed, so no other thread can put a packet into the held-CS stream.
    (Plain _serialised would release it as soon as the generator object is
    returned, before any byte moves.)

    The lock is an RLock, owned by the thread that first iterates the
    generator, so that same thread must finish or close it: a close from
    another thread raises RuntimeError and leaves the lock held. An abandoned,
    unclosed generator also keeps the lock until it is garbage-collected."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with _LINK_LOCK:
            yield from method(self, *args, **kwargs)
    return wrapper


class SPIDevice:
    """Low-level SPI device wrapper using packet protocol."""

    def __init__(self, spi_port):
        self.spi = spi_port
        self._rle_queue_bytes = RLE_QUEUE_START_BYTES
        self._seq = 0
        self._rx_buf = b''
        # Bytes between the end of a CMD_READ_CAPTURE request and the start of
        # its response, as last observed (None = use the historical default).
        # A continuous-capture image paces its SDRAM reads, so the latency is
        # larger (about 252 B at <=10 MS/s, 610 B at 100.2 MS/s measured) than
        # the 154 B the fixed slot sizes below were tuned for.
        self._block_latency = None
        # Response slot (bytes) for compressed batches as adapted from the last
        # clean batch (None = use BATCH_RSP_PAD_COMPRESSED).
        self._compressed_slot = None
        # batch_gap_pad when _compressed_slot was learned (None = treat the slot
        # as learned at the current gap). A response may start inside the gap,
        # so the slot only means something together with its gap.
        self._compressed_slot_gap = None
        # Last value this host knows the FPGA register holds (set by a
        # successful write or read through this object, dropped on any failure
        # or by invalidate_registers()). Only used to skip a write/read that
        # would change nothing, never for the config registers that arm a
        # capture (those are always written).
        self._reg_shadow = {}
        # True when the last batched read got only "idle" error replies from the
        # FPGA's block-read watchdog (readout starved, e.g. capture over-driven).
        self.last_read_starved = False

    def note_block_latency(self, latency_bytes):
        """Record the observed request-to-response latency (bytes)."""
        if latency_bytes is not None and latency_bytes >= 0:
            self._block_latency = int(latency_bytes)

    @property
    def batch_gap_pad(self) -> int:
        """Idle bytes between a block request and the next request slot."""
        if self._block_latency is None:
            return self.BATCH_GAP_PAD
        # The historical slots work up to BLOCK_LATENCY_TOLERATED (single-shot
        # readback measures 196 B on current images and was always read at the
        # 160 B gap); only the excess latency widens the slot, so single-shot
        # readback keeps its speed.
        excess = self._block_latency - self.BLOCK_LATENCY_TOLERATED
        if excess <= 0:
            return self.BATCH_GAP_PAD
        return self.BATCH_GAP_PAD + excess + 20

    @property
    def single_read_extra(self) -> int:
        """Extra clocks after a single block response for a late response."""
        if self._block_latency is None:
            return 128
        excess = self._block_latency - self.BLOCK_LATENCY_TOLERATED
        if excess <= 0:
            return 128
        return 128 + excess + 32

    def _default_ack_pad(self) -> int:
        """Safe ack_pad in SPI bytes for the current SPI clock rate.

        FPGA pipeline from ACK end to first sample ≈ 46 bytes at 30 MHz
        (= 12 µs). Scale bytes with SPI speed to preserve the same absolute
        guard time across clock rates.

          < 10 MHz:  32 bytes  (~10 µs guard)
          10–20 MHz: 48 bytes  (~5 µs guard)
          > 20 MHz:  64 bytes  (~2 µs guard)
        """
        speed = getattr(self.spi, 'speed_hz', 30_000_000)
        if speed <= 10_000_000:
            return 32
        elif speed <= 20_000_000:
            return 48
        return 64

    def _next_seq(self):
        s = self._seq
        self._seq = (self._seq + 1) & 0xFF
        return s

    @staticmethod
    def _decode_rle_stream_bytes(data: bytes, sample_count: int,
                                 allow_short: bool = False,
                                 min_count: int | None = None) -> bytes:
        """Decode little-endian (count, value) uint16 pairs to raw samples,
        skipping 0x0000 idle-filler words (see _decode_rle_into)."""
        sample_count = max(0, int(sample_count))
        if sample_count == 0:
            return b""
        out = bytearray()
        pos = 0
        total = 0
        limit = len(data)
        wanted = sample_count if min_count is None else int(min_count)
        while total < wanted:
            # Skip 0x0000 idle fillers, plus (before the first run only) any
            # leading guard words that cannot be a valid count (> sample_count,
            # e.g. 0xFFFF), so decoding aligns to the first real (count, value).
            while pos + 2 <= limit:
                w = data[pos] | (data[pos + 1] << 8)
                if w == 0 or (total == 0 and w > sample_count):
                    pos += 2
                else:
                    break
            if pos + 4 > limit:
                break
            count = struct.unpack('<H', data[pos:pos + 2])[0]
            value = data[pos + 2:pos + 4]
            pos += 4
            total += count
            if total > sample_count:
                raise RuntimeError("RLE stream decode failed: decoded past requested sample count")
            out.extend(value * count)
        if (total < wanted or (min_count is None and total != sample_count)) \
                and not allow_short:
            raise RuntimeError("RLE stream decode failed: truncated before requested sample count")
        return bytes(out)

    def _pop_response(self, seq: int):
        """Return matching response from buffered SPI bytes, if complete."""
        while self._rx_buf:
            sync_at = self._rx_buf.find(SYNC_RSP)
            if sync_at < 0:
                self._rx_buf = self._rx_buf[-1:] if self._rx_buf.endswith(SYNC_RSP[:1]) else b''
                return None
            if sync_at:
                self._rx_buf = self._rx_buf[sync_at:]
            if len(self._rx_buf) < 8:
                return None
            length = struct.unpack('<H', self._rx_buf[4:6])[0]
            if length > MAX_PAYLOAD:
                self._rx_buf = self._rx_buf[1:]
                continue
            total = 8 + length
            if len(self._rx_buf) < total:
                return None
            parsed = parse_response(self._rx_buf[:total])
            if parsed:
                status, rsp_seq, rsp_payload = parsed
                self._rx_buf = self._rx_buf[total:]
                if rsp_seq == seq:
                    return (status, rsp_seq, rsp_payload)
                continue
            self._rx_buf = self._rx_buf[1:]
        return None

    # ── Fast control transactions ────────────────────────────────────────
    # The classic transaction() sends the request in one CS frame and polls
    # for the reply in later frames: two or three USB round trips (2.4 to
    # 3.1 ms measured with the 1 ms FTDI latency timer). The dispatcher
    # answers a short command ~2 bytes after the request ends, so the reply
    # can be clocked out in the SAME CS frame behind the request, like block
    # reads do: one round trip (0.6 to 0.9 ms). Enabled by the driver on a real
    # FTDI link (``fast_transactions``); a missing/garbled reply falls back to
    # the classic path.
    fast_transactions = False
    # Replies are at most 8 + 24 bytes (status); pad generously, bytes are
    # cheap (0.27 us each at 30 MHz).
    FAST_REPLY_PAD = 96
    FAST_COMMANDS = frozenset((
        CMD_WRITE_REG, CMD_READ_REG, CMD_GET_STATUS, CMD_GET_METADATA,
        CMD_ARM_CAPTURE, CMD_ABORT_CAPTURE, CMD_ACK_CAPTURE_DONE,
        CMD_GEN_START, CMD_GEN_STOP))
    # Commands that must never be sent twice (a retry would re-arm / re-start).
    FAST_NO_RESEND = frozenset((CMD_ARM_CAPTURE, CMD_GEN_START))
    # Typical reply length (bytes) per command, for batch slot sizing.
    FAST_REPLY_LEN = {CMD_GET_STATUS: 32, CMD_READ_REG: 12, CMD_GET_METADATA: 24}

    @staticmethod
    def _find_reply(raw, seq):
        """Parse the reply for ``seq`` out of raw clocked-in bytes, or None."""
        idx = raw.find(SYNC_RSP)
        while idx >= 0:
            if len(raw) < idx + 8:
                return None
            plen = struct.unpack('<H', raw[idx + 4:idx + 6])[0]
            end = idx + 8 + plen
            if plen <= MAX_PAYLOAD and len(raw) >= end:
                parsed = parse_response(bytes(raw[idx:end]))
                if parsed and parsed[1] == seq:
                    return parsed
            idx = raw.find(SYNC_RSP, idx + 1)
        return None

    def _fast_transaction(self, req, seq):
        try:
            raw = self.spi.stream_payload(req + b"\xff" * self.FAST_REPLY_PAD)
        except LinkReadError as exc:
            self._link_failed(exc)       # logged; the classic path retries
            return None
        except Exception:
            return None
        return self._find_reply(raw, seq) if raw else None

    @_serialised
    def batch(self, commands):
        """Send several short commands in ONE CS frame (one USB round trip).

        ``commands`` is a list of ``(cmd, payload)``. Returns a list of parsed
        ``(status, seq, payload)`` tuples, ``None`` for any command whose reply
        was not seen. Each request is followed by enough idle clocks for the
        previous reply to finish (the dispatcher drops a request that arrives
        while it is still transmitting). Requires ``fast_transactions``;
        otherwise the commands are simply run one by one.
        """
        if not commands:
            return []
        if any(cmd == CMD_ABORT_CAPTURE for cmd, _ in commands):
            self._reg_shadow.clear()
        if not (self.fast_transactions and hasattr(self.spi, "stream_payload")):
            return [self.transaction(cmd, payload) for cmd, payload in commands]
        frame = bytearray()
        seqs = []
        for cmd, payload in commands:
            seq = self._next_seq()
            seqs.append(seq)
            frame += build_packet(cmd, seq, payload)
            frame += b"\xff" * (self.FAST_REPLY_LEN.get(cmd, 8) + 32)
        frame += b"\xff" * 16
        try:
            raw = self.spi.stream_payload(bytes(frame))
        except LinkReadError as exc:
            self._link_failed(exc)
            raw = b""
        except Exception:
            raw = b""
        out = []
        for seq in seqs:
            out.append(self._find_reply(raw, seq) if raw else None)
        return out

    @_serialised
    def transaction(self, cmd: int, payload: bytes = b'',
                    timeout: float = 2.0) -> tuple:
        """Send a command, wait for and return (status, seq, payload)."""
        if cmd == CMD_ABORT_CAPTURE:
            # an abort clears run-level registers (REG_CONT_MODE reads 0
            # afterwards); do not trust any remembered register value
            self._reg_shadow.clear()
        seq = self._next_seq()
        req = build_packet(cmd, seq, payload)

        if (self.fast_transactions and cmd in self.FAST_COMMANDS
                and hasattr(self.spi, "stream_payload")):
            parsed = self._fast_transaction(req, seq)
            if parsed:
                return parsed
            if cmd in self.FAST_NO_RESEND:
                # never resend ARM/START; only look for a late reply
                return self._reply_or_forget(self._poll_reply(seq, timeout))

        # Phase 1: Send request (separate CS transaction). A failed read
        # means the request went out but its echo was lost: poll, never
        # resend.
        first = self._link_read(self.spi.tx_bytes, req)
        if first:
            self._rx_buf += first[1:] if len(first) > 1 else first
            parsed = self._pop_response(seq)
            if parsed:
                return parsed

        # Phase 2: read the response (separate CS transactions)
        return self._reply_or_forget(self._poll_reply(seq, timeout))

    # Failures since the last warning, and when that warning was logged; and
    # every failure ever, so a caller can tell whether one happened during
    # its exchange (class defaults so a bare instance works too).
    _link_failures = 0
    _link_warned_at = float("-inf")
    _link_errors = 0

    def _link_read(self, read, *args, **kwargs):
        """Run one SPI link read; a failed FTDI read counts as no reply.

        The link raises LinkReadError when bytes may have been lost (a short
        read would be misaligned). For a packet exchange the recovery is the
        one a lost reply already gets: see _link_failed, then the caller
        polls again or reports None. Raw streams do not use this: they cannot
        be retried part-way through, so their errors still propagate.
        """
        try:
            return read(*args, **kwargs)
        except LinkReadError as exc:
            self._link_failed(exc)
            return b''

    def _link_failed(self, exc, consequence=""):
        """Recover from a LinkReadError: drop the partial receive buffer,
        resync the FTDI queue, stop trusting remembered register values, and
        log it (rate-limited) so the failure is not silent. ``consequence``
        says what the caller lost, for the log."""
        self._rx_buf = b''
        self._reg_shadow.clear()
        try:
            self.spi._drain()
        except Exception:
            pass
        self._link_errors += 1
        self._link_failures += 1
        now = time.monotonic()
        if now - self._link_warned_at >= LINK_WARN_INTERVAL_S:
            log.warning("SPI link read failed (%d since the last report), "
                        "resyncing%s: %s", self._link_failures,
                        f"; {consequence}" if consequence else "", exc)
            self._link_failures = 0
            self._link_warned_at = now

    def _reply_or_forget(self, parsed):
        """A command that got no reply may mean the FPGA was reloaded or
        reset behind this open link: stop trusting remembered register
        values (read_register_cached / write_register_if_changed)."""
        if parsed is None:
            self._reg_shadow.clear()
        return parsed

    # A reply normally sits in the FPGA by the first poll. Always poll at least
    # this many times (a lost reply then costs a few ms, as it always did),
    # then keep polling until the caller's timeout: it used to stop after
    # these eight polls whatever the timeout, so arm_capture(timeout=10)
    # gave up on a slow-but-coming reply within milliseconds.
    MIN_REPLY_POLLS = 8
    # Commands the FPGA answers within microseconds pass this short timeout,
    # so a lost reply fails as fast as it did under the old fixed loop.
    QUICK_REPLY_TIMEOUT = 0.02

    def _poll_reply(self, seq, timeout):
        """Poll for the reply to ``seq`` (never resend) until ``timeout``,
        but at least MIN_REPLY_POLLS times."""
        deadline = time.time() + timeout
        polls = 0
        while True:
            time.sleep(0.0005)
            # preamble + SYNC_RSP + status + seq + len + payload + crc: 132
            # bytes covers every short reply
            r = self._link_read(self.spi.tx_read, 132)
            polls += 1
            if r:
                self._rx_buf += r[1:] if len(r) > 1 else r   # drop preamble
                parsed = self._pop_response(seq)
                if parsed:
                    return parsed
            if polls >= self.MIN_REPLY_POLLS and time.time() >= deadline:
                return None

    def read_capture_block(self, addr: int, timeout: float = 5.0,
                           compressed: bool = False) -> bytes:
        """Read one 1024-byte capture block at given address."""
        payload = struct.pack('<I', addr)
        need = 8 + BLOCK_SIZE + 32  # sync(2) + header(4) + crc(2) + padding
        # A reply that starts later than the clocked window is cut off (and
        # lost); never hand back a short block. Retry with progressively wider
        # windows, each given only a short wait, and only the last one the full
        # timeout. The first window is the learned one, so a steady session pays
        # nothing for this.
        windows = [self.single_read_extra, 1024, 2048]
        link_errors_before = self._link_errors
        for i, extra in enumerate(windows):
            last = i == len(windows) - 1
            result = self._transaction_raw(
                CMD_READ_CAPTURE, payload, need,
                timeout if last else min(timeout, 0.05), extra_clocks=extra)
            if result and result[0] == ST_OK:
                # A narrower window lost to the link says nothing about the
                # latency, so only a clean miss widens the learned value.
                if (extra > self.single_read_extra
                        and self._link_errors == link_errors_before):
                    # the wide window was needed: the latency has grown
                    self._block_latency = max(
                        self._block_latency or 0,
                        extra - 128 - 32 + self.BLOCK_LATENCY_TOLERATED)
                return result[2]
        return b''

    # Batched block-read slot sizing (bytes on the SPI wire per block):
    # request 12 + FPGA fetch latency (measured deterministic 166 bytes at
    # 30 MHz = 44 us WAIT_BLOCK) + response 1032 (sync 2 + header 4 +
    # payload 1024 + crc 2) + margin. The next request must not start
    # before the previous response has fully shifted out, because the
    # dispatcher drops packets that arrive while it is still feeding TX.
    # 160 measured (2026-07-03) as the throughput sweet spot: 208->160 gains
    # ~5% wire with byte-identical results, and stays well clear of the
    # ~96-byte cliff below which throughput collapses. Kept at 160 (not lower)
    # for reliability margin over USB/scheduling jitter.
    BATCH_GAP_PAD = 160
    BATCH_RSP_PAD = 1056
    # Compressed responses are small for most content (measured 4..12 bytes
    # of payload for rle, so a fixed 430-byte slot wastes most of the wire
    # time). The slot adapts: it starts at 430, and after a clean batch it
    # shrinks to the furthest response END relative to its own request's gap
    # plus COMPRESSED_SLOT_MARGIN (never below COMPRESSED_SLOT_MIN). The FPGA's
    # request-to-response latency can exceed BATCH_GAP_PAD, so the response
    # starts past the gap and the slot must cover that part too. Busy signals
    # make compressed responses larger than 430, so when a batch loses blocks
    # the slot doubles (from at least 430, capped at MAX_COMPRESSED_SLOT) and
    # the batch is redone once. A block whose response still overruns its slot
    # is simply missing from the scan and gets the per-block raw retry below
    # — correctness never depends on the slot guess.
    BATCH_RSP_PAD_COMPRESSED = 430
    # Upper bound for a learned or regrown compressed slot (bytes): a raw
    # block's response is 1032 bytes, plus room for the ~36 bytes of FPGA
    # latency beyond the gap.
    MAX_COMPRESSED_SLOT = 1100
    COMPRESSED_SLOT_MARGIN = 24   # bytes added to the largest response seen
    COMPRESSED_SLOT_MIN = 48      # never go below this
    # Upper bound for a learned/bumped response latency (bytes).
    MAX_BLOCK_LATENCY = 2000
    # Request-to-response latency (bytes) the fixed slots above handle.
    BLOCK_LATENCY_TOLERATED = 197

    @property
    def compressed_rsp_pad(self) -> int:
        """Response slot (bytes) used for compressed batched reads."""
        if self._compressed_slot is None:
            return self.BATCH_RSP_PAD_COMPRESSED
        slot = self._compressed_slot
        if self._compressed_slot_gap is not None:
            # Keep the learned response window (gap + slot): when the observed
            # latency, and with it the gap, has since shrunk, the slot grows
            # by the same amount instead of losing the responses that used to
            # start inside the wider gap.
            slot += self._compressed_slot_gap - self.batch_gap_pad
        return max(self.COMPRESSED_SLOT_MIN,
                   min(self.MAX_COMPRESSED_SLOT, slot))

    @_serialised
    def read_capture_blocks(self, byte_addrs, stop_evt=None, compressed=False,
                            _retried=False):
        """Read multiple 1024-byte capture blocks in ONE CS-held transaction.

        Batches CMD_READ_CAPTURE requests with fixed response slots so the
        whole exchange is a single MPSSE write/read (no per-block USB round
        trip). Any block that fails to parse (rare CRC hit) is retried once
        via the packetized single-block path. Returns a list of payloads
        aligned with byte_addrs; failed blocks are b''.
        """
        byte_addrs = list(byte_addrs)
        if not byte_addrs:
            return []
        if not hasattr(self.spi, "stream_payload"):
            return [self.read_capture_block(a, compressed=compressed)
                    for a in byte_addrs]

        rsp_pad = (self.compressed_rsp_pad if compressed
                   else self.BATCH_RSP_PAD)
        gap = self.batch_gap_pad
        # each request is 12 bytes; request i starts at offset i * stride
        stride = 12 + gap + rsp_pad
        payload = bytearray()
        seqs = []
        for addr in byte_addrs:
            seq = self._next_seq()
            seqs.append(seq)
            payload.extend(build_packet(CMD_READ_CAPTURE, seq,
                                        struct.pack('<I', addr)))
            payload.extend(b"\xff" * (gap + rsp_pad))
        seq_index = {s: i for i, s in enumerate(seqs)}
        try:
            try:
                raw = self.spi.stream_payload(bytes(payload), stop_evt=stop_evt)
            except LinkReadError as exc:
                # The whole batch is lost to the link, not to the slot size
                # or latency, so keep it out of those guesses below: redo the
                # batch once, then fall back to single-block reads.
                self._link_failed(exc)
                self.last_read_starved = False
                stopped = stop_evt is not None and stop_evt.is_set()
                if not _retried and not stopped:
                    return self.read_capture_blocks(
                        byte_addrs, stop_evt=stop_evt, compressed=compressed,
                        _retried=True)
                result = []
                for addr in byte_addrs:
                    pl = None
                    if stop_evt is None or not stop_evt.is_set():
                        pl = self.read_capture_block(addr, compressed=compressed)
                    result.append(pl or b'')
                return result

            blocks = {}
            starved_replies = 0
            max_need = 0
            self.last_read_starved = False
            idx = raw.find(SYNC_RSP)
            if idx >= 12:
                # the request is 12 bytes: the rest is the response latency
                self.note_block_latency(idx - 12)
            while idx >= 0:
                if len(raw) < idx + 8:
                    break
                plen = struct.unpack('<H', raw[idx + 4:idx + 6])[0]
                end = idx + 8 + plen
                if plen > MAX_PAYLOAD:
                    idx = raw.find(SYNC_RSP, idx + 1)
                    continue
                if len(raw) < end:
                    break
                parsed = parse_response(raw[idx:end])
                if parsed:
                    status, rsp_seq, rsp_payload = parsed
                    if rsp_seq in seq_index:
                        # bytes this response needs past its gap (it may
                        # start after the gap: the latency can exceed it)
                        need = end - (seq_index[rsp_seq] * stride + 12 + gap)
                        max_need = max(max_need, need)
                    if status == ST_OK:
                        blocks.setdefault(rsp_seq, rsp_payload)
                    elif status == ST_CAPTURE_IDLE and not rsp_payload:
                        # The FPGA's block-read watchdog (OLS_Interface
                        # BLOCK_WD_MAX, 500 us) gave up: the readout was
                        # starved. Retrying cannot help.
                        starved_replies += 1
                    idx = raw.find(SYNC_RSP, end)
                else:
                    idx = raw.find(SYNC_RSP, idx + 1)

            if starved_replies and not blocks:
                self.last_read_starved = True
                return [b''] * len(byte_addrs)
            lost = sum(1 for s in seqs if blocks.get(s) is None)
            slot_regrow = False
            if compressed:
                if lost > 0 and rsp_pad < self.MAX_COMPRESSED_SLOT:
                    # The slot was too small for the responses (not the
                    # latency): double it, from at least the default, and
                    # redo the batch once.
                    self._compressed_slot = min(
                        self.MAX_COMPRESSED_SLOT,
                        max(self.BATCH_RSP_PAD_COMPRESSED, 2 * rsp_pad))
                    self._compressed_slot_gap = gap
                    slot_regrow = True
                    if not _retried and (stop_evt is None
                                         or not stop_evt.is_set()):
                        return self.read_capture_blocks(
                            byte_addrs, stop_evt=stop_evt, compressed=True,
                            _retried=True)
                elif lost == 0:
                    self._compressed_slot = max(
                        self.COMPRESSED_SLOT_MIN,
                        min(self.MAX_COMPRESSED_SLOT,
                            max_need + self.COMPRESSED_SLOT_MARGIN))
                    self._compressed_slot_gap = gap
            if (not slot_regrow and self._block_latency is not None
                    and lost * 4 >= len(seqs) and lost > 0):
                # A quarter or more of the batch was lost to a latency the slot
                # did not cover (it grew since it was learned): widen the next
                # batch. An occasional lost block (a rare CRC hit) is just
                # retried singly and must not slow every later batch.
                self._block_latency = min(
                    self.MAX_BLOCK_LATENCY, self._block_latency + 100)
                if not _retried and (stop_evt is None or not stop_evt.is_set()):
                    # Redo the whole batch once with the slot that matches the
                    # latency just observed instead of fetching each lost block
                    # singly (hundreds of slow round trips).
                    return self.read_capture_blocks(
                        byte_addrs, stop_evt=stop_evt, compressed=compressed,
                        _retried=True)
            result = []
            for addr, seq in zip(byte_addrs, seqs):
                pl = blocks.get(seq)
                if pl is None and (stop_evt is None or not stop_evt.is_set()):
                    pl = self.read_capture_block(addr, compressed=compressed)
                result.append(pl or b'')
            return result
        finally:
            try:
                self.spi._drain()
            except Exception:
                pass

    def read_stream_block(self, timeout: float = 5.0) -> bytes:
        """Read one streaming block (1024 bytes uncompressed, 384 compressed)."""
        need = 8 + 1024 + 32  # sync + header + max payload + crc + padding
        result = self._transaction_raw(CMD_READ_STREAM_BLOCK, b'', need, timeout)
        if result and result[0] == ST_OK:
            return result[2]
        return b''

    def load_gen_data(self, data: bytes, timeout: float = 2.0) -> bool:
        """Load generator data via CMD_GEN_LOAD."""
        if not data:
            return True
        if len(data) > GEN_FIFO_DEPTH:
            raise ValueError(
                f"Generator payload is {len(data)} bytes; FPGA FIFO holds "
                f"{GEN_FIFO_DEPTH} bytes")
        result = self.transaction(CMD_GEN_LOAD, data, timeout)
        if result is not None and result[0] == ST_OK:
            return True
        # Fallback: single-byte FIFO writes via REG_GEN_DATA (low byte only)
        for b in data:
            if not self.write_register(REG_GEN_DATA, b):
                return False
        return True

    @_serialised
    def _transaction_raw(self, cmd: int, payload: bytes, read_extra: int,
                         timeout: float = 2.0, extra_clocks: int = 128) -> tuple:
        """Like transaction() but for large read responses."""
        seq = self._next_seq()
        req = build_packet(cmd, seq, payload)
        if hasattr(self.spi, "stream_command"):
            # Packet responses can begin noticeably after the nominal
            # request+ack guard window, so over-read enough clocks to
            # include the full response frame and trailing CRC.
            raw = self._link_read(
                self.spi.stream_command,
                req,
                max(132, read_extra + extra_clocks),
                ack_pad=self._default_ack_pad(),
            )
            if raw:
                self._rx_buf += raw
                parsed = self._pop_response(seq)
                if parsed:
                    return parsed

        first = self._link_read(self.spi.tx_bytes, req)
        if first:
            self._rx_buf += first[1:] if len(first) > 1 else first
            parsed = self._pop_response(seq)
            if parsed:
                return parsed

        deadline = time.time() + timeout
        read_n = max(132, read_extra + 8)
        while time.time() < deadline:
            time.sleep(0.0005)
            r = self._link_read(self.spi.tx_read, read_n)
            if not r:
                continue
            data = r[1:] if len(r) > 1 else r
            self._rx_buf += data
            parsed = self._pop_response(seq)
            if parsed:
                return parsed
            if time.time() > deadline:
                break
        return None

    def arm_capture(self) -> int:
        result = self.transaction(CMD_ARM_CAPTURE, timeout=10.0)
        if result:
            return result[0]
        return -1

    def ack_capture_done(self, seq: int) -> bool:
        if seq is None:
            raise ValueError("capture_seq is required for CMD_ACK_CAPTURE_DONE")
        payload = struct.pack('<I', seq & 0xFFFFFFFF)
        result = self.transaction(CMD_ACK_CAPTURE_DONE, payload,
                                  timeout=self.QUICK_REPLY_TIMEOUT)
        return result is not None and result[0] == ST_OK

    def get_status(self) -> dict:
        return self.parse_status(self.transaction(
            CMD_GET_STATUS, timeout=self.QUICK_REPLY_TIMEOUT))

    @staticmethod
    def parse_status(result) -> dict:
        """Status dict from a CMD_GET_STATUS reply tuple ({} if missing)."""
        if result:
            st, _, pl = result
            info = {
                'capture_status': st,
                'fifo_level': pl[0] if len(pl) > 0 else 0,
                'gen_load_events': pl[2] if len(pl) > 2 else 0,
            }
            # Only report generator state the reply actually carried: a
            # missing byte must not read as "generator idle".
            if len(pl) > 1:
                info['gen_busy'] = bool(pl[1] & 1)
                info['gen_start_req'] = bool(pl[1] & 2)
            if len(pl) >= 24:
                (info['capture_seq'], info['producer_index'],
                 info['oldest_index'], info['newest_index'],
                 info['overrun_count'], done_latched) = struct.unpack('<IIIIIB', pl[3:24])
                info['done_latched'] = bool(done_latched)
            return info
        return {}

    def write_register(self, addr: int, value: int) -> bool:
        payload = bytes([addr & 0xFF]) + struct.pack('<I', value)
        result = self.transaction(CMD_WRITE_REG, payload,
                                  timeout=self.QUICK_REPLY_TIMEOUT)
        ok = result is not None and result[0] == ST_OK
        if ok:
            self._reg_shadow[addr & 0xFF] = int(value) & 0xFFFFFFFF
        else:
            self._reg_shadow.pop(addr & 0xFF, None)
        return ok

    def read_register(self, addr: int) -> int:
        payload = bytes([addr & 0xFF])
        result = self.transaction(CMD_READ_REG, payload,
                                  timeout=self.QUICK_REPLY_TIMEOUT)
        if result and result[0] == ST_OK:
            value = struct.unpack('<I', result[2][:4])[0]
            self._reg_shadow[addr & 0xFF] = value
            return value
        self._reg_shadow.pop(addr & 0xFF, None)
        return -1

    def note_register_written(self, addr: int, value: int) -> None:
        """Record a write that went out through a batch frame."""
        self._reg_shadow[addr & 0xFF] = int(value) & 0xFFFFFFFF

    def invalidate_registers(self) -> None:
        self._reg_shadow.clear()

    def read_register_cached(self, addr: int) -> int:
        """Register value, from the shadow when this host wrote/read it last."""
        value = self._reg_shadow.get(addr & 0xFF)
        return value if value is not None else self.read_register(addr)

    def write_register_if_changed(self, addr: int, value: int) -> bool:
        """write_register, skipped when the register is known to hold ``value``."""
        if self._reg_shadow.get(addr & 0xFF) == (int(value) & 0xFFFFFFFF):
            return True
        return self.write_register(addr, value)

    def start_stream(self, start_sample: int) -> tuple:
        """Start streaming from absolute sample index.

        Legacy two-step helper. Prefer start_stream_read(), which holds CS
        across command, ack, and stream data.
        """
        payload = struct.pack('<I', _ring_byte_address(start_sample))
        result = self.transaction(CMD_START_STREAM, payload,
                                  timeout=self.QUICK_REPLY_TIMEOUT)
        if result is None or result[0] != ST_STREAM_ACTIVE or len(result[2]) < 8:
            raise RuntimeError("start_stream failed")
        return struct.unpack('<II', result[2][:8])

    def start_stream_read(self, start_sample: int, n_bytes: int,
                          stop_evt=None) -> tuple:
        """Compatibility wrapper for raw sample streaming."""
        if n_bytes & 1:
            raise ValueError("start_stream_read requires an even byte count")
        return self.start_raw_stream_read(
            start_sample, n_bytes // 2, stop_evt=stop_evt)

    def start_raw_stream_read(self, start_sample: int, sample_count: int,
                              stop_evt=None, ack_pad: int | None = None) -> tuple:
        """Read ``sample_count`` samples starting at ``start_sample`` as a raw stream.

        Returns (producer_index, oldest_index, data_bytes) with exactly the
        samples mem[start_sample .. start_sample+sample_count-1]. When
        SDRAM_READ_LEAD_WORDS is non-zero (older FPGA images), that many extra
        leading words are requested and dropped here.
        """
        sample_count = max(0, int(sample_count))
        if sample_count == 0:
            return 0, 0, b''
        lead = SDRAM_READ_LEAD_WORDS
        per = MAX_RAW_STREAM_SAMPLES - lead
        if (sample_count > per and not lead and ack_pad is None
                and hasattr(self.spi, "stream_commands_queued")):
            return self._raw_streams_queued(
                int(start_sample), sample_count, per, stop_evt)
        producer = oldest = 0
        data = bytearray()
        done = 0
        while done < sample_count:
            take = min(per, sample_count - done)
            producer, oldest, chunk = self._start_raw_stream_words(
                start_sample + done, take + lead,
                stop_evt=stop_evt, ack_pad=ack_pad)
            data.extend(chunk[lead * 2:])
            done += take
        return producer, oldest, bytes(data)

    @_serialised
    def _raw_streams_queued(self, start_sample, sample_count, per, stop_evt):
        """start_raw_stream_read for more than one request: queue them all.

        The wire then never waits for the host between requests: 1.66 against
        1.46 MS/s on the board (2026-12-23). A reply without an ack, or whose
        ack came so late that its samples are cut, is read again with an
        ordinary request, and so is every reply queued behind it: the FPGA may
        still have been clearing the cut stream when the next request arrived.
        """
        spans = [(start_sample + off, min(per, sample_count - off))
                 for off in range(0, sample_count, per)]
        seqs = []

        def commands():
            for start, count in spans:
                seqs.append(self._next_seq())
                yield (build_packet(
                    CMD_START_RAW_STREAM, seqs[-1],
                    struct.pack('<II', _ring_byte_address(start), count)),
                    count * 2 + RAW_QUEUE_SLACK_BYTES)

        producer = oldest = 0
        parts = []
        replies = self.spi.stream_commands_queued(
            commands(), ack_pad=max(self._default_ack_pad(), 96),
            stop_evt=stop_evt)
        try:
            for index, reply in enumerate(replies):
                found = self._find_stream_ack(bytearray(reply), seqs[index])
                n_bytes = spans[index][1] * 2
                if found is None or len(reply) < found[2] + n_bytes:
                    break
                producer, oldest, end = found
                parts.append(reply[end:end + n_bytes])
        finally:
            replies.close()
        for start, count in spans[len(parts):]:
            if stop_evt is not None and stop_evt.is_set():
                raise RuntimeError("start_raw_stream_read failed: stopped")
            producer, oldest, data = self._start_raw_stream_words(
                start, count, stop_evt=stop_evt)
            parts.append(data)
        return producer, oldest, b''.join(parts)

    @_serialised
    def _start_raw_stream_words(self, start_sample: int, sample_count: int,
                                stop_evt=None, ack_pad: int | None = None) -> tuple:
        """Start a true raw sample stream and read it under one CS-held transaction.

        Returns (producer_index, oldest_index, data_bytes), where ``data_bytes``
        contains ``sample_count`` 16-bit little-endian samples.
        """
        sample_count = max(0, int(sample_count))
        if sample_count == 0:
            return 0, 0, b''
        if sample_count > MAX_RAW_STREAM_SAMPLES:
            producer = oldest = None
            data = bytearray()
            done = 0
            while done < sample_count:
                take = min(MAX_RAW_STREAM_SAMPLES, sample_count - done)
                pi, oi, chunk = self._start_raw_stream_words(
                    start_sample + done, take, stop_evt=stop_evt, ack_pad=ack_pad)
                producer, oldest = pi, oi
                data.extend(chunk)
                done += take
            return producer or 0, oldest or 0, bytes(data)
        payload = struct.pack('<II', _ring_byte_address(start_sample), sample_count)
        seq = self._next_seq()
        req = build_packet(CMD_START_RAW_STREAM, seq, payload)
        if (hasattr(self.spi, "stream_command_begin")
                and hasattr(self.spi, "stream_command_clock")
                and hasattr(self.spi, "stream_command_end")):
            return self._raw_stream_via_precise_clocking(req, seq, sample_count, stop_evt)
        if not hasattr(self.spi, "stream_command"):
            raise RuntimeError("raw stream path requires stream_command")
        n_bytes = sample_count * 2
        pad = ack_pad if ack_pad is not None else self._default_ack_pad()
        raw = self.spi.stream_command(
            req, n_bytes, ack_pad=pad, stop_evt=stop_evt)
        found = self._find_stream_ack(bytearray(raw), seq)
        if found is not None:
            producer, oldest, end = found
            data = raw[end:end + n_bytes]
            if len(data) == n_bytes:
                return producer, oldest, data
        raise RuntimeError("start_raw_stream_read failed")

    @_serialised
    def start_live_stream_read(self, sample_count: int, stop_evt=None,
                               ack_pad: int | None = None,
                               compact_3bit: bool = False) -> tuple:
        """Read ordered samples from the FPGA live-tap FIFO.

        Unlike :meth:`start_raw_stream_read`, this command carries no SDRAM
        address and the returned words are the samples accepted by the live
        capture tap after the command was armed. The CS-held response shape is
        intentionally identical: ``(sequence, fifo_flags, data_bytes)``.
        ``fifo_flags`` is reserved for a future overflow bit; a non-zero value
        means the caller must treat the stream as discontinuous. With
        ``compact_3bit``, the FPGA sends the selected three waveform bits
        densely packed, eight samples into three wire bytes (LSB-first).
        """
        sample_count = max(0, int(sample_count))
        if sample_count == 0:
            return 0, 0, b''
        if sample_count > MAX_RAW_STREAM_SAMPLES:
            out = bytearray()
            sequence = flags = 0
            done = 0
            while done < sample_count:
                take = min(MAX_RAW_STREAM_SAMPLES, sample_count - done)
                sequence, flags, chunk = self.start_live_stream_read(
                    take, stop_evt=stop_evt, ack_pad=ack_pad,
                    compact_3bit=compact_3bit)
                out.extend(chunk)
                done += take
            return sequence, flags, bytes(out)

        payload_count = sample_count | (0x80000000 if compact_3bit else 0)
        payload = struct.pack('<I', payload_count)
        seq = self._next_seq()
        req = build_packet(CMD_START_LIVE_STREAM, seq, payload)
        n_bytes = (packed_3bit_wire_bytes(sample_count)
                   if compact_3bit else sample_count * 2)
        # A direct FIFO ACK is intentionally delayed until the requested
        # source window is staged.  Cover that wait with one bulk held-CS
        # transfer; the old precise path polled in 16-byte USB round trips,
        # which could take tens of milliseconds at a MHz-rate source and let
        # the FPGA FIFO overflow before the ACK was found.  The fixed bulk
        # primitive is used first because it performs one MPSSE write/read
        # exchange and does not wait for an exact-size FTDI queue fill.
        if compact_3bit and hasattr(self.spi, "stream_command_chunks"):
            # A compact window can take several milliseconds to stage at the
            # capture clock. The chunked reader keeps clocking while waiting
            # for the ACK instead of imposing a fixed 4 KiB/1 ms budget.
            return self._live_stream_via_chunks(
                req, seq, n_bytes, stop_evt=stop_evt)
        if hasattr(self.spi, "stream_command"):
            return self._live_stream_via_bulk(
                req, seq, n_bytes, stop_evt=stop_evt)
        if hasattr(self.spi, "stream_command_chunks"):
            return self._live_stream_via_chunks(
                req, seq, n_bytes, stop_evt=stop_evt)
        if (hasattr(self.spi, "stream_command_begin")
                and hasattr(self.spi, "stream_command_clock")
                and hasattr(self.spi, "stream_command_end")):
            return self._live_stream_via_precise_clocking(
                req, seq, n_bytes, stop_evt)
        raise RuntimeError("live stream path requires stream_command")

    @_serialised_generator
    def start_live_stream_continuous(self, stop_evt=None, packed_tokens=False,
                                     sparse_packed=False, sparse_sample_bits=3,
                                     sparse_rle=False, tagged_packed=False):
        """Yield bytes from the framed held-CS live waveform stream.

        Each byte contains one low-nibble token: bit 3 marks a real sample
        and bits 2:0 carry CH13..CH15. Zero tokens are explicit source-starved
        idle, so a USB/MPSSE chunk boundary cannot become fake waveform data.
        """
        if not hasattr(self.spi, "stream_command_chunks"):
            raise RuntimeError("continuous live stream requires chunked transport")
        # bit30 selects framed mode; bit29 requests packed 3-bit samples.
        # bit28 requests sparse packed framing: one A5 sync byte starts the
        # stream, then each following three bytes carry eight samples. This
        # removes the per-group marker from the USB budget while retaining a
        # deterministic alignment seam at stream start.
        # bit25 requests tagged packed framing: A5 starts the stream, 00 is
        # idle, 80 starts a fixed-size packed record, and FF is overflow.
        mode = 0x40000000
        if packed_tokens:
            mode |= 0x20000000
            if int(sparse_sample_bits) == 2:
                mode |= 0x08000000
            if sparse_packed:
                mode |= 0x10000000
            if sparse_rle:
                mode |= 0x04000000
            if tagged_packed:
                mode |= 0x02000000
        payload = struct.pack('<I', mode)
        seq = self._next_seq()
        req = build_packet(CMD_START_LIVE_STREAM, seq, payload)
        gen = self.spi.stream_command_chunks(
            req, ack_pad=max(self._default_ack_pad(), 64),
            # Keep each MPSSE quantum below the compact FPGA FIFO's source
            # time. A large read takes milliseconds on the held-CS link while
            # the capture tap continues at 1 MHz, so a USB scheduling pause
            # can overrun the FIFO before the next read is issued. Short
            # quanta preserve the same continuous ordered stream while
            # bounding the capture time exposed to each host-side gap.
            chunk_bytes=DIRECT_LIVE_WIRE_CHUNK_BYTES,
            stop_evt=stop_evt, overlap_io=True)
        acc = bytearray()
        active = False
        try:
            for chunk in gen:
                if stop_evt is not None and stop_evt.is_set():
                    break
                if not active:
                    acc.extend(chunk)
                    found = self._find_stream_ack(acc, seq)
                    if found is None:
                        continue
                    _sequence, flags, end = found
                    if flags:
                        raise RuntimeError(
                            f"continuous live stream FIFO overflow (flags=0x{flags:x})")
                    active = True
                    if len(acc) > end:
                        tail = bytes(acc[end:])
                        if not packed_tokens and 0x07 in tail:
                            raise RuntimeError(
                                "continuous live stream FIFO overflow")
                        yield tail
                else:
                    if not packed_tokens and 0x07 in chunk:
                        raise RuntimeError(
                            "continuous live stream FIFO overflow")
                    yield bytes(chunk)
        finally:
            gen.close()
        if not active and not (stop_evt is not None and stop_evt.is_set()):
            raise RuntimeError("continuous live stream failed: no stream ack")

    def _live_stream_via_bulk(self, req, seq, n_bytes, stop_evt=None):
        """Read one finite live window in a single held-CS bulk transfer."""
        pad = max(self._default_ack_pad(), 64)
        # The FPGA direct path stages at most 0.8 ms before acknowledging. At
        # 30 MHz, 4096 dummy clocks cover that interval while still leaving
        # room for the requested payload after the ACK.
        wire_budget = max(4096, int(n_bytes) + 128)
        raw = self.spi.stream_command(
            req, wire_budget, ack_pad=pad, stop_evt=stop_evt)
        found = self._find_stream_ack(bytearray(raw), seq)
        if found is None:
            raise RuntimeError("start_live_stream_read failed: no stream ack")
        sequence, flags, end = found
        data = raw[end:end + n_bytes]
        if len(data) < n_bytes:
            raise RuntimeError("start_live_stream_read failed: truncated live stream")
        return sequence, flags, data

    def _live_stream_via_chunks(self, req, seq, n_bytes, stop_evt=None):
        """Read one finite live window using bulk held-CS clocking."""
        pad = max(self._default_ack_pad(), 64)
        gen = self.spi.stream_command_chunks(
            req, ack_pad=pad,
            # Keep the first post-guard transfer bounded.  A 4 KiB MPSSE
            # read can wait for the FTDI queue to fill even though the FPGA
            # has already produced the ACK and requested window.
            chunk_bytes=max(1024, int(n_bytes) + 128), stop_evt=stop_evt)
        acc = bytearray()
        sequence = flags = None
        data = bytearray()
        try:
            for chunk in gen:
                if stop_evt is not None and stop_evt.is_set():
                    break
                if sequence is None:
                    acc.extend(chunk)
                    found = self._find_stream_ack(acc, seq)
                    if found is None:
                        continue
                    sequence, flags, end = found
                    data.extend(acc[end:])
                else:
                    data.extend(chunk)
                if len(data) >= n_bytes:
                    break
        finally:
            gen.close()
        if sequence is None:
            raise RuntimeError("start_live_stream_read failed: no stream ack")
        if len(data) < n_bytes:
            raise RuntimeError("start_live_stream_read failed: truncated live stream")
        return sequence, flags, bytes(data[:n_bytes])

    def _live_stream_via_precise_clocking(self, req, seq, n_bytes, stop_evt):
        """Clock only the live-stream ACK and requested sample payload."""
        acc = bytearray(self.spi.stream_command_begin(req, stop_evt=stop_evt))
        sequence = flags = None
        data = bytearray()
        try:
            for _ in range(256):
                found = self._find_stream_ack(acc, seq)
                if found is not None:
                    sequence, flags, end = found
                    data.extend(acc[end:])
                    break
                if stop_evt is not None and stop_evt.is_set():
                    break
                acc.extend(self.spi.stream_command_clock(16, stop_evt=stop_evt))
            while sequence is not None and len(data) < n_bytes:
                if stop_evt is not None and stop_evt.is_set():
                    break
                data.extend(self.spi.stream_command_clock(
                    min(4096, n_bytes - len(data)), stop_evt=stop_evt))
        finally:
            self.spi.stream_command_end()
        if sequence is None:
            raise RuntimeError("start_live_stream_read failed: no stream ack")
        if len(data) < n_bytes:
            raise RuntimeError("start_live_stream_read failed: truncated live stream")
        return sequence, flags, bytes(data[:n_bytes])

    def _raw_stream_via_precise_clocking(self, req, seq, sample_count, stop_evt):
        """Clock only the bytes needed for a raw stream: enough to parse the
        ack, then exactly ``sample_count * 2`` sample bytes after the ack."""
        n_bytes = sample_count * 2
        # Clock the first ACK-hunt bytes (0x11 idle, as stream_command_clock
        # sends) in the same transfer as the request: one USB round trip less.
        acc = bytearray(self.spi.stream_command_begin(
            req + b"\x11" * RAW_STREAM_FIRST_HUNT_BYTES, stop_evt=stop_evt))
        producer = oldest = None
        data = bytearray()
        try:
            # The ACK should arrive within the request/guard window. Bound the
            # hunt so a disconnected or wedged target cannot hang the caller.
            # The ACK normally ends about 22 bytes after the request, inside
            # the bytes clocked with it; later hunt steps are 16 bytes.
            for _ in range(256):
                found = self._find_stream_ack(acc, seq)
                if found is not None:
                    producer, oldest, end = found
                    data.extend(acc[end:])
                    break
                if stop_evt is not None and stop_evt.is_set():
                    break
                acc.extend(self.spi.stream_command_clock(16, stop_evt=stop_evt))

            # Then clock the rest of the samples in as few transfers as the
            # FTDI buffers allow. Every stream_command_clock is a full USB
            # write-then-read round trip (~1-2 ms), so 4 KB pieces held a
            # 32 KB stream to about 2.2 MB/s against the link's 3.3 MB/s.
            # Clocking a whole stream at once is safe since the cut-short
            # cancel (f82e808): a stream that ends early leaves nothing behind.
            while producer is not None and len(data) < n_bytes:
                if stop_evt is not None and stop_evt.is_set():
                    break
                need = min(RAW_STREAM_CLOCK_BYTES, n_bytes - len(data))
                data.extend(self.spi.stream_command_clock(need, stop_evt=stop_evt))
        finally:
            self.spi.stream_command_end()
        if producer is None:
            raise RuntimeError("start_raw_stream_read failed: no stream ack")
        if len(data) < n_bytes:
            raise RuntimeError("start_raw_stream_read failed: truncated raw stream")
        return producer, oldest, bytes(data[:n_bytes])

    def _find_stream_ack(self, buf, seq):
        """Locate a ST_STREAM_ACTIVE ack in ``buf``; return (producer, oldest,
        end_offset) or None if not yet fully present."""
        sync_at = buf.find(SYNC_RSP)
        while sync_at >= 0:
            if len(buf) < sync_at + 8:
                return None
            plen = struct.unpack('<H', buf[sync_at + 4:sync_at + 6])[0]
            end = sync_at + 8 + plen
            if len(buf) < end:
                return None
            parsed = parse_response(bytes(buf[sync_at:end]))
            if parsed:
                status, rsp_seq, rsp_payload = parsed
                if (status == ST_STREAM_ACTIVE and rsp_seq == seq
                        and len(rsp_payload) >= 8):
                    producer, oldest = struct.unpack('<II', rsp_payload[:8])
                    return producer, oldest, end
            sync_at = buf.find(SYNC_RSP, sync_at + 1)
        return None

    def start_rle_stream_read(self, start_sample: int, sample_count: int,
                              stop_evt=None, ack_pad: int | None = None) -> tuple:
        """RLE stream of exactly mem[start_sample .. +sample_count-1] (decoded).

        Requests SDRAM_READ_LEAD_WORDS extra leading word(s) (older images only)
        and drops them after decoding, like start_raw_stream_read.
        """
        sample_count = max(0, int(sample_count))
        if sample_count == 0:
            return 0, 0, b''
        lead = SDRAM_READ_LEAD_WORDS
        guard = RLE_STREAM_TAIL_GUARD
        per = min(MAX_RAW_STREAM_SAMPLES, MAX_RLE_STREAM_SAMPLES) - lead - guard
        if (sample_count > per and not lead and not guard and ack_pad is None
                and hasattr(self.spi, "stream_commands_queued")):
            return self._rle_streams_queued(
                int(start_sample), sample_count, per, stop_evt)
        producer = oldest = 0
        data = bytearray()
        done = 0
        while done < sample_count:
            take = min(per, sample_count - done)
            producer, oldest, chunk = self._start_rle_stream_words(
                start_sample + done, take + lead, stop_evt=stop_evt, ack_pad=ack_pad,
                guard=guard)
            data.extend(chunk[lead * 2:])
            done += take
        return producer, oldest, bytes(data)

    @_serialised
    def _rle_streams_queued(self, start_sample, sample_count, per, stop_evt):
        """start_rle_stream_read for more than one request: queue them all.

        A reply whose byte budget was too small for its samples is completed
        with an ordinary request afterwards; the samples are still in the ring.
        So is every reply queued behind it: the FPGA is still clearing the cut
        stream when the next request arrives, and that reply decodes to the
        right number of samples but starts with leftovers.
        """
        spans = [(start_sample + off, min(per, sample_count - off))
                 for off in range(0, sample_count, per)]
        budget = self._rle_queue_bytes
        seqs = []

        def commands():
            for start, count in spans:
                seqs.append(self._next_seq())
                yield (build_packet(
                    CMD_START_RAW_STREAM, seqs[-1],
                    struct.pack('<II', _ring_byte_address(start), count)),
                    budget * count // per + 64)

        producer = oldest = largest = 0
        cut = False
        parts = []
        replies = self.spi.stream_commands_queued(
            commands(), ack_pad=max(self._default_ack_pad(), 96),
            stop_evt=stop_evt)
        try:
            for index, reply in enumerate(replies):
                found = self._find_stream_ack(bytearray(reply), seqs[index])
                if found is None or cut:
                    cut = True
                    parts.append(b'')
                    continue
                producer, oldest, end = found
                count = spans[index][1]
                data, used = decode_rle_reply(reply[end:], count)
                parts.append(data)
                have = len(data) // 2
                if have < count:
                    cut = True
                    # what the whole reply would have taken
                    used = used * count // max(1, have)
                if count == per:   # a short last request says little
                    largest = max(largest, used)
        finally:
            replies.close()
        self._rle_queue_bytes = min(
            RLE_QUEUE_MAX_BYTES, largest + largest // 16 or RLE_QUEUE_START_BYTES)
        for index, data in enumerate(parts):
            start, count = spans[index]
            have = len(data) // 2
            if have < count:
                # Too small a budget, or a lost ack: a bad guess must not repeat.
                self._rle_queue_bytes = min(
                    RLE_QUEUE_MAX_BYTES, max(self._rle_queue_bytes, budget * 2))
                producer, oldest, rest = self._start_rle_stream_words(
                    start + have, count - have, stop_evt=stop_evt)
                parts[index] = data + rest
                if len(parts[index]) < count * 2:
                    # stopped part way: what follows would not be contiguous
                    del parts[index + 1:]
                    break
        return producer, oldest, b''.join(parts)

    @_serialised
    def _start_rle_stream_words(self, start_sample: int, sample_count: int,
                                stop_evt=None, ack_pad: int | None = None,
                                guard: int = 0) -> tuple:
        """Start an RLE-compressed stream and return decoded raw sample bytes.

        The FPGA encodes exactly ``sample_count`` source samples and streams the
        resulting ``(count, value)`` pairs. The wire length of that stream is
        content-dependent, so the host reads until it has *decoded* the
        requested sample count rather than clocking a fixed byte budget: the
        chunked transport stops early on compressible data (the win) and keeps
        reading on incompressible data (no truncation).
        """
        # Ring cursors are supplied by a status packet and can briefly be
        # invalid while a previous capture is being torn down.  Do not let a
        # negative cursor wrap when it is converted to the FPGA's byte
        # address; that can make the stream start at the end of SDRAM and
        # leave the caller waiting forever for a producer advance.
        start_sample = max(0, int(start_sample))
        sample_count = max(0, int(sample_count))
        if sample_count == 0:
            return 0, 0, b''
        max_chunk = min(MAX_RAW_STREAM_SAMPLES, MAX_RLE_STREAM_SAMPLES)
        if sample_count > max_chunk:
            producer = oldest = None
            data = bytearray()
            done = 0
            while done < sample_count:
                take = min(max_chunk, sample_count - done)
                pi, oi, chunk = self._start_rle_stream_words(
                    start_sample + done, take, stop_evt=stop_evt, ack_pad=ack_pad)
                producer, oldest = pi, oi
                data.extend(chunk)
                done += take
            return producer or 0, oldest or 0, bytes(data)
        guard = max(0, int(guard))
        request_count = sample_count + guard
        payload = struct.pack('<II', _ring_byte_address(start_sample), request_count)
        seq = self._next_seq()
        req = build_packet(CMD_START_RAW_STREAM, seq, payload)
        # RLE streaming needs a longer post-request guard than the raw path
        # because the stream begins immediately after the ack packet.  Keep
        # the explicit override for probes, but make the default safe enough
        # for the rolling live-readback harness.
        pad = ack_pad if ack_pad is not None else max(self._default_ack_pad(), 96)
        if hasattr(self.spi, "stream_command_chunks"):
            return self._rle_stream_via_chunks(
                req, seq, request_count, pad, stop_evt,
                timeout=RLE_STREAM_TIMEOUT_S, min_count=sample_count)
        if hasattr(self.spi, "stream_command"):
            return self._rle_stream_via_fixed(
                req, seq, request_count, pad, stop_evt, min_count=sample_count)
        raise RuntimeError("RLE stream path requires stream_command(_chunks)")

    def _rle_stream_via_chunks(self, req, seq, sample_count, pad, stop_evt,
                               timeout=RLE_STREAM_TIMEOUT_S, min_count=None):
        """Preferred path: read variable-length stream until ``sample_count``
        samples decode, then break (which raises CS)."""
        gen = self.spi.stream_command_chunks(
            req, ack_pad=pad, stop_evt=stop_evt,
            chunk_bytes=rle_stream_chunk_bytes(sample_count),
            merge_first_chunk=True)
        acc = bytearray()
        producer = oldest = None
        out = bytearray()
        pending = bytearray()   # undecoded stream bytes (partial pair carry-over)
        total = 0
        deadline = time.monotonic() + max(0.01, float(timeout))
        try:
            for chunk in gen:
                if time.monotonic() >= deadline:
                    raise RuntimeError("RLE stream timed out before decoding window")
                if producer is None:
                    acc.extend(chunk)
                    found = self._find_stream_ack(acc, seq)
                    if found is None:
                        continue
                    producer, oldest, end = found
                    # The compressed stream begins immediately after the ack
                    # packet (unlike the raw path, whose SDRAM fetch latency
                    # pushes data out to the ack_pad boundary). Any guard/idle
                    # words before the first run are dropped by the decoder's
                    # leading-skip, so just start at ack_end.
                    pending.extend(acc[end:])
                else:
                    pending.extend(chunk)
                total = self._decode_rle_into(
                    pending, out, total, sample_count, min_count=min_count)
                if total >= (sample_count if min_count is None else min_count):
                    break
                if stop_evt is not None and stop_evt.is_set():
                    break
        finally:
            gen.close()
        if producer is None:
            # Cancellation can race with the caller's loop condition: the
            # transport may observe an already-set stop event and deliberately
            # yield no bytes.  That is a clean early stop, not a missing FPGA
            # acknowledgement.
            if stop_evt is not None and stop_evt.is_set():
                return 0, 0, b''
            raise RuntimeError("start_rle_stream_read failed: no stream ack")
        wanted = sample_count if min_count is None else min_count
        if total < wanted or (min_count is None and total != sample_count):
            if stop_evt is not None and stop_evt.is_set():
                return producer, oldest, bytes(out)
            raise RuntimeError(
                "RLE stream decode failed: truncated before requested sample count")
        return producer, oldest, bytes(out[:wanted * 2])

    def _rle_stream_via_fixed(self, req, seq, sample_count, pad, stop_evt,
                              min_count=None):
        """Fallback for backends without stream_command_chunks: clock a fixed
        worst-case-plus-margin budget in one transaction, then decode."""
        max_wire_bytes = (sample_count * MAX_RLE_STREAM_BYTES_PER_SAMPLE
                          + len(req) + pad + 64)
        raw = self.spi.stream_command(
            req, max_wire_bytes, ack_pad=pad, stop_evt=stop_evt)
        found = self._find_stream_ack(bytearray(raw), seq)
        if found is None:
            raise RuntimeError("start_rle_stream_read failed")
        producer, oldest, end = found
        # RLE data begins right after the ack packet (see _rle_stream_via_chunks).
        decoded = self._decode_rle_stream_bytes(
            raw[end:], sample_count,
            allow_short=bool(stop_evt is not None and stop_evt.is_set()),
            min_count=min_count)
        if min_count is not None:
            decoded = decoded[:min_count * 2]
        return producer, oldest, decoded

    @staticmethod
    def _decode_rle_into(pending: bytearray, out: bytearray,
                         total: int, sample_count: int,
                         min_count: int | None = None) -> int:
        """Decode as many complete (count, value) pairs as ``pending`` holds,
        appending expanded samples to ``out`` and consuming decoded bytes.
        Returns the running decoded-sample total. Safe across chunk boundaries:
        a trailing partial pair (<4 bytes) is left in ``pending``.

        The FPGA inserts 0x0000 filler WORDS whenever it starves the wire while
        it reads/compresses the next run (a count word is never 0x0000, since
        count >= 1, so this is unambiguous). Idle words only ever land on a pair
        boundary, so skipping them there keeps the stream word-aligned."""
        pos = 0
        n = len(pending)
        wanted = sample_count if min_count is None else int(min_count)
        while total < wanted:
            # Skip idle-filler words at this pair boundary; before the first run
            # (total == 0) also skip leading guard words that cannot be a valid
            # count (> sample_count, e.g. 0xFFFF) so we align to the first pair.
            while pos + 2 <= n:
                w = pending[pos] | (pending[pos + 1] << 8)
                if w == 0 or (total == 0 and w > sample_count):
                    pos += 2
                else:
                    break
            if pos + 4 > n:
                break
            count = pending[pos] | (pending[pos + 1] << 8)
            value = bytes(pending[pos + 2:pos + 4])
            pos += 4
            # count cannot be 0 here (idle words were skipped above).
            total += count
            if total > sample_count:
                raise RuntimeError(
                    "RLE stream decode failed: decoded past requested sample count")
            out.extend(value * count)
        del pending[:pos]
        return total

    def start_stream_read_compressed(self, start_sample: int, n_bytes: int,
                                     stop_evt=None, ack_pad: int = 96) -> tuple:
        raise RuntimeError("compressed stream blocks are no longer supported")

    def read_stream(self, n_bytes: int, stop_evt=None) -> bytes:
        """Read n_bytes of raw streaming data via CS-held SPI."""
        return self.spi.stream_read(n_bytes, stop_evt)
