library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

-- A repeating pattern told to Finish plays to the end of its pass, holds the
-- last symbol its full time, goes idle and leaves the FIFO empty.
entity tb_bit_engine_finish is
end entity;

architecture bench of tb_bit_engine_finish is
  constant DIV : natural := 3;                       -- 4 clocks + the load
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
    -- Two bytes. Out_0 is low only in the very last symbol of the pass.
    type bytes_t is array (0 to 1) of std_logic_vector(7 downto 0);
    constant PATTERN : bytes_t := (x"FF", "10111111");
    variable lows, passes : natural := 0;
    variable low_clocks : natural := 0;
    variable was_low : boolean := false;

    procedure play is
    begin
      for i in PATTERN'range loop
        tx_data <= PATTERN(i);
        tx_we <= '1';
        wait until rising_edge(clk);
      end loop;
      tx_we <= '0';
      start <= '1';
      wait until rising_edge(clk);
      start <= '0';
    end procedure;
  begin
    for run in 1 to 2 loop                -- the second proves a clean restart
      finish_i <= '0';
      play;
      passes := 0;
      was_low := false;
      -- three whole passes, then ask to finish in the middle of the fourth
      while passes < 3 loop
        wait until rising_edge(clk);
        if out_0 = '0' then
          was_low := true;
        elsif was_low then
          was_low := false;
          passes := passes + 1;
        end if;
      end loop;
      for i in 1 to 10 loop
        wait until rising_edge(clk);
      end loop;
      finish_i <= '1';
      lows := 0;
      low_clocks := 0;
      for i in 0 to 400 loop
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
      assert lows = 1 report "Finish did not end exactly at the end of the pass"
        severity failure;
      assert low_clocks >= DIV + 1
        report "the last symbol was cut short: " & integer'image(low_clocks)
        severity failure;
      assert busy = '0' report "still busy after Finish" severity failure;
      assert unsigned(tx_used) = 0 report "Finish left bytes in the FIFO"
        severity failure;
    end loop;
    report "PASS: Bit_Engine finishes the pass before stopping" severity note;
    std.env.finish;
    wait;
  end process;

  -- a stuck engine must fail, not run forever
  watchdog : process
  begin
    wait for 100 us;
    report "timeout" severity failure;
  end process;
end architecture;
