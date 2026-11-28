-- Equivalence check for the area-reduced Generic_Pattern_Trigger.
-- Generic_Pattern_Trigger_ref below is the pre-2026-11-26 implementation
-- (two-mux channel select, up-counting timer with adders and compares),
-- kept verbatim except for its name. The bench drives both with the same
-- random inputs and configurations and requires identical Trigger output
-- on every cycle.
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.NUMERIC_STD.ALL;

-- Protocol-independent sampled pattern trigger.
--
-- Data_Channel_0 is the compact selector for the input bit that is appended
-- on each sample edge. Multi-channel patterns are refined in software after
-- capture; the FPGA provides a selectable coarse trigger channel. The
-- module deliberately runs in the system/sample clock domain: an external
-- clock is detected as an edge on Clock_Channel, which makes the interface
-- safe to use with the already-synchronised capture inputs.
entity Generic_Pattern_Trigger_ref is
  port (
    CLK               : in  std_logic;
    Inputs            : in  std_logic_vector(15 downto 0);
    Prev_Inputs       : in  std_logic_vector(15 downto 0);
    Enable            : in  std_logic;
    Clock_Source      : in  std_logic; -- 0 = internal baud divider, 1 = external edge
    Clock_Edge        : in  std_logic; -- 0 = rising, 1 = falling
    Start_Mode        : in  std_logic; -- 0 = none, 1 = edge on Start_Channel
    Start_Channel     : in  natural range 0 to 15;
    Start_Polarity    : in  std_logic; -- asserted level: 0 = falling, 1 = rising
    Clock_Channel     : in  natural range 0 to 15;
    Data_Channel_0    : in  natural range 0 to 15;
    Baud_Div          : in  natural range 1 to 65535;
    Frame_Width       : in  natural range 1 to 32;
    Match_Value       : in  std_logic_vector(31 downto 0);
    Match_Mask        : in  std_logic_vector(31 downto 0);
    -- Register-compatibility indicator. The host normalizes LSB-first values
    -- into the fixed left-shift compare order before writing the registers.
    Bit_Order         : in  std_logic; -- 0 = LSB first, 1 = MSB first
    Trigger           : out std_logic := '0'
  );
end Generic_Pattern_Trigger_ref;

architecture rtl of Generic_Pattern_Trigger_ref is
  -- The channel selectors are configuration state, but indexing Inputs
  -- directly in the matcher creates a wide mux feeding the frame compare and
  -- timer clear in the same sys_clk cycle. Register the selected lanes first.
  -- This adds one deterministic observation cycle and keeps the trigger
  -- sample order unchanged; it does not decimate or debounce the input.
  signal data_bit_q       : std_logic := '0';
  signal prev_data_bit_q  : std_logic := '0';
  signal clock_bit_q      : std_logic := '0';
  signal prev_clock_bit_q : std_logic := '0';
  signal start_bit_q      : std_logic := '0';
  signal prev_start_bit_q : std_logic := '0';
begin
  process (CLK)
  begin
    if rising_edge(CLK) then
      data_bit_q       <= Inputs(Data_Channel_0);
      prev_data_bit_q  <= Prev_Inputs(Data_Channel_0);
      clock_bit_q      <= Inputs(Clock_Channel);
      prev_clock_bit_q <= Prev_Inputs(Clock_Channel);
      start_bit_q      <= Inputs(Start_Channel);
      prev_start_bit_q <= Prev_Inputs(Start_Channel);
    end if;
  end process;

  process (CLK)
    variable frame       : std_logic_vector(31 downto 0) := (others => '0');
    variable bit_count   : natural range 0 to 32 := 0;
    variable timer       : natural range 0 to 65535 := 0;
    variable sample_edge : boolean;
    variable start_edge  : boolean;
    variable started     : boolean := false;
    variable waiting     : boolean := false;
  begin
    if rising_edge(CLK) then
      Trigger <= '0';

      if Enable = '0' then
        frame := (others => '0');
        bit_count := 0;
        timer := 0;
        started := false;
        waiting := false;
      else
        start_edge := false;
        if Start_Polarity = '1' then
          start_edge := start_bit_q = '1' and prev_start_bit_q = '0';
        else
          start_edge := start_bit_q = '0' and prev_start_bit_q = '1';
        end if;

        if Start_Mode = '1' and not started and start_edge then
          started := true;
          timer := 0;
          waiting := Clock_Source = '0';
        elsif Start_Mode = '0' then
          started := true;
        end if;

        sample_edge := false;
        if Clock_Source = '1' then
          if Clock_Edge = '0' then
            sample_edge := clock_bit_q = '1' and prev_clock_bit_q = '0';
          else
            sample_edge := clock_bit_q = '0' and prev_clock_bit_q = '1';
          end if;
        elsif started then
          -- A start-qualified internal-baud frame begins at the centre of the
          -- start bit, then waits one full bit before sampling data bit 0.
          -- This preserves the UART alignment of the legacy trigger.
          if waiting then
            if Baud_Div < 2 then
              timer := 0;
              waiting := false;
            elsif timer = (Baud_Div / 2) - 1 then
              timer := 0;
              waiting := false;
            else
              timer := timer + 1;
            end if;
          elsif Baud_Div < 2 then
            timer := 0;
            sample_edge := true;
          elsif timer = Baud_Div - 1 then
            timer := 0;
            sample_edge := true;
          else
            timer := timer + 1;
          end if;
        end if;

        if started and sample_edge then
          -- This is intentionally a single-lane coarse matcher. When the
          -- configured pattern has more channels, the host projects it onto
          -- Data_Channel_0 and the backend refines the full capture.
          frame := std_logic_vector(shift_left(unsigned(frame), 1));
          frame(0) := data_bit_q;

          -- The compare register is a fixed left-shifting register. The
          -- The register's MSB-to-LSB order is always the wire order. For
          -- LSB-first protocols the host reverses the configured value/mask
          -- within Frame_Width before writing the registers. The host also
          -- clears bits above Frame_Width; keeping both normalizations out of
          -- this datapath is what keeps the implementation small.
          if bit_count + 1 >= Frame_Width then
            if unsigned((frame xor Match_Value) and Match_Mask) = 0 then
              Trigger <= '1';
            end if;
            frame := (others => '0');
            bit_count := 0;
            -- A start-qualified frame waits for the next start condition;
            -- a free-running matcher continues with the next frame.
            if Start_Mode = '1' then
              started := false;
            end if;
          else
            bit_count := bit_count + 1;
          end if;
        end if;
      end if;
    end if;
  end process;
end rtl;

library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.NUMERIC_STD.ALL;
use IEEE.MATH_REAL.ALL;

entity tb_pattern_trigger_equiv is
end tb_pattern_trigger_equiv;

architecture bench of tb_pattern_trigger_equiv is
  constant T : time := 10 ns;
  constant SCENARIOS : natural := 400;

  signal clk : std_logic := '0';
  signal done : boolean := false;
  signal inputs, prev_inputs : std_logic_vector(15 downto 0) := (others => '0');
  signal enable, clock_source, clock_edge, start_mode, start_pol, bit_order : std_logic := '0';
  signal start_ch, clock_ch, data_ch : natural range 0 to 15 := 0;
  signal baud_div : natural range 1 to 65535 := 1;
  signal frame_width : natural range 1 to 32 := 1;
  signal match_value, match_mask : std_logic_vector(31 downto 0) := (others => '0');
  signal trig_new, trig_ref : std_logic;
  signal mismatches, triggers : natural := 0;
begin
  clk <= not clk after T / 2 when not done;

  -- Prev_Inputs is Inputs one clock earlier, as OLS_Interface drives it.
  process (clk)
  begin
    if rising_edge(clk) then
      prev_inputs <= inputs;
    end if;
  end process;

  dut : entity work.Generic_Pattern_Trigger
    port map (CLK => clk, Inputs => inputs, Prev_Inputs => prev_inputs,
              Enable => enable, Clock_Source => clock_source, Clock_Edge => clock_edge,
              Start_Mode => start_mode, Start_Channel => start_ch, Start_Polarity => start_pol,
              Clock_Channel => clock_ch, Data_Channel_0 => data_ch, Baud_Div => baud_div,
              Frame_Width => frame_width, Match_Value => match_value, Match_Mask => match_mask,
              Bit_Order => bit_order, Trigger => trig_new);

  ref : entity work.Generic_Pattern_Trigger_ref
    port map (CLK => clk, Inputs => inputs, Prev_Inputs => prev_inputs,
              Enable => enable, Clock_Source => clock_source, Clock_Edge => clock_edge,
              Start_Mode => start_mode, Start_Channel => start_ch, Start_Polarity => start_pol,
              Clock_Channel => clock_ch, Data_Channel_0 => data_ch, Baud_Div => baud_div,
              Frame_Width => frame_width, Match_Value => match_value, Match_Mask => match_mask,
              Bit_Order => bit_order, Trigger => trig_ref);

  compare : process (clk)
  begin
    if falling_edge(clk) then
      if trig_new /= trig_ref then
        mismatches <= mismatches + 1;
        report "Trigger mismatch: new=" & std_logic'image(trig_new) &
               " ref=" & std_logic'image(trig_ref) severity error;
      end if;
      if trig_ref = '1' then
        triggers <= triggers + 1;
      end if;
    end if;
  end process;

  stim : process
    variable s1, s2 : positive := 7;
    variable r : real;
    variable run_len, hold : natural;
    impure function rnd(n : natural) return natural is
    begin
      uniform(s1, s2, r);
      return natural(floor(r * real(n)));
    end function;
    impure function rbit return std_logic is
    begin
      if rnd(2) = 1 then return '1'; else return '0'; end if;
    end function;
    variable v : std_logic_vector(31 downto 0);
    variable w : natural;
  begin
    for sc in 1 to SCENARIOS loop
      -- Configure while disabled (the trigger's selectors are static while armed).
      enable <= '0';
      clock_source <= rbit; clock_edge <= rbit; start_mode <= rbit; start_pol <= rbit;
      bit_order <= rbit;
      start_ch <= rnd(4); clock_ch <= rnd(4); data_ch <= rnd(4);
      case rnd(4) is
        when 0 => baud_div <= 1;
        when 1 => baud_div <= 2 + rnd(2);
        when 2 => baud_div <= 4 + rnd(9);
        when others => baud_div <= 1 + rnd(40);
      end case;
      w := 1 + rnd(4);
      frame_width <= w;
      for b in 0 to 31 loop v(b) := rbit; end loop;
      match_value <= v;
      for b in 0 to 31 loop
        if b < w and rnd(4) /= 0 then v(b) := '1'; else v(b) := '0'; end if;
      end loop;
      match_mask <= v;
      for k in 1 to 4 loop wait until rising_edge(clk); end loop;

      enable <= '1';
      run_len := 300 + rnd(900);
      hold := 0;
      for k in 1 to run_len loop
        -- Inputs on lanes 0-3 change every few cycles so edges and frames occur.
        if hold = 0 then
          v(15 downto 0) := inputs;
          v(rnd(4)) := rbit;
          if rnd(3) = 0 then v(rnd(4)) := rbit; end if;
          inputs <= v(15 downto 0);
          hold := rnd(6);
        else
          hold := hold - 1;
        end if;
        wait until rising_edge(clk);
      end loop;
    end loop;
    enable <= '0';
    for k in 1 to 4 loop wait until rising_edge(clk); end loop;

    report "pattern trigger equivalence: " & integer'image(SCENARIOS) & " scenarios, " &
           integer'image(triggers) & " triggers, " & integer'image(mismatches) & " mismatches";
    assert triggers > 100 report "too few triggers for a meaningful comparison" severity failure;
    assert mismatches = 0 report "new trigger differs from the reference" severity failure;
    done <= true;
    std.env.finish;
  end process;
end bench;
