-- tb_spi_rx_oversize: a packet longer than MAX_RX_PAYLOAD_BYTES is a clean
-- oversize error, not an out-of-range assignment.
--
-- spi_packet_rx used to store LEN in plen (range 0..MAX_RX_PAYLOAD_BYTES)
-- before checking it, so LEN 257..65535 was a VHDL range-check failure in
-- simulation and an undefined length in synthesis. This bench sends LEN 257
-- and 65535 (expects err_oversize and packet_err, no payload bytes, and the
-- receiver back at sync), then a good zero-length packet that must still be
-- accepted, and a LEN of exactly MAX_RX_PAYLOAD_BYTES that must not be
-- flagged oversize.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.spi_protocol_pkg.all;

entity tb_spi_rx_oversize is
end entity;

architecture bench of tb_spi_rx_oversize is
  signal clk : std_logic := '0';
  signal done : boolean := false;
  signal rx_byte : std_logic_vector(7 downto 0) := (others => '0');
  signal rx_valid : std_logic := '0';
  signal cmd_active, seq, payload_byte : std_logic_vector(7 downto 0);
  signal payload_len : natural range 0 to MAX_RX_PAYLOAD_BYTES;
  signal payload_valid, packet_ok, packet_err, in_packet : std_logic;
  signal err_bad_crc, err_bad_sync, err_oversize : std_logic;
  signal oversize_seen, err_seen, ok_seen : natural := 0;
  signal payload_seen : natural := 0;
begin
  clk <= not clk after 5 ns when not done;

  dut : entity work.spi_packet_rx
    port map (clk => clk, rst => '0', rx_byte => rx_byte, rx_valid => rx_valid,
              cs_rise => '0', cmd_active => cmd_active, seq => seq,
              payload_len => payload_len, payload_byte => payload_byte,
              payload_valid => payload_valid, packet_ok => packet_ok,
              packet_err => packet_err, in_packet => in_packet,
              err_bad_crc => err_bad_crc, err_bad_sync => err_bad_sync,
              err_oversize => err_oversize);

  count : process(clk)
  begin
    if rising_edge(clk) then
      if err_oversize = '1' then oversize_seen <= oversize_seen + 1; end if;
      if packet_err = '1' then err_seen <= err_seen + 1; end if;
      if packet_ok = '1' then ok_seen <= ok_seen + 1; end if;
      if payload_valid = '1' then payload_seen <= payload_seen + 1; end if;
    end if;
  end process;

  stim : process
    procedure send(b : natural) is
    begin
      rx_byte <= std_logic_vector(to_unsigned(b, 8));
      rx_valid <= '1';
      wait until rising_edge(clk);
      rx_valid <= '0';
      wait until rising_edge(clk);
    end procedure;
    procedure header(len : natural) is
    begin
      send(16#55#); send(16#AA#);          -- SYNC_REQ on the wire
      send(16#01#); send(16#07#);          -- CMD, SEQ
      send(len mod 256); send(len / 256);  -- LEN little-endian
    end procedure;
    -- CRC16/MODBUS over CMD..PAYLOAD, sent low byte first
    procedure good_empty_packet is
      variable crc : natural := 16#FFFF#;
    begin
      crc := crc16_int(16#01#, crc); crc := crc16_int(16#07#, crc);
      crc := crc16_int(0, crc); crc := crc16_int(0, crc);
      header(0);
      send(crc mod 256); send(crc / 256);
    end procedure;
  begin
    wait until rising_edge(clk);

    header(257);
    for i in 1 to 4 loop send(16#11#); end loop;   -- would-be payload bytes
    header(65535);
    for i in 1 to 4 loop send(16#22#); end loop;
    assert oversize_seen = 2
      report "oversize LEN not flagged: " & integer'image(oversize_seen) severity failure;
    assert err_seen >= 2 report "oversize LEN did not raise packet_err" severity failure;
    assert payload_seen = 0 report "oversize packet leaked payload bytes" severity failure;

    good_empty_packet;
    wait until rising_edge(clk);
    assert ok_seen = 1 report "receiver did not recover after oversize" severity failure;

    header(MAX_RX_PAYLOAD_BYTES);
    assert oversize_seen = 2
      report "LEN = MAX_RX_PAYLOAD_BYTES wrongly flagged oversize" severity failure;
    assert in_packet = '1'
      report "LEN = MAX_RX_PAYLOAD_BYTES not accepted" severity failure;

    report "tb_spi_rx_oversize PASSED";
    done <= true;
    finish;
  end process;
end architecture;
