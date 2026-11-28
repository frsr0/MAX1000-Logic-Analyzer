-- level_match_cdc.vhd - masked level match on the coherent fast_clk word.
--
-- The REG_TRIGGER_MASK level trigger (mode "00") used to compare the pins in
-- sys_clk, on a word whose 16 bits each crossed from fast_clk through their
-- own 2-FF synchroniser. Bits that changed together could land in different
-- sys_clk cycles, so the compare could see a mix of the old and new word and
-- fire on a state that never existed on the pins.
--
-- Here the compare runs in fast_clk on capture_data_fast, where every word is
-- one real sample, and only the one-bit result crosses into sys_clk. The
-- result is held for three fast_clk cycles (15 ns at 200.4 MHz, longer than
-- one 9.98 ns sys_clk period), so a match that lasts a single fast sample is
-- still seen in sys_clk.
--
-- Mask and Value are sys_clk registers that only change while the trigger is
-- not armed (the host writes them before REG_CONT_MODE arms the capture);
-- the clock groups are asynchronous, so the path is not timed.
library ieee;
use ieee.std_logic_1164.all;

entity level_match_cdc is
  generic (
    WIDTH : positive := 16
  );
  port (
    Fast_Clk   : in  std_logic;
    Sys_Clk    : in  std_logic;
    Inputs_F   : in  std_logic_vector(WIDTH-1 downto 0);  -- fast_clk domain
    Mask       : in  std_logic_vector(WIDTH-1 downto 0);  -- quasi-static
    Value      : in  std_logic_vector(WIDTH-1 downto 0);  -- quasi-static
    Match_Sys  : out std_logic                           -- sys_clk domain
  );
end entity;

architecture rtl of level_match_cdc is
  signal match_d1  : std_logic := '0';
  signal match_d2  : std_logic := '0';
  signal match_f   : std_logic := '0';  -- registered, stretched; the CDC source
  signal match_m   : std_logic := '0';
  signal match_s   : std_logic := '0';

  attribute altera_attribute : string;
  attribute altera_attribute of match_m : signal is
    "-name SYNCHRONIZER_IDENTIFICATION ""FORCED IF ASYNCHRONOUS""";
  attribute altera_attribute of match_s : signal is
    "-name SYNCHRONIZER_IDENTIFICATION ""FORCED IF ASYNCHRONOUS""";
begin
  process(Fast_Clk)
    variable now_v : std_logic;
  begin
    if rising_edge(Fast_Clk) then
      if ((Inputs_F xor Value) and Mask) = (WIDTH-1 downto 0 => '0') then
        now_v := '1';
      else
        now_v := '0';
      end if;
      match_d1 <= now_v;
      match_d2 <= match_d1;
      match_f  <= now_v or match_d1 or match_d2;
    end if;
  end process;

  process(Sys_Clk)
  begin
    if rising_edge(Sys_Clk) then
      match_m <= match_f;
      match_s <= match_m;
    end if;
  end process;

  Match_Sys <= match_s;
end architecture;
