library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.sim_pkg.all;

entity altera_modular_adc_control is
  generic (
    clkdiv                          : integer := 4;
    tsclkdiv                        : integer := 1;
    tsclksel                        : integer := 1;
    hard_pwd                        : integer := 0;
    prescalar                       : integer := 0;
    refsel                          : integer := 1;
    device_partname_fivechar_prefix : string := "10M08";
    is_this_first_or_second_adc     : integer := 1;
    analog_input_pin_mask           : integer := 65791;
    dual_adc_mode                   : integer := 0;
    enable_usr_sim                  : integer := 0;
    reference_voltage_sim           : integer := 65536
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
end altera_modular_adc_control;

architecture sim of altera_modular_adc_control is
  -- Behavioural model of the Intel modular ADC control handshake (the FSM in
  -- altera_modular_adc_control_fsm.v), scaled: one conversion slot of SLOT
  -- clk cycles stands for one ADC core clock (eoc) period.
  --   * The command on the bus is converted; cmd_ready pulses for one cycle
  --     as that conversion ends (PUTRESP).
  --   * Results are delivered one conversion late, in order: the pulse that
  --     acknowledges command N also carries the response of command N-1.
  --   * If cmd_valid is high 2 cycles after the ack (the FSM's PUTRESP_DLY3
  --     check) the next conversion runs in the next slot. Otherwise the FSM
  --     flushes the pending response after one more slot (WAIT_PEND) and a
  --     later command waits a slot (PRE_CONV) before converting in the slot
  --     after: about three slots per sample instead of one.
  constant SLOT : natural := 20;
  signal slot_cnt   : natural range 0 to SLOT - 1 := 0;
  signal conv_active, pre, pend : std_logic := '0';
  signal conv_ch, pend_ch : std_logic_vector(4 downto 0) := (others => '0');
  signal ack_wait   : natural range 0 to 3 := 0;
  signal seq        : unsigned(7 downto 0) := (others => '0');
begin

  sync_valid <= '0';

  process(clk)
    variable slot_end : boolean;
    procedure respond(ch : std_logic_vector(4 downto 0)) is
    begin
      rsp_valid <= '1';
      rsp_sop <= '1';
      rsp_eop <= '1';
      rsp_channel <= ch;
      if adc_model_tagged then
        rsp_data <= ch(3 downto 0) & std_logic_vector(seq);
      else
        rsp_data <= x"AAA";
      end if;
      seq <= seq + 1;
    end procedure;
  begin
    if rising_edge(clk) then
      if rst_n = '0' then
        slot_cnt <= 0;
        conv_active <= '0'; pre <= '0'; pend <= '0';
        ack_wait <= 0;
        cmd_ready <= '0';
        rsp_valid <= '0'; rsp_sop <= '0'; rsp_eop <= '0';
        rsp_data <= (others => '0');
        rsp_channel <= (others => '0');
        seq <= (others => '0');
      else
        cmd_ready <= '0';
        rsp_valid <= '0'; rsp_sop <= '0'; rsp_eop <= '0';
        slot_end := slot_cnt = SLOT - 1;
        if slot_end then
          slot_cnt <= 0;
        else
          slot_cnt <= slot_cnt + 1;
        end if;

        -- PUTRESP_DLY3: back-to-back command -> convert in the next slot
        if ack_wait > 0 then
          if ack_wait = 1 then
            if cmd_valid = '1' then
              conv_active <= '1';
              conv_ch <= cmd_channel;
            end if;
          end if;
          ack_wait <= ack_wait - 1;
        end if;

        if slot_end then
          if conv_active = '1' then
            -- conversion done: ack its command, deliver the previous result
            cmd_ready <= '1';
            if pend = '1' then
              respond(pend_ch);
            end if;
            pend <= '1';
            pend_ch <= conv_ch;
            conv_active <= '0';
            ack_wait <= 2;
          elsif pre = '1' then
            -- PRE_CONV saw its eoc: convert in the next slot
            pre <= '0';
            conv_active <= '1';
            conv_ch <= cmd_channel;
          elsif pend = '1' then
            -- WAIT_PEND: no follow-on command, flush the pending result;
            -- a command waiting by now converts next (PUTRESP_PEND -> GETCMD)
            respond(pend_ch);
            pend <= '0';
            if cmd_valid = '1' then
              conv_active <= '1';
              conv_ch <= cmd_channel;
            end if;
          end if;
        end if;

        -- WAIT -> GETCMD_W -> PRE_CONV for a command arriving while idle
        if conv_active = '0' and pre = '0' and ack_wait = 0 and pend = '0'
           and cmd_valid = '1' and not slot_end then
          pre <= '1';
        end if;
      end if;
    end if;
  end process;

end sim;
