-- tb_bit_engine_fifo_counts: FIFO counts stay exact when the host writes or
-- reads in the same cycle the engine loads or pushes.
--
-- Bit_Engine assigned tx_count twice in one cycle when a host TX write met a
-- LOAD (the later -1 won), and rx_count twice when a host RX read met an RX
-- push (the later +1 won). The TX FIFO could then look empty with bytes left
-- (the burst ended early, those bytes never went out) and the RX FIFO look
-- fuller than it was (false overflow, captured bytes dropped).
--
-- This bench writes a TX byte on every cycle of a burst (so writes land on
-- LOAD cycles) and reads RX on every cycle the FIFO is not empty (so reads land
-- on push cycles). Throughout, and at the end, each count must equal the
-- distance between its write and read pointers; at the end every TX byte
-- must have been loaded (read pointer caught up with the write pointer).
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_bit_engine_fifo_counts is
end entity;

architecture bench of tb_bit_engine_fifo_counts is
  constant DEPTH : natural := 256;
  signal clk : std_logic := '0';
  signal done : boolean := false;
  signal tx_data : std_logic_vector(7 downto 0) := x"A5";
  signal tx_we, rx_re, start, clear : std_logic := '0';
  signal tx_used, rx_data, rx_used : std_logic_vector(7 downto 0);
  signal rx_overflow, busy, eng_done, out0, out1 : std_logic;
  signal in0 : std_logic := '0';
  signal phase : natural := 0;   -- 1: burst with concurrent host traffic
begin
  clk <= not clk after 5 ns when not done;
  in0 <= not in0 after 7 ns when not done;   -- something to capture

  dut : entity work.Bit_Engine
    generic map (FIFO_DEPTH => DEPTH)
    port map (CLK => clk, TX_Data => tx_data, TX_We => tx_we, TX_Used => tx_used,
              RX_Data => rx_data, RX_Re => rx_re, RX_Used => rx_used,
              RX_Overflow => rx_overflow, Bit_Div => x"000000",
              Num_Syms => x"FFFF", Over_Sample => "00", RX_Enable => '1',
              Clk_Toggle => '0', Start => start, Repeat => '0', Busy => busy,
              Done => eng_done, Clear => clear, Out_0 => out0, Out_1 => out1,
              In_0 => in0);

  check : process(clk)
    alias tx_wr is <<signal .tb_bit_engine_fifo_counts.dut.tx_wr_ptr : unsigned(7 downto 0)>>;
    alias tx_rd is <<signal .tb_bit_engine_fifo_counts.dut.tx_rd_ptr : unsigned(7 downto 0)>>;
    alias tx_n  is <<signal .tb_bit_engine_fifo_counts.dut.tx_count : natural range 0 to DEPTH>>;
    alias rx_wr is <<signal .tb_bit_engine_fifo_counts.dut.rx_wr_ptr : unsigned(7 downto 0)>>;
    alias rx_rd is <<signal .tb_bit_engine_fifo_counts.dut.rx_rd_ptr : unsigned(7 downto 0)>>;
    alias rx_n  is <<signal .tb_bit_engine_fifo_counts.dut.rx_count : natural range 0 to DEPTH>>;
  begin
    if falling_edge(clk) and phase >= 1 then
      -- a full FIFO has wr = rd, so compare modulo the depth
      assert tx_n mod DEPTH = to_integer(tx_wr - tx_rd)
        report "TX count " & integer'image(tx_n) & " /= pointer distance "
             & integer'image(to_integer(tx_wr - tx_rd)) severity failure;
      assert rx_n mod DEPTH = to_integer(rx_wr - rx_rd)
        report "RX count " & integer'image(rx_n) & " /= pointer distance "
             & integer'image(to_integer(rx_wr - rx_rd)) severity failure;
      assert rx_overflow = '0' report "false RX overflow" severity failure;
    end if;
  end process;

  stim : process
    alias tx_wr is <<signal .tb_bit_engine_fifo_counts.dut.tx_wr_ptr : unsigned(7 downto 0)>>;
    alias tx_rd is <<signal .tb_bit_engine_fifo_counts.dut.tx_rd_ptr : unsigned(7 downto 0)>>;
    variable writes : natural := 0;
  begin
    clear <= '1'; wait until rising_edge(clk); clear <= '0';
    -- preload a few bytes, start the burst
    for i in 1 to 4 loop
      tx_we <= '1'; wait until rising_edge(clk);
    end loop;
    tx_we <= '0';
    start <= '1'; wait until rising_edge(clk); start <= '0';
    phase <= 1;
    -- host traffic on every cycle while the burst runs: 600 writes span
    -- many LOAD cycles (one per 4 symbols, a symbol per cycle at Bit_Div 0)
    for i in 1 to 600 loop
      tx_we <= '1' when unsigned(tx_used) < 250 else '0';
      rx_re <= '1' when unsigned(rx_used) > 0 else '0';
      wait until rising_edge(clk);
    end loop;
    tx_we <= '0';
    -- let the burst drain the TX FIFO, keep reading RX
    for i in 1 to 20000 loop
      rx_re <= '1' when unsigned(rx_used) > 0 else '0';
      wait until rising_edge(clk);
      exit when busy = '0' and unsigned(tx_used) = 0;
    end loop;
    rx_re <= '0';
    wait until rising_edge(clk);
    assert unsigned(tx_used) = 0 report "burst did not drain the TX FIFO" severity failure;
    assert tx_rd = tx_wr
      report "burst ended with TX bytes never loaded" severity failure;
    report "tb_bit_engine_fifo_counts PASSED";
    done <= true;
    finish;
  end process;
end architecture;
