# On-board LIS3DH Accelerometer

The validation hardware targets the 8kLE MAX1000 build (Intel MAX 10
`10M08SAU169C8G`, 8 MB SDRAM, 8 MB flash), matching the currently offered
Trenz Electronic **TEI0001-04-DBC87A** variant. It carries an on-board LIS3DH
accelerometer. It is
an actual protocol partner for the analyzer, not a simulated peripheral: the
Bit Banger can talk to it over I²C or SPI, and the capture path can mirror the
bus dialogue into normal logic-analyzer channels.

## Board orientation

The live-pose drawing is a top-side view of the physical MAX1000: the Pmod is
at left and the Micro USB connector at right. Its axis key is anchored to U4,
the LIS3DH location in the upper-left section of the board:

| LIS3DH axis | Direction in the top-side drawing |
|---|---|
| `+X` | toward the lower board edge |
| `+Y` | toward the Micro USB connector (right) |
| `+Z` | out of the component side of the PCB |

This is derived from U4's pin-1 position in Trenz's top-side assembly drawing
and the LIS3DH package-axis drawing. The renderer uses `X` for rotation about
the USB axis and `Y` for rotation about the header axis, matching the physical
sensor-to-board frame rather than the browser's screen axes.

## Physical wiring

| Board signal | Pin-pool index | Function |
|---|---:|---|
| `SEN_SDO` | 23 | SPI MISO / I²C address strap (`SA0`) |
| `SEN_SDI` | 24 | SPI MOSI / I²C SDA |
| `SEN_SPC` | 25 | SPI SCLK / I²C SCL |
| `SEN_CS` | dedicated output | Chip select; held high for I²C and asserted for SPI |

The host adapter maps capture channels 13, 14, and 15 to the sensor data,
clock, and response lines when an attached accelerometer dialogue is captured.
The normal programmable pin pool exposes the three sensor signals as indices
23–25; the physical route and auxiliary capture selectors are documented in
[Generator Routing](generator-routing.md).

## Supported protocols

### I²C

The LIS3DH responds at address `0x18` or `0x19`, depending on the `SA0` strap.
The host probes both addresses. Register reads use a write phase containing
the register address, a repeated START, the read address, the requested number
of bytes, and STOP. SDA is open-drain: the generator releases the line during
ACK and read-bit slots.

The standard identity check reads register `WHO_AM_I` (`0x0F`) and expects
`0x33`. The validation also reads `CTRL_REG1` (`0x20`) to prove that a second
register address is handled correctly. I²C is tested at 50 kHz and 100 kHz.

### SPI

The LIS3DH uses SPI mode 3 (`CPOL=1`, `CPHA=1`): SCLK idles high, data changes
on the falling edge, and data is sampled on the rising edge. Register reads
set the read bit in the register command and clock the response on `SEN_SDO`.

The same `WHO_AM_I` check expects `0x33` at a stable response offset. The
validation repeats the read to ensure the result is stable rather than a
floating-line artifact.

## Registers and FIFO

The **Registers and FIFO** section of the accelerometer app (folded) reads the
sensor's registers as listed in ST's datasheet (DocID17530, sections 7 and 8):
name, address, hex, binary and, for the control, FIFO, interrupt, click and
activity registers, each field in words. A value that was not acknowledged by
the sensor is an error, never shown as 0x00 or 0xFF.

- **Reads that change something** are left out of **Refresh registers** and
  marked: REFERENCE (a read resets the high-pass filter), INT1_SRC, INT2_SRC and
  CLICK_SRC (a read clears the latched interrupt), and the six output registers
  while the FIFO is on (a read takes a sample). Open one and press **Read**.
- **Writes** need the **Allow writes** switch, and the backend needs
  `allow_writes: true` in the request. Reserved addresses (ST warns they can
  damage the sensor), read-only registers, reserved bits (CTRL_REG0 bits 6:0
  must stay `0010000`), data-rate codes above 9 and self-test `11` are always
  refused. The register is read back after the write, and a different value is
  an error (the self-clearing BOOT bit excepted).
- **Restore the app's settings** writes every writable register with the value
  the app uses and the FIFO in stream mode, and reads them back. It uses the
  settings chosen in the card.
- **Read FIFO** takes what the FIFO holds, up to 32 samples, and converts it
  with the range, resolution and byte order the sensor has at that moment.
- **Tracking owns the sensor bus.** Everything here is refused while it runs or
  is still stopping, because its scaling assumes the settings it wrote. The next
  tracking start writes all writable registers again, so nothing left by a
  register write carries into it.

![CTRL_REG4 changed to ±4 g and read back, with the FIFO's samples](../../frontend/test-results/screenshots/accelerometer-registers.png)

The sensor keeps written values while the board has power.

## Data-rate and word-layout contract

The LIS3DH high-rate `CTRL_REG1` codes are mode-dependent. The application
therefore validates the mode/rate pair before writing registers and reports
both the sensor ODR and the measured host decoded rate:

| Operating mode | Highest ODR choices | Output word | Unused low bits |
|---|---:|---:|---:|
| Normal | 1.344 kHz | 10-bit | 6 |
| High resolution | 1.344 kHz | 12-bit | 4 |
| Low power | 1.60 or 5.376 kHz | 8-bit | 8 |

The host rate is a transport measurement, not a claim about the sensor’s
configured ODR. It includes only complete, structurally validated I²C XYZ
transactions and exposes the USB/ring transport ceiling when it is lower than
the sensor rate. The implementation follows ST’s [LIS3DH datasheet](https://www.st.com/resource/en/datasheet/CD00274221.pdf),
including the mode-dependent ODR table and full-scale sensitivities.

![The accelerometer app tracking the board live](../../frontend/test-results/screenshots/accelerometer-live.png)

*The Hardware lab app tracking the board on 2026-12-15.*

## Host and application surfaces

| Layer | Implementation |
|---|---|
| Bit-level encoding | `host/driver/bit_bang.py` — `i2c_read_symbols()` and `spi3_read_symbols()` |
| Device operations | `host/driver/ols_spi_device.py` — accelerometer register and capture helpers |
| Backend diagnostic | `backend/app/api/diagnostics.py` — `/api/diagnostics/live-accel-session` |
| Backend adapter | `backend/app/hardware/existing_host_adapter.py` — physical LIS3DH route handling |
| Web UI | Live session is shown in the normal waveform viewer with an I²C decoder |
| HDL | `Signal_Gen`, `Bit_Engine`, auxiliary capture routing, and `GEN_ACCEL_ATTACH` |

The live diagnostic creates a normal persisted session named `LIS3DH WHO_AM_I
live`, captures the dialogue at 2 MHz, maps SDA/SCL to the sensor channels,
and attaches the standard I²C decoder. Direct-live-capable FPGA images feed
that waveform through an ordered capture-tap FIFO; only CH13/CH14/CH15 cross
the direct FIFO, and the SPI payload packs eight three-bit samples into three
bytes. A direct chunk is acknowledged only after its complete bounded FIFO
window is staged. Older images retain the SDRAM-ring fallback. This makes the
peripheral useful both as a device-level self-test and as a realistic protocol
waveform source.

## Live pose timing and recovery

The live path now publishes the ordered packed bus waveform separately from
the backend's legacy decoded-pose messages. `frontend/src/workers/liveI2cDecoder.ts`
keeps the I²C transaction state across WebSocket chunk boundaries, validates
the address/register/ACK layout and LIS3DH word padding, and emits a complete
XYZ point as soon as its final byte is observed. The display target consumes
those frontend-decoded points; its `requestAnimationFrame` paint coalescing is
presentation only and does not delay acquisition or publication.

The raw decoded point is retained on the FIFO history stream. The pose mailbox
also applies a causal physical-plausibility check, so a complete but
protocol-shaped/misaligned frame cannot flip the board orientation; the check
drops that one pose update without waiting for a later confirmation point.
The normal/high-resolution path uses a 2 MHz capture ring, standard 400 kHz
I²C, a 1,792-sample tail window, and no host prefetch. For the low-power
5.376 kHz setting, the generator reads 24 bytes from the LIS3DH FIFO per
dialogue and uses an 8,192-sample ring window to amortise fixed USB block-read
setup without turning the batching window into visible UI latency.
`source_backlog_samples` is the unread source queue after the returned window;
it must remain zero or near zero. `source_age_samples` is a separate point-age
measurement and may be non-zero even when the queue is empty.

The sensor ODR and host decoded rate are intentionally reported separately.
The direct held-CS stream now carries eight CH13/CH14/CH15 samples in three
payload bytes plus an explicit frame marker. The bounded hardware check
validated the 2 MHz waveform tap with no FIFO overflow; a 3 MHz request
delivered 2.33 MS/s in the same test, establishing the current USB/MPSSE drain
ceiling rather than silently switching to SDRAM history or invented XYZ
values. This is a bounded throughput result, not a guarantee of indefinite
operation: direct transport health must still be watched through its explicit
state/error and waveform metrics. Higher rates require a concurrently drained
USB endpoint; larger browser buffers would only add latency.

The application keeps separate WebSocket contracts so presentation cannot hold
up history or raw decoding:

| Endpoint | Contract |
|---|---|
| `/ws/accelerometer` | FIFO stream of every validated point for archival/history consumers |
| `/ws/accelerometer/pose` | Replaceable latest-value stream for the visualization target; stale pending poses are dropped |
| `/ws/accelerometer/waveform` | Legacy ordered JSON/base64 waveform chunks for frontend protocol decoding; each client has a two-chunk lossless handoff and is disconnected when it cannot keep up |
| `/ws/accelerometer/waveform-binary` | Ordered binary waveform chunks for the worker; each client has the same two-chunk lossless handoff and slow-client eviction policy |

The waveform WebSocket is the board's live source of truth. If a chunk is lost,
its sequence gap resets the incremental decoder instead of allowing unrelated
waveform sections to complete a plausible-looking fake frame. Direct transport
status is reported separately from pose data: `mode`, `state`, `fallback`, and
`error` identify whether the waveform came from the ordered FPGA FIFO, the
legacy SDRAM ring, or a bounded atomic-read recovery path. A direct FIFO
overrun or incomplete window is a transport error, not valid waveform data.

Each sample trace carries the decoder sequence, ring source index and
producer/oldest pointers, source backlog, `decoded_at`, `gate_accepted_at`,
`published_at`, WebSocket enqueue/send timestamps, and browser receive,
target-selection, state-update, and render timestamps. The Hardware lab shows
the resulting backlog and capture→publish, decode→publish, and
WebSocket→render latencies. The browser separately reports waveform packet
count, sequence gaps, disconnects, and frontend decode latency; these are
transport metrics and must not be inferred from `source_backlog_samples`.

If the board is unplugged, the failed owner can be reclaimed from the visible
`Retry / reconnect` action. Reconnect stops the live worker and ring capture,
closes the old transport, reacquires control, reopens the device, restores the
pending LIS3DH configuration, and waits for a fresh decoded point before
reporting success. A failed attempt leaves the transport and control ownership
clean for another retry after the board is replugged.

### Worker and fallback rules

`accelerometerStream.worker.ts` owns the normal binary waveform path. It
decodes every ordered packet and keeps the incremental I²C decoder state across
packet boundaries. A missing sequence number resets the decoder so a damaged
section cannot produce a plausible point. The worker's ACK mailbox and
`requestAnimationFrame` scheduling limit pending UI paints only; they do not
drop waveform packets or raw decoded samples.

The fallback `/ws/accelerometer/pose` path is intentionally different: it is a
latest-value visualization stream, so stale poses may be replaced. It does not
duplicate the raw waveform decoder on the main thread. The binary and legacy
text waveform endpoints use the same per-client bounded, lossless handoff:
healthy clients receive chunks in order; a client with two pending chunks or a
send that exceeds the 10 ms handoff budget is removed and explicitly closed
with WebSocket code 1013, allowing the frontend `onclose` handler to reconnect.
The legacy text path does not use a shared drop-oldest queue.

The live diagnostics keep these measurements separate:

| Layer | Measurements |
|---|---|
| FPGA/source | `source_backlog_samples`, `source_age_samples`, direct state/error |
| Backend transport | publish/enqueue/send latency, slow-client disconnects |
| Browser waveform | packet count, sequence gaps, reconnects/disconnects, decode latency |
| Browser presentation | target selection, state-update, and render latency |

Therefore `source_backlog_samples=0` proves only that the FPGA/ring source is
clear; it does not prove that a browser transport queue is empty.

## Hardware validation status

The 2026-09-09 persistent seed-10 image (SOF `0x0050492F`) passed the on-board
accelerometer checks as part of the **436/436** connected-board regression.
The 2026-11-26 seed-6 image also passed them (accel mode 6/6), within the 449/449 full suite, and they run in every full-suite pass since (429/429 on the current generation-13 image).
The persistent 2026-08-27 image retains its historical **383/383** evidence.
The test covers:

- I²C `WHO_AM_I` at 50 kHz and 100 kHz, probing both possible addresses;
- I²C `CTRL_REG1` read;
- repeated SPI mode-3 `WHO_AM_I` reads;
- stable SPI response-offset detection;
- capture-visible I²C and SPI dialogue decoding.

The frontend’s live accelerometer session and waveform screenshot were also
produced against the real backend and physical board. The test is included in
`host/app/hw_validation.py` as `test_accelerometer_whoami` and can be run
directly with:

```powershell
cd host
python -m app.hw_validation accel
```

This validates the analyzer-to-LIS3DH connection and protocol handling. It is
not a full accelerometer functional-characterization suite: it does not claim
calibration accuracy, motion performance, interrupt behavior, or every LIS3DH
register mode.

The current software transport checks were also run on 2026-09-16 with the
board connected: the backend five-second live-backlog watch passed, and the
frontend connected binary-packet decoder test reported 11/11 passing cases.
These focused checks complement the full board regression (449/449 with 0 skips on the 2026-11-26 seed-6 image); they do not
replace a full-duration FIFO/USB soak or sensor calibration test.

The temporary live server was stopped and disconnected after validation. A
later teardown status reported a direct FIFO-overflow fault from the
long-running stream; this is recorded as an operational boundary, not claimed
as a pass for indefinite direct streaming.

## Related documentation

- [Signal Generator and Bit Engine](hdl/signal-generator.md)
- [Top-Level Architecture](hdl/top-level-architecture.md)
- [Hardware Validation](hardware-validation.md)
- [Decoder Implementations](backend/decoder-implementations.md)
- [Frontend build and test evidence](frontend/build-and-test.md)
