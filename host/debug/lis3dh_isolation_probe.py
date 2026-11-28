"""Does generator traffic that is NOT aimed at the accelerometer reach it?

Sends the same "leave the LIS3DH holding SDA" I2C burst as
lis3dh_stuck_bus_probe.py, but with the Accel_Attach flag (REG_GEN_DATA bit 4)
clear, as every non-accelerometer generator test does. On an image that drives
SEN_SPC/SEN_SDI for every burst the sensor is left stuck and the following
read needs a bus recovery; on an image that gates the sensor bus on
Accel_Attach (2026-11-18) the sensor never sees the burst and the read
succeeds first time. Run from repo/host:
  python debug/lis3dh_isolation_probe.py [trials]
"""
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from driver import bit_bang  # noqa: E402
from driver.ols_spi_device import OLSDeviceSPI, GEN_SCL_PARK  # noqa: E402
from driver.spi_protocol import (  # noqa: E402
    CMD_ABORT_CAPTURE, CMD_GEN_START, REG_GEN_AUX_PINS, REG_GEN_BAUD,
    REG_GEN_DATA, REG_GEN_PROTO,
)

sys.path.insert(0, os.path.join(os.getcwd(), "debug"))
from lis3dh_stuck_bus_probe import data_clock_rises  # noqa: E402


def burst_without_attach(dev, syms, div):
    dev._accel_i2c_setup = None
    dev.pkt.transaction(CMD_ABORT_CAPTURE, timeout=0.5)
    dev.pkt.write_register(REG_GEN_DATA, 1 << 8)          # attach bit clear
    dev.pkt.write_register(REG_GEN_PROTO, 0)
    dev.pkt.write_register(REG_GEN_AUX_PINS, 0)
    dev._pins(tx_pin=24, scl_pin=GEN_SCL_PARK)
    dev.pkt.write_register(REG_GEN_BAUD, div & dev.gen_div_mask)
    dev.pkt.load_gen_data(bit_bang.pack_symbols(syms))
    dev.spi.flush()
    dev.pkt.transaction(CMD_GEN_START, timeout=1.0)
    dev._wait_gen_idle(timeout=0.5)


def main():
    trials = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    dev = OLSDeviceSPI()
    dev.open()
    dev.reset()
    time.sleep(0.5)
    full = bit_bang.i2c_read_symbols(bytes([0x32, 0x0F]), 1, 0x33)
    cut = full[:data_clock_rises(full)[27] - 1]
    div = max(1, int(round(dev.sys_clk / (4 * 50_000) - 1.25)))
    reached = 0
    try:
        for t in range(trials):
            dev.reset()
            dev.spi.flush()
            before = dev.accel_read_i2c(0x0F, dev_addr=0x19, speed=50_000)
            burst_without_attach(dev, cut, div)
            rec0 = dev.accel_i2c_recoveries
            after = dev.accel_read_i2c(0x0F, dev_addr=0x19, speed=50_000)
            used = dev.accel_i2c_recoveries - rec0
            reached += 1 if used else 0
            print(f"trial {t}: before={before} after={after} "
                  f"recoveries needed={used}", flush=True)
    finally:
        dev.close()
    print(f"RESULT: non-accelerometer burst reached the sensor in "
          f"{reached}/{trials} trials")
    return 0


if __name__ == "__main__":
    sys.exit(main())
