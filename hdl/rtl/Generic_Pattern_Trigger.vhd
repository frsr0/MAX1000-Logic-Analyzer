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
entity Generic_Pattern_Trigger is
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
end Generic_Pattern_Trigger;

architecture rtl of Generic_Pattern_Trigger is
  -- The channel selectors are configuration state, but indexing Inputs
  -- directly in the matcher creates a wide mux feeding the frame compare and
  -- timer clear in the same sys_clk cycle. Register the selected lanes first.
  -- This adds one deterministic observation cycle and keeps the trigger
  -- sample order unchanged; it does not decimate or debounce the input.
  signal data_bit_q       : std_logic := '0';
  signal clock_bit_q      : std_logic := '0';
  signal prev_clock_bit_q : std_logic := '0';
  signal start_bit_q      : std_logic := '0';
  signal prev_start_bit_q : std_logic := '0';
begin
  -- Prev_Inputs is Inputs one sys_clk earlier, so the previous selected bit
  -- is the selected bit's own one-cycle delay: one 16:1 mux per lane instead
  -- of two (the selectors are static while a capture is armed).
  -- Prev_Inputs is kept as a port for the caller's register map.
  process (CLK)
  begin
    if rising_edge(CLK) then
      data_bit_q       <= Inputs(Data_Channel_0);
      clock_bit_q      <= Inputs(Clock_Channel);
      prev_clock_bit_q <= clock_bit_q;
      start_bit_q      <= Inputs(Start_Channel);
      prev_start_bit_q <= start_bit_q;
    end if;
  end process;

  process (CLK)
    variable frame       : std_logic_vector(31 downto 0) := (others => '0');
    variable bit_count   : natural range 0 to 32 := 0;
    -- Down-counter that fires at 1 and reloads: no Baud_Div-1 or
    -- Baud_Div/2-1 adders and no 16-bit equality compares. Holding
    -- Baud_Div while disabled keeps the first free-running sample
    -- Baud_Div cycles after enable, as before.
    variable timer       : natural range 0 to 65535 := 1;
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
        timer := Baud_Div;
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
          -- Half a bit to the start-bit centre, at least one cycle.
          if Baud_Div < 2 then
            timer := 1;
          else
            timer := Baud_Div / 2;
          end if;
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
          if timer <= 1 then
            timer := Baud_Div;
            if waiting then
              waiting := false;
            else
              sample_edge := true;
            end if;
          else
            timer := timer - 1;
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
