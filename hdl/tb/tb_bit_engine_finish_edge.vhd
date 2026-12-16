library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

-- Edge cases of Bit_Engine's finish-at-end-of-pass (tb_bit_engine_finish covers
-- the basic 2-byte pattern):
--
--   (a) a TX write landing on exactly the finish-clear cycle. The clear must
--       win: the FIFO count and TX_Used end at 0 (the write is dropped), and
--       the next Start with a freshly loaded pattern plays only the new bytes.
--       The count used to be overridden by the same-cycle write's net update,
--       leaving count = 1 with both pointers at 0.
--   (b) finish with a FULL 256-byte FIFO, where the read pointer has wrapped
--       to the write pointer: the pass completes, the last symbol is held its
--       full time and the FIFO is left empty.
entity tb_bit_engine_finish_edge is
end entity;

architecture bench of tb_bit_engine_finish_edge is
  constant DIV : natural := 3;                       -- 4 clocks per symbol
  signal clk      : std_logic := '0';
  signal tx_data  : std_logic_vector(7 downto 0) := (others => '0');
  signal tx_we    : std_logic := '0';
  signal tx_used  : std_logic_vector(7 downto 0);
  signal busy     : std_logic;
  signal done     : std_logic;
  signal start    : std_logic := '0';
  signal finish_i : std_logic := '0';
  signal out_0    : std_logic;
  signal out_1    : std_logic;
begin
  clk <= not clk after 5 ns;

  dut : entity work.Bit_Engine
    port map (
      CLK => clk, TX_Data => tx_data, TX_We => tx_we, TX_Used => tx_used,
      RX_Data => open, RX_Re => '0', RX_Used => open, RX_Overflow => open,
      Bit_Div => std_logic_vector(to_unsigned(DIV, 24)), Num_Syms => x"FFFF",
      Over_Sample => "00", RX_Enable => '0', Clk_Toggle => '0',
      Start => start, Repeat => '1', Finish => finish_i,
      Busy => busy, Done => done, Clear => '0',
      Out_0 => out_0, Out_1 => out_1, In_0 => '1');

  process
    alias last_held_s is <<signal .tb_bit_engine_finish_edge.dut.last_held : std_logic>>;
    alias tick_s      is <<signal .tb_bit_engine_finish_edge.dut.tick : std_logic>>;

    -- Out_0 is low only in the very last symbol of a pass (byte 10111111).
    constant LAST_BYTE : std_logic_vector(7 downto 0) := "10111111";

    procedure load(constant b : in std_logic_vector(7 downto 0)) is
    begin
      tx_data <= b;
      tx_we <= '1';
      wait until rising_edge(clk);
      tx_we <= '0';
    end procedure;

    procedure go is
    begin
      start <= '1';
      wait until rising_edge(clk);
      start <= '0';
    end procedure;

    -- Watch n clocks: number of low groups on Out_0 and total low clocks.
    procedure watch(constant n : in natural;
                    variable lows : out natural;
                    variable low_clocks : out natural) is
      variable was_low : boolean := false;
    begin
      lows := 0;
      low_clocks := 0;
      for i in 1 to n loop
        wait until rising_edge(clk);
        if out_0 = '0' then
          if not was_low then
            lows := lows + 1;
          end if;
          was_low := true;
          low_clocks := low_clocks + 1;
        else
          was_low := false;
        end if;
      end loop;
    end procedure;

    variable lows, low_clocks : natural;
    variable seen : boolean;
  begin
    wait until rising_edge(clk);

    ------------------------------------------------------------------
    -- (a) a write on exactly the finish-clear cycle
    ------------------------------------------------------------------
    finish_i <= '1';
    load(x"FF");
    load(LAST_BYTE);
    go;
    -- Drive the write at the falling edge so the next rising edge (the one
    -- that performs the clear) samples it: last_held and tick both high.
    seen := false;
    for i in 1 to 400 loop
      wait until falling_edge(clk);
      if last_held_s = '1' and tick_s = '1' then
        tx_data <= x"00";                 -- stale byte that must not survive
        tx_we <= '1';
        seen := true;
        wait until falling_edge(clk);
        tx_we <= '0';
        exit;
      end if;
    end loop;
    assert seen report "never reached the finish-clear cycle" severity failure;
    for i in 1 to 20 loop
      wait until rising_edge(clk);
    end loop;
    assert busy = '0' report "(a) still busy after Finish" severity failure;
    assert unsigned(tx_used) = 0
      report "(a) a write on the clear cycle left TX_Used = "
             & integer'image(to_integer(unsigned(tx_used)))
      severity failure;

    -- the next pattern plays only its own bytes
    load(x"FF");
    load(LAST_BYTE);
    go;
    watch(300, lows, low_clocks);
    assert lows = 1
      report "(a) second pass played " & integer'image(lows)
             & " low groups, expected only the new pattern's one"
      severity failure;
    assert low_clocks >= DIV + 1 and low_clocks <= DIV + 3
      report "(a) second pass low time " & integer'image(low_clocks)
      severity failure;
    assert busy = '0' report "(a) second pass still busy" severity failure;
    assert unsigned(tx_used) = 0 report "(a) second pass left bytes"
      severity failure;

    ------------------------------------------------------------------
    -- (b) finish with a FULL 256-byte FIFO
    ------------------------------------------------------------------
    finish_i <= '0';
    for i in 0 to 254 loop
      load(x"FF");
    end loop;
    load(LAST_BYTE);
    assert unsigned(tx_used) = 255 or tx_used = x"FF"
      report "(b) FIFO not full" severity failure;
    go;
    -- one whole pass (the low last symbol), then ask to finish in pass two
    seen := false;
    for i in 1 to 6000 loop
      wait until rising_edge(clk);
      if out_0 = '0' then
        seen := true;
      elsif seen then
        exit;
      end if;
    end loop;
    assert seen report "(b) first pass never completed" severity failure;
    for i in 1 to 200 loop
      wait until rising_edge(clk);
    end loop;
    finish_i <= '1';
    watch(5000, lows, low_clocks);
    assert lows = 1
      report "(b) full FIFO: " & integer'image(lows)
             & " low groups after Finish, expected exactly one"
      severity failure;
    assert low_clocks >= DIV + 1
      report "(b) full FIFO: last symbol cut short: "
             & integer'image(low_clocks)
      severity failure;
    assert busy = '0' report "(b) still busy after Finish" severity failure;
    assert unsigned(tx_used) = 0 report "(b) Finish left bytes in the FIFO"
      severity failure;

    report "PASS: Bit_Engine finish clear and full-FIFO finish" severity note;
    std.env.finish;
    wait;
  end process;

  -- a stuck engine must fail, not run forever
  watchdog : process
  begin
    wait for 400 us;
    report "timeout" severity failure;
  end process;
end architecture;
