library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;
use work.sim_pkg.all;

entity tb_adc_controller is
  generic (
    CLK_FREQ : natural := 96000000
  );
end tb_adc_controller;

architecture bench of tb_adc_controller is
  constant CLK_PERIOD : time := 1 sec / real(CLK_FREQ);

  signal clk    : std_logic := '0';
  signal reset  : std_logic := '0';
  signal start  : std_logic := '0';
  signal results : std_logic_vector(47 downto 0);
  signal valid  : std_logic_vector(3 downto 0);
begin

  gen_clk(clk, CLK_PERIOD / 2);

  -- The current ADC_Controller entity has no busy output: conversions are
  -- reported by per-channel chN_valid pulses (one cycle each) with the
  -- result on chN_result. This TB drives the same 4-channel scenarios and
  -- observes valid/result instead of busy.
  DUT : entity work.ADC_Controller
    port map (
      sys_clk        => clk,
      sys_clk_locked => '1',
      reset          => reset,
      ch0_sel        => 0,
      ch0_start      => start,
      ch0_result     => results(11 downto 0),
      ch0_valid      => valid(0),
      ch1_sel        => 1,
      ch1_start      => start,
      ch1_result     => results(23 downto 12),
      ch1_valid      => valid(1),
      ch2_sel        => 2,
      ch2_start      => start,
      ch2_result     => results(35 downto 24),
      ch2_valid      => valid(2),
      ch3_sel        => 3,
      ch3_start      => start,
      ch3_result     => results(47 downto 36),
      ch3_valid      => valid(3)
    );

  -- No concurrent monitor: each chN_valid is a 1-cycle pulse, and the stim
  -- process already waits for every channel's pulse via wait_until (which is
  -- level-sensitive and delta-safe), so conversion completion is verified by
  -- those waits directly.

  process
    variable seen : std_logic_vector(3 downto 0) := (others => '0');
    variable n, tag, s, last_seq : natural := 0;
    variable have_seq : boolean := false;
  begin
    wait_cycles(clk, 5000);  -- wait out the ADC IP init window
    report "=== ADC Controller tests ===";

    -- Test 1: one start pulse sweeps all 4 requested channels
    report "Test 1: 4-channel sequence";
    seen := (others => '0');
    start <= '1';
    wait_cycles(clk, 1);
    start <= '0';
    wait_until(clk, valid(0), '1', 200 us, "CH0 should produce a result");
    seen(0) := '1';
    wait_until(clk, valid(1), '1', 200 us, "CH1 should produce a result");
    seen(1) := '1';
    wait_until(clk, valid(2), '1', 200 us, "CH2 should produce a result");
    seen(2) := '1';
    wait_until(clk, valid(3), '1', 200 us, "CH3 should produce a result");
    seen(3) := '1';
    check(seen = "1111", "All four channels should have converted");
    report "Test 1: PASS";

    -- Test 2: back-to-back start pulses each sweep the 4 channels
    report "Test 2: Back-to-back sequences";
    for i in 0 to 4 loop
      seen := (others => '0');
      start <= '1';
      wait_cycles(clk, 1);
      start <= '0';
      for cycle in 0 to 20_000 loop
        wait until rising_edge(clk);
        seen := seen or valid;
        exit when seen = "1111";
      end loop;
      check(seen = "1111", "Every channel converted in seq " & integer'image(i));
    end loop;
    check(seen = "1111", "All channels converted in final sequence");
    report "Test 2: PASS";

    -- Test 3: Reset during conversion clears pending state
    report "Test 3: Reset during conversion";
    start <= '1';
    wait_cycles(clk, 1);
    start <= '0';
    wait_until(clk, valid(0), '1', 200 us, "ADC should convert before reset");
    reset <= '1';
    wait_cycles(clk, 5);
    reset <= '0';
    wait_cycles(clk, 5000);  -- DUT re-runs its 4095-cycle init sequence
    check(valid = "0000", "Valids cleared after reset");
    -- Normal conversion after reset
    seen := (others => '0');
    start <= '1';
    wait_cycles(clk, 1);
    start <= '0';
    wait_until(clk, valid(0), '1', 200 us, "CH0 should convert after reset");
    seen(0) := '1';
    check(seen(0) = '1', "CH0 converted after reset");
    report "Test 3: PASS";

    -- Test 4: sustained requests convert back to back. The model takes
    -- one slot (20 cycles) per conversion when the next command is queued
    -- before the previous one ends, about three when it is not. Every result
    -- must belong to its channel, in order, with none lost.
    report "Test 4: Pipelined throughput";
    adc_model_tagged <= true;
    wait_cycles(clk, 200);
    start <= '1';
    wait_cycles(clk, 400);               -- reach steady state
    n := 0;
    have_seq := false;
    for cycle in 1 to 20 * 400 loop
      wait until rising_edge(clk);
      for ch in 0 to 3 loop
        if valid(ch) = '1' then
          tag := to_integer(unsigned(results(ch * 12 + 11 downto ch * 12 + 8)));
          check(tag = ch, "result on CH" & integer'image(ch) & " came from channel "
                          & integer'image(tag));
          s := to_integer(unsigned(results(ch * 12 + 7 downto ch * 12)));
          if have_seq then
            check(s = (last_seq + 1) mod 256, "result sequence skipped: "
                  & integer'image(last_seq) & " -> " & integer'image(s));
          end if;
          last_seq := s;
          have_seq := true;
          n := n + 1;
        end if;
      end loop;
    end loop;
    start <= '0';
    report "Test 4: " & integer'image(n) & " conversions in 400 slots";
    check(n >= 360, "conversions must run back to back (>= 0.9 per slot), got "
                    & integer'image(n) & " in 400 slots");
    adc_model_tagged <= false;
    report "Test 4: PASS";

    report "=== ALL ADC CONTROLLER TESTS PASSED ===";
    std.env.finish;
    wait;
  end process;

end bench;
