library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;

entity ADC_Controller is
  port (
    sys_clk        : in  std_logic;
    sys_clk_locked : in  std_logic := '1';
    -- Dedicated ADC conversion clock (12 MHz from SDRAM_PLL c3). The MAX10 ADC
    -- hard IP requires a clean PLL clock here at its rated frequency; the
    -- 100 MHz sys_clk violates the adcblock minimum-pulse-width spec.
    adc_clk        : in  std_logic := '0';
    adc_clk_locked : in  std_logic := '1';
    reset          : in  std_logic := '0';
    ch0_sel        : in  natural range 0 to 31 := 0;
    ch0_start      : in  std_logic := '0';
    ch0_result     : out std_logic_vector(11 downto 0) := (others => '0');
    ch0_valid      : out std_logic := '0';
    ch1_sel        : in  natural range 0 to 31 := 1;
    ch1_start      : in  std_logic := '0';
    ch1_result     : out std_logic_vector(11 downto 0) := (others => '0');
    ch1_valid      : out std_logic := '0';
    -- Channels 2 and 3 extend the round-robin to 4 analog inputs for the
    -- bit-packing capture pipeline. They default off/unconnected so existing
    -- 2-channel instantiations are unaffected. NOTE: ch2_sel/ch3_sel must name
    -- analog pins that are enabled in analog_input_pin_mask below, and those
    -- board pins must be wired -- otherwise these channels return no valid ADC.
    ch2_sel        : in  natural range 0 to 31 := 2;
    ch2_start      : in  std_logic := '0';
    ch2_result     : out std_logic_vector(11 downto 0) := (others => '0');
    ch2_valid      : out std_logic := '0';
    ch3_sel        : in  natural range 0 to 31 := 3;
    ch3_start      : in  std_logic := '0';
    ch3_result     : out std_logic_vector(11 downto 0) := (others => '0');
    ch3_valid      : out std_logic := '0'
  );
end ADC_Controller;

architecture rtl of ADC_Controller is

  -- ADC control core interface
  signal cmd_valid     : std_logic := '0';
  signal cmd_channel   : std_logic_vector(4 downto 0) := (others => '0');
  signal cmd_sop       : std_logic := '0';
  signal cmd_eop       : std_logic := '0';
  signal cmd_ready     : std_logic := '0';
  signal rsp_valid     : std_logic := '0';
  signal rsp_data      : std_logic_vector(11 downto 0) := (others => '0');

  type state_t is (INIT, IDLE, ISSUE);
  signal state : state_t := INIT;
  signal init_cnt : natural range 0 to 4095 := 0;
  -- Channels still to issue in the current sweep, and start requests that
  -- arrived since it began (served by the next sweep, back to back).
  signal ch_req    : std_logic_vector(3 downto 0) := "0000";
  signal start_pend : std_logic_vector(3 downto 0) := "0000";
  signal ch_index  : natural range 0 to 3 := 0;
  -- Channel indices of accepted commands whose results are still to come,
  -- oldest first. The control core returns results in command order, one
  -- conversion late, so at most two are outstanding; four entries is slack.
  type idx_arr is array(0 to 3) of natural range 0 to 3;
  signal q_idx : idx_arr := (others => 0);
  signal q_cnt : natural range 0 to 4 := 0;

  -- Per-channel state as 4-wide arrays so the round-robin is index-driven.
  type   result_arr is array(0 to 3) of std_logic_vector(11 downto 0);
  type   sel_arr_t  is array(0 to 3) of natural range 0 to 31;
  signal ch_r      : result_arr := (others => (others => '0'));
  signal ch_valid_i : std_logic_vector(3 downto 0) := (others => '0');
  signal sel_arr   : sel_arr_t;
  signal start_v   : std_logic_vector(3 downto 0);

  -- Lowest requested channel index in mask (0 when none is requested).
  function first_ch(mask : std_logic_vector(3 downto 0)) return natural is
  begin
    for i in 0 to 3 loop
      if mask(i) = '1' then
        return i;
      end if;
    end loop;
    return 0;
  end function;

  component altera_modular_adc_control is
    generic (
      clkdiv                          : integer;
      tsclkdiv                        : integer;
      tsclksel                        : integer;
      hard_pwd                        : integer;
      prescalar                       : integer;
      refsel                          : integer;
      device_partname_fivechar_prefix : string;
      is_this_first_or_second_adc     : integer;
      analog_input_pin_mask           : integer;
      dual_adc_mode                   : integer;
      enable_usr_sim                  : integer;
      reference_voltage_sim           : integer
    );
    port (
      clk               : in  std_logic;
      rst_n             : in  std_logic;
      cmd_valid         : in  std_logic;
      cmd_channel       : in  std_logic_vector(4 downto 0);
      cmd_sop           : in  std_logic;
      cmd_eop           : in  std_logic;
      cmd_ready         : out std_logic;
      rsp_valid         : out std_logic;
      rsp_channel       : out std_logic_vector(4 downto 0);
      rsp_data          : out std_logic_vector(11 downto 0);
      rsp_sop           : out std_logic;
      rsp_eop           : out std_logic;
      clk_in_pll_c0     : in  std_logic;
      clk_in_pll_locked : in  std_logic;
      sync_valid        : out std_logic;
      sync_ready        : in  std_logic
    );
  end component;

begin

  adc_control : altera_modular_adc_control
    generic map (
      -- 2 = divide by 10: the 9.92 MHz PLL c3 clock gives a 992 kHz ADC core
      -- clock, one conversion per period (the IP's 1 MS/s setting with a
      -- 10 MHz input). It was 4 (divide by 40) with an 11.93 MHz clock:
      -- 298 kHz, and a third of that through the old unpipelined issue.
      clkdiv                          => 2,
      tsclkdiv                        => 1,
      tsclksel                        => 1,
      hard_pwd                        => 0,
      prescalar                       => 0,
      refsel                          => 1,
      device_partname_fivechar_prefix => "10M08",
      is_this_first_or_second_adc     => 1,
      analog_input_pin_mask           => 65791,
      dual_adc_mode                   => 0,
      enable_usr_sim                  => 0,
      reference_voltage_sim           => 65536
    )
    port map (
      clk               => sys_clk,
      rst_n             => not reset,
      cmd_valid         => cmd_valid,
      cmd_channel       => cmd_channel,
      cmd_sop           => cmd_sop,
      cmd_eop           => cmd_eop,
      cmd_ready         => cmd_ready,
      rsp_valid         => rsp_valid,
      rsp_channel       => open,
      rsp_data          => rsp_data,
      rsp_sop           => open,
      rsp_eop           => open,
      clk_in_pll_c0     => adc_clk,
      clk_in_pll_locked => adc_clk_locked,
      sync_valid        => open,
      sync_ready        => '0'
    );

  -- Pack the per-channel select/start inputs into index-addressable vectors.
  sel_arr <= (0 => ch0_sel, 1 => ch1_sel, 2 => ch2_sel, 3 => ch3_sel);
  start_v <= ch3_start & ch2_start & ch1_start & ch0_start;

  -- Pipelined command issue. The modular ADC control core converts the
  -- command on the bus and pulses cmd_ready as that conversion ends; it
  -- returns each result one conversion late. When the next command is
  -- already on the bus at that pulse the core converts it in the next ADC
  -- clock period; when it is not, the core flushes the pending result and
  -- waits two more periods for a new command (WAIT_PEND, then PRE_CONV), so
  -- issuing one command and waiting for its result before the next ran at a
  -- third of the ADC's rate. cmd_valid therefore stays high, and the next
  -- channel is placed on the bus the cycle after each acceptance, while a
  -- sweep is in progress or another start request is waiting; results are
  -- matched to channels through the in-order queue q_idx.
  process(sys_clk)
    variable remaining : std_logic_vector(3 downto 0);
    variable cnt       : natural range 0 to 4;
    variable idx       : natural range 0 to 3;
  begin
    if rising_edge(sys_clk) then
      if reset = '1' then
        state <= INIT;
        init_cnt <= 0;
        cmd_valid <= '0';
        cmd_sop <= '0';
        cmd_eop <= '0';
        ch_req <= (others => '0');
        start_pend <= (others => '0');
        q_cnt <= 0;
        ch_r <= (others => (others => '0'));
        ch_valid_i <= (others => '0');
      else
        ch_valid_i <= (others => '0');
        cnt := q_cnt;

        -- Result for the oldest accepted command.
        if rsp_valid = '1' and cnt > 0 then
          ch_r(q_idx(0))       <= rsp_data;
          ch_valid_i(q_idx(0)) <= '1';
          q_idx(0 to 2) <= q_idx(1 to 3);
          cnt := cnt - 1;
        end if;

        start_pend <= start_pend or start_v;

        case state is

          when INIT =>
            start_pend <= (others => '0');
            if init_cnt < 4095 then
              init_cnt <= init_cnt + 1;
            else
              state <= IDLE;
            end if;

          when IDLE =>
            if (start_pend or start_v) /= "0000" then
              -- Begin a sweep: put its first requested channel on the bus.
              idx := first_ch(start_pend or start_v);
              ch_req <= (start_pend or start_v);
              ch_req(idx) <= '0';
              start_pend <= (others => '0');
              ch_index <= idx;
              -- Bit 4 is held at 0: the board's inputs are channels 0-8, and
              -- channels 17 (temperature sensor) and 31 (recalibrate) are
              -- never requested. A constant bit 4 lets synthesis remove the
              -- Altera FSM's temperature-averaging and recalibration logic.
              cmd_channel <= '0' & std_logic_vector(to_unsigned(sel_arr(idx) mod 16, 4));
              cmd_valid <= '1';
              cmd_sop <= '1';
              cmd_eop <= '1';
              state <= ISSUE;
            end if;

          when ISSUE =>
            if cmd_ready = '1' then
              -- The command on the bus was accepted: queue its channel and
              -- put the next one up at once.
              -- (cnt already counts this cycle's pop, and this assignment
              -- follows the shift, so it lands on the new tail.)
              if cnt < 4 then
                q_idx(cnt) <= ch_index;
                cnt := cnt + 1;
              end if;
              remaining := ch_req;
              if remaining = "0000" then
                -- Sweep done: start the next one now if requested.
                remaining := start_pend or start_v;
                start_pend <= (others => '0');
              end if;
              if remaining /= "0000" then
                idx := first_ch(remaining);
                ch_req <= remaining;
                ch_req(idx) <= '0';
                ch_index <= idx;
                cmd_channel <= '0' & std_logic_vector(to_unsigned(sel_arr(idx) mod 16, 4));
              else
                cmd_valid <= '0';
                cmd_sop <= '0';
                cmd_eop <= '0';
                state <= IDLE;
              end if;
            end if;

        end case;
        q_cnt <= cnt;
      end if;
    end if;
  end process;

  ch0_result <= ch_r(0);  ch0_valid <= ch_valid_i(0);
  ch1_result <= ch_r(1);  ch1_valid <= ch_valid_i(1);
  ch2_result <= ch_r(2);  ch2_valid <= ch_valid_i(2);
  ch3_result <= ch_r(3);  ch3_valid <= ch_valid_i(3);

end rtl;
