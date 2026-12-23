  
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;
library lpm;
use lpm.lpm_components.all;
use work.spi_protocol_pkg.all; 


ENTITY OLS_Interface IS
  GENERIC (
      CLK_Frequency   :   INTEGER     := 12000000;    
      SAMPLE_CLK_HZ  :   INTEGER     := 200_000_000;
    Max_Samples     :   NATURAL     := 25000;
    -- Level trigger compares Inputs_Fast in FAST_CLK (level_match_cdc)
    -- instead of the per-bit-synchronised sys_clk Inputs word.
    FAST_LEVEL_MATCH :  BOOLEAN     := false

  );
PORT (
  CLK : IN STD_LOGIC;
  FAST_CLK : IN STD_LOGIC := '0';
  -- Ordered live capture tap. The source is written in FAST_CLK and is
  -- consumed directly by CMD_START_LIVE_STREAM; it is intentionally separate
  -- from the SDRAM response FIFO.
  Live_Stream_Data  : IN STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  Live_Stream_Valid : IN STD_LOGIC := '0';
  SPI_CS       : IN  STD_LOGIC := '1';
  SPI_SCK      : IN  STD_LOGIC := '0';
  SPI_MOSI     : IN  STD_LOGIC := '0';
  SPI_MISO     : OUT STD_LOGIC := 'Z';
  Interface_Mode : OUT STD_LOGIC := '1';
  Inputs       : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  -- The same pins as one coherent FAST_CLK word (capture_data_fast).
  Inputs_Fast  : IN  STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  Rate_Div     : BUFFER NATURAL range 1 to 500000000 := 12; 
  Rate_Tog     : OUT STD_LOGIC := '0';  -- toggles after Rate_Div took a write
  Samples      : BUFFER NATURAL range 1 to Max_Samples   := Max_Samples;  
  Start_Offset : BUFFER NATURAL range 0 to Max_Samples   := 0;  
  Run          : BUFFER STD_LOGIC := '0'; 
  Full         : IN  STD_LOGIC := '0'; 
  Index_Hold   : OUT STD_LOGIC := '0';
  Address      : BUFFER NATURAL range 0 to Max_Samples-1 := 0;
  Outputs      : IN STD_LOGIC_VECTOR(31 downto 0);
  Gen_Load_Byte : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  Gen_Load_We   : OUT STD_LOGIC := '0';
  Gen_Start     : OUT STD_LOGIC := '0';
  Gen_Baud_Div  : OUT STD_LOGIC_VECTOR(23 downto 0) := (others => '0');
  Gen_Busy      : IN  STD_LOGIC := '0';
  Gen_Fifo_Count : IN STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  Gen_Proto     : OUT STD_LOGIC;
    Gen_TX_Pin    : OUT NATURAL range 0 to 31 := 0;
    Gen_SCL_Pin   : OUT NATURAL range 0 to 31 := 0;
    Gen_DE_Pin    : OUT NATURAL range 0 to 31 := 0;
    Gen_DE_Enable : OUT STD_LOGIC := '0';
    Gen_CS_Pin    : OUT NATURAL range 0 to 31 := 0;
    Gen_CS_Enable : OUT STD_LOGIC := '0';
    Gen_MISO_Pin  : OUT NATURAL range 0 to 31 := 0;
    Gen_MISO_Enable : OUT STD_LOGIC := '0';
   Gen_Clear      : OUT STD_LOGIC := '0';
   Gen_I2C_Rd_Len : OUT NATURAL range 0 to 255 := 0;
   Gen_I2C_Dev_R  : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    Gen_I2C_Test   : OUT STD_LOGIC := '0';
    Gen_SPI_Test   : OUT STD_LOGIC := '0';
    Gen_Repeat     : OUT STD_LOGIC := '0';
    Gen_Finish     : OUT STD_LOGIC := '0';
    Gen_RS485_Pair : OUT STD_LOGIC := '0';
    Gen_Accel_Attach : OUT STD_LOGIC := '0';
     Armed          : OUT STD_LOGIC := '0';
      Fast_Mode      : OUT STD_LOGIC := '0';
      Continuous_Mode : OUT STD_LOGIC := '0';
      Narrow_Enable   : OUT STD_LOGIC := '0';
      Narrow_Channel  : OUT NATURAL range 0 to 15 := 0;
      Narrow_Width    : OUT NATURAL range 0 to 3 := 0;
      Analog_Enable   : OUT STD_LOGIC := '0';
      Analog_Only     : OUT STD_LOGIC := '0';
      Analog_Profile  : OUT STD_LOGIC_VECTOR(1 downto 0) := (others => '0');
      Analog_Channel  : OUT NATURAL range 0 to 31 := 1;
      -- Parallel bit-packing capture mode select (REG_FLAGS bit 20). When set,
      -- the mso_capture front end drives the SDRAM write FIFO instead of the
      -- 128-bit Analog_Frame path.
      Packed_Mode     : OUT STD_LOGIC := '0';
      -- REG_FLAGS bit 23: packed capture carries analog blocks only (no
      -- digital RLE packets), for four-channel analog streaming.
      Packed_Analog_Only : OUT STD_LOGIC := '0';
      -- REG_FLAGS bit 7: packed capture sweeps two analog lanes (A, B, A, B)
      -- instead of four; REG_FLAGS bits 9:8 and 11:10 name lanes A and B.
      Packed_Pair : OUT STD_LOGIC := '0';
      -- REG_FLAGS bits 31:24: keep one ADC frame in every (value + 1).
      Analog_Decimation : OUT NATURAL range 0 to 255 := 0;
       Buffer_Full     : IN  STD_LOGIC_VECTOR(2 downto 0) := (others => '0');
       Buffer_Ack      : OUT STD_LOGIC_VECTOR(2 downto 0) := (others => '0');
        Pin_Map_Write   : OUT STD_LOGIC := '0';
        Pin_Map_Channel : OUT NATURAL range 0 to 15 := 0;
        Pin_Map_Pin     : OUT NATURAL range 0 to 31 := 0;
         Gen_Capture_Tx_Channel  : OUT NATURAL range 0 to 15 := 0;
         Gen_Capture_Scl_Channel : OUT NATURAL range 0 to 15 := 1;
         Gen_Capture_CS_Channel  : OUT NATURAL range 0 to 15 := 0;
         Gen_Capture_CS_Enable   : OUT STD_LOGIC := '0';
         Gen_Capture_MISO_Channel : OUT NATURAL range 0 to 15 := 1;
         Gen_Capture_MISO_Enable  : OUT STD_LOGIC := '0';
         Gen_Capture_Active : OUT STD_LOGIC := '0';
         Gen_Start_Ack      : IN  STD_LOGIC := '0';
         Gen_Start_Reject   : IN  STD_LOGIC := '0';
         Gen_Done_Pulse     : IN  STD_LOGIC := '0';
         Gen_RX_Data      : IN  STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
         Gen_RX_Used      : IN  STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
         Gen_RX_Re        : OUT STD_LOGIC := '0';
         -- Block readout (CMD_READ_CAPTURE) via the FLA response FIFO. Replaces
         -- the fixed-latency Address/Outputs latch and its prime/drain hack.
         Blk_Rd_Req_Tog : OUT STD_LOGIC := '0';
         -- Toggles when a CS rise ends a raw SDRAM stream: the FLA stops the
         -- readout so no words of the abandoned request reach the FIFO later.
         Blk_Rd_Cancel_Tog : OUT STD_LOGIC := '0';
         Blk_Rd_Base    : OUT NATURAL range 0 to Max_Samples := 0;
         Blk_Rd_Count   : OUT NATURAL range 0 to Max_Samples := 0;
         -- Auto-renew block read (pass-through to FLA, controlled by dispatch)
         Auto_Renew     : OUT STD_LOGIC := '0';
         Rd_Fifo_Q      : IN  STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
         Rd_Fifo_Empty  : IN  STD_LOGIC := '1';
         Rd_Fifo_RdReq  : OUT STD_LOGIC := '0';
         Producer_Index : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Oldest_Index   : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Newest_Index   : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Overrun_Count  : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Pump_Valid_Cycles   : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Pump_Ready_Cycles   : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Pump_Accept_Cycles  : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Pump_Stall_Cycles   : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Pump_NoData_Cycles  : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
         Pump_Overflow_Count : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0')

);
END OLS_Interface;

ARCHITECTURE BEHAVIORAL OF OLS_Interface IS

  SIGNAL Run_OLS  : STD_LOGIC := '0';
  SIGNAL Trigger_Mask   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL Trigger_Values : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pattern_ctrl    : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pattern_channels : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pattern_value   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pattern_mask    : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pattern_baud    : NATURAL range 1 to 65535 := 1;
  SIGNAL pattern_width   : NATURAL range 1 to 32 := 8;
  SIGNAL pattern_trigger : STD_LOGIC := '0';
  SIGNAL inputs_prev    : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL level_match_fast : STD_LOGIC := '0';  -- sys_clk, from level_match_cdc
  SIGNAL level_match      : STD_LOGIC := '0';
  SIGNAL Divider : NATURAL range 0 to 16777215 := 0;
  SIGNAL divider_wr_q, divider_wr_q2, rate_tog_i : STD_LOGIC := '0';
  -- Count registers only ever need to represent values up to 2*Max_Samples-1
  -- (larger writes saturate); a constrained range keeps them ~23 bits wide
  -- instead of 31 and shrinks the compare/subtract logic below.
  CONSTANT COUNT_MAX : NATURAL := 2*Max_Samples - 1;
  SIGNAL Read_Count  : NATURAL range 0 to COUNT_MAX := 0;
  SIGNAL Delay_Count : NATURAL range 0 to COUNT_MAX := 0;
  SIGNAL analog_enable_i  : STD_LOGIC := '0';
  SIGNAL analog_only_i    : STD_LOGIC := '0';
  SIGNAL analog_profile_i : STD_LOGIC_VECTOR(1 downto 0) := (others => '0');
  SIGNAL analog_channel_i : NATURAL range 0 to 31 := 1;
  SIGNAL packed_mode_i    : STD_LOGIC := '0';
  SIGNAL packed_analog_only_i : STD_LOGIC := '0';
  SIGNAL packed_pair_i : STD_LOGIC := '0';
  SIGNAL analog_decimation_i : NATURAL range 0 to 255 := 0;
  SIGNAL SPI_RX_Valid     : STD_LOGIC := '0';
  SIGNAL SPI_RX_Data      : STD_LOGIC_VECTOR (8-1 DOWNTO 0) := (others => '0');
  -- SPI mode only: directly use SPI signals (no UART muxing)
  -- Generator FIFO depth (matches Signal_Gen.vhd generic)
  constant GEN_FIFO_DEPTH : natural := 256;


  SIGNAL gen_start_cnt : NATURAL range 0 to 63 := 0;
  SIGNAL gen_start_req : STD_LOGIC := '0';
  SIGNAL gen_busy_d    : STD_LOGIC := '0';
  SIGNAL gen_load_cnt  : NATURAL range 0 to 63 := 0;
  SIGNAL gen_load_events : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL gen_reg_load_req  : STD_LOGIC := '0';
  SIGNAL gen_reg_load_byte : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL disp_gen_load_d   : STD_LOGIC := '0';
  SIGNAL gen_reg_load_req_d : STD_LOGIC := '0';
   SIGNAL gen_tx_pin_int  : NATURAL range 0 to 31 := 3;
   SIGNAL gen_scl_pin_int : NATURAL range 0 to 31 := 1;  -- default=1 (CH0 is test counter, can't use 0)
  SIGNAL gen_de_pin_int   : NATURAL range 0 to 31 := 0;
  SIGNAL gen_de_enable_int : STD_LOGIC := '0';
  SIGNAL gen_cs_pin_int   : NATURAL range 0 to 31 := 0;
  SIGNAL gen_cs_enable_int : STD_LOGIC := '0';
  SIGNAL gen_miso_pin_int : NATURAL range 0 to 31 := 0;
  SIGNAL gen_miso_enable_int : STD_LOGIC := '0';
  SIGNAL gen_i2c_rd_len_int : NATURAL range 0 to 255 := 0;
  SIGNAL gen_i2c_dev_r_int  : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
   SIGNAL gen_i2c_test_int   : STD_LOGIC := '0';
   SIGNAL gen_spi_test_int   : STD_LOGIC := '0';
  SIGNAL gen_repeat_int     : STD_LOGIC := '0';
  SIGNAL gen_finish_int     : STD_LOGIC := '0';
   SIGNAL gen_rs485_pair_int : STD_LOGIC := '0';
   SIGNAL gen_accel_attach_int : STD_LOGIC := '0';
  SIGNAL compress_mode_i    : STD_LOGIC_VECTOR(1 downto 0) := "00";
   SIGNAL gen_proto_int      : STD_LOGIC := '0';
   SIGNAL gen_baud_div_int   : STD_LOGIC_VECTOR(23 downto 0) := (others => '0');
  SIGNAL fast_mode_i        : STD_LOGIC := '0';
  SIGNAL continuous_mode_i   : STD_LOGIC := '0';
  SIGNAL narrow_enable_i     : STD_LOGIC := '0';
  SIGNAL narrow_channel_i    : NATURAL range 0 to 15 := 0;
  SIGNAL narrow_width_i      : NATURAL range 0 to 3 := 0;
  SIGNAL spi_preamble        : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL spi_preamble_r      : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL spi_tx_ready_i      : STD_LOGIC := '0';

  -- Direct live waveform FIFO: FAST_CLK capture tap -> CLK/SPI dispatcher.
  -- This is an elastic CDC queue, not capture history. The live producer is
  -- backpressured by the stream-session contract and the host drains four
  -- packed samples per SPI byte, so a multi-tens-of-thousands entry history
  -- queue only hides a stalled consumer and consumes scarce MAX10 resources.
  -- Keep a bounded 8K-entry cushion (~4 ms at 2 MS/s) for clock-domain and
  -- USB scheduling jitter; an actual sustained consumer stall is reported as
  -- an overrun instead of silently replaying stale waveform history.
  CONSTANT LIVE_FIFO_DEPTH : NATURAL := 8192;
  CONSTANT LIVE_FIFO_WIDTHU : NATURAL := 13;
  -- The live LIS decoder consumes only CH13/CH14 (SDA/SCL). Store those two
  -- bits directly in the CDC FIFO; the read-side serializer restores them to
  -- the normal capture-word positions, so the host waveform contract remains
  -- unchanged while the FIFO can be much deeper on this resource-constrained
  -- MAX10 device.
  SIGNAL live_fifo_q       : STD_LOGIC_VECTOR(1 downto 0) := (others => '0');
  SIGNAL live_fifo_empty   : STD_LOGIC := '1';
  SIGNAL live_fifo_full    : STD_LOGIC := '0';
  SIGNAL live_fifo_wrreq   : STD_LOGIC := '0';
  -- Registered almost-full (wrusedw >= DEPTH-8). overflow_checking is OFF, so
  -- the FIFO does NOT reject writes at full; writing past full wraps the
  -- pointers and corrupts the queue. The 8-word margin covers the two
  -- register stages between wrusedw and wrreq.
  SIGNAL live_fifo_wrusedw : STD_LOGIC_VECTOR(LIVE_FIFO_WIDTHU-1 downto 0) := (others => '0');
  SIGNAL live_fifo_afull   : STD_LOGIC := '0';
  SIGNAL live_fifo_rdreq   : STD_LOGIC := '0';
  SIGNAL live_fifo_rdusedw : STD_LOGIC_VECTOR(LIVE_FIFO_WIDTHU-1 downto 0) := (others => '0');
  SIGNAL live_stream_arm   : STD_LOGIC := '0';
  SIGNAL live_stream_arm_s1 : STD_LOGIC := '0';
  SIGNAL live_stream_arm_s2 : STD_LOGIC := '0';
  SIGNAL live_fifo_overflow : STD_LOGIC := '0';
  SIGNAL live_fifo_overflow_s1 : STD_LOGIC := '0';
  SIGNAL live_fifo_overflow_s2 : STD_LOGIC := '0';

  SIGNAL ch_mode             : STD_LOGIC := '0';  -- 0=8ch/500k, 1=4ch/4M
  SIGNAL gen_capture_tx_channel_i  : NATURAL range 0 to 15 := 0;
  SIGNAL gen_capture_scl_channel_i : NATURAL range 0 to 15 := 1;
  SIGNAL gen_capture_cs_channel_i  : NATURAL range 0 to 15 := 0;
  SIGNAL gen_capture_cs_enable_i   : STD_LOGIC := '0';
  SIGNAL gen_capture_miso_channel_i : NATURAL range 0 to 15 := 1;
  SIGNAL gen_capture_miso_enable_i  : STD_LOGIC := '0';
  SIGNAL gen_capture_active_i  : STD_LOGIC := '0';
  SIGNAL gen_capture_done_i    : STD_LOGIC := '0';
  SIGNAL gen_capture_error_i   : STD_LOGIC := '0';
  SIGNAL gen_start_pulse     : STD_LOGIC := '0';
  SIGNAL gen_capture_guard   : NATURAL range 0 to 255 := 0;
  SIGNAL gen_capture_start   : STD_LOGIC := '0';
  type gen_cap_state_t is (GENCAP_IDLE, GENCAP_LOOPBACK_ON, GENCAP_ARM, GENCAP_GUARD, GENCAP_WAIT_BUSY, GENCAP_RUNNING, GENCAP_RUNNING_REPEAT, GENCAP_WAIT_FULL, GENCAP_DONE, GENCAP_ERROR);
  SIGNAL gen_cap_state : gen_cap_state_t := GENCAP_IDLE;
  -- Watchdog for a generator that never finishes: 12,500,000 wd_tick ticks
  -- (x16 = 200,000,000 CLK cycles = 2 s at 100 MHz). A running burst is ended
  -- by Gen_Busy falling (or by the capture filling), not by a fixed duration,
  -- so this only bounds a stuck generator. The phase offset of the shared tick
  -- bounds the real timeout at 2 s + at most 160 ns.
  CONSTANT GEN_CAPTURE_WATCHDOG : NATURAL := 12_500_000;

  -- Synthesis preserve: prevent Quartus from optimizing away gen start chain
  attribute preserve : boolean;
  attribute preserve of gen_start_cnt : signal is true;
  attribute preserve of gen_load_cnt : signal is true;
  attribute preserve of gen_start_req : signal is true;

  -- SPI packet protocol signals (streaming architecture — no wide payload buses)
  SIGNAL spi_cs_rise      : STD_LOGIC := '0';
  SIGNAL pkt_cmd_active       : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL pkt_seq              : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL pkt_payload_len      : NATURAL range 0 to MAX_RX_PAYLOAD_BYTES := 0;
  SIGNAL pkt_payload_byte     : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL pkt_payload_valid    : STD_LOGIC := '0';
  SIGNAL pkt_ok               : STD_LOGIC := '0';
  SIGNAL pkt_in_packet        : STD_LOGIC := '0';
  -- CLK-domain hold request for the FLA index snapshot (see Index_Hold).
  SIGNAL index_hold_r         : STD_LOGIC := '0';
  -- Two-flop synchroniser for Full (FLA pclk domain -> CLK domain).
  SIGNAL full_s1              : STD_LOGIC := '0';
  SIGNAL full_sync            : STD_LOGIC := '0';
  ATTRIBUTE altera_attribute : string;
  ATTRIBUTE altera_attribute OF full_s1   : SIGNAL IS "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF";
  ATTRIBUTE altera_attribute OF full_sync : SIGNAL IS "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF";
  SIGNAL pkt_err              : STD_LOGIC := '0';
  -- First 8 payload bytes captured for quick dispatch access
  TYPE payload_header_t IS ARRAY(0 TO 7) OF STD_LOGIC_VECTOR(7 DOWNTO 0);
  SIGNAL rx_payload_header    : payload_header_t := (others => (others => '0'));
  SIGNAL rx_header_idx        : NATURAL range 0 TO 8 := 0;
  SIGNAL rx_header_len        : NATURAL range 0 TO MAX_RX_PAYLOAD_BYTES := 0;
  -- TX streaming interface
  SIGNAL pkt_tx_byte          : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL pkt_tx_done          : STD_LOGIC := '0';
  SIGNAL pkt_tx_payload_ready : STD_LOGIC := '0';
  SIGNAL raw_stream_tx_byte   : STD_LOGIC_VECTOR(7 downto 0) := x"FF";
  SIGNAL raw_stream_tx_sel    : STD_LOGIC := '0';
  SIGNAL disp_tx_build        : STD_LOGIC := '0';
  SIGNAL disp_tx_status       : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL disp_tx_len          : NATURAL range 0 to MAX_TX_PAYLOAD_BYTES := 0;
  SIGNAL disp_tx_seq          : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL disp_tx_payload_in   : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL disp_tx_payload_vld  : STD_LOGIC := '0';
  SIGNAL disp_arm             : STD_LOGIC := '0';
  SIGNAL disp_gen_arm         : STD_LOGIC := '0';
  SIGNAL disp_abort           : STD_LOGIC := '0';
  SIGNAL disp_reg_write       : STD_LOGIC := '0';
  SIGNAL disp_reg_addr        : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL disp_reg_wdata       : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL disp_gen_start       : STD_LOGIC := '0';
  SIGNAL disp_gen_load    : STD_LOGIC := '0';
  SIGNAL disp_gen_data    : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL disp_gen_stop       : STD_LOGIC := '0';
  SIGNAL block_rd_pending     : STD_LOGIC := '0';
  SIGNAL block_rd_ack         : STD_LOGIC := '0';
  -- 23-bit BYTE address = 22-bit sample index: the whole 4,194,304-sample
  -- SDRAM. (A 16-bit address here made every read beyond sample 32,767 alias
  -- back onto the first 32,768 samples.)
  SIGNAL block_rd_addr        : STD_LOGIC_VECTOR(22 downto 0) := (others => '0');
  SIGNAL block_rd_issue_req   : STD_LOGIC := '0';
  SIGNAL block_rd_issue_addr  : STD_LOGIC_VECTOR(22 downto 0) := (others => '0');
  SIGNAL block_rd_release     : STD_LOGIC := '0';
  SIGNAL block_rd_state       : NATURAL range 0 to 8 := 0;
  -- Watchdog kill: forces the block-read FSM back to idle when the dispatch
  -- gives up on a stalled block read (e.g. a read issued during continuous
  -- capture, where rd_mode is false so the FLA never streams and the response
  -- FIFO never fills). Without this the dispatch hangs in WAIT_BLOCK forever
  -- and every later command is ignored (the unrecoverable continuous wedge).
  SIGNAL block_rd_kill        : STD_LOGIC := '0';
  -- Each 1024-byte read block holds one sample per 16-bit block_buf entry, so
  -- one block carries 512 samples on the wire as contiguous 16-bit
  -- little-endian words.
  CONSTANT BLOCK_SAMPLES      : INTEGER := 512;
  -- Block readout now streams the 512 samples through the FLA response FIFO
  -- (a true CLK<->pclk CDC), so there is no fixed-latency latch to warm and the
  -- old prime/drain read-ahead/read-behind padding has been removed.
  SIGNAL block_rd_j           : INTEGER range 0 to BLOCK_SAMPLES := 0;
  SIGNAL capture_seq          : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL done_latched         : STD_LOGIC := '0';
  SIGNAL done_suppressed      : STD_LOGIC := '0';
  SIGNAL disp_ack_done        : STD_LOGIC := '0';
  SIGNAL raw_blk_rd_count_cfg : NATURAL range 0 to 16384 := 0;
  SIGNAL raw_stream_req_active : STD_LOGIC := '0';
  SIGNAL raw_stream_comp_mode : STD_LOGIC := '0';
  SIGNAL raw_blk_req_fire     : STD_LOGIC := '0';
  SIGNAL block_fifo_rdreq     : STD_LOGIC := '0';
  SIGNAL raw_fifo_rdreq       : STD_LOGIC := '0';
  SIGNAL raw_fifo_drain_active : STD_LOGIC := '0';
  SIGNAL raw_comp_fifo_rdreq  : STD_LOGIC := '0';
  SIGNAL raw_comp_state       : NATURAL range 0 to 6 := 0;
  -- Samples the compressed raw stream still has to feed, down-counted from
  -- raw_blk_rd_count_cfg, plus the registered "all requested samples fed" flag
  -- that replaces the old count-up >= compare (15-bit counter and 15-bit
  -- comparator become a counter and one flop).
  SIGNAL raw_comp_rem         : NATURAL range 0 to 16384 := 0;
  SIGNAL raw_comp_all_fed     : STD_LOGIC := '0';
  SIGNAL raw_comp_flush_issued : STD_LOGIC := '0';
  SIGNAL raw_comp_done        : STD_LOGIC := '0';
  SIGNAL comp_sample_in        : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  -- Output FIFO between the streaming RLE compressor and the SPI shifter. The
  -- compressor runs far ahead of the slow SPI drain (it feeds a sample every
  -- few 100 MHz cycles; SPI clocks one byte every ~160), emitting runs into
  -- this FIFO in bursts which SPI then drains contiguously. Without buffering,
  -- the wire would go idle between runs during a long run's accumulation and
  -- the host would decode the idle bytes as bogus pairs. A WORD FIFO (not a
  -- byte FIFO) is used: the compressor emits one 16-bit word per valid, so a
  -- single write per emit -- half the entries and no per-entry dual-byte write
  -- mux, which matters on this ~full device. Bytes are split out at the SPI
  -- side (low byte first), like the raw-stream path. raw_comp_pop is the
  -- SPI-side "byte consumed" handshake. Depth 16 words (block RAM, so depth
  -- is free) with the DEPTH-4 feed gate below keeps the (up to two feeds x
  -- two words) in flight from overflowing.
  CONSTANT RAW_COMP_FIFO_DEPTH : NATURAL := 16;  -- words
  CONSTANT RAW_COMP_FIFO_LAST  : NATURAL := RAW_COMP_FIFO_DEPTH - 1;
  TYPE raw_comp_fifo_t IS ARRAY(0 TO RAW_COMP_FIFO_LAST) OF STD_LOGIC_VECTOR(15 downto 0);
  -- Storage is an inferred M9K: ONE write site (raw_comp_ram_proc) and a
  -- registered read. Process 1 only drives we/waddr/wdata and the pointers.
  SIGNAL raw_comp_fifo        : raw_comp_fifo_t := (others => (others => '0'));
  SIGNAL raw_comp_fifo_we     : STD_LOGIC := '0';
  SIGNAL raw_comp_fifo_waddr  : NATURAL range 0 to RAW_COMP_FIFO_LAST := 0;
  SIGNAL raw_comp_fifo_wdata  : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL raw_comp_fifo_q      : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL raw_comp_fifo_wr_ptr : NATURAL range 0 to RAW_COMP_FIFO_LAST := 0;
  SIGNAL raw_comp_fifo_rd_ptr : NATURAL range 0 to RAW_COMP_FIFO_LAST := 0;
  -- count: all unpopped words (incl. in flight to RAM and the head); used by
  -- the feed gate, flush-when-empty and finish logic.
  SIGNAL raw_comp_fifo_count  : NATURAL range 0 to RAW_COMP_FIFO_DEPTH := 0;
  -- avail: unpopped words whose RAM write has completed (safe to read).
  SIGNAL raw_comp_fifo_avail  : NATURAL range 0 to RAW_COMP_FIFO_DEPTH := 0;
  -- Head word = raw_comp_fifo_q, valid only while raw_comp_head_valid = '1'.
  -- head_wait: rd_ptr was stable and the word committed one cycle ago, so q
  -- now holds ram(rd_ptr).
  SIGNAL raw_comp_head_wait   : STD_LOGIC := '0';
  SIGNAL raw_comp_head_valid  : STD_LOGIC := '0';
  -- Byte serialization + idle framing live in the SPI dispatch process; process
  -- 1 only does whole-word pops via raw_comp_pop. When the FIFO is empty while
  -- streaming, the dispatch process shifts out 0x0000 filler WORDS (a count word
  -- is never 0x0000, so the host skips them) so the continuously-clocked wire is
  -- never starved into carrying ambiguous data between runs.
  SIGNAL raw_comp_pop         : STD_LOGIC := '0';
  CONSTANT SAMPLE_CLK_KHZ_SLV : STD_LOGIC_VECTOR(31 downto 0) :=
    STD_LOGIC_VECTOR(TO_UNSIGNED(SAMPLE_CLK_HZ / 1000, 32));
  -- Image identification returned by CMD_GET_METADATA bytes 10 and 11.
  -- Generation 13: the plain configuration registers read back from a block
  -- RAM copy of what was written (no feature flag: the values the host writes
  -- read back unchanged).
  -- Generation 4: read-timing fix (bit0), dropped-sample counter (bit1), RLE
  -- stream flush fix (bit2), continuous capture runs between host reads (bit3),
  -- narrow 200 MHz loses no samples (bit4), generator capture has no fixed
  -- 50 ms limit (bit5: a burst ends on Gen_Busy or Full, 2 s watchdog).
  -- Generation 10: review fixes (Bit_Engine FIFO counts stay exact under
  -- concurrent host access, spi_packet_rx checks LEN before storing it,
  -- capture_compressor never accepts a sample it would drop, spi_packet_tx
  -- keeps a build that arrives as SEND_DONE ends).
  -- Generation 9: the level trigger compares the coherent fast_clk word
  -- (level_match_cdc), so it no longer fires on a torn mix of two states.
  -- Generation 8: packed analog deltas wrap modulo 4096 (width up to 12) so
  -- steps over 1023 codes decode exactly (they saturated before), and
  -- REG_FLAGS bit 7 sweeps two packed lanes (bits 9:8, 11:10) at half the
  -- ADC rate each.
  -- Generation 14: a REG_DIVIDER write during a capture changes its sample
  -- rate without a restart (it used to wait for the next one).
  -- Generation 7: the ADC converts back to back at 992 kS/s (pipelined
  -- commands, 9.92 MHz clock, divide by 10; was 99.4 kS/s), and REG_FLAGS
  -- bits 31:24 keep one ADC frame in every (value + 1).
  -- Generation 6: REG_FLAGS bit 23 drops the digital RLE packets from a
  -- packed capture (four-channel analog streams at ~61 k words/s instead
  -- of ~1.6 M); the host checks the generation, the flag byte is full.
  -- Generation 5: narrow mode packs 1, 2, 4 or 8 channels per word
  -- (bit7, REG_FLAGS bits 22:21). Bit6 is reserved for the host's
  -- chained-delta readback flag and stays clear on this image.
  CONSTANT IMAGE_FEATURES2 : STD_LOGIC_VECTOR(7 downto 0) := x"BF";
  CONSTANT IMAGE_GENERATION : STD_LOGIC_VECTOR(7 downto 0) := x"0E";
  -- Shared watchdog tick: one free-running prescaler in the CLK domain. The
  -- software timeouts that can tolerate a 16-cycle quantum count these ticks
  -- instead of CLK cycles, so they need no second (sub)counter and their
  -- counters are 4 bits narrower. Timeout bounds are unchanged to within one
  -- tick (<0.05% for the 500 us/20 ms/2 s bounds). Timeouts that need
  -- cycle resolution stay on their own CLK count (see the comments at
  -- comp_wait_cnt and gen_capture_guard).
  CONSTANT WD_TICK_DIV : NATURAL := 16;   -- 160 ns at 100 MHz
  SIGNAL wd_tick_cnt   : NATURAL range 0 to WD_TICK_DIV - 1 := 0;
  SIGNAL wd_tick       : STD_LOGIC := '0';
  SIGNAL sig_rd_pend_d1       : STD_LOGIC := '0';
  -- Drives the OUT request toggle so the FSM can read/flip it (port is OUT).
  SIGNAL blk_req_tog_i        : STD_LOGIC := '0';
  -- Cut-short raw stream teardown. raw_rd_issued: a raw stream has requested
  -- an SDRAM readout since the last CS rise. On the CS rise that ends it the
  -- FLA readout is cancelled (blk_cancel_tog_i), and the residual drain (see
  -- raw_fifo_drain_active) keeps running until the next command has started,
  -- which covers the cancel's pclk crossing and the last in-flight word.
  -- Before this the drain stopped on the first empty cycle while the readout
  -- kept streaming the rest of the request, so the next read started 200-300
  -- samples late.
  SIGNAL blk_cancel_tog_i     : STD_LOGIC := '0';
  SIGNAL raw_rd_issued        : STD_LOGIC := '0';
-- Max entries per block read: 512 uncompressed, 192 when compression is active in streaming mode
SIGNAL blk_rd_samples : INTEGER range 0 to 512 := BLOCK_SAMPLES;
SIGNAL blk_rsp_words : INTEGER range 0 to 512 := BLOCK_SAMPLES;
  -- Local readback compressor (CLK domain — deliberately NOT in the FLA's
  -- 167 MHz cone). Passthrough when compression is disabled, so all block
  -- reads share one drain/store path.
  SIGNAL drain_in_cnt  : INTEGER range 0 to 512 := 0;
  -- Compressor flush give-up bound. Deliberately NOT on wd_tick: today it is a
  -- 64-CLK (640 ns) timeout, and a 16-cycle tick can only land at 33-48 or
  -- 49-64 CLK depending on the tick phase, i.e. -48%..0% -- outside the +-10%
  -- the tick conversion must respect. A 6-bit counter is cheaper than a
  -- 1-clock-resolution tick, so this stays on its own CLK count.
  SIGNAL comp_wait_cnt : INTEGER range 0 to 63 := 0;
  SIGNAL comp_rst_i    : STD_LOGIC := '0';
  SIGNAL comp_feed_i   : STD_LOGIC := '0';
  SIGNAL comp_flush_i  : STD_LOGIC := '0';
  SIGNAL comp_sample_hold : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL comp_out_data   : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL comp_out_valid  : STD_LOGIC := '0';
  SIGNAL comp_busy_i     : STD_LOGIC := '0';
  SIGNAL comp_in_ready_i : STD_LOGIC := '1';
  SIGNAL comp_enable_i : STD_LOGIC := '0';
  SIGNAL delta_mode_i : STD_LOGIC := '0';
  SIGNAL codec_out_data  : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL codec_out_valid : STD_LOGIC := '0';
  SIGNAL codec_busy      : STD_LOGIC := '0';
  SIGNAL codec_in_ready  : STD_LOGIC := '1';
  TYPE block_buf_t IS ARRAY(0 TO BLOCK_SAMPLES - 1) OF STD_LOGIC_VECTOR(15 DOWNTO 0);
  SIGNAL block_buf            : block_buf_t := (others => (others => '0'));
  -- The block is filled completely before FEED_TX reads it.  There is no
  -- architecturally visible read-during-write case, so avoid Quartus' large
  -- inferred-RAM bypass network and use the M9K directly.
  ATTRIBUTE ramstyle : string;
  ATTRIBUTE ramstyle OF block_buf : SIGNAL IS "M9K, no_rw_check";
  ATTRIBUTE ramstyle OF raw_comp_fifo : SIGNAL IS "M9K, no_rw_check";
  -- Read-back copy of the plain configuration registers. Every CMD_WRITE_REG
  -- also lands here, and CMD_READ_REG answers from it, so those registers need
  -- no leg in the read mux (about 300 LEs for 4 kbit of spare block RAM). They
  -- therefore read back as written, not as clamped or masked by the decode.
  -- Status registers and those built from several writes (FLAGS, CONT_MODE,
  -- GEN_DATA, GEN_RX_DATA) stay on the live mux.
  -- The initial values repeat the power-up defaults of the registers.
  TYPE cfg_shadow_t IS ARRAY(0 TO 127) OF STD_LOGIC_VECTOR(31 downto 0);
  SIGNAL cfg_shadow : cfg_shadow_t := (
    16#16# => x"00000001", 16#32# => x"00000103",
    16#41# => x"00000001", 16#45# => x"00000100",
    others => (others => '0'));
  SIGNAL cfg_shadow_q : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  ATTRIBUTE ramstyle OF cfg_shadow : SIGNAL IS "M9K, no_rw_check";
  COMPONENT spi_packet_rx IS
  PORT (
    clk         : IN  STD_LOGIC;
    rst         : IN  STD_LOGIC := '0';
    rx_byte     : IN  STD_LOGIC_VECTOR(7 downto 0);
    rx_valid    : IN  STD_LOGIC;
    cs_rise     : IN  STD_LOGIC := '0';
    cmd_active  : OUT STD_LOGIC_VECTOR(7 downto 0);
    seq         : OUT STD_LOGIC_VECTOR(7 downto 0);
    payload_len : OUT NATURAL range 0 to MAX_RX_PAYLOAD_BYTES;
    payload_byte   : OUT STD_LOGIC_VECTOR(7 downto 0);
    payload_valid  : OUT STD_LOGIC;
    packet_ok   : OUT STD_LOGIC;
    packet_err  : OUT STD_LOGIC;
    in_packet   : OUT STD_LOGIC;
    err_bad_crc  : OUT STD_LOGIC;
    err_bad_sync : OUT STD_LOGIC;
    err_oversize : OUT STD_LOGIC
  );
  END COMPONENT;

  COMPONENT spi_packet_tx IS
  PORT (
    clk         : IN  STD_LOGIC;
    rst         : IN  STD_LOGIC := '0';
    req_seq     : IN  STD_LOGIC_VECTOR(7 downto 0);
    build       : IN  STD_LOGIC;
    rsp_status  : IN  STD_LOGIC_VECTOR(7 downto 0);
    rsp_len     : IN  NATURAL range 0 to MAX_TX_PAYLOAD_BYTES;
    payload_byte_in  : IN  STD_LOGIC_VECTOR(7 downto 0);
    payload_valid_in : IN  STD_LOGIC;
    payload_ready    : OUT STD_LOGIC;
    tx_ready    : IN  STD_LOGIC := '1';
    tx_byte     : OUT STD_LOGIC_VECTOR(7 downto 0);
    tx_done     : OUT STD_LOGIC
  );
  END COMPONENT;



  COMPONENT SPI_Slave2 IS
  PORT (
    sys_clk    : IN  STD_LOGIC;
    fast_clk   : IN  STD_LOGIC := '0';
    reset      : IN  STD_LOGIC := '0';
    SCK        : IN  STD_LOGIC := '0';
    MOSI       : IN  STD_LOGIC := '0';
    MISO       : OUT STD_LOGIC := 'Z';
    CS_n       : IN  STD_LOGIC := '1';
    TX_Data    : IN  STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    SPI_Preamble   : IN  STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    TX_Ready   : OUT STD_LOGIC := '0';
    RX_Data    : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    RX_Valid   : OUT STD_LOGIC := '0';
    CS_Rise    : OUT STD_LOGIC := '0'
  );
  END COMPONENT;

  COMPONENT dcfifo IS
  GENERIC (
    lpm_width       : NATURAL;
    lpm_widthu      : NATURAL;
    lpm_numwords    : NATURAL;
    lpm_showahead   : STRING;
    lpm_type        : STRING;
    overflow_checking : STRING;
    rdsync_delaypipe : NATURAL;
    wrsync_delaypipe : NATURAL;
    intended_device_family : STRING
  );
  PORT (
    aclr     : IN STD_LOGIC;
    data     : IN STD_LOGIC_VECTOR(lpm_width-1 downto 0);
    wrreq    : IN STD_LOGIC;
    wrclk    : IN STD_LOGIC;
    rdreq    : IN STD_LOGIC;
    rdclk    : IN STD_LOGIC;
    q        : OUT STD_LOGIC_VECTOR(lpm_width-1 downto 0);
    rdempty  : OUT STD_LOGIC;
    wrfull   : OUT STD_LOGIC;
    wrusedw  : OUT STD_LOGIC_VECTOR(lpm_widthu-1 downto 0);
    rdusedw  : OUT STD_LOGIC_VECTOR(lpm_widthu-1 downto 0)
  );
  END COMPONENT;

BEGIN
  -- The live FIFO is written only while a direct stream is armed. It is
  -- drained whenever idle, so an interrupted CS-held transaction cannot
  -- poison the next one with stale waveform words.
  live_fifo_writer : PROCESS (FAST_CLK)
  BEGIN
    IF RISING_EDGE(FAST_CLK) THEN
      live_stream_arm_s1 <= live_stream_arm;
      live_stream_arm_s2 <= live_stream_arm_s1;
      live_fifo_wrreq <= '0';
      IF live_fifo_wrusedw(LIVE_FIFO_WIDTHU-1 downto 3) = (LIVE_FIFO_WIDTHU-4 downto 0 => '1') THEN
        live_fifo_afull <= '1';
      ELSE
        live_fifo_afull <= '0';
      END IF;
      IF live_stream_arm_s2 = '1' AND Live_Stream_Valid = '1' THEN
        -- overflow_checking is OFF (timing), so the megafunction will NOT
        -- reject a write at full. Gate on the registered almost-full instead;
        -- a dropped word is still latched as an overrun for the stream ACK.
        IF live_fifo_afull = '1' THEN
          live_fifo_overflow <= '1';
        ELSE
          live_fifo_wrreq <= '1';
        END IF;
      END IF;
      IF live_stream_arm_s2 = '0' THEN
        live_fifo_overflow <= '0';
      END IF;
    END IF;
  END PROCESS;

  -- The overflow latch is generated in FAST_CLK but reported in the CLK
  -- domain as part of the next direct-stream ACK.
  live_fifo_overflow_sync : PROCESS (CLK)
  BEGIN
    IF RISING_EDGE(CLK) THEN
      live_fifo_overflow_s1 <= live_fifo_overflow;
      live_fifo_overflow_s2 <= live_fifo_overflow_s1;
    END IF;
  END PROCESS;

  live_fifo : dcfifo
  GENERIC MAP (
    lpm_width => 2,
    lpm_widthu => LIVE_FIFO_WIDTHU,
    lpm_numwords => LIVE_FIFO_DEPTH,
    lpm_showahead => "ON",
    lpm_type => "dcfifo",
    -- The write-side full comparator is on the 200 MHz capture clock. With
    -- overflow checking enabled, the megafunction feeds that comparator back
    -- into its write-enable path and creates the critical timing path. The
    -- stream writer still observes wrfull and latches an overrun explicitly;
    -- disabling the megafunction's gate lets the registered producer run at
    -- the capture rate, while the host aborts a stream if the FIFO ever fills.
    overflow_checking => "OFF",
    -- wrsync_delaypipe 5: three synchroniser registers on the read pointer's
    -- way into the write (fast_clk) domain. At 4 (two registers) Quartus's
    -- metastability report gave these chains the design's worst-case MTBF
    -- (313 s at the slow corner on seed 42; typical silicon over 10^9 years),
    -- with little settling time left after placement at 99% fill. rdsync
    -- stays 4, and the capture FIFO (afifo) keeps 4/4: a third stage there
    -- as well did not close timing on any of 40 seeds.
    rdsync_delaypipe => 4,
    wrsync_delaypipe => 5,
    intended_device_family => "MAX 10"
  )
  PORT MAP (
    aclr => '0',
    data => Live_Stream_Data(14 downto 13),
    wrreq => live_fifo_wrreq,
    wrclk => FAST_CLK,
    rdreq => live_fifo_rdreq,
    rdclk => CLK,
    q => live_fifo_q,
    rdempty => live_fifo_empty,
    wrfull => live_fifo_full,
    wrusedw => live_fifo_wrusedw,
    rdusedw => live_fifo_rdusedw
  );

  -- Level trigger (REG_TRIGGER_MASK mode "00"). On FAST_SPEED builds the
  -- masked compare runs on the coherent fast_clk word and only the result
  -- crosses clocks, so it can no longer match a mix of an old and a new word
  -- (each bit of Inputs crosses on its own). Edge modes stay on Inputs: they
  -- look at each bit separately, which per-bit synchronisation keeps exact.
  gen_level_fast : IF FAST_LEVEL_MATCH GENERATE
    Level_Match_Inst : entity work.level_match_cdc
      generic map (WIDTH => 16)
      port map (
        Fast_Clk  => FAST_CLK,
        Sys_Clk   => CLK,
        Inputs_F  => Inputs_Fast,
        Mask      => Trigger_Mask(15 downto 0),
        Value     => Trigger_Values(15 downto 0),
        Match_Sys => level_match_fast
      );
    level_match <= level_match_fast;
  END GENERATE;
  gen_level_sys : IF NOT FAST_LEVEL_MATCH GENERATE
    level_match <= '1' WHEN UNSIGNED((Inputs(15 downto 0) XOR Trigger_Values(15 downto 0))
                                     AND Trigger_Mask(15 downto 0)) = 0 ELSE '0';
  END GENERATE;

  Generic_Trigger : entity work.Generic_Pattern_Trigger
    port map (
      CLK               => CLK,
      Inputs            => Inputs(15 downto 0),
      Prev_Inputs       => inputs_prev(15 downto 0),
      Enable            => Run_OLS and pattern_ctrl(0),
      Clock_Source      => pattern_ctrl(1),
      Clock_Edge        => pattern_ctrl(2),
      Start_Mode        => pattern_ctrl(3),
      Start_Channel     => TO_INTEGER(UNSIGNED(pattern_ctrl(9 downto 6))),
      Start_Polarity    => pattern_ctrl(4),
      Clock_Channel     => TO_INTEGER(UNSIGNED(pattern_ctrl(14 downto 11))),
      Data_Channel_0    => TO_INTEGER(UNSIGNED(pattern_channels(3 downto 0))),
      Baud_Div          => pattern_baud,
      Frame_Width       => pattern_width,
      Match_Value       => pattern_value,
      Match_Mask        => pattern_mask,
      Bit_Order         => pattern_ctrl(5),
      Trigger           => pattern_trigger
    );

  -- The register address is the first payload byte, stable for the rest of the
  -- frame (value, CRC), so the one-cycle RAM read is always settled in EXEC.
  -- A GEN_PINS write with bit 31 set is a pin-map write, not new generator
  -- pins, so it leaves the copy alone.
  cfg_shadow_proc : PROCESS (CLK)
  BEGIN
    IF RISING_EDGE(CLK) THEN
      IF disp_reg_write = '1' AND disp_reg_addr(7) = '0'
         AND NOT (disp_reg_addr = REG_GEN_PINS AND disp_reg_wdata(31) = '1') THEN
        cfg_shadow(TO_INTEGER(UNSIGNED(disp_reg_addr(6 downto 0)))) <= disp_reg_wdata;
      END IF;
      cfg_shadow_q <= cfg_shadow(TO_INTEGER(UNSIGNED(rx_payload_header(0)(6 downto 0))));
    END IF;
  END PROCESS;

  -- Free-running watchdog tick (see WD_TICK_DIV). Every tick-consuming
  -- timeout advances on wd_tick, so the phase offset is at most 15 cycles and
  -- at most one extra tick of latency.
  wd_tick_gen : PROCESS (CLK)
  BEGIN
    IF RISING_EDGE(CLK) THEN
      IF wd_tick_cnt = WD_TICK_DIV - 1 THEN
        wd_tick_cnt <= 0;
        wd_tick     <= '1';
      ELSE
        wd_tick_cnt <= wd_tick_cnt + 1;
        wd_tick     <= '0';
      END IF;
    END IF;
  END PROCESS;

  PROCESS (CLK)
    variable fifo_wr_v : natural range 0 to RAW_COMP_FIFO_LAST;
    variable fifo_rd_v : natural range 0 to RAW_COMP_FIFO_LAST;
    variable fifo_count_v : natural range 0 to RAW_COMP_FIFO_DEPTH;
    variable fifo_avail_v : natural range 0 to RAW_COMP_FIFO_DEPTH;
    variable head_valid_v : std_logic;
    variable head_wait_v  : std_logic;
  BEGIN
  IF RISING_EDGE(CLK) THEN
    fifo_wr_v := raw_comp_fifo_wr_ptr;
    fifo_rd_v := raw_comp_fifo_rd_ptr;
    fifo_count_v := raw_comp_fifo_count;
    fifo_avail_v := raw_comp_fifo_avail;
    head_valid_v := raw_comp_head_valid;
    head_wait_v := raw_comp_head_wait;
    raw_comp_fifo_we <= '0';
    Pin_Map_Write <= '0';
    gen_reg_load_req <= '0';
    if raw_blk_req_fire = '1' then
      blk_req_tog_i <= NOT blk_req_tog_i;
    end if;
      IF disp_arm = '1' THEN
        Run_OLS <= '1';
      Run <= '0';  -- force a clean 0->1 Run edge so the FLA starts a new capture
      done_latched <= '0';
      done_suppressed <= '0';
      capture_seq <= std_logic_vector(unsigned(capture_seq) + 1);
    ELSIF disp_abort = '1' THEN
      Run_OLS <= '0';
      Run <= '0';
      done_latched <= '0';
      done_suppressed <= '1';
    ELSIF disp_ack_done = '1' THEN
      -- disp_ack_done pulses the cycle after EXEC; the ACK's sequence bytes
      -- are still in rx_payload_header (it changes only when the next
      -- packet's payload arrives), so compare them directly instead of
      -- through a 32-bit copy. No sequence (len < 4) or sequence 0 matches.
      IF rx_header_len < 4
         OR (rx_payload_header(3) & rx_payload_header(2) &
             rx_payload_header(1) & rx_payload_header(0)) = x"00000000"
         OR (rx_payload_header(3) & rx_payload_header(2) &
             rx_payload_header(1) & rx_payload_header(0)) = capture_seq THEN
        done_latched <= '0';
      END IF;
    ELSIF full_sync = '1' AND done_suppressed = '0' THEN
      done_latched <= '1';
    END IF;
    IF disp_reg_write = '1' THEN
      CASE disp_reg_addr IS
        WHEN REG_DIVIDER =>
          Divider <= TO_INTEGER(UNSIGNED(disp_reg_wdata(23 downto 0)));
        WHEN REG_SAMPLE_COUNT =>
          IF UNSIGNED(disp_reg_wdata(29 downto 0)) > COUNT_MAX THEN
            Read_Count <= COUNT_MAX;
          ELSE
            Read_Count <= TO_INTEGER(UNSIGNED(disp_reg_wdata(29 downto 0)));
          END IF;
        WHEN REG_DELAY_COUNT =>
          IF UNSIGNED(disp_reg_wdata(29 downto 0)) > COUNT_MAX THEN
            Delay_Count <= COUNT_MAX;
          ELSE
            Delay_Count <= TO_INTEGER(UNSIGNED(disp_reg_wdata(29 downto 0)));
          END IF;
        WHEN REG_TRIGGER_MASK =>
          Trigger_Mask <= disp_reg_wdata;
        WHEN REG_TRIGGER_VALUE =>
          Trigger_Values <= disp_reg_wdata;
        WHEN REG_PATTERN_CTRL =>
          pattern_ctrl <= disp_reg_wdata;
          IF TO_INTEGER(UNSIGNED(disp_reg_wdata(21 downto 16))) < 1 THEN
            pattern_width <= 1;
          ELSIF TO_INTEGER(UNSIGNED(disp_reg_wdata(21 downto 16))) > 32 THEN
            pattern_width <= 32;
          ELSE
            pattern_width <= TO_INTEGER(UNSIGNED(disp_reg_wdata(21 downto 16)));
          END IF;
        WHEN REG_PATTERN_CHANNELS =>
          pattern_channels <= disp_reg_wdata;
        WHEN REG_PATTERN_VALUE =>
          pattern_value <= disp_reg_wdata;
        WHEN REG_PATTERN_MASK =>
          pattern_mask <= disp_reg_wdata;
        WHEN REG_PATTERN_BAUD =>
          IF TO_INTEGER(UNSIGNED(disp_reg_wdata(15 downto 0))) = 0 THEN
            pattern_baud <= 1;
          ELSE
            pattern_baud <= TO_INTEGER(UNSIGNED(disp_reg_wdata(15 downto 0)));
          END IF;
        WHEN REG_FLAGS =>
          fast_mode_i <= disp_reg_wdata(0);
          continuous_mode_i <= disp_reg_wdata(1);
          ch_mode <= disp_reg_wdata(2);
          analog_enable_i <= disp_reg_wdata(3);
          analog_only_i <= disp_reg_wdata(4);
          analog_profile_i <= disp_reg_wdata(6 downto 5);
          analog_channel_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(12 downto 8)));
          narrow_enable_i <= disp_reg_wdata(13);
          narrow_channel_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(17 downto 14)));
          compress_mode_i <= disp_reg_wdata(19 downto 18);
          packed_mode_i <= disp_reg_wdata(20);
          -- Narrow lane count (log2): 0 = 1, 1 = 2, 2 = 4, 3 = 8 channels.
          narrow_width_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(22 downto 21)));
          packed_analog_only_i <= disp_reg_wdata(23);
          packed_pair_i <= disp_reg_wdata(7);
          analog_decimation_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(31 downto 24)));
        WHEN REG_FAST_MODE =>
          fast_mode_i <= disp_reg_wdata(0);
        WHEN REG_CONT_MODE =>
          continuous_mode_i <= disp_reg_wdata(0);
          IF disp_reg_wdata(0) = '1' THEN
            Run_OLS <= '1';
          ELSE
            -- Stop continuous. Only clear Run_OLS here; the capture-engine Run is
            -- owned by the arm/abort logic (disp_arm forces a clean 0->1 edge and
            -- abort clears it). Driving Run from this register handler too breaks
            -- ARM (it would also fire on stray reg writes and stick Run at 0).
            Run_OLS <= '0';
          END IF;
        WHEN REG_GEN_PROTO =>
          gen_proto_int <= disp_reg_wdata(0);
        WHEN REG_GEN_BAUD =>
          gen_baud_div_int <= disp_reg_wdata(23 downto 0);
        WHEN REG_GEN_PINS =>
          IF disp_reg_wdata(31) = '1' THEN
            Pin_Map_Channel <= TO_INTEGER(UNSIGNED(disp_reg_wdata(3 downto 0)));
            Pin_Map_Pin <= TO_INTEGER(UNSIGNED(disp_reg_wdata(12 downto 8)));
            Pin_Map_Write <= '1';
          ELSE
            gen_tx_pin_int <= TO_INTEGER(UNSIGNED(disp_reg_wdata(4 downto 0)));
            gen_scl_pin_int <= TO_INTEGER(UNSIGNED(disp_reg_wdata(12 downto 8)));
          END IF;
        WHEN REG_GEN_DATA =>
          -- Legacy CMD_I2C_TEST (0xA7) layout when upper bytes are set.
          -- Low-byte-only writes load the gen FIFO without touching mode flags.
          IF disp_reg_wdata(31 downto 8) = x"000000" THEN
            gen_reg_load_byte <= disp_reg_wdata(7 downto 0);
            gen_reg_load_req <= '1';
          ELSE
            gen_i2c_test_int <= disp_reg_wdata(0);
            gen_spi_test_int <= disp_reg_wdata(1);
            gen_repeat_int <= disp_reg_wdata(2);
            -- bit 5: end a repeating pattern when its current pass ends.
            gen_finish_int <= disp_reg_wdata(5);
            gen_rs485_pair_int <= disp_reg_wdata(3);
            -- bit 4: mirror the accelerometer bus (SDI/SPC/SDO) onto
            -- capture channels 13/14/15 so a normal capture shows the
            -- Bit_Engine <-> LIS3DH dialogue.
            gen_accel_attach_int <= disp_reg_wdata(4);
            gen_i2c_rd_len_int <= TO_INTEGER(UNSIGNED(disp_reg_wdata(15 downto 8)));
            gen_i2c_dev_r_int <= disp_reg_wdata(23 downto 16);
          END IF;

        WHEN REG_GEN_AUX_PINS =>
          gen_de_pin_int <= TO_INTEGER(UNSIGNED(disp_reg_wdata(4 downto 0)));
          gen_de_enable_int <= disp_reg_wdata(5);
          gen_cs_pin_int <= TO_INTEGER(UNSIGNED(disp_reg_wdata(12 downto 8)));
          gen_cs_enable_int <= disp_reg_wdata(13);
          gen_miso_pin_int <= TO_INTEGER(UNSIGNED(disp_reg_wdata(20 downto 16)));
          gen_miso_enable_int <= disp_reg_wdata(21);

        WHEN REG_GEN_CAPTURE_TX_CHAN =>
          gen_capture_tx_channel_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(3 downto 0)));
        WHEN REG_GEN_CAPTURE_SCL_CHAN =>
          gen_capture_scl_channel_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(3 downto 0)));
        WHEN REG_GEN_CAPTURE_AUX =>
          gen_capture_cs_channel_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(3 downto 0)));
          gen_capture_cs_enable_i <= disp_reg_wdata(4);
          gen_capture_miso_channel_i <= TO_INTEGER(UNSIGNED(disp_reg_wdata(11 downto 8)));
          gen_capture_miso_enable_i <= disp_reg_wdata(12);
        WHEN others => null;
      END CASE;
    END IF;

    -- Divider holds the write one cycle later and Rate_Div two.
    divider_wr_q <= '0';
    IF disp_reg_write = '1' AND disp_reg_addr = REG_DIVIDER THEN
      divider_wr_q <= '1';
    END IF;
    divider_wr_q2 <= divider_wr_q;
    IF divider_wr_q2 = '1' THEN
      rate_tog_i <= NOT rate_tog_i;
    END IF;
    IF (Divider < SAMPLE_CLK_HZ) THEN
      Rate_Div <= Divider + 1;
    ELSE
      Rate_Div <= SAMPLE_CLK_HZ;
    END IF;
    IF (Read_Count < Max_Samples) THEN
      IF (Read_Count > 1) THEN
        Samples <= Read_Count;
      ELSE
        Samples <= 2;
      END IF;
    ELSE
      Samples <= Max_Samples;
    END IF;
    -- Delay_Count=0 means read from sample 0 (legacy CMD_DELAY 0xC2 was a no-op).
    -- For triggered captures, set 0 < Delay_Count < Read_Count for pre-trigger depth.
    IF Delay_Count = 0 THEN
      Start_Offset <= 0;
    ELSIF (Read_Count > Delay_Count) THEN
      IF (Read_Count-Delay_Count < Max_Samples) THEN
        Start_Offset <= Read_Count-Delay_Count;
      ELSE
        Start_Offset <= Max_Samples - 1;
      END IF;
    ELSE
      IF (Read_Count > Max_Samples) THEN
        Start_Offset <= 10;
      ELSE
        Start_Offset <= 0;
      END IF;
    END IF;
    IF (Run = '0') THEN
      IF (Run_OLS = '1') THEN
        IF pattern_ctrl(0) = '1' THEN
          IF pattern_trigger = '1' THEN
            Run <= '1';
          END IF;
        ELSIF (UNSIGNED(Trigger_Mask(15 downto 0)) = 0) THEN
          Run <= '1';
        ELSIF (Trigger_Mask(31 downto 30) = "00") THEN
          -- Level trigger: fire when inputs match Trigger_Values on masked bits
          IF level_match = '1' THEN
            Run <= '1';
          END IF;
        ELSIF (Trigger_Mask(31 downto 30) = "01") THEN
          -- Rising edge: 0→1 transition on any masked channel
          IF (UNSIGNED(Inputs(15 downto 0) AND NOT inputs_prev(15 downto 0) AND Trigger_Mask(15 downto 0)) /= 0) THEN
            Run <= '1';
          END IF;
          ELSIF (Trigger_Mask(31 downto 30) = "10") THEN
            -- Falling edge: 1→0 transition on any masked channel
            IF (UNSIGNED(inputs_prev(15 downto 0) AND NOT Inputs(15 downto 0) AND Trigger_Mask(15 downto 0)) /= 0) THEN
              Run <= '1';
            END IF;
          END IF;
        END IF;
    END IF;
    -- Track the previous sample every clock (not only while armed) so the first
    -- edge compare after arm never sees a stale value from an earlier capture.
    inputs_prev <= Inputs;
    -- ── Block read state machine (for CMD_READ_CAPTURE) ──────────────
    -- Request a BLOCK_SAMPLES-long raw stream from the FLA and drain it
    -- through the response FIFO (a true pclk->CLK CDC), feeding every popped
    -- word through the merged delta->RLE compressor. With compression
    -- disabled the wrapper is a 1:1 passthrough, so one unified store path
    -- packs the (raw or compressed) output words into block_buf and
    -- blk_rsp_words carries the exact response word count.
    sig_rd_pend_d1 <= block_rd_pending;
    block_fifo_rdreq <= '0';
    comp_feed_i <= '0';
    comp_rst_i <= '0';
    comp_flush_i <= '0';
    raw_comp_fifo_rdreq <= '0';
    -- The dispatch process consumed a whole output word: pop it off the FIFO.
    -- A word written last cycle is now in the RAM (readable from next cycle).
    if raw_comp_fifo_we = '1' then
      fifo_avail_v := fifo_avail_v + 1;
    end if;
    if raw_comp_pop = '1' and head_valid_v = '1' and fifo_count_v > 0 then
      if fifo_rd_v = RAW_COMP_FIFO_LAST then
        fifo_rd_v := 0;
      else
        fifo_rd_v := fifo_rd_v + 1;
      end if;
      fifo_count_v := fifo_count_v - 1;
      fifo_avail_v := fifo_avail_v - 1;
      head_valid_v := '0';
      head_wait_v := '0';
    elsif head_valid_v = '0' then
      -- Head fetch. The decision uses the REGISTERED avail (not the variable
      -- incremented above) so the RAM read edge never coincides with the write
      -- edge of that word; rd_ptr is stable in this cycle (no pop).
      if head_wait_v = '1' then
        head_valid_v := '1';
        head_wait_v := '0';
      elsif raw_comp_fifo_avail > 0 then
        head_wait_v := '1';
      end if;
    end if;
    if raw_stream_comp_mode = '0' then
      fifo_wr_v := 0;
      fifo_rd_v := 0;
      fifo_count_v := 0;
      fifo_avail_v := 0;
      head_valid_v := '0';
      head_wait_v := '0';
      raw_comp_fifo_we <= '0';
      raw_comp_state <= 0;
      raw_comp_rem <= 0;
      raw_comp_all_fed <= '0';
      raw_comp_flush_issued <= '0';
      raw_comp_done <= '0';
    end if;

    -- Store path: one compressor output word (raw passthrough or delta
    -- stream) per 16-bit block_buf entry. Clamped at BLOCK_SAMPLES words:
    -- incompressible content can emit MORE words than went in (overflow
    -- keyframes); a truncated payload decompresses short and the host
    -- retries that block uncompressed.
    -- NB: this if/elsif is the ONLY block_buf write site — a second write
    -- elsewhere in the process makes the writes non-exclusive, block_buf
    -- stops inferring as an M9K altsyncram, and 8 kbit of RAM explodes into
    -- ~15k logic cells of registers and muxes.
    IF comp_out_valid = '1' THEN
      IF raw_stream_comp_mode = '1' THEN
        -- Push one emitted word into the word FIFO. The FETCH feed gate leaves
        -- room for the (at most two feeds x two words) that can be in flight.
        if fifo_count_v < RAW_COMP_FIFO_DEPTH then
          raw_comp_fifo_we <= '1';
          raw_comp_fifo_waddr <= fifo_wr_v;
          raw_comp_fifo_wdata <= comp_out_data;
          if fifo_wr_v = RAW_COMP_FIFO_LAST then
            fifo_wr_v := 0;
          else
            fifo_wr_v := fifo_wr_v + 1;
          end if;
          fifo_count_v := fifo_count_v + 1;
        else
          report "raw RLE output FIFO overflow" severity failure;
        end if;
      ELSIF block_rd_j < BLOCK_SAMPLES THEN
        block_buf(block_rd_j) <= comp_out_data;
        block_rd_j <= block_rd_j + 1;
      END IF;
    END IF;

    IF block_rd_release = '1' THEN
      block_rd_pending <= '0';
    END IF;
    IF block_rd_kill = '1' THEN
      -- Dispatch watchdog gave up on a stalled stream; unwind the FSM so the
      -- next block read starts clean instead of resuming a half-finished one.
      block_rd_state <= 0;
      block_rd_ack   <= '0';
      block_rd_pending <= '0';
    ELSIF block_rd_issue_req = '1' AND block_rd_pending = '0' THEN
      block_rd_addr <= block_rd_issue_addr;
      block_rd_pending <= '1';
    ELSIF block_rd_pending = '1' AND sig_rd_pend_d1 = '0' THEN
      -- block_rd_addr is a BYTE address; the wire is 2 bytes/sample, so the
      -- base sample index = byte_addr / 2 (one 1024-byte block = 512 samples).
      block_rd_j <= 0;
      drain_in_cnt <= 0;
      blk_rsp_words <= 0;
      comp_rst_i <= '1';   -- fresh anchor per block: each response payload
                           -- must be independently decodable by the host
      block_rd_state <= 1;
    END IF;
    CASE block_rd_state IS
      WHEN 1 =>
        -- Base/Count have been stable since the pending edge; fire the request
        -- toggle (single-bit CDC) to start the stream on the FLA side.
        blk_req_tog_i <= NOT blk_req_tog_i;
        block_rd_state <= 2;
      WHEN 2 =>
        -- Drain one sample: pop when the FIFO has data (rdreq asserted next
        -- cycle, q valid the cycle after that -- showahead OFF). The pop is
        -- also gated on comp_in_ready: the compressor drops inputs while it
        -- flushes a packed group.
        IF drain_in_cnt = blk_rd_samples THEN
          comp_wait_cnt <= 0;
          block_rd_state <= 6;
        ELSIF Rd_Fifo_Empty = '0' AND comp_in_ready_i = '1' THEN
          block_fifo_rdreq <= '1';
          block_rd_state <= 3;
        END IF;
      WHEN 3 =>
        block_rd_state <= 4;
      WHEN 4 =>
        block_rd_state <= 7;
      WHEN 7 =>
        -- q now holds the popped sample. Latch it first so the compressor sees
        -- a stable word for the full cycle before sample_valid is pulsed.
        comp_sample_hold <= Rd_Fifo_Q;
        block_rd_state <= 8;
      WHEN 8 =>
        comp_feed_i <= '1';
        drain_in_cnt <= drain_in_cnt + 1;
        block_rd_state <= 2;
      WHEN 6 =>
        comp_flush_i <= '1';
        -- All input words fed; wait for the compressor to finish flushing
        -- the final packed group. If overflow keyframes left a partial tail
        -- group (busy never clears without more input), time out — the
        -- short payload is caught by the host's uncompressed retry.
        IF (comp_busy_i = '0' AND comp_out_valid = '0')
           OR comp_wait_cnt = 63 THEN
          block_rd_state <= 5;
        ELSE
          comp_wait_cnt <= comp_wait_cnt + 1;
        END IF;
      WHEN 5 =>
        blk_rsp_words <= block_rd_j;
        block_rd_ack <= '1';
        IF block_rd_pending = '0' THEN
          block_rd_ack <= '0';
          block_rd_state <= 0;
        END IF;
      WHEN OTHERS =>
        null;
    END CASE;

    if raw_blk_req_fire = '1' and raw_stream_comp_mode = '1' then
      comp_rst_i <= '1';
      raw_comp_state <= 1;
      raw_comp_rem <= raw_blk_rd_count_cfg;
      -- A zero-length request feeds nothing, so all_fed is already true and
      -- state 1 flushes immediately (matches the old 0 >= 0 compare).
      if raw_blk_rd_count_cfg = 0 then
        raw_comp_all_fed <= '1';
      else
        raw_comp_all_fed <= '0';
      end if;
      raw_comp_flush_issued <= '0';
      raw_comp_done <= '0';
      fifo_wr_v := 0;
      fifo_rd_v := 0;
      fifo_count_v := 0;
      fifo_avail_v := 0;
      head_valid_v := '0';
      head_wait_v := '0';
      raw_comp_fifo_we <= '0';
    elsif raw_stream_comp_mode = '1' then
      case raw_comp_state is
        -- ── STATE 1: FETCH ───────────────────────────────────────────────
        -- Issue one FIFO read, or transition to flush once every requested
        -- source sample has been fed. Gated only on the compressor being ready
        -- and the output FIFO having room (so the compressor may run ahead of
        -- the slow SPI drain and buffer whole runs). Rd_Fifo latency is two
        -- cycles (mirror the block-read drain): rdreq here, WAIT (state 2), q
        -- valid in state 3, latched there, then fed in state 5.
        when 1 =>
          if raw_comp_all_fed = '1' then
            raw_comp_state <= 4;  -- all samples fed; go flush
          elsif Rd_Fifo_Empty = '0'
                and comp_in_ready_i = '1'
                and fifo_count_v <= RAW_COMP_FIFO_DEPTH - 4 then
            raw_comp_fifo_rdreq <= '1';
            raw_comp_rem <= raw_comp_rem - 1;
            if raw_comp_rem = 1 then
              raw_comp_all_fed <= '1';
            else
              raw_comp_all_fed <= '0';
            end if;
            raw_comp_state <= 2;
          end if;

        -- ── STATE 2: WAIT ────────────────────────────────────────────────
        -- Rd_Fifo latency cycle: rdreq was asserted in state 1, but Rd_Fifo_Q
        -- does not present the popped sample until the following cycle.
        when 2 =>
          raw_comp_state <= 3;

        -- ── STATE 3: FEED ────────────────────────────────────────────────
        -- Rd_Fifo_Q now holds the requested sample. Latch it before pulsing
        -- sample_valid so the compressor does not sample a moving FIFO output.
        when 3 =>
          raw_comp_state <= 5;

        -- Feed the previously latched sample into the compressor.
        when 5 =>
          comp_sample_hold <= Rd_Fifo_Q;
          raw_comp_state <= 6;

        when 6 =>
          comp_feed_i <= '1';
          raw_comp_state <= 1;

        -- ── STATE 4: FLUSH ───────────────────────────────────────────────
        -- All samples fed: drain the FIFO, emit the compressor's final held
        -- run, then finish.
        when 4 =>
          if raw_comp_flush_issued = '0'
             and fifo_count_v = 0 then
            comp_flush_i <= '1';
            raw_comp_flush_issued <= '1';
          elsif raw_comp_flush_issued = '1'
                and comp_busy_i = '0' and comp_out_valid = '0' then
            raw_comp_done <= '1';
            raw_comp_state <= 0;
          end if;

        when others =>
          raw_comp_state <= 0;
      end case;
    end if;

    raw_comp_fifo_avail <= fifo_avail_v;
    raw_comp_head_valid <= head_valid_v;
    raw_comp_head_wait  <= head_wait_v;
    raw_comp_fifo_wr_ptr <= fifo_wr_v;
    raw_comp_fifo_rd_ptr <= fifo_rd_v;
    raw_comp_fifo_count <= fifo_count_v;
  END IF;
  END PROCESS;

  -- Word FIFO storage: single write site + registered read -> M9K.
  raw_comp_ram_proc : PROCESS (CLK)
  BEGIN
    IF RISING_EDGE(CLK) THEN
      IF raw_comp_fifo_we = '1' THEN
        raw_comp_fifo(raw_comp_fifo_waddr) <= raw_comp_fifo_wdata;
      END IF;
      raw_comp_fifo_q <= raw_comp_fifo(raw_comp_fifo_rd_ptr);
    END IF;
  END PROCESS;

  -- Generator load/start: dedicated process so FIFO writes and Start are not
  -- lost across the dispatch/streaming handshake timing.
  gen_ctl: PROCESS (CLK)
  BEGIN
    IF RISING_EDGE(CLK) THEN
      Gen_Load_We <= '0';
      Gen_Start <= '0';
      Gen_Clear <= disp_abort or disp_gen_stop;  -- abort clears FIFO; gen_stop also clears FIFO

      IF (disp_gen_load = '1' AND disp_gen_load_d = '0')
         OR (gen_reg_load_req = '1' AND gen_reg_load_req_d = '0') THEN
        IF disp_gen_load = '1' AND disp_gen_load_d = '0' THEN
          Gen_Load_Byte <= disp_gen_data;
        ELSE
          Gen_Load_Byte <= gen_reg_load_byte;
        END IF;
        Gen_Load_We <= '1';
        IF unsigned(gen_load_events) < 255 THEN
          gen_load_events <= std_logic_vector(unsigned(gen_load_events) + 1);
        END IF;
      END IF;
      disp_gen_load_d <= disp_gen_load;
      gen_reg_load_req_d <= gen_reg_load_req;

      -- Keep Start asserted long enough for the Bit_Engine to leave IDLE,
      -- then release it on the first busy edge.  Repeat-mode generators stay
      -- busy for the lifetime of a live ring, so waiting for Busy to fall
      -- would hold a level-sensitive Start command high indefinitely.
      IF disp_abort = '1' THEN
        gen_start_req <= '0';
        gen_load_events <= (others => '0');
      ELSIF disp_gen_start = '1' OR gen_start_pulse = '1' OR (pkt_ok = '1' AND pkt_cmd_active = CMD_GEN_START) THEN
        gen_start_req <= '1';
      ELSIF Gen_Busy = '1' AND gen_busy_d = '0' THEN
        gen_start_req <= '0';
      ELSIF Gen_Busy = '0' AND gen_busy_d = '1' THEN
        gen_start_req <= '0';
      END IF;
      gen_busy_d <= Gen_Busy;

      IF gen_start_req = '1' THEN
        Gen_Start <= '1';
      END IF;
    END IF;
  END PROCESS;

  -- Generated-capture FSM: guard period + GEN_START after ARM.
  -- gen_capture_active is set when Gen_Busy goes high and held until
  -- Full (capture buffer full), ensuring the loopback mux stays active
  -- until the capture completes — not tied to gen_busy duration alone.
  -- A running burst has no fixed duration limit: GENCAP_RUNNING ends when
  -- Gen_Busy falls and GENCAP_WAIT_FULL ends when the capture fills, so a
  -- legitimate burst of any length survives intact.  The countdown is only a
  -- watchdog for a generator that never finishes.
  gen_capture_fsm: PROCESS (CLK)
    VARIABLE guard_var : NATURAL range 0 to 1023 := 0;
    VARIABLE timeout_var : NATURAL range 0 to GEN_CAPTURE_WATCHDOG := 0;
    VARIABLE disp_gen_arm_d : STD_LOGIC := '0';
  BEGIN
    IF RISING_EDGE(CLK) THEN
      gen_start_pulse <= '0';
      IF disp_abort = '1' THEN
        gen_cap_state <= GENCAP_IDLE;
        gen_capture_active_i <= '0';
        gen_capture_done_i <= '0';
        gen_capture_error_i <= '0';
      ELSE
        CASE gen_cap_state IS
          WHEN GENCAP_IDLE =>
            IF disp_gen_arm = '1' AND disp_gen_arm_d = '0' THEN
              gen_capture_active_i <= '1';
              gen_capture_done_i <= '0';
              gen_capture_error_i <= '0';
              guard_var := 512;
              gen_cap_state <= GENCAP_GUARD;
            END IF;
          WHEN GENCAP_GUARD =>
            IF guard_var > 0 THEN
              -- Fixed settle delay, deliberately NOT on wd_tick: it decides
              -- when Gen_Start is issued (512 CLK cycles = 5.12 us), and no
              -- host-visible contract depends on quantising it.
              guard_var := guard_var - 1;
            ELSE
              gen_start_pulse <= '1';
              timeout_var := 125;   -- 125 wd_tick ticks = 2000 CLK cycles
              gen_cap_state <= GENCAP_WAIT_BUSY;
            END IF;
          WHEN GENCAP_WAIT_BUSY =>
            gen_start_pulse <= '1';
            -- Enter RUNNING on Gen_Busy only.  Gen_Start_Ack is a
            -- combinational "start issued and engine idle" level, so it also
            -- rises when nothing is loaded and the engine never starts; a
            -- start that never goes busy must fail the 2000-clock
            -- acknowledge timeout so the error flag still reports it.
            IF Gen_Busy = '1' THEN
              timeout_var := GEN_CAPTURE_WATCHDOG;
              -- Select the terminal behavior once, at start acknowledgment.
              -- The repeat-running state has no timeout/busy-fall predicate,
              -- keeping the ordinary running path and its timing cone small.
              IF gen_repeat_int = '1' THEN
                gen_cap_state <= GENCAP_RUNNING_REPEAT;
              ELSE
                gen_cap_state <= GENCAP_RUNNING;
              END IF;
            ELSIF Gen_Start_Reject = '1' OR timeout_var = 0 THEN
              gen_cap_state <= GENCAP_ERROR;
            ELSIF wd_tick = '1' THEN
              timeout_var := timeout_var - 1;
            END IF;
          WHEN GENCAP_RUNNING =>
            gen_start_pulse <= '0';
            IF Gen_Busy = '0' AND gen_busy_d = '1' THEN
              gen_cap_state <= GENCAP_WAIT_FULL;
            ELSIF timeout_var = 0 THEN
              gen_cap_state <= GENCAP_ERROR;
            ELSIF wd_tick = '1' THEN
              timeout_var := timeout_var - 1;
            END IF;
          WHEN GENCAP_RUNNING_REPEAT =>
            -- A repeating generator is deliberately busy for the lifetime
            -- of a continuous ring capture.  Abort is the explicit teardown
            -- path, handled by the enclosing disp_abort branch.
            gen_start_pulse <= '0';
          WHEN GENCAP_WAIT_FULL =>
            gen_start_pulse <= '0';
            IF full_sync = '1' THEN
              gen_capture_active_i <= '0';
              gen_capture_done_i <= '1';
              gen_cap_state <= GENCAP_DONE;
            END IF;
          WHEN GENCAP_DONE =>
            gen_start_pulse <= '0';
            NULL;
          WHEN GENCAP_ERROR =>
            gen_start_pulse <= '0';
            gen_capture_error_i <= '1';
            gen_capture_active_i <= '0';
            gen_cap_state <= GENCAP_IDLE;
          WHEN OTHERS =>
            NULL;
        END CASE;
      END IF;
      disp_gen_arm_d := disp_gen_arm;
    END IF;
  END PROCESS;

  -- Gen-FIFO depth invariant (simulation-only check)
  -- pragma translate_off
  assert GEN_FIFO_DEPTH > 0 report "GEN_FIFO_DEPTH must be > 0" severity failure;
  -- pragma translate_on

  -- CDC: Full is a level generated in the FLA pclk domain and consumed here in
  -- the CLK domain; synchronise it once and use full_sync everywhere.
  full_sync_proc: process(CLK)
  begin
    if rising_edge(CLK) then
      full_s1   <= Full;
      full_sync <= full_s1;
    end if;
  end process;

  -- Bring-up/status preamble: run flags plus sticky SPI packet diagnostics.
  -- Registered on sys_clk before crossing to fast_clk SPI slave domain.
  spi_preamble <= Run & Run_OLS & full_sync & '1' & "0000";
  process(CLK)
  begin
    if rising_edge(CLK) then
      spi_preamble_r <= spi_preamble;
    end if;
  end process;

  Gen_Proto    <= gen_proto_int;
  Gen_Baud_Div <= gen_baud_div_int;
  Gen_TX_Pin   <= gen_tx_pin_int;
  Gen_SCL_Pin <= gen_scl_pin_int;
  Gen_DE_Pin <= gen_de_pin_int;
  Gen_DE_Enable <= gen_de_enable_int;
  Gen_CS_Pin <= gen_cs_pin_int;
  Gen_CS_Enable <= gen_cs_enable_int;
  Gen_MISO_Pin <= gen_miso_pin_int;
  Gen_MISO_Enable <= gen_miso_enable_int;
  Gen_I2C_Rd_Len <= gen_i2c_rd_len_int;
  Gen_I2C_Dev_R  <= gen_i2c_dev_r_int;
  Gen_I2C_Test   <= gen_i2c_test_int;
  Gen_SPI_Test   <= gen_spi_test_int;
  Gen_Repeat     <= gen_repeat_int;
  Gen_Finish     <= gen_finish_int;
  Gen_RS485_Pair <= gen_rs485_pair_int;
  Gen_Accel_Attach <= gen_accel_attach_int;
  Fast_Mode      <= fast_mode_i;
  Blk_Rd_Req_Tog <= blk_req_tog_i;
  Blk_Rd_Cancel_Tog <= blk_cancel_tog_i;
  -- A raw stream's base is block_rd_issue_addr / 2: START_RAW_STREAM loads
  -- it, and nothing else writes it while the stream holds CS (the FLA also
  -- latches the base at its request toggle). Block reads keep their own
  -- block_rd_addr copy, since a batch can stage the next address early.
  Blk_Rd_Base    <= TO_INTEGER(UNSIGNED(block_rd_issue_addr(22 downto 1)))
                    when raw_stream_req_active = '1'
                    else TO_INTEGER(UNSIGNED(block_rd_addr(22 downto 1)));
  Blk_Rd_Count   <= raw_blk_rd_count_cfg when raw_stream_req_active = '1'
                    else blk_rd_samples;
  Continuous_Mode <= continuous_mode_i;
  Narrow_Enable <= narrow_enable_i;
  Narrow_Channel <= narrow_channel_i;
  Narrow_Width <= narrow_width_i;
  Analog_Enable <= analog_enable_i;
  Analog_Only <= analog_only_i;
  Analog_Profile <= analog_profile_i;
  Analog_Channel <= analog_channel_i;
  Packed_Mode <= packed_mode_i;
  Packed_Analog_Only <= packed_analog_only_i;
  Packed_Pair <= packed_pair_i;
  Analog_Decimation <= analog_decimation_i;
  Buffer_Ack      <= (others => '0');  -- FLA frees its own continuous buffers
  Armed          <= Run_OLS;
  Rate_Tog       <= rate_tog_i;
  Gen_Capture_Tx_Channel <= gen_capture_tx_channel_i;
  Gen_Capture_Scl_Channel <= gen_capture_scl_channel_i;
  Gen_Capture_CS_Channel <= gen_capture_cs_channel_i;
  Gen_Capture_CS_Enable <= gen_capture_cs_enable_i;
  Gen_Capture_MISO_Channel <= gen_capture_miso_channel_i;
  Gen_Capture_MISO_Enable <= gen_capture_miso_enable_i;
  Gen_Capture_Active <= gen_capture_active_i;
  -- Pin_Map_Write is driven from the main process (default low, pulsed in CMD_PIN_MAP handler)

  Interface_Mode <= '1';

  -- Mux TX_Data between UART path (UART mode) and packet protocol (SPI mode)
  Rd_Fifo_RdReq <= '1' when block_fifo_rdreq = '1'
                           or raw_fifo_rdreq = '1'
                           or raw_comp_fifo_rdreq = '1' else '0';

  spi_tx_mux : block
    signal spi_tx_tdata : std_logic_vector(7 downto 0) := x"FF";
  begin
    spi_tx_tdata <= raw_stream_tx_byte when raw_stream_tx_sel = '1' else pkt_tx_byte;
      SPI_Slave1 : SPI_Slave2
      PORT MAP (
        sys_clk    => CLK,
        fast_clk   => FAST_CLK,
      reset      => '0',
      SCK        => SPI_SCK,
      MOSI       => SPI_MOSI,
      MISO       => SPI_MISO,
      CS_n       => SPI_CS,
      TX_Data    => spi_tx_tdata,
      SPI_Preamble   => spi_preamble_r,
        TX_Ready   => spi_tx_ready_i,
        RX_Data    => SPI_RX_Data,
        RX_Valid   => SPI_RX_Valid,
        CS_Rise    => spi_cs_rise
      );
  end block;

  -- ── SPI Packet Protocol (parallel path, SPI mode only) ───────────
  -- Decode SPI byte stream into framed packets
  pkt_rx_inst : spi_packet_rx
  PORT MAP (
    clk         => CLK,
    rst         => '0',
    rx_byte     => SPI_RX_Data,
    rx_valid    => SPI_RX_Valid,
    cs_rise     => spi_cs_rise,
    seq         => pkt_seq,
    payload_len => pkt_payload_len,
    payload_byte   => pkt_payload_byte,
    payload_valid  => pkt_payload_valid,
    cmd_active     => pkt_cmd_active,
    packet_ok   => pkt_ok,
    packet_err  => pkt_err,
    in_packet   => pkt_in_packet,
    err_bad_crc  => open,
    err_bad_sync => open,
    err_oversize => open
  );

  -- Index_Hold: freeze request for the FLA's pclk-domain index snapshot.
  -- Asserted for the whole frame body (in_packet) and kept for one more cycle
  -- by pkt_ok, which covers the cycle where in_packet has already fallen but
  -- the dispatcher is still in IDLE (it sees pkt_ok in that cycle and is in
  -- EXEC in the next). Because this register is a pure function of
  -- (in_packet or pkt_ok) it is high through that EXEC cycle and low from the
  -- following cycle: the dispatcher samples the index ports only in EXEC.
  -- Idle bytes outside a frame never raise in_packet, so they never hold.
  index_hold_proc: process(CLK)
  begin
    if rising_edge(CLK) then
      index_hold_r <= pkt_in_packet or pkt_ok;
    end if;
  end process;
  Index_Hold <= index_hold_r;

  -- ── RX payload header capture & GEN_LOAD streaming ───────────────
  -- Captures first 8 payload bytes for quick dispatch access.
  -- Routes GEN_LOAD payload bytes to disp_gen_data (caught by main process).
  rx_stream_handler: process(CLK)
  begin
    if rising_edge(CLK) then
      disp_gen_load <= '0';
      if pkt_payload_valid = '1' then
        if rx_header_idx < 8 then
          rx_payload_header(rx_header_idx) <= pkt_payload_byte;
          rx_header_idx <= rx_header_idx + 1;
        end if;
        if pkt_cmd_active = CMD_GEN_LOAD then
          disp_gen_data <= pkt_payload_byte;
          disp_gen_load <= '1';
        end if;
      end if;
      if pkt_ok = '1' or pkt_err = '1' then
        rx_header_idx <= 0;
      end if;
    end if;
  end process;
  rx_header_len <= pkt_payload_len;

  -- ── SPI Packet Protocol: Dispatch & Response Builder (streaming) ─
  -- All control registers are small (no wide payload buses).
  -- Block read data is streamed directly from block_buf to the TX.
  spi_pkt_dispatch: process(CLK)
    type state_t is (IDLE, EXEC, WAIT_BLOCK, BUILD_RSP, FEED_TX, WAIT_TX,
                     RAW_WAIT_DRAIN, RAW_WAIT_READY, LIVE_WAIT_DRAIN,
                     RAW_STREAM);
    variable st : state_t := IDLE;
    variable rsp_seq_v : std_logic_vector(7 downto 0) := (others => '0');
    variable rsp_stat_v : std_logic_vector(7 downto 0) := ST_OK;
    variable rsp_len_v : natural range 0 to MAX_TX_PAYLOAD_BYTES := 0;
    -- Small response buffer (24 bytes covers status metadata responses)
    type rspbuf_t is array(0 to 23) of std_logic_vector(7 downto 0);
    variable rsp_buf : rspbuf_t;
    variable rsp_buf_len : natural range 0 to 24 := 0;
    variable rsp_buf_idx : natural range 0 to 24 := 0;
    variable reg_val : std_logic_vector(31 downto 0) := (others => '0');
    -- Block-read streaming state
    variable blk_bytes_sent : natural range 0 to MAX_TX_PAYLOAD_BYTES := 0;
    -- Flag: true when payload comes from block_buf, not rsp_buf
    variable feeding_block : boolean := false;
    variable feed_wait_ready_low : boolean := false;
    variable block_last_v : boolean := false;
    -- A normal 512-sample block read completes in ~5000 CLK cycles (~50 us at
    -- 100 MHz); 3125 wd_tick ticks (x16 = 50000 CLK cycles, 500 us) gives ~10x
    -- margin before the watchdog declares a stall.
    constant BLOCK_WD_MAX : natural := 3125;
    -- Watchdog for WAIT_BLOCK. A healthy block read completes in a few thousand
    -- CLK cycles; if block_rd_ack has not arrived well past that the stream has
    -- stalled (read issued during continuous capture), so give up and recover
    -- rather than hang the whole command dispatcher forever.
    variable block_wd : natural range 0 to BLOCK_WD_MAX := 0;
    variable raw_start_pending : boolean := false;
    variable raw_words_rem : unsigned(14 downto 0) := (others => '0');
    -- Keep the direct-live count out of the legacy SDRAM raw-stream counter.
    -- The latter is a 15-bit decrementing counter in the packet dispatcher;
    -- sharing it with the live command adds another wide mux/compare cone to
    -- the 100 MHz path. Continuous live mode uses this as an active sentinel
    -- and never decrements it; finite compact mode decrements it per sample.
    variable raw_live_words_rem : natural range 0 to 16384 := 0;
    variable raw_fetch_state : natural range 0 to 2 := 0;
    variable raw_word : std_logic_vector(15 downto 0) := (others => '0');
    variable raw_have_word : boolean := false;
    variable raw_byte_hi_next : boolean := false;
    variable raw_live_source : boolean := false;
    variable raw_live_compact : boolean := false;
    -- Framed live mode is a held-CS continuous stream. Each wire byte carries
    -- one four-bit token in its low nibble: bit 3 is valid and bits 2:0 are
    -- CH13..CH15. A zero token is an explicit source-starved idle, never a
    -- stale MISO byte. The host clocks this stream until it has decoded the
    -- requested amount, so no command/ACK gap can accumulate in the FIFO.
    variable raw_live_framed : boolean := false;
    variable raw_live_continuous : boolean := false;
    variable raw_live_packed : boolean := false;
    variable raw_live_two_bit : boolean := false;
    variable raw_live_tagged : boolean := false;
    -- Direct live compact transport packs eight 3-bit capture words into
    -- three SPI bytes. The capture FIFO still stores one word per accepted
    -- sample; these variables only reduce the wire representation.
    variable raw_live_pack_value : std_logic_vector(23 downto 0) :=
      (others => '0');
    variable raw_live_pack_count : natural range 0 to 8 := 0;
    variable raw_live_pack_bytes : natural range 0 to 4 := 0;
    variable raw_live_pack_byte_idx : natural range 0 to 3 := 0;
    variable raw_live_pack_marker : boolean := false;
    variable raw_live_pack_sync_sent : boolean := false;
    variable raw_live_pack_current_byte : std_logic_vector(7 downto 0) :=
      (others => '0');
    -- The raw FIFO is fed by an asynchronous block-read request.  Do not
    -- advertise ST_STREAM_ACTIVE until the first word has crossed into this
    -- clock domain: the SPI master starts clocking sample bytes immediately
    -- after the response frame, and an early response otherwise shifts stale
    -- bytes into the first sample.  The watchdog keeps a genuinely empty or
    -- wedged request from monopolising the command dispatcher.
    -- A full direct compact window is staged before its fixed-length SPI
    -- response is admitted. A missing source must still fail within a
    -- bounded interval, but lower-rate windows need more than one millisecond
    -- to fill. The bound is 20 ms: 125,000 wd_tick ticks (x16 = 2,000,000 CLK
    -- cycles at 100 MHz). The old 20-cycle sub-counter and its procedure are
    -- gone -- the shared tick provides the prescale.
    constant RAW_READY_WD_MAX : natural := 125000;
    variable raw_ready_wd : natural range 0 to RAW_READY_WD_MAX := 0;
    -- Compressed-stream byte serializer state: which byte of the current
    -- output word is next, and whether that word is a 0x0000 idle filler
    -- (FIFO was empty at the word boundary) rather than a real FIFO word.
    variable raw_comp_bhi : std_logic := '0';
    variable raw_comp_word_idle : boolean := false;
  begin
    if rising_edge(CLK) then
      -- Defaults
      disp_tx_build <= '0';
      disp_arm <= '0';
      disp_gen_arm <= '0';
      disp_abort <= '0';
      disp_reg_write <= '0';
      disp_gen_start <= '0';
      disp_tx_payload_vld <= '0';
      block_rd_kill <= '0';
      Gen_RX_Re <= '0';
      block_rd_issue_req <= '0';
      block_rd_release <= '0';
      disp_ack_done <= '0';
      raw_blk_req_fire <= '0';
      raw_fifo_rdreq <= '0';
      live_fifo_rdreq <= '0';
      raw_comp_pop <= '0';
      disp_gen_stop <= '0';

      -- (The idle-loop SDRAM prefetch that used to live here was removed:
      -- a prefetch block read was never released by anyone — its ack/pending
      -- stuck high until the next host WAIT_BLOCK consumed the stale ack and
      -- served the WRONG address's data while the host request's own issue
      -- was silently swallowed. During continuous capture it also reissued
      -- endlessly as Oldest advanced, stealing the SDRAM bus from the write
      -- pump. It only existed to feed the abandoned compressed-streaming
      -- path. See tb_batched_reads.)
      if disp_arm = '1' then
        raw_stream_tx_sel <= '0';
        raw_stream_req_active <= '0';
        raw_stream_comp_mode <= '0';
        raw_start_pending := false;
        raw_words_rem := (others => '0');
        raw_live_words_rem := 0;
        live_stream_arm <= '0';
        raw_live_source := false;
        raw_live_compact := false;
        raw_live_framed := false;
        raw_live_continuous := false;
        raw_live_packed := false;
        raw_live_two_bit := false;
        raw_live_tagged := false;
        raw_live_pack_value := (others => '0');
        raw_live_pack_count := 0;
        raw_live_pack_bytes := 0;
        raw_live_pack_byte_idx := 0;
        raw_live_pack_marker := false;
        raw_live_pack_sync_sent := false;
      elsif disp_abort = '1' then
        raw_stream_tx_sel <= '0';
        raw_stream_req_active <= '0';
        raw_stream_comp_mode <= '0';
        raw_start_pending := false;
        raw_words_rem := (others => '0');
        raw_live_words_rem := 0;
        live_stream_arm <= '0';
        raw_live_source := false;
        raw_live_compact := false;
        raw_live_framed := false;
        raw_live_continuous := false;
        raw_live_packed := false;
        raw_live_two_bit := false;
        raw_live_tagged := false;
        raw_live_pack_value := (others => '0');
        raw_live_pack_count := 0;
        raw_live_pack_bytes := 0;
        raw_live_pack_byte_idx := 0;
        raw_live_pack_marker := false;
        raw_live_pack_sync_sent := false;
      end if;
        if raw_blk_req_fire = '1' then
          raw_rd_issued <= '1';
        end if;
        -- Clear streaming mode on CS rise (host drops SPI chip select).
        -- Also flag the residual Rd_Fifo entries so the drain logic below
        -- flushes them before the next command reuses the FIFO read path.
        -- A raw stream's readout is cancelled first (see raw_rd_issued).
        -- Block reads never set raw_rd_issued, so a CS rise between a
        -- CMD_READ_CAPTURE request and its response is not affected.
        if spi_cs_rise = '1' then
          if raw_rd_issued = '1' or raw_blk_req_fire = '1' then
            blk_cancel_tog_i <= not blk_cancel_tog_i;
          end if;
          raw_rd_issued <= '0';
          raw_stream_tx_sel <= '0';
          raw_stream_req_active <= '0';
          raw_stream_comp_mode <= '0';
        raw_start_pending := false;
        raw_words_rem := (others => '0');
        raw_live_words_rem := 0;
        -- A direct live stream is made of several CS-held chunks. Preserve
        -- the capture-tap arm between those chunks; CMD_ABORT_CAPTURE (or a
        -- subsequent non-live stream command) explicitly disarms it.
        if (not raw_live_source) or raw_live_continuous then
          live_stream_arm <= '0';
          raw_live_source := false;
          raw_live_compact := false;
          raw_live_framed := false;
          raw_live_continuous := false;
          raw_live_packed := false;
          raw_live_two_bit := false;
          raw_live_tagged := false;
          raw_live_pack_value := (others => '0');
          raw_live_pack_count := 0;
          raw_live_pack_bytes := 0;
          raw_live_pack_byte_idx := 0;
          raw_live_pack_marker := false;
          raw_live_pack_sync_sent := false;
        end if;
        if st = RAW_STREAM then
          st := IDLE;
        end if;
        raw_fifo_drain_active <= '1';
      end if;

      -- Keep the live FIFO empty between direct sessions. While a session is
      -- armed, only the RAW fetch state may consume it.
      if live_stream_arm = '0' and live_fifo_empty = '0' then
        live_fifo_rdreq <= '1';
      end if;

      if (raw_start_pending or st = RAW_STREAM)
         and raw_stream_comp_mode = '0'
         -- Compact direct streams are admitted only after the complete
         -- requested window is staged. Otherwise the SPI master clocks a
         -- fixed byte count while the FIFO is empty and MISO retains an old
         -- byte, which is indistinguishable from a real waveform sample.
         -- Their RAW_WAIT_READY branch gates on live_fifo_rdusedw, so the
         -- fetch must stay parked while the window accumulates. Every other
         -- path (notably the SDRAM raw stream) must keep fetching during
         -- RAW_WAIT_READY, whose readiness test IS raw_have_word; excluding it
         -- unconditionally wedged that path until the 1 ms BUSY watchdog.
         and (st /= RAW_WAIT_READY
              or not (raw_live_source and raw_live_compact))
         and (not raw_live_source or live_stream_arm = '1') then
        if (not raw_have_word)
           and ((raw_live_source and raw_live_words_rem > 0)
                or ((not raw_live_source)
                    and raw_words_rem /= to_unsigned(0, raw_words_rem'length))) then
          case raw_fetch_state is
            when 0 =>
              if raw_live_source then
                if live_fifo_empty = '0' then
                  -- The direct FIFO is show-ahead, but rdreq is a registered
                  -- signal.  Request the pop first and latch q in the next
                  -- dispatcher cycle; latching here sees the current head
                  -- again on the cycle the FIFO accepts rdreq and duplicates
                  -- every live sample on the wire.
                  live_fifo_rdreq <= '1';
                  raw_fetch_state := 1;
                end if;
              elsif Rd_Fifo_Empty = '0' then
                raw_fifo_rdreq <= '1';
                raw_fetch_state := 1;
              end if;
            when 1 =>
              if raw_live_source then
                -- The show-ahead q value is the word popped by the request
                -- from the previous cycle.  Capture it before issuing the
                -- next request so the direct FIFO is consumed exactly once.
                raw_word := (others => '0');
                raw_word(14 downto 13) := live_fifo_q;
                raw_have_word := true;
                raw_fetch_state := 0;
              else
                raw_fetch_state := 2;
              end if;
            when others =>
              raw_word := Rd_Fifo_Q;
              raw_have_word := true;
              raw_fetch_state := 0;
          end case;
        end if;
      else
        raw_fetch_state := 0;
        raw_have_word := false;
        if raw_stream_comp_mode = '0' then
          raw_byte_hi_next := false;
        end if;
      end if;

      -- Drain residual Rd_Fifo entries left from a raw-stream session.
      -- The raw stream ends on CS rise (handled above); by that time the FLA
      -- has finished streaming every requested sample into the dcfifo, but
      -- straggler words that were enqueued but never read by the raw-stream
      -- byte shifter remain.  Without this drain, the next CMD_READ_CAPTURE
      -- reads stale FIFO data first, corrupting the block payload.
      -- Pop every other cycle: rdreq is registered, so on the cycle after a
      -- pop Rd_Fifo_Empty does not yet reflect it, and popping again there
      -- read an empty FIFO whenever the last word was taken.
      -- The drain ends on an empty FIFO only once the next command has left
      -- IDLE. A command is a whole SPI packet after the CS rise (microseconds),
      -- far longer than a cancelled readout's last word needs to arrive; an
      -- earlier end let late words through to the next read.
      if raw_fifo_drain_active = '1' then
        if Rd_Fifo_Empty = '0' then
          if raw_fifo_rdreq = '0' then
            raw_fifo_rdreq <= '1';
          end if;
        elsif st /= IDLE then
          raw_fifo_drain_active <= '0';
        end if;
      end if;

      case st is
        when IDLE =>
          if pkt_ok = '1' then
            rsp_seq_v := pkt_seq;
            rsp_stat_v := ST_OK;
            rsp_len_v := 0;
            rsp_buf_len := 0;
            feeding_block := false;
            feed_wait_ready_low := false;
            st := EXEC;
          end if;

        when EXEC =>
          case pkt_cmd_active is
            when CMD_PING =>
              rsp_buf(0) := x"01";
              rsp_buf(1) := x"01";
              rsp_buf(2) := x"00";
              rsp_buf_len := 3;
              rsp_len_v := 3;
              st := BUILD_RSP;

            when CMD_GET_STATUS =>
              -- DONE is a sticky host contract and must outrank the live
              -- Run/Armed levels. Otherwise a short Full pulse latches DONE in
              -- payload byte 23 while the primary status misleadingly returns
              -- ARMED/BUSY, so a normal status poll can miss completion.
              if done_latched = '1' then
                rsp_stat_v := ST_CAPTURE_DONE;
              elsif Run_OLS = '1' and Run = '0' then
                rsp_stat_v := ST_CAPTURE_ARMED;
              elsif Run = '1' and full_sync = '0' then
                rsp_stat_v := ST_CAPTURE_BUSY;
              else
                rsp_stat_v := ST_CAPTURE_IDLE;
              end if;
              rsp_buf(0) := Gen_Fifo_Count;
              rsp_buf(2) := gen_load_events;
              rsp_buf(1)(0) := Gen_Busy;
              rsp_buf(1)(1) := gen_start_req;
              rsp_buf(1)(7 downto 2) := (others => '0');
              rsp_buf(3) := capture_seq(7 downto 0);
              rsp_buf(4) := capture_seq(15 downto 8);
              rsp_buf(5) := capture_seq(23 downto 16);
              rsp_buf(6) := capture_seq(31 downto 24);
              rsp_buf(7) := Producer_Index(7 downto 0);
              rsp_buf(8) := Producer_Index(15 downto 8);
              rsp_buf(9) := Producer_Index(23 downto 16);
              rsp_buf(10) := Producer_Index(31 downto 24);
              rsp_buf(11) := Oldest_Index(7 downto 0);
              rsp_buf(12) := Oldest_Index(15 downto 8);
              rsp_buf(13) := Oldest_Index(23 downto 16);
              rsp_buf(14) := Oldest_Index(31 downto 24);
              rsp_buf(15) := Newest_Index(7 downto 0);
              rsp_buf(16) := Newest_Index(15 downto 8);
              rsp_buf(17) := Newest_Index(23 downto 16);
              rsp_buf(18) := Newest_Index(31 downto 24);
              rsp_buf(19) := Overrun_Count(7 downto 0);
              rsp_buf(20) := Overrun_Count(15 downto 8);
              rsp_buf(21) := Overrun_Count(23 downto 16);
              rsp_buf(22) := Overrun_Count(31 downto 24);
              rsp_buf(23)(0) := done_latched;
              rsp_buf(23)(7 downto 1) := (others => '0');
              rsp_buf_len := 24;
              rsp_len_v := 24;
              st := BUILD_RSP;

            when CMD_GET_METADATA =>
              rsp_buf(0) := x"10";
              rsp_buf(1) := x"10";  -- 16 channels
              rsp_buf(2) := x"00";
              rsp_buf(3) := x"F0";
              rsp_buf(4) := x"01";
              -- bytes 5-8: SAMPLE_CLK_HZ in kHz, little-endian uint32
              -- (constant declared near the top; sliced type conversions are
              -- not portable to GHDL)
              rsp_buf(5) := SAMPLE_CLK_KHZ_SLV(7 downto 0);
              rsp_buf(6) := SAMPLE_CLK_KHZ_SLV(15 downto 8);
              rsp_buf(7) := SAMPLE_CLK_KHZ_SLV(23 downto 16);
              rsp_buf(8) := SAMPLE_CLK_KHZ_SLV(31 downto 24);
              -- byte 9: feature flags. bit0 = 24-bit REG_GEN_BAUD divider
              -- (Bit_Engine supports symbol rates down to ~6 Hz at 100 MHz;
              -- without it the divider is 16-bit with a ~1.5 kHz floor).
              -- bit0 = 24-bit generator divider, bit1 = direct live FIFO,
              -- bit2 = framed held-CS live stream (continuous waveform).
              rsp_buf(9) := x"0F";
              -- byte 10: image feature flags (second flag byte). Old hosts read
              -- only bytes 0-9 (they check len >= 10), so the extra bytes are
              -- backwards compatible.
              --   bit0 = SDRAM read data is true (read-timing fix: data is
              --          latched inside the chip's CL3 window)
              --   bit1 = dropped-sample counter present (REG 0x60 bits 15:0)
              --   bit2 = RLE stream flush fixed (the final run is always sent)
              --   bit3 = continuous capture does not lose samples to host reads
              --   bit4 = narrow 200 MHz capture loses no samples
              --   bit5 = generator capture has no fixed 50 ms limit
              --   bit7 = narrow packs 1/2/4/8 channels (REG_FLAGS 22:21)
              rsp_buf(10) := IMAGE_FEATURES2;
              -- byte 11: image generation (increments with each image that
              -- changes host-visible behaviour).
              rsp_buf(11) := IMAGE_GENERATION;
              rsp_buf_len := 12;
              rsp_len_v := 12;
              st := BUILD_RSP;

            when CMD_ARM_CAPTURE =>
              disp_arm <= '1';
              rsp_stat_v := ST_CAPTURE_ARMED;
              st := BUILD_RSP;

            when CMD_ABORT_CAPTURE =>
              disp_abort <= '1';
              rsp_stat_v := ST_CAPTURE_IDLE;
              st := BUILD_RSP;

            when CMD_START_RAW_STREAM =>
              if rx_header_len >= 8 then
                raw_live_source := false;
                raw_live_compact := false;
                live_stream_arm <= '0';
                reg_val(7 downto 0)   := rx_payload_header(0);
                reg_val(15 downto 8)  := rx_payload_header(1);
                reg_val(23 downto 16) := rx_payload_header(2);
                block_rd_issue_addr   <= reg_val(22 downto 0);
                reg_val(7 downto 0) := rx_payload_header(4);
                reg_val(15 downto 8) := rx_payload_header(5);
                reg_val(23 downto 16) := rx_payload_header(6);
                reg_val(31 downto 24) := rx_payload_header(7);
                raw_blk_rd_count_cfg <= TO_INTEGER(UNSIGNED(reg_val(14 downto 0)));
                raw_stream_req_active <= '1';
                if comp_enable_i = '1' then
                  raw_stream_comp_mode <= '1';
                else
                  raw_stream_comp_mode <= '0';
                end if;
                raw_words_rem := unsigned(reg_val(14 downto 0));
                raw_start_pending := (raw_words_rem /= to_unsigned(0, raw_words_rem'length));
                raw_have_word := false;
                raw_fetch_state := 0;
                raw_byte_hi_next := false;
                raw_comp_bhi := '0';
                raw_comp_word_idle := false;
                rsp_buf(0) := Producer_Index(7 downto 0);
                rsp_buf(1) := Producer_Index(15 downto 8);
                rsp_buf(2) := Producer_Index(23 downto 16);
                rsp_buf(3) := Producer_Index(31 downto 24);
                rsp_buf(4) := Oldest_Index(7 downto 0);
                rsp_buf(5) := Oldest_Index(15 downto 8);
                rsp_buf(6) := Oldest_Index(23 downto 16);
                rsp_buf(7) := Oldest_Index(31 downto 24);
                rsp_buf_len := 8;
                rsp_len_v := 8;
                rsp_stat_v := ST_STREAM_ACTIVE;
                raw_ready_wd := 0;
                -- In uncompressed mode the first FIFO word is the stream's
                -- first byte.  A CS rise from the previous command may still
                -- be draining residual read-FIFO words; wait for that drain
                -- before toggling a new SDRAM request so the two rdreq paths
                -- cannot consume one another's data.  Then wait for the first
                -- real word before building the ACK.  The compressed path
                -- deliberately emits explicit idle words and keeps its
                -- existing immediate handoff behavior.
                if comp_enable_i = '0'
                   and raw_words_rem /= to_unsigned(0, raw_words_rem'length) then
                  if raw_fifo_drain_active = '1' then
                    st := RAW_WAIT_DRAIN;
                  else
                    raw_blk_req_fire <= '1';
                    st := RAW_WAIT_READY;
                  end if;
                else
                  raw_blk_req_fire <= '1';
                  st := BUILD_RSP;
                end if;
              else
                rsp_stat_v := ST_BAD_LEN;
                raw_start_pending := false;
                raw_words_rem := (others => '0');
                st := BUILD_RSP;
              end if;

            when CMD_START_LIVE_STREAM =>
              -- The direct stream has no ring cursor. It arms the small
              -- FAST_CLK->CLK FIFO only after stale words have drained, then
              -- reuses the proven CS-held byte serializer below.
              IF rx_header_len >= 4 THEN
                reg_val := (others => '0');
                reg_val(7 downto 0) := rx_payload_header(0);
                reg_val(15 downto 8) := rx_payload_header(1);
                reg_val(23 downto 16) := rx_payload_header(2);
                reg_val(31 downto 24) := rx_payload_header(3);
                -- bit31 selects legacy compact 3-bit windows. bit30 selects
                -- the framed held-CS stream; in that mode a zero sample count
                -- means "run until CS rises" and is valid.
                IF ((unsigned(reg_val(14 downto 0)) = to_unsigned(0, 15))
                    AND reg_val(30) = '0')
                   OR unsigned(reg_val(14 downto 0)) > to_unsigned(16384, 15) THEN
                  rsp_stat_v := ST_BAD_LEN;
                  st := BUILD_RSP;
                ELSE
                  raw_live_source := true;
                  raw_live_compact := (reg_val(31) = '1') or
                                      (reg_val(29) = '1');
                  raw_live_framed := (reg_val(30) = '1');
                  raw_live_packed := raw_live_framed and
                                     (reg_val(29) = '1');
                  raw_live_two_bit := raw_live_packed and
                                      (reg_val(27) = '1');
                  -- Fixed-width packed records are the live transport
                  -- contract.  Keep bit 25 reserved for compatibility, but
                  -- do not synthesize the optional nibble-expansion path: it
                  -- doubles wire traffic and costs scarce MAX10 logic.
                  raw_live_tagged := false;
                  raw_live_continuous := raw_live_framed and
                                         (unsigned(reg_val(14 downto 0)) =
                                          to_unsigned(0, 15));
                  raw_live_pack_value := (others => '0');
                  raw_live_pack_count := 0;
                  raw_live_pack_bytes := 0;
                  raw_live_pack_byte_idx := 0;
                  raw_live_pack_marker := false;
                  raw_live_pack_sync_sent := false;
                  raw_stream_req_active <= '0';
                  raw_stream_comp_mode <= '0';
                  raw_live_words_rem := TO_INTEGER(UNSIGNED(reg_val(14 downto 0)));
                  if raw_live_continuous then
                    -- Keep the fetch sequencer live until CS teardown. The
                    -- count is not a finite endpoint in this mode.
                    raw_live_words_rem := 16384;
                  end if;
                  raw_start_pending := (raw_live_words_rem /= 0);
                  raw_have_word := false;
                  raw_fetch_state := 0;
                  raw_byte_hi_next := false;
                  raw_ready_wd := 0;
                  -- A direct stream reports zeroed reserved cursor fields.
                  -- The host uses the same ACK parser as the SDRAM stream.
                  rsp_buf(0) := x"00";
                  rsp_buf(1) := x"00";
                  rsp_buf(2) := x"00";
                  rsp_buf(3) := x"00";
                  -- Direct streams use the second reserved cursor word as a
                  -- transport-status word. Bit 0 means the bounded live FIFO
                  -- overflowed and the waveform is discontinuous.
                  IF live_fifo_overflow_s2 = '1' THEN
                    rsp_buf(4) := x"01";
                  ELSE
                    rsp_buf(4) := x"00";
                  END IF;
                  rsp_buf(5) := x"00";
                  rsp_buf(6) := x"00";
                  rsp_buf(7) := x"00";
                  rsp_buf_len := 8;
                  rsp_len_v := 8;
                  rsp_stat_v := ST_STREAM_ACTIVE;
                  if live_stream_arm = '1' then
                    -- Consecutive direct chunks share the same armed FIFO;
                    -- do not drain the samples that arrived between CS
                    -- transactions.
                    st := RAW_WAIT_READY;
                  else
                    st := LIVE_WAIT_DRAIN;
                  end if;
                END IF;
              ELSE
                rsp_stat_v := ST_BAD_LEN;
                st := BUILD_RSP;
              END IF;

            when CMD_ACK_CAPTURE_DONE =>
              -- The sequence compare reads rx_payload_header directly.
              disp_ack_done <= '1';
              st := BUILD_RSP;

            when CMD_READ_CAPTURE =>
              if rx_header_len >= 4 then
                block_rd_issue_addr(7 downto 0)   <= rx_payload_header(0);
                block_rd_issue_addr(15 downto 8)  <= rx_payload_header(1);
                block_rd_issue_addr(22 downto 16) <= rx_payload_header(2)(6 downto 0);
                block_rd_issue_req <= '1';
                block_wd := 0;
                st := WAIT_BLOCK;
              else
                rsp_stat_v := ST_BAD_LEN;
                st := BUILD_RSP;
              end if;

            when CMD_WRITE_REG =>
              if rx_header_len >= 5 then
                disp_reg_addr <= rx_payload_header(0);
                disp_reg_wdata(7 downto 0)   <= rx_payload_header(1);
                disp_reg_wdata(15 downto 8)  <= rx_payload_header(2);
                disp_reg_wdata(23 downto 16) <= rx_payload_header(3);
                disp_reg_wdata(31 downto 24) <= rx_payload_header(4);
                disp_reg_write <= '1';
              else
                rsp_stat_v := ST_BAD_LEN;
              end if;
              st := BUILD_RSP;

            when CMD_READ_REG =>
              if rx_header_len >= 1 then
                reg_val := (others => '0');
                case rx_payload_header(0) is
                  when REG_DIVIDER | REG_SAMPLE_COUNT | REG_DELAY_COUNT
                     | REG_TRIGGER_MASK | REG_TRIGGER_VALUE
                     | REG_PATTERN_CTRL | REG_PATTERN_CHANNELS | REG_PATTERN_VALUE
                     | REG_PATTERN_MASK | REG_PATTERN_BAUD
                     | REG_GEN_PROTO | REG_GEN_BAUD | REG_GEN_PINS | REG_GEN_AUX_PINS
                     | REG_GEN_CAPTURE_TX_CHAN | REG_GEN_CAPTURE_SCL_CHAN
                     | REG_GEN_CAPTURE_AUX =>
                    reg_val := cfg_shadow_q;
                  when REG_FLAGS | REG_FAST_MODE =>
                    reg_val(0) := fast_mode_i;
                    reg_val(1) := continuous_mode_i;
                    reg_val(2) := ch_mode;
                    reg_val(3) := analog_enable_i;
                    reg_val(4) := analog_only_i;
                    reg_val(6 downto 5) := analog_profile_i;
                    reg_val(12 downto 8) := std_logic_vector(to_unsigned(analog_channel_i, 5));
                    reg_val(13) := narrow_enable_i;
                    reg_val(17 downto 14) := std_logic_vector(to_unsigned(narrow_channel_i, 4));
                    reg_val(19 downto 18) := compress_mode_i;
                    reg_val(20) := packed_mode_i;
                    reg_val(22 downto 21) := std_logic_vector(to_unsigned(narrow_width_i, 2));
                    reg_val(23) := packed_analog_only_i;
                    reg_val(7) := packed_pair_i;
                    reg_val(31 downto 24) := std_logic_vector(to_unsigned(analog_decimation_i, 8));
                  when REG_CONT_MODE =>
                    reg_val(0) := continuous_mode_i;
                  when REG_GEN_DATA =>
                    reg_val(0) := gen_i2c_test_int;
                    reg_val(1) := gen_spi_test_int;
                    reg_val(2) := gen_repeat_int;
                    reg_val(3) := gen_rs485_pair_int;
                    reg_val(4) := gen_accel_attach_int;
                    reg_val(5) := gen_finish_int;
                    reg_val(15 downto 8) := std_logic_vector(to_unsigned(gen_i2c_rd_len_int, 8));
                    reg_val(23 downto 16) := gen_i2c_dev_r_int;
                  when REG_GEN_RX_DATA =>
                    reg_val(7 downto 0)  := Gen_RX_Data;
                    reg_val(15 downto 8) := Gen_RX_Used;
                  when REG_CAPTURE_SEQ =>
                    reg_val := capture_seq;
                  when REG_PRODUCER_INDEX =>
                    reg_val := Producer_Index;
                  when REG_OLDEST_INDEX =>
                    reg_val := Oldest_Index;
                  when REG_NEWEST_INDEX =>
                    reg_val := Newest_Index;
                  when REG_OVERRUN_COUNT =>
                    reg_val := Overrun_Count;
                  when REG_DONE_LATCHED =>
                    reg_val(0) := done_latched;
                  when REG_PUMP_VALID_CYCLES =>
                    reg_val := Pump_Valid_Cycles;
                  when REG_PUMP_READY_CYCLES =>
                    reg_val := Pump_Ready_Cycles;
                  when REG_PUMP_ACCEPT_CYCLES =>
                    reg_val := Pump_Accept_Cycles;
                  when REG_PUMP_STALL_CYCLES =>
                    reg_val := Pump_Stall_Cycles;
                  when REG_PUMP_NODATA_CYCLES =>
                    reg_val := Pump_NoData_Cycles;
                  when REG_PUMP_OVERFLOW_COUNT =>
                    reg_val := Pump_Overflow_Count;
                  when REG_STREAM_DEBUG0 | REG_STREAM_DEBUG1 =>
                    reg_val := (others => '0');
                  when others => null;
                end case;
                rsp_buf(0) := reg_val(7 downto 0);
                rsp_buf(1) := reg_val(15 downto 8);
                rsp_buf(2) := reg_val(23 downto 16);
                rsp_buf(3) := reg_val(31 downto 24);
                rsp_buf_len := 4;
                -- Pop the RX FIFO on the address being READ (NOT
                -- disp_reg_addr, which only tracks register WRITES and
                -- left the FIFO stuck at its head byte forever).
                if rx_payload_header(0) = REG_GEN_RX_DATA then
                  Gen_RX_Re <= '1';
                end if;
                rsp_len_v := 4;
              else
                rsp_stat_v := ST_BAD_LEN;
              end if;
              st := BUILD_RSP;

            when CMD_GEN_START =>
              disp_gen_start <= '1';
              -- GEN_START is a normal framed command.  The old fire-and-hold
              -- implementation pulsed the generator but left the response
              -- state in EXEC, so the host saw no ACK and could not reliably
              -- distinguish acceptance from a stale/empty FIFO.
              rsp_stat_v := ST_OK;
              st := BUILD_RSP;
            when CMD_GEN_STOP =>
              disp_gen_stop <= '1';
              st := BUILD_RSP;

            when CMD_GEN_LOAD =>
              -- GEN_LOAD payload bytes were already written to Gen_Load_Byte
              -- by rx_stream_handler during RX.  Nothing more to do.
              st := BUILD_RSP;

            when CMD_GEN_CAPTURE =>
              if gen_cap_state = GENCAP_IDLE then
                disp_gen_arm <= '1';
                disp_arm <= '1';
                rsp_stat_v := ST_CAPTURE_ARMED;
              else
                rsp_stat_v := ST_BUSY;
              end if;
              st := BUILD_RSP;

            when CMD_GEN_STATUS =>
              rsp_buf(0)(0) := Gen_Busy;
              rsp_buf(0)(1) := Gen_Start_Ack;
              rsp_buf(0)(2) := gen_capture_error_i;
              rsp_buf(0)(3) := gen_capture_active_i;
              rsp_buf(0)(4) := gen_capture_done_i;
              rsp_buf(0)(5) := Gen_Start_Reject;
              IF unsigned(Gen_Fifo_Count) > 0 THEN rsp_buf(0)(6) := '1'; ELSE rsp_buf(0)(6) := '0'; END IF;
              rsp_buf(0)(7) := Gen_Done_Pulse;
              rsp_buf_len := 1;
              rsp_len_v := 1;
              st := BUILD_RSP;

            when others =>
              rsp_stat_v := ST_BAD_CMD;
              st := BUILD_RSP;
          end case;

        when WAIT_BLOCK =>
          if block_rd_ack = '1' then
            rsp_len_v := blk_rsp_words * 2;
            block_rd_release <= '1';
            blk_bytes_sent := 0;
            feeding_block := true;
            st := BUILD_RSP;
          elsif block_wd >= BLOCK_WD_MAX then
            -- Stream stalled (e.g. block read during continuous capture). Kill
            -- the block-read FSM, drop the pending request, and return an empty
            -- error response so the dispatcher frees up for the next command
            -- instead of wedging the device until it is reconfigured.
            block_rd_kill <= '1';
            rsp_stat_v := ST_CAPTURE_IDLE;
            rsp_len_v := 0;
            st := BUILD_RSP;
          elsif wd_tick = '1' then
            block_wd := block_wd + 1;
          end if;

        when BUILD_RSP =>
          disp_tx_seq <= rsp_seq_v;
          disp_tx_status <= rsp_stat_v;
          disp_tx_len <= rsp_len_v;
          disp_tx_build <= '1';
          if rsp_len_v = 0 then
            st := WAIT_TX;
          else
            rsp_buf_idx := 0;
            feed_wait_ready_low := false;
            st := FEED_TX;
          end if;

        when FEED_TX =>
          if feed_wait_ready_low then
            if pkt_tx_payload_ready = '0' then
              feed_wait_ready_low := false;
            end if;
          elsif pkt_tx_payload_ready = '1' then
            if feeding_block then
              -- Stream from block_buf; rsp_len_v carries the exact byte count.
              -- One byte counter addresses the buffer: entry = byte / 2, low
              -- byte first. The last byte index is 1023, so the mod only
              -- keeps the simulator in range (it is bits 9:1 in hardware).
              if (blk_bytes_sent mod 2) = 0 then
                disp_tx_payload_in <= block_buf((blk_bytes_sent / 2) mod BLOCK_SAMPLES)(7 downto 0);
              else
                disp_tx_payload_in <= block_buf((blk_bytes_sent / 2) mod BLOCK_SAMPLES)(15 downto 8);
              end if;
              disp_tx_payload_vld <= '1';
              feed_wait_ready_low := true;
              block_last_v := (blk_bytes_sent + 1 >= rsp_len_v);
              if block_last_v then
                st := WAIT_TX;
              else
                blk_bytes_sent := blk_bytes_sent + 1;
              end if;
            else
              -- Stream from rsp_buf
              if rsp_buf_idx < rsp_buf_len then
                disp_tx_payload_in <= rsp_buf(rsp_buf_idx);
                disp_tx_payload_vld <= '1';
                feed_wait_ready_low := true;
                rsp_buf_idx := rsp_buf_idx + 1;
              end if;
              if rsp_buf_idx >= rsp_buf_len then
                st := WAIT_TX;
              end if;
            end if;
          end if;

        when WAIT_TX =>
          if pkt_tx_done = '1' then
            if raw_start_pending then
              if raw_live_source and raw_live_framed then
                -- Framed live bytes are produced by the direct serializer,
                -- including an explicit idle token when the FIFO is empty.
                raw_stream_tx_sel <= '1';
                raw_stream_tx_byte <= x"00";
              elsif raw_stream_comp_mode = '1' then
                -- Seed an explicit 0x0000 filler word at the handoff. Without
                -- this, one stale packet-side byte can leak ahead of the RAW
                -- stream and misalign every later filler/real word boundary.
                raw_stream_tx_sel <= '1';
                raw_stream_tx_byte <= x"00";
                raw_comp_bhi := '1';
                raw_comp_word_idle := true;
              else
                if raw_have_word then
                  raw_stream_tx_sel <= '1';
                  raw_stream_tx_byte <= raw_word(7 downto 0);
                  raw_byte_hi_next := true;
                else
                  raw_stream_tx_sel <= '0';
                  raw_byte_hi_next := false;
                end if;
              end if;
              st := RAW_STREAM;
            else
              st := IDLE;
            end if;
          end if;

        when RAW_WAIT_DRAIN =>
          -- CS teardown and the next command can be only a few system-clock
          -- cycles apart.  Do not let the residual FIFO drain share a read
          -- request with this stream's block; either wait until it is idle or
          -- return a bounded BUSY response so the host can use its safe
          -- block-read fallback.
          if raw_fifo_drain_active = '0' then
            raw_blk_req_fire <= '1';
            raw_ready_wd := 0;
            st := RAW_WAIT_READY;
          elsif raw_ready_wd >= RAW_READY_WD_MAX then
            rsp_stat_v := ST_BUSY;
            rsp_len_v := 0;
            raw_start_pending := false;
            raw_words_rem := (others => '0');
            raw_stream_req_active <= '0';
            raw_stream_comp_mode <= '0';
            st := BUILD_RSP;
          else
            if wd_tick = '1' then raw_ready_wd := raw_ready_wd + 1; end if;
          end if;

        when RAW_WAIT_READY =>
          -- raw_have_word is set by the small two-cycle Rd_Fifo fetch sequencer
          -- above.  Keeping this wait ahead of BUILD_RSP guarantees that the
          -- response CRC/bytes and the first raw sample cannot overlap on the
          -- held-CS SPI transaction.
          if raw_live_source and raw_live_continuous then
            -- Continuous framed mode needs only one source word to start.
            -- Explicit idle tokens cover any short source-to-wire phase
            -- difference without inventing a waveform sample.
            if live_fifo_empty = '0' then
              st := BUILD_RSP;
            elsif raw_ready_wd >= RAW_READY_WD_MAX then
              rsp_stat_v := ST_BUSY;
              rsp_len_v := 0;
              raw_start_pending := false;
              raw_live_words_rem := 0;
              live_stream_arm <= '0';
              st := BUILD_RSP;
            else
              if wd_tick = '1' then raw_ready_wd := raw_ready_wd + 1; end if;
            end if;
          elsif raw_live_source and raw_live_compact then
            if unsigned(live_fifo_rdusedw) >=
               to_unsigned(raw_live_words_rem, live_fifo_rdusedw'length) then
              st := BUILD_RSP;
            elsif raw_ready_wd >= RAW_READY_WD_MAX then
              rsp_stat_v := ST_BUSY;
              rsp_len_v := 0;
              raw_start_pending := false;
              raw_live_words_rem := 0;
              live_stream_arm <= '0';
              st := BUILD_RSP;
            else
              if wd_tick = '1' then raw_ready_wd := raw_ready_wd + 1; end if;
            end if;
          elsif raw_have_word then
            st := BUILD_RSP;
          elsif raw_ready_wd >= RAW_READY_WD_MAX then
            -- Return a normal framed error instead of entering RAW_STREAM with
            -- no source word (which would leave MISO idle forever).  The host
            -- can then use its bounded block-read fallback and the CS rise
            -- teardown path still drains any late FIFO entries.
            rsp_stat_v := ST_BUSY;
            rsp_len_v := 0;
            raw_start_pending := false;
            raw_words_rem := (others => '0');
            raw_stream_req_active <= '0';
            raw_stream_comp_mode <= '0';
            st := BUILD_RSP;
          else
            if wd_tick = '1' then raw_ready_wd := raw_ready_wd + 1; end if;
          end if;

        when LIVE_WAIT_DRAIN =>
          -- The direct FIFO is drained whenever its arm level is low. Do not
          -- start writing new capture words until its read-side empty flag is
          -- observed, otherwise a stopped CS session can replay stale bus
          -- samples at the head of the next session.
          if live_fifo_empty = '1' then
            live_stream_arm <= '1';
            st := RAW_WAIT_READY;
          elsif raw_ready_wd >= RAW_READY_WD_MAX then
            rsp_stat_v := ST_BUSY;
            rsp_len_v := 0;
            raw_start_pending := false;
            raw_words_rem := (others => '0');
            raw_live_source := false;
            st := BUILD_RSP;
          else
            if wd_tick = '1' then raw_ready_wd := raw_ready_wd + 1; end if;
          end if;

        when RAW_STREAM =>
          if raw_stream_comp_mode = '1' then
            -- Serialize output words low-byte-first. At each word boundary
            -- (raw_comp_bhi = '0') pick a real FIFO word if one is available,
            -- else -- if not finished -- a 0x0000 idle filler word so the
            -- continuously-clocked wire is never starved into ambiguous bytes.
            -- raw_comp_word_idle latches that choice so the two bytes of a word
            -- are never mixed (idle low + real high or vice-versa), which keeps
            -- the host word-aligned and lets it skip whole idle words.
            if spi_tx_ready_i = '1' then
              if raw_comp_bhi = '0' then
                if raw_comp_head_valid = '1' then
                  raw_comp_word_idle := false;
                  raw_stream_tx_sel <= '1';
                  raw_stream_tx_byte <= raw_comp_fifo_q(7 downto 0);
                  raw_comp_bhi := '1';
                elsif raw_comp_done = '1' and raw_comp_fifo_count = 0 then
                  -- done AND no word left in the FIFO or in flight to head
                  raw_start_pending := false;
                  st := IDLE;
                else
                  raw_comp_word_idle := true;
                  raw_stream_tx_sel <= '1';
                  raw_stream_tx_byte <= x"00";
                  raw_comp_bhi := '1';
                end if;
              else
                raw_stream_tx_sel <= '1';
                if raw_comp_word_idle then
                  raw_stream_tx_byte <= x"00";
                else
                  raw_stream_tx_byte <= raw_comp_fifo_q(15 downto 8);
                  raw_comp_pop <= '1';  -- whole real word consumed
                end if;
                raw_comp_bhi := '0';
              end if;
            end if;
          elsif raw_live_source and raw_live_framed
                and (not raw_live_packed) then
            -- One low-nibble token per wire byte.  0x0 is source-starved
            -- idle; 0x8..0xF are valid CH13..CH15 samples. 0x7 is a reserved
            -- overflow marker. This branch stays
            -- active until CS rises, so host USB boundaries cannot create a
            -- producer/consumer gap in the live path.
            if spi_tx_ready_i = '1' then
              raw_stream_tx_sel <= '1';
              -- _s2: the latch is FAST_CLK; read only its CLK-domain copy.
              if live_fifo_overflow_s2 = '1' then
                -- Overflow checking is disabled inside the megafunction to
                -- remove its 200 MHz write-enable feedback path. Surface the
                -- resulting diagnostic explicitly before terminating, so a
                -- slow host cannot mistake overwritten history for a live
                -- waveform.
                raw_stream_tx_byte <= x"07";
                raw_start_pending := false;
                raw_live_words_rem := 0;
                live_stream_arm <= '0';
                st := IDLE;
              elsif raw_have_word then
                raw_stream_tx_byte <= "0000" & '1' & raw_word(15 downto 13);
                raw_have_word := false;
              else
                raw_stream_tx_byte <= x"00";
              end if;
            end if;
          elsif raw_live_source and raw_live_compact then
            -- Accelerometer live mode only needs CH13/CH14/CH15. Accumulate
            -- eight two-bit words, then emit their 16 bits as four tagged
            -- nibbles. The A0/B0 nibble tags keep every payload byte nonzero,
            -- so source-starved 00 bytes can be discarded anywhere by the
            -- host without making the record ambiguous.
            -- This preserves the exact logical waveform while reducing the
            -- direct-stream wire volume by 2.67x.
            -- Report an overrun only at a packed-frame boundary.  The host
            -- parser can then see the reserved 0x07 token outside A5 + 3
            -- payload bytes and fail closed instead of silently decoding a
            -- waveform with missing FIFO words.
            if raw_live_packed and live_fifo_overflow_s2 = '1'
                  and raw_live_pack_bytes = 0
                  and (not raw_live_pack_marker) then
              if spi_tx_ready_i = '1' then
                raw_stream_tx_sel <= '1';
                -- C3 is outside the A0/B0 tagged payload alphabet.
                raw_stream_tx_byte <= x"C3";
                raw_start_pending := false;
                raw_live_words_rem := 0;
                live_stream_arm <= '0';
                st := IDLE;
              end if;
            elsif raw_live_packed and raw_live_pack_marker then
              if spi_tx_ready_i = '1' then
                raw_stream_tx_sel <= '1';
                if raw_live_tagged and (not raw_live_pack_sync_sent) then
                  -- A5 is the one-time stream sync. The following cycle
                  -- emits the first tagged data record.
                  raw_stream_tx_byte <= x"A5";
                  raw_live_pack_sync_sent := true;
                  raw_live_pack_marker := false;
                  raw_live_pack_bytes := 4;
                  raw_live_pack_byte_idx := 0;
                else
                  if raw_live_tagged then
                    -- Subsequent tagged groups are headerless. Consume the
                    -- first A0/B0 byte in this ready cycle so no placeholder
                    -- byte is inserted between packed records.
                    raw_live_pack_current_byte :=
                      x"A0" or ("0000" & raw_live_pack_value(7 downto 4));
                    raw_stream_tx_byte <= raw_live_pack_current_byte;
                    raw_live_pack_byte_idx := 1;
                  else
                    raw_stream_tx_byte <= x"A5";
                    raw_live_pack_byte_idx := 0;
                  end if;
                  raw_live_pack_marker := false;
                  raw_live_pack_sync_sent := true;
                  if raw_live_tagged then
                    raw_live_pack_bytes := 4;
                  elsif raw_live_two_bit then
                    raw_live_pack_bytes := 2;
                  else
                    raw_live_pack_bytes := 3;
                  end if;
                  if not raw_live_tagged then
                    raw_live_pack_byte_idx := 0;
                  end if;
                end if;
              end if;
            elsif raw_live_pack_bytes > 0 then
              if spi_tx_ready_i = '1' then
                raw_stream_tx_sel <= '1';
                if raw_live_tagged then
                  -- Turn each packed byte into A0|high-nibble and
                  -- B0|low-nibble. This reserves no payload value and makes
                  -- 00 a safe idle byte even between record bytes.
                  case raw_live_pack_byte_idx is
                    when 0 =>
                      raw_live_pack_current_byte :=
                        x"A0" or ("0000" & raw_live_pack_value(7 downto 4));
                    when 1 =>
                      raw_live_pack_current_byte :=
                        x"B0" or ("0000" & raw_live_pack_value(3 downto 0));
                    when 2 =>
                      raw_live_pack_current_byte :=
                        x"A0" or ("0000" & raw_live_pack_value(15 downto 12));
                    when others =>
                      raw_live_pack_current_byte :=
                        x"B0" or ("0000" & raw_live_pack_value(11 downto 8));
                  end case;
                else
                  case raw_live_pack_byte_idx is
                    when 0 =>
                      raw_live_pack_current_byte := raw_live_pack_value(7 downto 0);
                    when 1 =>
                      raw_live_pack_current_byte := raw_live_pack_value(15 downto 8);
                  when others =>
                    raw_live_pack_current_byte := raw_live_pack_value(23 downto 16);
                  end case;
                end if;
                raw_stream_tx_byte <= raw_live_pack_current_byte;
                if raw_live_pack_byte_idx + 1 >= raw_live_pack_bytes then
                  raw_live_pack_value := (others => '0');
                  raw_live_pack_count := 0;
                  raw_live_pack_bytes := 0;
                  raw_live_pack_byte_idx := 0;
                  if raw_live_words_rem = 0 then
                    raw_start_pending := false;
                    st := IDLE;
                  end if;
                else
                  raw_live_pack_byte_idx := raw_live_pack_byte_idx + 1;
                end if;
              end if;
            elsif raw_live_pack_count < 8 and raw_live_words_rem > 0
                  and raw_have_word then
              if raw_live_two_bit then
                -- Shift older two-bit I2C samples down and insert the newest
                -- sample at the top. After eight samples, the low bits are
                -- again in chronological order for the host decoder.
                raw_live_pack_value := std_logic_vector(
                  shift_right(unsigned(raw_live_pack_value), 2));
                raw_live_pack_value(15 downto 14) := raw_word(14 downto 13);
              else
                case raw_live_pack_count is
                  when 0 =>
                    raw_live_pack_value(2 downto 0) := raw_word(15 downto 13);
                  when 1 =>
                    raw_live_pack_value(5 downto 3) := raw_word(15 downto 13);
                  when 2 =>
                    raw_live_pack_value(8 downto 6) := raw_word(15 downto 13);
                  when 3 =>
                    raw_live_pack_value(11 downto 9) := raw_word(15 downto 13);
                  when 4 =>
                    raw_live_pack_value(14 downto 12) := raw_word(15 downto 13);
                  when 5 =>
                    raw_live_pack_value(17 downto 15) := raw_word(15 downto 13);
                  when 6 =>
                    raw_live_pack_value(20 downto 18) := raw_word(15 downto 13);
                  when others =>
                    raw_live_pack_value(23 downto 21) := raw_word(15 downto 13);
                end case;
              end if;
              raw_live_pack_count := raw_live_pack_count + 1;
              raw_have_word := false;
              if not raw_live_continuous then
                raw_live_words_rem := raw_live_words_rem - 1;
              end if;
            elsif raw_live_pack_count > 0
                  and (raw_live_pack_count = 8 or raw_live_words_rem = 0) then
              if raw_live_packed then
                raw_live_pack_marker := true;
              else
                if raw_live_two_bit then
                  raw_live_pack_bytes := (raw_live_pack_count * 2 + 7) / 8;
                else
                  raw_live_pack_bytes := (raw_live_pack_count * 3 + 7) / 8;
                end if;
                raw_live_pack_byte_idx := 0;
              end if;
            elsif raw_live_packed and spi_tx_ready_i = '1' then
              -- The marker/data framing makes a zero byte unambiguously an
              -- idle interval between complete eight-sample groups.
              raw_stream_tx_sel <= '1';
              raw_stream_tx_byte <= x"00";
            end if;
          elsif raw_live_source and live_fifo_overflow_s2 = '1' then
            -- Do not continue after a direct FIFO overrun. The host sees a
            -- truncated CS-held response and resets its waveform decoder;
            -- sending old words would be indistinguishable from real time.
            raw_start_pending := false;
            raw_live_words_rem := 0;
            live_stream_arm <= '0';
            st := IDLE;
          elsif spi_tx_ready_i = '1' and raw_have_word then
            if raw_stream_tx_sel = '0' then
              raw_stream_tx_sel <= '1';
              raw_stream_tx_byte <= raw_word(7 downto 0);
              raw_byte_hi_next := true;
            elsif raw_byte_hi_next then
              raw_stream_tx_byte <= raw_word(15 downto 8);
              raw_byte_hi_next := false;
              raw_have_word := false;
              if raw_words_rem /= to_unsigned(0, raw_words_rem'length) then
                raw_words_rem := raw_words_rem - to_unsigned(1, raw_words_rem'length);
              end if;
              -- raw_words_rem is a variable, so this reads the POST-decrement
              -- count: 0 means the high byte just queued completes the LAST
              -- requested word. The old "<= 1" exit here left one word unsent
              -- on every stream segment (host saw 0xFFFF idle in the final
              -- word slot; hw-verified 2026-07-04).
              if raw_words_rem = to_unsigned(0, raw_words_rem'length) then
                raw_start_pending := false;
                st := IDLE;
              end if;
            else
              raw_stream_tx_byte <= raw_word(7 downto 0);
              raw_byte_hi_next := true;
            end if;
          end if;
      end case;
    end if;
  end process;

  -- Build response packets from dispatch output (streaming payload)
  pkt_tx_inst : spi_packet_tx
  PORT MAP (
    clk         => CLK,
    rst         => '0',
    req_seq     => disp_tx_seq,
    build       => disp_tx_build,
    rsp_status  => disp_tx_status,
    rsp_len     => disp_tx_len,
    payload_byte_in  => disp_tx_payload_in,
        payload_valid_in => disp_tx_payload_vld,
        payload_ready    => pkt_tx_payload_ready,
        tx_ready    => spi_tx_ready_i,
        tx_byte     => pkt_tx_byte,
        tx_done     => pkt_tx_done
      );



  -- Debug: rising-edge detect on SPI_RX_Valid (sys_clk domain)
  -- Auto_Renew: drives FLA block-read auto-renew.  Default '0' (single-shot).
  Auto_Renew <= '0';

  blk_rd_samples <= BLOCK_SAMPLES;
  comp_enable_i <= '1' when compress_mode_i /= "00" and analog_enable_i = '0' else '0';

  -- One shared RLE stage keeps both compressed modes timing-friendly:
  -- mode "01" selects delta-packing before RLE, mode "10" feeds full words
  -- directly into the same RLE stage, and mode "00" remains raw.
  rd_readback_compressor : entity work.delta_rle_compressor
    PORT MAP (
      clk                => CLK,
      rst                => comp_rst_i,
      sample_in          => comp_sample_in,
      sample_valid       => comp_feed_i,
      compression_enable => comp_enable_i,
      delta_mode         => delta_mode_i,
      flush              => comp_flush_i,
      comp_data          => codec_out_data,
      comp_valid         => codec_out_valid,
      busy               => codec_busy,
      in_ready           => codec_in_ready
    );

  -- The codec select is configuration state held for the duration of a
  -- readback. Keep the common drain-facing interface registered/controlled by
  -- that stable mode bit; the inactive codec is reset and cannot contribute
  -- output words.
  comp_out_data   <= codec_out_data;
  comp_out_valid  <= codec_out_valid;
  comp_busy_i     <= codec_busy;
  comp_in_ready_i <= codec_in_ready;

  -- Streaming RLE feeds the compressor directly from the SDRAM read FIFO
  -- output; the FETCH/WAIT/FEED sequencer above only asserts comp_feed_i in the
  -- cycle Rd_Fifo_Q is valid, so no skid/holding register is needed.
  comp_sample_in <= comp_sample_hold;
  delta_mode_i <= '1' when compress_mode_i = "01" else '0';

END BEHAVIORAL;
