"""Protocol encoders for the FPGA Bit_Engine (generic 2-bit symbol shifter).

The Bit_Engine (hdl/rtl/Bit_Engine.vhd) replaced the protocol-aware
Signal_Gen: the FPGA now shifts out a host-supplied stream of 2-bit symbols
at the Bit_Div rate and all protocol encoding lives here.

Symbol format (one symbol = 2 bits, 4 symbols packed per FIFO byte,
symbol k of a byte occupies bits [2k+1:2k]):
    bit 0 -> Out_0 (gen_tx,  routed to the generator TX/SDA/MOSI pin)
    bit 1 -> Out_1 (gen_scl, routed to the generator SCL/SCLK pin when the
                    I2C/SPI routing flags are set; idles high otherwise)

Engine timing: one symbol per (Bit_Div + 1) sys_clk cycles, plus one stall
cycle per 4 symbols (the LOAD state).  Both output lines idle high (IDLE
state and burst end force '1'), so patterns must start and finish in states
that tolerate a high idle level.

Capacity: the generator FIFO holds GEN_FIFO_DEPTH (256) bytes = 1024
symbols per burst.  Encoders raise ValueError when a pattern cannot fit;
callers that stream arbitrary payloads should clamp first (see
max_uart_bytes / max_spi_bytes / max_i2c_bytes).
"""

GEN_FIFO_DEPTH = 256
MAX_SYMBOLS = GEN_FIFO_DEPTH * 4

# Symbol values (bit0 = data/SDA/MOSI, bit1 = clock/SCL/SCLK)
_IDLE = 0b11


def pack_symbols(symbols):
    """Pack a list of 2-bit symbols into generator FIFO bytes (4 per byte).

    A final partial byte is padded with idle (both lines high) symbols.
    """
    if len(symbols) > MAX_SYMBOLS:
        raise ValueError(
            f"pattern is {len(symbols)} symbols; generator FIFO holds "
            f"{MAX_SYMBOLS}")
    out = bytearray()
    for i in range(0, len(symbols), 4):
        group = symbols[i:i + 4]
        b = 0
        for k in range(4):
            s = group[k] if k < len(group) else _IDLE
            b |= (s & 3) << (2 * k)
        out.append(b)
    return bytes(out)


# ── UART ────────────────────────────────────────────────────────────
# One symbol per bit time.  Line idles high; frame = start(0), 8 data bits
# LSB-first, stop(1).  Out_1 is held high (unused).

def max_uart_bytes():
    return MAX_SYMBOLS // 10 - 1          # 10 symbols/frame + trailing idle


def uart_symbols(data, idle_bits=2):
    syms = []
    for byte in data:
        syms.append(0b10)                          # start bit (line low)
        for b in range(8):
            syms.append(0b10 | ((byte >> b) & 1))  # data LSB-first
        syms.append(0b11)                          # stop bit (line high)
    syms.extend([_IDLE] * idle_bits)
    return syms


# ── SPI (mode 0: CPOL=0/CPHA=0, MSB-first) ─────────────────────────
# Two symbols per bit: SCLK low with data set, then SCLK high (receiver
# samples the high plateau).  A final high guard keeps the last high plateau
# alive for the capture engine; the Bit_Engine's forced-high idle then cannot
# create another rising edge while CS is still asserted.

def max_spi_bytes():
    # spi_symbols emits 16 symbols per byte plus one trailing high guard, so
    # N bytes needs 16*N + 1 <= MAX_SYMBOLS.
    return (MAX_SYMBOLS - 1) // 16


def spi_symbols(data):
    syms = []
    for byte in data:
        for b in range(7, -1, -1):
            d = (byte >> b) & 1
            syms.append(d)          # SCLK low, MOSI = d
            syms.append(0b10 | d)   # SCLK high, MOSI = d
    syms.append(0b11)                # high guard; no additional SCLK edge
    return syms


# ── SPI, any mode, on external pins (the SPI bus tool) ──────────────
# Two symbols per bit.  The second one starts with the edge on which the
# device samples (so the master samples there too), in every mode:
#   CPHA=0: [SCLK idle, data set] [SCLK active]     leading edge samples
#   CPHA=1: [SCLK active, data set] [SCLK idle]     trailing edge samples
# CPOL is the idle level of SCLK.  The engine itself idles high and drives
# that for one symbol time before the first symbol, so with CPOL=0 the first
# symbol is a falling edge.  The burst ends by releasing every pin: the last
# symbol lasts one system clock only, so the tail repeats the idle level.
#
# The symbol count is a multiple of 8, or the last RX byte would be lost.

SPI_LEAD_SYMBOLS = 4
SPI_TAIL_SYMBOLS = 4

# The RX sample index to read, counted from the sample-edge symbol of a bit.
# rx[i] is MISO as it stood at the end of symbol i-1 (see external_spi_transfer
# in ols_spi_device), so 0 reads it just before the sample edge leaves the pin,
# as an SPI master does.  Measured on the board (2026-12-24) with the on-board
# LIS3DH: 0 and +1 read its ID, -2, -1 and +2 read it one bit off.
SPI_RX_OFFSET = 0


def max_spi_transfer_bytes():
    return (MAX_SYMBOLS - SPI_LEAD_SYMBOLS - SPI_TAIL_SYMBOLS) // 16


def spi_transfer_symbols(data, mode, cs_on_data=False, lsb_first=False):
    """Symbols that clock *data* out, and the sample-edge symbol of each bit.

    Bit 0 of a symbol is MOSI and bit 1 is SCLK.  With *cs_on_data* there is
    no MOSI: bit 0 drives chip select instead, high before the first edge and
    high again after the last one, and the values of *data* are not sent.
    """
    if mode not in (0, 1, 2, 3):
        raise ValueError("SPI mode must be 0 to 3")
    data = bytes(data)
    if not 1 <= len(data) <= max_spi_transfer_bytes():
        raise ValueError(
            f"SPI transfer must be 1 to {max_spi_transfer_bytes()} bytes")
    idle = mode >> 1
    setup = idle ^ (mode & 1)       # SCLK level of a bit's first symbol
    order = range(8) if lsb_first else range(7, -1, -1)
    bits = [0 if cs_on_data else (byte >> b) & 1
            for byte in data for b in order]
    if cs_on_data:
        lead = [1, 1, 0, 0]
        tail = [0, 0, 1, 1]
    else:
        lead = [bits[0]] * SPI_LEAD_SYMBOLS
        tail = [bits[-1]] * SPI_TAIL_SYMBOLS
    symbols = [(idle << 1) | level for level in lead]
    samples = []
    for level in bits:
        symbols.append((setup << 1) | level)
        symbols.append(((setup ^ 1) << 1) | level)
        samples.append(len(symbols) - 1)
    symbols += [(idle << 1) | level for level in tail]
    return symbols, samples


# ── I2C (master write, open-loop) ───────────────────────────────────
# Four symbols per bit so SDA only changes while SCL is low and each SCL
# high plateau is two symbols wide (decoders sample mid-plateau).  The ACK
# slot releases SDA (reads back as NACK with no slave, which is expected
# for loopback benches).  Frame = START, data bytes MSB-first, STOP.

def max_i2c_bytes():
    return (MAX_SYMBOLS - 8) // 36


def i2c_symbols(frame):
    syms = [_IDLE, _IDLE,       # bus idle (both high)
            0b10, 0b10]         # START: SDA falls while SCL high
    sda = 0                     # SDA level after START
    for byte in frame:
        for b in range(7, -1, -1):
            d = (byte >> b) & 1
            syms.append(sda)         # SCL falls, SDA holds previous level
            syms.append(d)           # SDA moves while SCL low
            syms.append(0b10 | d)    # SCL high
            syms.append(0b10 | d)    # SCL high (sampled mid-plateau)
            sda = d
        # ACK clock: master releases SDA (no slave -> reads as NACK)
        syms.append(sda)
        syms.append(0b01)
        syms.append(0b11)
        syms.append(0b11)
        sda = 1
    # STOP: SDA low while SCL low, SCL up, then SDA rises while SCL high
    syms.append(sda & 1)        # SCL falls (SDA still released/high)
    syms.append(0b00)           # SDA low while SCL low
    syms.append(0b10)           # SCL high, SDA low
    syms.append(0b11)           # SDA rises while SCL high = STOP
    return syms


# ── I2C bus clear (recovery from a stuck SDA) ───────────────────────
# A burst that ends while a slave is driving SDA low leaves that slave
# holding the line: the next START cannot form and the transaction NACKs.
# The standard I2C bus clear releases SDA and pulses SCL nine times (enough
# clocks for a slave to finish whatever byte it is shifting out), then issues
# a STOP to return both lines to the idle state.  Four symbols per clock, the
# same style as i2c_read_symbols; SDA stays released (high) throughout the
# nine pulses.

def i2c_bus_clear_symbols():
    """Symbols that release a stuck slave: 9 SDA-released clocks, then STOP.

    Layout: two idle symbols, nine clock pulses (SCL low then high, twice each,
    SDA released), a STOP (SDA low->high while SCL high), two idle symbols.
    """
    syms = [_IDLE, _IDLE]       # bus idle (both high)
    for _ in range(9):
        syms.append(0b01)       # SCL low, SDA released
        syms.append(0b01)       # SCL low (second slot)
        syms.append(0b11)       # SCL high, SDA released
        syms.append(0b11)       # SCL high (sampled mid-plateau)
    # STOP: SDA low while SCL low, SCL up, then SDA rises while SCL high
    syms.append(0b01)           # SCL low, SDA released
    syms.append(0b00)           # SDA low while SCL low
    syms.append(0b10)           # SCL high, SDA low
    syms.append(0b11)           # SDA rises while SCL high = STOP
    syms.extend([_IDLE, _IDLE])  # back to idle
    return syms


# ── I2C master-write-then-read (for sensor register reads) ───────────
# Generates: START | write_frame bytes | repeated START | dev_r |
#            read_len bytes (master releases SDA, slave drives) |
#            ACK intermediate bytes, NACK final byte | STOP.
# The repeated START unconditionally raises SDA then lowers it so
# decode_i2c sees a START even when SDA was already high (no-slave bench).

def max_i2c_read_bytes(write_len):
    """Max read_len that fits the FIFO given a write frame of write_len bytes."""
    overhead = 48  # idle + START + repeated START + dev_r byte + STOP
    return max(0, (MAX_SYMBOLS - overhead - write_len * 36) // 36)


def i2c_read_symbols(write_frame, read_len, dev_r):
    """I2C master-write-then-read symbols.

    write_frame -- bytes to send before the repeated START
                   (typically [dev_w, reg_addr]).
    read_len    -- number of bytes to read after dev_r (clamped to FIFO).
    dev_r       -- device read address byte (e.g. 0x33 for LIS3DH SA0=high).
    Returns list of 2-bit symbols.
    """
    # read_len == 0: pure write (delegate to i2c_symbols)
    if read_len <= 0:
        return i2c_symbols(write_frame)
    # Clamp to FIFO capacity
    max_read = max_i2c_read_bytes(len(bytes(write_frame or b'')))
    if read_len > max_read:
        read_len = max_read

    syms = [_IDLE, _IDLE,       # bus idle (both high)
            0b10, 0b10]         # START: SDA falls while SCL high
    sda = 0                     # SDA level after START

    # ── Write phase ──────────────────────────────────────────────
    for byte in bytes(write_frame or b''):
        for b in range(7, -1, -1):
            d = (byte >> b) & 1
            syms.append(sda)         # SCL falls, SDA holds previous level
            syms.append(d)           # SDA moves while SCL low
            syms.append(0b10 | d)    # SCL high
            syms.append(0b10 | d)    # SCL high (sampled mid-plateau)
            sda = d
        # ACK clock: master releases SDA (no slave -> reads as NACK)
        syms.append(sda)
        syms.append(0b01)
        syms.append(0b11)
        syms.append(0b11)
        sda = 1

    # ── Repeated START ───────────────────────────────────────────
    # The slave is still DRIVING its ACK low on the current SCL-high
    # plateau and only releases SDA after the next SCL falling edge —
    # raising SDA on the same plateau produces no edge the slave can see
    # (it kept the LIS3DH in write mode, ACKing the read address as
    # pointer data).  Drop SCL first so the slave lets go, let SDA rise
    # while SCL is low, then clock SCL high and pull SDA low = START.
    syms.append(0b01)        # SCL low: slave releases its ACK drive
    syms.append(0b01)        # SDA rises via pull-up while SCL low
    syms.append(0b11)        # SCL high, SDA high
    syms.append(0b10)        # SDA falls while SCL high = repeated START
    syms.append(0b10)        # Hold
    sda = 0                  # SDA is low after the START

    # ── Read address byte ────────────────────────────────────────
    rdev = dev_r & 0xFF
    for b in range(7, -1, -1):
        d = (rdev >> b) & 1
        syms.append(sda)         # SCL falls, SDA holds previous level
        syms.append(d)           # SDA moves while SCL low
        syms.append(0b10 | d)    # SCL high
        syms.append(0b10 | d)    # SCL high (sampled mid-plateau)
        sda = d
    # ACK slot: master releases SDA (slave ACKs by pulling low)
    syms.append(sda)
    syms.append(0b01)
    syms.append(0b11)
    syms.append(0b11)
    sda = 1                     # Released after ACK

    # ── Read data bytes ──────────────────────────────────────────
    for i in range(read_len):
        # Master releases SDA (drives high) — slave drives data
        for _ in range(8):
            syms.append(sda)     # SCL falls, SDA holds previous level
            syms.append(1)       # SDA=1 (released) while SCL low
            syms.append(0b11)    # SCL high, SDA=1 (sampled — slave drives)
            syms.append(0b11)    # Hold
            sda = 1
        # ACK (master drives SDA low) or NACK (master releases high)
        is_last = (i == read_len - 1)
        ack_val = 0b01 if is_last else 0b00    # NACK=0b01, ACK=0b00
        ack_sda = 1 if is_last else 0
        syms.append(sda)         # SCL falls, SDA holds previous level
        syms.append(ack_val)     # SCL=0, SDA=ACK or NACK
        syms.append(0b10 | ack_sda)  # SCL high
        syms.append(0b10 | ack_sda)  # Hold
        sda = ack_sda

    # ── STOP ─────────────────────────────────────────────────────
    syms.append(sda & 1)        # SCL falls (SDA holds last ACK/NACK level)
    syms.append(0b00)           # SDA low while SCL low
    syms.append(0b10)           # SCL high, SDA low
    syms.append(0b11)           # SDA rises while SCL high = STOP
    return syms


def i2c_plain_read_symbols(read_len, dev_r):
    """START | dev_r | read_len bytes | STOP, with no write phase.

    This is i2c_read_symbols without its repeated START (the five symbols
    after the four of idle and START).  max_i2c_read_bytes(0) bytes fit.
    """
    symbols = i2c_read_symbols(b'', read_len, dev_r)
    return symbols[:4] + symbols[9:]


# ── I2C line check ──────────────────────────────────────────────────
# Pulls SDA and SCL low and releases them again, so the RX sampler can tell
# whether each line comes back up (a pull-up, and nothing holding it low).
# On the wire: START, one clock, STOP.  A device sees an unfinished byte and
# drops it.  The RX sampler follows one line per burst.

I2C_CHECK_SDA_SAMPLE = 18    # SDA released, SCL low
I2C_CHECK_SCL_SAMPLE = 26    # both released


def i2c_line_check_symbols():
    """48 symbols (a whole number of RX bytes, so no sample is lost)."""
    return ([_IDLE] * 4 + [0b10] * 4 + [0b00] * 4 + [0b01] * 8 + [_IDLE] * 8
            + [0b01] * 4 + [0b00] * 4 + [0b10] * 4 + [_IDLE] * 8)


def i2c_read_symbols_compact(write_frame, read_len, dev_r):
    """Encode one I²C read with two symbols per SCL period.

    The normal encoder uses four symbols per clock so offline captures have a
    generous high plateau.  A live FIFO burst instead needs several complete
    six-byte transactions to fit in the 1,024-symbol generator FIFO.  This
    compact form still changes SDA while SCL is low and leaves one full
    symbol for the sampled high phase; the live ring capture runs without the
    non-causal majority filter when this encoder is selected.
    """
    read_len = int(read_len)
    if read_len <= 0:
        raise ValueError("compact I2C reads require at least one byte")

    syms = [_IDLE, _IDLE, 0b10, 0b10]
    sda = 0

    def add_driven_byte(value):
        nonlocal sda
        for bit in range(7, -1, -1):
            sda = (int(value) >> bit) & 1
            syms.extend((sda, 0b10 | sda))
        # Release SDA for the slave ACK. The attach mirror supplies the real
        # response on the high phase.
        syms.extend((0b01, 0b11))
        sda = 1

    for value in bytes(write_frame or b''):
        add_driven_byte(value)

    # Release the write ACK, then create a repeated START after the slave has
    # had a low SCL phase in which to release SDA.
    syms.extend((0b01, 0b01, 0b11, 0b10, 0b10))
    sda = 0
    add_driven_byte(dev_r & 0xFF)

    # ``add_driven_byte`` emitted a write-style ACK slot for the read address;
    # its released SDA/high phase is exactly the slave ACK phase on the wire.
    for index in range(read_len):
        for _ in range(8):
            # Master releases SDA; the slave drives the data bit on the
            # attach mirror during the high phase.
            syms.extend((0b01, 0b11))
            sda = 1
        is_last = index == read_len - 1
        syms.extend((0b01 if is_last else 0b00,
                     0b11 if is_last else 0b10))
        sda = 1 if is_last else 0

    # STOP: keep SDA low while SCL is low, raise SCL, then release SDA.
    syms.extend((0b00, 0b00, 0b10, 0b11))
    if len(syms) > MAX_SYMBOLS:
        raise ValueError(
            f"compact I2C pattern is {len(syms)} symbols; generator FIFO "
            f"holds {MAX_SYMBOLS}")
    return syms


# ── SWD (ARM Serial Wire Debug, host role, open-loop) ────────────────
# bit 0 = SWDIO (gen_tx pin), bit 1 = SWCLK (gen_scl pin).  Two symbols
# per SWCLK cycle, like the SPI encoder: SWCLK low with SWDIO set, then
# SWCLK high — the target samples SWDIO on the rising edge.  During
# target-driven phases (turnaround, ACK, read data) the host releases
# SWDIO with a 1.  That releases the pin only when it is open drain
# (REG_GEN_PROTO=1, as OLSDeviceSPI.capture_with_gen sets for SWD): then
# SWDIO and SWCLK both need a pull-up to the target's supply (about
# 2.2 kohm, never above 3.3 V) and no series resistor.  The capture must
# record the SWDIO *pin* (aux MISO lane); the TX lane only shows what the
# host drives.  A target changes SWDIO on the SWCLK rising edge, so a
# decoder has to sample just before that edge.
# The Bit Banger path sends the same symbols push-pull: it cannot hear a
# target.
#
# Packet on the wire (LSB-first everywhere):
#   request(8) | Trn | ACK(3, target) | [Trn] | data(32)+parity | idle(0s)
# Write has the extra Trn between ACK and host data; read data+parity is
# target-driven and is followed by the Trn back to the host.  Both are
# SWD_PACKET_CLOCKS = 46 clocks before the idle tail.
#
# Every packet tail ends on a (SWCLK=1, SWDIO=0) symbol, so the engine's
# forced-high idle raises SWDIO while SWCLK is already high — no SWCLK
# edge, hence no spurious start bit at burst end.

SWD_ACK_OK = 1
SWD_ACK_WAIT = 2
SWD_ACK_FAULT = 4
SWD_ACK_NO_TARGET = 7        # all-released bits: nothing drove the line

SWD_PACKET_CLOCKS = 46
_SWD_JTAG_TO_SWD = 0xE79E    # magic select sequence, sent LSB-first


def _swd_bit(d):
    """One SWCLK cycle carrying SWDIO=d: clock-low then clock-high symbol."""
    d &= 1
    return [d, 0b10 | d]


def _swd_bits(value, nbits):
    syms = []
    for i in range(nbits):
        syms += _swd_bit((value >> i) & 1)
    return syms


def swd_request_byte(apndp, rnw, addr):
    """8-bit SWD request: start, APnDP, RnW, A[2:3], parity, stop, park.

    addr is the register address (0x0/0x4/0x8/0xC); only A[3:2] go on the
    wire.  E.g. DP IDCODE read = 0xA5, DP ABORT write = 0x81, AP reads 0x87+.
    """
    apndp &= 1
    rnw &= 1
    a2 = (addr >> 2) & 1
    a3 = (addr >> 3) & 1
    parity = (apndp ^ rnw ^ a2 ^ a3) & 1
    return (1 | (apndp << 1) | (rnw << 2) | (a2 << 3) | (a3 << 4) |
            (parity << 5) | (0 << 6) | (1 << 7))


def swd_line_reset_symbols(reset_clocks=56, idle_clocks=4):
    """Line reset: >=50 clocks with SWDIO high, then idle clocks low."""
    syms = []
    for _ in range(reset_clocks):
        syms += _swd_bit(1)
    for _ in range(idle_clocks):
        syms += _swd_bit(0)
    return syms


def swd_jtag_to_swd_symbols(reset_clocks=56):
    """JTAG-to-SWD switch: reset, 0xE79E LSB-first, reset, idle."""
    syms = []
    for _ in range(reset_clocks):
        syms += _swd_bit(1)
    syms += _swd_bits(_SWD_JTAG_TO_SWD, 16)
    return syms + swd_line_reset_symbols(reset_clocks)


def _swd_header_symbols(apndp, rnw, addr):
    """Request byte + turnaround + 3 released ACK clocks (target drives)."""
    syms = _swd_bits(swd_request_byte(apndp, rnw, addr), 8)
    syms += _swd_bit(1)              # Trn: host releases SWDIO
    for _ in range(3):
        syms += _swd_bit(1)          # ACK bits, target drives
    return syms


def swd_write_symbols(apndp, addr, value, idle_clocks=8):
    """One SWD write packet (host drives data phase regardless of ACK)."""
    value &= 0xFFFFFFFF
    syms = _swd_header_symbols(apndp, 0, addr)
    syms += _swd_bit(1)              # Trn: bus turns back to host
    syms += _swd_bits(value, 32)
    syms += _swd_bit(bin(value).count('1') & 1)   # even parity
    for _ in range(idle_clocks):
        syms += _swd_bit(0)
    return syms


def swd_read_symbols(apndp, addr, idle_clocks=8):
    """One SWD read packet; data+parity clocks are released for the target."""
    syms = _swd_header_symbols(apndp, 1, addr)
    for _ in range(33):
        syms += _swd_bit(1)          # data + parity, target drives
    syms += _swd_bit(1)              # Trn: bus turns back to host
    for _ in range(idle_clocks):
        syms += _swd_bit(0)
    return syms


SWD_MAX_PIN = 22             # header pins that can drive; 23-25 are the sensor


def swd_capture_lanes(swdio_pin, swclk_pin):
    """Capture lanes of an SWD burst: (SWDIO pin, SWCLK, host's SWDIO drive).

    A pin below 16 keeps the lane of the same number; a higher pin has no lane
    of its own and takes a free one.  The third lane is always a spare one:
    on the SWDIO lane it would hide the pin, and with it the target's answer.
    """
    pins = (int(swdio_pin), int(swclk_pin))
    if pins[0] == pins[1] or not all(0 <= p <= SWD_MAX_PIN for p in pins):
        raise ValueError(
            f"SWDIO and SWCLK must be two different header pins (0-{SWD_MAX_PIN}), "
            f"not {pins[0]} and {pins[1]}")
    used = {p for p in pins if p < 16}
    lanes = []
    for pin in pins:
        lane = pin if pin < 16 else next(c for c in range(16) if c not in used)
        used.add(lane)
        lanes.append(lane)
    echo = next(c for c in range(16) if c not in used)
    return lanes[0], lanes[1], echo


def max_swd_ops(connect=True, idle_clocks=8):
    """How many read/write packets fit in one generator burst."""
    budget = MAX_SYMBOLS
    if connect:
        budget -= len(swd_jtag_to_swd_symbols())
    else:
        budget -= len(swd_line_reset_symbols())
    return max(0, budget // (2 * (SWD_PACKET_CLOCKS + idle_clocks)))


def swd_sequence_symbols(ops, connect=True, idle_clocks=8):
    """Compose a full SWD burst from a list of operations.

    ops     -- iterable of ('w', apndp, addr, value) and ('r', apndp, addr)
               tuples, e.g. [('r', 0, 0x0)] reads DP IDCODE.
    connect -- prefix the JTAG-to-SWD switch sequence (True, for a cold
               target) or just a line reset (False).
    """
    syms = swd_jtag_to_swd_symbols() if connect else swd_line_reset_symbols()
    for op in ops:
        kind = op[0].lower() if isinstance(op[0], str) else op[0]
        if kind == 'w':
            _, apndp, addr, value = op
            syms += swd_write_symbols(apndp, addr, value, idle_clocks)
        elif kind == 'r':
            _, apndp, addr = op[:3]
            syms += swd_read_symbols(apndp, addr, idle_clocks)
        else:
            raise ValueError(f"unknown SWD op {op!r}; use 'r' or 'w'")
    if len(syms) > MAX_SYMBOLS:
        raise ValueError(
            f"SWD sequence is {len(syms)} symbols; generator FIFO holds "
            f"{MAX_SYMBOLS} (max {max_swd_ops(connect, idle_clocks)} ops)")
    return syms


# ── SPI mode 3 write-then-read (LIS3DH register reads) ───────────────
# The LIS3DH speaks SPI mode 3 (CPOL=1/CPHA=1): SCLK idles HIGH — which
# matches the Bit_Engine's forced-high idle exactly — data changes on the
# falling edge and is sampled on the rising edge.  Per bit: SCLK low with
# MOSI set, then SCLK high.  During the read clocks MOSI is released high;
# the target's SDO is captured by the Bit_Engine RX path (In_0 muxed to
# SEN_SDO under GEN_FLAG_SPI_TEST), one RX bit per symbol.

def spi3_read_symbols(tx, read_len):
    """SPI mode-3 symbols: clock out tx bytes MSB-first, then read_len
    bytes of read clocks with MOSI released. Ends SCLK-high (mode-3 idle),
    so the engine's forced-high idle adds no clock edge."""
    syms = []
    for byte in bytes(tx):
        for b in range(7, -1, -1):
            d = (byte >> b) & 1
            syms.append(d)          # SCLK falls, MOSI = d
            syms.append(0b10 | d)   # SCLK high (target samples)
    for _ in range(int(read_len) * 8):
        syms.append(0b01)           # SCLK low, MOSI released high
        syms.append(0b11)           # SCLK high (host samples SDO here)
    return syms


def spi3_read_bit_positions(tx_len, read_len):
    """Symbol indices of the SCLK-high phase of each read bit (MSB-first),
    i.e. where the RX stream holds the target's SDO data."""
    base = int(tx_len) * 16
    return [base + i * 2 + 1 for i in range(int(read_len) * 8)]
