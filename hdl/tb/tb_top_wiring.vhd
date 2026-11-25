-- Top-level wiring regressions, through the real OLS_SDRAM_Top hierarchy.
--
-- Unit benches drive each block's ports directly, so they cannot see a port
-- the parent never connects. Two such gaps shipped until 2026-11-25:
--
--  1. Index_Hold: OLS_Interface drove it, but the core never mapped the FLA's
--     input, which sat at its '0' default. tb_index_snapshot passed because it
--     drives the FLA itself. Checked here: the FLA input follows OLS_Interface
--     on every packet, and a hold is actually seen.
--  2. mso_capture reset: was "not armed_i" (sys_clk, unsynchronised, released
--     at arm). With a trigger the FLA holds Packed_Ready low until Run, so the
--     packer stalled and dropped deltas before the trigger. Checked here: with
--     a level trigger that does not match, the capture is armed but
--     mso_capture stays in reset; when the trigger matches, the reset releases
--     with the FLA's FAST_CLK Run, and follows it exactly throughout.
--
-- Also checks REG_FLAGS bit 20 (packed mode) reads back (it did not before).
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;
use work.sim_pkg.all;
use work.spi_protocol_pkg.all;

entity tb_top_wiring is
  generic (SPI_HALF : time := 100 ns);
end tb_top_wiring;

architecture bench of tb_top_wiring is
  constant CLK_PERIOD : time := 1 sec / 100200000;

  signal clk_12 : std_logic := '0';
  signal spi_cs  : std_logic := '1';
  signal sck     : std_logic := '0';
  signal spi_mosi : std_logic := '0';
  signal spi_miso : std_logic;

  signal mkr_d  : std_logic_vector(14 downto 0) := (others => '0');
  signal pmod   : std_logic_vector(7 downto 0) := (others => '0');

  signal sdram_addr : std_logic_vector(11 downto 0);
  signal sdram_ba   : std_logic_vector(1 downto 0);
  signal sdram_cas_n : std_logic;
  signal sdram_cke   : std_logic;
  signal sdram_cs_n  : std_logic;
  signal sdram_dq    : std_logic_vector(15 downto 0);
  signal sdram_dqm   : std_logic_vector(1 downto 0);
  signal sdram_ras_n : std_logic;
  signal sdram_we_n  : std_logic;
  signal sdram_clk   : std_logic;

  signal sen_sdi : std_logic := 'H';
  signal sen_spc : std_logic := 'H';
  signal sen_cs  : std_logic;
  signal sen_sdo : std_logic := '0';
  signal led : std_logic_vector(7 downto 0);

  signal holds_seen   : natural := 0;
  signal hold_errors  : natural := 0;
  signal reset_errors : natural := 0;
  signal monitor_on   : boolean := false;

  function flatten(b : byte_array; n : natural) return std_logic_vector is
    variable r : std_logic_vector(n*8-1 downto 0);
  begin
    for i in 0 to n-1 loop
      r(i*8+7 downto i*8) := b(b'low + i);
    end loop;
    return r;
  end function;

  procedure pkt_send(
    signal cs_n : out std_logic; signal sck_o : out std_logic;
    signal mosi : out std_logic; signal miso : in std_logic;
    constant cmd : in std_logic_vector(7 downto 0);
    constant payload : in byte_array; constant plen : in natural) is
    variable tx : byte_array(0 to 63);
    variable rx : byte_array(0 to 63);
    variable len_v : std_logic_vector(15 downto 0);
    variable crc_v : std_logic_vector(15 downto 0);
    variable crc_data : std_logic_vector((4+plen)*8-1 downto 0);
  begin
    tx(0) := x"55"; tx(1) := x"AA";
    tx(2) := cmd; tx(3) := x"00";
    len_v := std_logic_vector(to_unsigned(plen, 16));
    tx(4) := len_v(7 downto 0); tx(5) := len_v(15 downto 8);
    for i in 0 to plen-1 loop tx(6+i) := payload(i); end loop;
    crc_data := flatten(tx(2 to 5+plen), 4+plen);
    crc_v := crc16(crc_data);
    tx(6+plen) := crc_v(7 downto 0); tx(7+plen) := crc_v(15 downto 8);
    spi_xfer(cs_n, sck_o, mosi, miso, SPI_HALF, tx(0 to 7+plen), rx(0 to 7+plen));
  end procedure;

  procedure pkt_cmd(
    signal cs_n : out std_logic; signal sck_o : out std_logic;
    signal mosi : out std_logic; signal miso : in std_logic;
    constant cmd : in std_logic_vector(7 downto 0);
    constant payload : in byte_array; constant plen : in natural;
    variable status : out std_logic_vector(7 downto 0);
    variable rsp : out byte_array) is
    variable tx : byte_array(0 to 39);
    variable rx : byte_array(0 to 39);
    variable found : boolean := false;
  begin
    pkt_send(cs_n, sck_o, mosi, miso, cmd, payload, plen);
    wait for 6 us;
    for i in 0 to 39 loop tx(i) := x"FF"; end loop;
    spi_xfer(cs_n, sck_o, mosi, miso, SPI_HALF, tx, rx);
    status := x"FF";
    for i in 0 to 33 loop
      if not found and rx(i) = x"AA" and rx(i+1) = x"55" then
        status := rx(i+2);
        for k in 0 to 3 loop rsp(rsp'low + k) := rx(i+6+k); end loop;
        found := true;
      end if;
    end loop;
  end procedure;

  procedure wreg(
    signal cs_n : out std_logic; signal sck_o : out std_logic;
    signal mosi : out std_logic; signal miso : in std_logic;
    constant reg : in std_logic_vector(7 downto 0);
    constant value : in integer) is
    variable pld : byte_array(0 to 4);
    variable v : std_logic_vector(31 downto 0);
    variable st : std_logic_vector(7 downto 0);
    variable rsp : byte_array(0 to 3);
  begin
    v := std_logic_vector(to_unsigned(value, 32));
    pld(0) := reg;
    pld(1) := v(7 downto 0); pld(2) := v(15 downto 8);
    pld(3) := v(23 downto 16); pld(4) := v(31 downto 24);
    pkt_cmd(cs_n, sck_o, mosi, miso, CMD_WRITE_REG, pld, 5, st, rsp);
  end procedure;

begin
  gen_clk(clk_12, CLK_PERIOD / 2);

  DUT : entity work.OLS_SDRAM_Top
    generic map (TX_PIN => 3, PLL_MULT => 8, PLL_DIV => 1,
                 Sim => true, FAST_SPEED => true)
    port map (
      CLK => clk_12,
      SPI_CS => spi_cs, SPI_SCK => sck, SPI_MOSI => spi_mosi, SPI_MISO => spi_miso,
      MKR_D => mkr_d, PMOD => pmod,
      sdram_addr => sdram_addr, sdram_ba => sdram_ba, sdram_cas_n => sdram_cas_n,
      sdram_cke => sdram_cke, sdram_cs_n => sdram_cs_n, sdram_dq => sdram_dq,
      sdram_dqm => sdram_dqm, sdram_ras_n => sdram_ras_n, sdram_we_n => sdram_we_n,
      sdram_clk => sdram_clk,
      SEN_SDI => sen_sdi, SEN_SPC => sen_spc, SEN_CS => sen_cs, SEN_SDO => sen_sdo,
      LED => led);

  -- 1. The FLA's Index_Hold input must equal the hold OLS_Interface drives.
  hold_monitor : process
    alias ih_if  is <<signal .tb_top_wiring.DUT.SDRAM_Analyzer.OLS_Interface1.Index_Hold : std_logic>>;
    alias ih_fla is <<signal .tb_top_wiring.DUT.SDRAM_Analyzer.Fast_Logic_Analyzer_SDRAM1.Index_Hold : std_logic>>;
  begin
    wait on ih_if;
    wait for 1 ns;
    if ih_fla /= ih_if then
      hold_errors <= hold_errors + 1;
      report "Index_Hold not wired: OLS_Interface=" & std_logic'image(ih_if) &
             " FLA input=" & std_logic'image(ih_fla) severity error;
    end if;
    if ih_if = '1' then
      holds_seen <= holds_seen + 1;
    end if;
  end process;

  -- 2. mso_capture's reset must be exactly "not FAST_CLK Run" at all times.
  reset_monitor : process
    alias run_f   is <<signal .tb_top_wiring.DUT.SDRAM_Analyzer.Fast_Logic_Analyzer_SDRAM1.run_f_level : std_logic>>;
    alias mso_rst is <<signal .tb_top_wiring.DUT.gen_mso_cap.MSO_CAP.rst : std_logic>>;
  begin
    wait on run_f, mso_rst;
    wait for 1 ns;
    if monitor_on and mso_rst /= (not run_f) then
      reset_errors <= reset_errors + 1;
      report "mso_capture rst=" & std_logic'image(mso_rst) &
             " but FAST_CLK Run=" & std_logic'image(run_f) severity error;
    end if;
  end process;

  stim : process
    alias armed   is <<signal .tb_top_wiring.DUT.armed_i : std_logic>>;
    alias run_f   is <<signal .tb_top_wiring.DUT.SDRAM_Analyzer.Fast_Logic_Analyzer_SDRAM1.run_f_level : std_logic>>;
    alias mso_rst is <<signal .tb_top_wiring.DUT.gen_mso_cap.MSO_CAP.rst : std_logic>>;
    variable st  : std_logic_vector(7 downto 0);
    variable rsp : byte_array(0 to 3);
    variable empty : byte_array(0 to 0);
    variable reg_pld : byte_array(0 to 0);
    variable flags : std_logic_vector(31 downto 0);
  begin
    mkr_d <= (others => '0');
    wait for 30 us;  -- PLL lock + init
    monitor_on <= true;

    pkt_cmd(spi_cs, sck, spi_mosi, spi_miso, CMD_ABORT_CAPTURE, empty, 0, st, rsp);
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_DIVIDER, 0);
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_SAMPLE_COUNT, 4096);
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_DELAY_COUNT, 4096);
    -- Level trigger on CH0 = 1 (mask bits 31:30 = "00"); CH0 is held at 0.
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_TRIGGER_MASK, 1);
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_TRIGGER_VALUE, 1);
    -- Packed MSO capture: MODE_MIXED (bit 3) + packed mode (bit 20).
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_FLAGS, 16#100008#);
    wreg(spi_cs, sck, spi_mosi, spi_miso, REG_FAST_MODE, 1);

    -- REG_FLAGS must read back bit 20 as written.
    reg_pld(0) := REG_FLAGS;
    pkt_cmd(spi_cs, sck, spi_mosi, spi_miso, CMD_READ_REG, reg_pld, 1, st, rsp);
    flags := rsp(3) & rsp(2) & rsp(1) & rsp(0);
    check(st = ST_OK, "READ_REG REG_FLAGS status " & to_hstring(st));
    check(flags(20) = '1', "REG_FLAGS bit 20 (packed mode) did not read back: " &
          to_hstring(flags));
    check(flags(3) = '1', "REG_FLAGS bit 3 did not read back: " & to_hstring(flags));

    pkt_cmd(spi_cs, sck, spi_mosi, spi_miso, CMD_ARM_CAPTURE, empty, 0, st, rsp);
    wait for 40 us;
    check(armed = '1', "capture did not arm");
    check(run_f = '0', "Run rose although the trigger does not match");
    check(mso_rst = '1', "mso_capture left reset at arm, before the trigger");

    -- Status polls while armed: each packet must raise Index_Hold.
    for i in 1 to 3 loop
      pkt_cmd(spi_cs, sck, spi_mosi, spi_miso, CMD_GET_STATUS, empty, 0, st, rsp);
    end loop;
    check(mso_rst = '1', "mso_capture left reset while still waiting for the trigger");

    -- Fire the trigger.
    mkr_d(0) <= '1';
    wait for 5 us;
    check(run_f = '1', "Run did not rise after the trigger matched");
    check(mso_rst = '0', "mso_capture did not leave reset with Run");

    pkt_cmd(spi_cs, sck, spi_mosi, spi_miso, CMD_ABORT_CAPTURE, empty, 0, st, rsp);
    wait for 5 us;
    check(mso_rst = '1', "mso_capture did not return to reset after abort");

    check(holds_seen >= 8, "Index_Hold was raised only " & integer'image(holds_seen) &
          " times; the wiring check did not run");
    check(hold_errors = 0, integer'image(hold_errors) & " Index_Hold wiring mismatches");
    check(reset_errors = 0, integer'image(reset_errors) & " mso_capture reset mismatches");

    report "tb_top_wiring: PASS (Index_Hold wired, " & integer'image(holds_seen) &
           " holds; mso_capture reset follows Run; REG_FLAGS bit 20 reads back)";
    std.env.finish;
  end process;

end bench;
