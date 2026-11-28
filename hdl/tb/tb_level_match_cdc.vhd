-- tb_level_match_cdc: the level trigger compares one coherent fast_clk word.
--
-- Before image generation 9 the level trigger compared a sys_clk word whose
-- bits each crossed from fast_clk on their own, so two bits that changed
-- together could be seen half old, half new. This bench drives bits 1:0
-- through 01 -> 10 -> 01 swaps (the trigger state 11 never exists on the
-- pins) and checks:
--   1. a model of the old path (bit 0 reaching sys_clk 6 ns late, as uneven
--      routing can) does fire on that stimulus, so the stimulus is relevant;
--   2. level_match_cdc never fires on it, with sys_clk on the fast_clk edges
--      (as the PLL makes them) and with sys_clk 3 ns off them;
--   3. a 11 that lasts one fast sample (5 ns) is caught, starting on either
--      fast edge phase, within 4 sys_clk cycles, and the match clears again;
--   4. unmasked bits are ignored and the mask/value select the match.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_level_match_cdc is
end entity;

architecture bench of tb_level_match_cdc is
  constant FAST_PERIOD : time := 5 ns;
  constant SYS_PERIOD  : time := 10 ns;

  signal fclk   : std_logic := '0';
  signal sclk_a : std_logic := '0';   -- aligned with fclk rising edges
  signal sclk_b : std_logic := '0';   -- 3 ns off them
  signal done   : boolean := false;

  signal word   : std_logic_vector(15 downto 0) := (others => '0');
  signal mask   : std_logic_vector(15 downto 0) := x"0003";
  signal value  : std_logic_vector(15 downto 0) := x"0003";
  signal match_a, match_b : std_logic;

  -- Old path model: per-bit synchronisers with uneven routing.
  signal word_skewed : std_logic_vector(15 downto 0) := (others => '0');
  signal old_meta, old_sync : std_logic_vector(15 downto 0) := (others => '0');
  signal old_fired : boolean := false;

  signal phase      : natural := 0;
  signal fired_a, fired_b : boolean := false;
begin
  fclk   <= not fclk after FAST_PERIOD / 2 when not done;
  sclk_a <= not sclk_a after SYS_PERIOD / 2 when not done;
  sclk_b_gen : process
  begin
    wait for 3 ns;
    while not done loop
      sclk_b <= '1'; wait for SYS_PERIOD / 2;
      sclk_b <= '0'; wait for SYS_PERIOD / 2;
    end loop;
    wait;
  end process;

  dut_a : entity work.level_match_cdc
    generic map (WIDTH => 16)
    port map (Fast_Clk => fclk, Sys_Clk => sclk_a, Inputs_F => word,
              Mask => mask, Value => value, Match_Sys => match_a);
  dut_b : entity work.level_match_cdc
    generic map (WIDTH => 16)
    port map (Fast_Clk => fclk, Sys_Clk => sclk_b, Inputs_F => word,
              Mask => mask, Value => value, Match_Sys => match_b);

  -- Old path: bit 0 arrives 6 ns after the fast edge, the rest at once.
  word_skewed(0) <= transport word(0) after 6 ns;
  word_skewed(15 downto 1) <= word(15 downto 1);
  old_path : process(sclk_a)
  begin
    if rising_edge(sclk_a) then
      old_meta <= word_skewed;
      old_sync <= old_meta;
      if phase = 1 and ((old_sync xor value) and mask) = x"0000" then
        old_fired <= true;
      end if;
    end if;
  end process;

  watch : process(sclk_a, sclk_b)
  begin
    if rising_edge(sclk_a) and phase = 1 and match_a = '1' then
      fired_a <= true;
    end if;
    if rising_edge(sclk_b) and phase = 1 and match_b = '1' then
      fired_b <= true;
    end if;
  end process;

  stim : process
    variable lfsr : unsigned(15 downto 0) := x"ACE1";
    procedure fast_cycles(n : natural) is
    begin
      for i in 1 to n loop
        wait until rising_edge(fclk);
      end loop;
    end procedure;
    -- Within n sys_clk cycles each match must show want (a single-sample
    -- match is one sys cycle wide, so the two clock phases see it at
    -- different times; sample at the fast rate and track each separately).
    procedure expect_both(want : std_logic; n : natural; what : string) is
      variable seen_a, seen_b : boolean := false;
    begin
      for i in 1 to 2 * n loop
        wait until rising_edge(fclk);
        seen_a := seen_a or match_a = want;
        seen_b := seen_b or match_b = want;
        exit when seen_a and seen_b;
      end loop;
      assert seen_a and seen_b
        report what & ": match did not reach " & std_logic'image(want)
          & " within " & integer'image(n) & " sys cycles (a seen="
          & boolean'image(seen_a) & ", b seen=" & boolean'image(seen_b) & ")"
        severity failure;
    end procedure;
    procedure pulse_11(what : string) is
    begin
      word(1 downto 0) <= "11";
      wait until rising_edge(fclk);
      word(1 downto 0) <= "00";
      expect_both('1', 4, what & " rise");
      expect_both('0', 5, what & " clear");
    end procedure;
  begin
    word <= x"0001";
    fast_cycles(20);

    -- 1/2: swaps 01 <-> 10 with hold times 1..5 fast cycles (so changes
    -- land on both fast edge phases), unmasked bits 15:2 pseudo-random.
    phase <= 1;
    for i in 0 to 399 loop
      lfsr := lfsr(14 downto 0) & (lfsr(15) xor lfsr(13) xor lfsr(12) xor lfsr(10));
      word(15 downto 2) <= std_logic_vector(lfsr(15 downto 2));
      if word(1 downto 0) = "01" then
        word(1 downto 0) <= "10";
      else
        word(1 downto 0) <= "01";
      end if;
      fast_cycles(1 + (i mod 5));
    end loop;
    word <= x"0000";
    fast_cycles(10);
    phase <= 2;
    wait until rising_edge(sclk_a);
    assert old_fired
      report "old-path model never fired: the stimulus does not show the tear"
      severity failure;
    assert not fired_a
      report "level_match_cdc (aligned sys_clk) fired on a state that never existed"
      severity failure;
    assert not fired_b
      report "level_match_cdc (offset sys_clk) fired on a state that never existed"
      severity failure;

    -- 3: a single-sample 11, starting on each fast edge phase.
    wait until rising_edge(sclk_a);       -- next fast edge is mid sys cycle
    pulse_11("single sample, mid phase");
    wait until rising_edge(sclk_a);
    wait until rising_edge(fclk);         -- this fast edge is a sys edge
    pulse_11("single sample, sys-edge phase");

    -- 4: unmasked bits do not matter; mask/value pick the state.
    word <= x"FFFC";                       -- bits 1:0 = 00
    mask <= x"0003"; value <= x"0000";
    expect_both('1', 6, "00 under mask 0003 with bits 15:2 set");
    mask <= x"0004"; value <= x"0004";     -- bit 2 high
    expect_both('1', 6, "bit 2 high");
    value <= x"0000";                      -- bit 2 low: no match
    expect_both('0', 6, "bit 2 low");
    mask <= x"0000";                       -- empty mask always matches
    expect_both('1', 6, "empty mask");

    report "tb_level_match_cdc PASSED";
    done <= true;
    finish;
  end process;
end architecture;
