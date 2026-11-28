"""Reproduce the intermittent first-transaction LIS3DH I2C NACK on demand.

Every generator burst drives the accelerometer bus (SEN_SPC = SCL, SEN_SDI =
SDA, open drain) while SEN_CS stays high, so the LIS3DH sits in I2C mode and
sees the traffic of unrelated generator tests. If a burst ends while the
sensor is driving a data bit low, it keeps SDA low, the next real transaction
cannot make a START and NACKs, and its clocks free the bus for the one after.

This probe creates that state deliberately: it sends an I2C read of WHO_AM_I
(0x33 = 0b00110011, first data bit 0) and cuts the burst just before the first
read-data clock, so the sensor is left holding SDA low. Then it reads normally
twice. Run from repo/host:  python debug/lis3dh_stuck_bus_probe.py [trials]
"""
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from driver import bit_bang  # noqa: E402
from driver.ols_spi_device import OLSDeviceSPI  # noqa: E402


def data_clock_rises(syms):
    scl = [(s >> 1) & 1 for s in syms]
    sda = [s & 1 for s in syms]
    rises = []
    for k in range(1, len(syms)):
        if scl[k] and not scl[k - 1]:
            e = k
            while e < len(syms) and scl[e]:
                e += 1
            if all(sda[j] == sda[k] for j in range(k, e)):
                rises.append(k)
    return rises


def main():
    trials = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    dev = OLSDeviceSPI()
    dev.open()
    dev.reset()
    time.sleep(0.5)
    dev_w, dev_r = 0x32, 0x33
    full = bit_bang.i2c_read_symbols(bytes([dev_w, 0x0F]), 1, dev_r)
    rises = data_clock_rises(full)
    # 27 data clocks address the read (dev_w+ACK, reg+ACK, dev_r+ACK); stop just
    # before the 28th, the first clock of the sensor's data byte.
    cut = full[:rises[27] - 1]
    div = max(1, int(round(dev.sys_clk / (4 * 50_000) - 1.25)))
    results = []
    try:
        for t in range(trials):
            dev.reset()
            dev.spi.flush()
            base = dev.accel_read_i2c(0x0F, dev_addr=0x19, speed=50_000)
            dev._gen_run_and_rx(cut, div, spi_test=False, timeout=0.25)
            r1 = dev.accel_read_i2c(0x0F, dev_addr=0x19, speed=50_000)
            r2 = dev.accel_read_i2c(0x0F, dev_addr=0x19, speed=50_000)
            results.append((base, r1, r2))
            print(f"trial {t}: before={base} after-cut first={r1} second={r2}",
                  flush=True)
    finally:
        dev.close()
    stuck = sum(1 for b, r1, r2 in results if b == 0x33 and r1 is None and r2 == 0x33)
    print(f"RESULT: {stuck}/{len(results)} trials show fail-then-recover")
    return 0


if __name__ == "__main__":
    sys.exit(main())
