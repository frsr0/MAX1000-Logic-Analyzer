  
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all; 


ENTITY OLS_Logic_Analyzer IS
  GENERIC (
      CLK_Frequency   : INTEGER := 12000000;
      SDRAM_CLK_HZ   : INTEGER := 166_666_667;
      SAMPLE_CLK_HZ  : INTEGER := 200_000_000;
    Max_Samples     : NATURAL := 4194304;
    Channels        : NATURAL := 4;
    Sim             : boolean := false;
    FAST_SPEED      : boolean := false;
    -- Full feature build by default; RawOnly is an explicit opt-out.
    FAST_RAW_BUILD  : boolean := false
  );
PORT (
  CLK : IN STD_LOGIC;
  SDRAM_CLK_IN : IN STD_LOGIC := '0';
  FAST_CLK : IN STD_LOGIC := '0';
  Inputs_Sys         : IN  STD_LOGIC_VECTOR(Channels-1 downto 0);
  Inputs_Fast        : IN  STD_LOGIC_VECTOR(Channels-1 downto 0);
  SPI_CS             : IN  STD_LOGIC := '1';
  SPI_SCK            : IN  STD_LOGIC := '0';
  SPI_MOSI           : IN  STD_LOGIC := '0';
  SPI_MISO           : OUT STD_LOGIC := 'Z';
  Interface_Mode     : OUT STD_LOGIC := '1';
  sdram_addr  : OUT std_logic_vector (11 downto 0);
  sdram_ba    : OUT std_logic_vector (1 downto 0);
  sdram_cas_n : OUT std_logic;
  sdram_dq    : INOUT std_logic_vector (15 downto 0) := (others => '0');
  sdram_dqm   : OUT std_logic_vector (1 downto 0);
  sdram_ras_n : OUT std_logic;
  sdram_we_n  : OUT std_logic;
  sdram_cke   : OUT std_logic := '1';
  sdram_cs_n  : OUT std_logic := '0';
  sdram_clk   : OUT std_logic;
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
    Gen_RX_Data      : IN  STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    Gen_RX_Used      : IN  STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    Gen_RX_Re        : OUT STD_LOGIC := '0';
    Gen_Repeat     : OUT STD_LOGIC := '0';
    Gen_Finish     : OUT STD_LOGIC := '0';
    Gen_RS485_Pair : OUT STD_LOGIC := '0';
    Gen_Accel_Attach : OUT STD_LOGIC := '0';
    Armed          : OUT STD_LOGIC := '0';
    Fast_Mode      : OUT STD_LOGIC := '0';
    Narrow_Enable  : OUT STD_LOGIC := '0';
    Narrow_Channel : OUT NATURAL range 0 to 15 := 0;
    Analog_Enable  : OUT STD_LOGIC := '0';
    Analog_Only    : OUT STD_LOGIC := '0';
    Analog_Profile : OUT STD_LOGIC_VECTOR(1 downto 0) := (others => '0');
    Analog_Channel : OUT NATURAL range 0 to 31 := 1;
    Status        : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    Continuous_Mode : OUT STD_LOGIC := '0';
    Analog_Frame_Data : IN STD_LOGIC_VECTOR(127 downto 0) := (others => '0');
    Analog_Frame_Len  : IN NATURAL range 1 to 14 := 1;
    Analog_Stream_Mode : IN STD_LOGIC := '0';
    Analog_Frame_Toggle : IN STD_LOGIC := '0';
    -- Parallel bit-packing capture: Packed_Mode out (host REG_FLAGS bit 20, for
    -- ADC channel enable in the top), the packed 16-bit stream in from the
    -- top's mso_capture, and Packed_Ready backpressure out.
    Packed_Mode   : OUT STD_LOGIC := '0';
    Packed_Analog_Only : OUT STD_LOGIC := '0';
    Packed_Pair : OUT STD_LOGIC := '0';
    Analog_Decimation : OUT NATURAL range 0 to 255 := 0;
    Packed_Data   : IN  STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
    Packed_Valid  : IN  STD_LOGIC := '0';
    Packed_Ready  : OUT STD_LOGIC := '0';
    Packed_Run_F  : OUT STD_LOGIC := '0';  -- FAST_CLK Run: mso_capture reset release
    Pin_Map_Write  : OUT STD_LOGIC := '0';
    Pin_Map_Channel : OUT NATURAL range 0 to 15 := 0;
    Pin_Map_Pin     : OUT NATURAL range 0 to 31 := 0;
    Gen_Capture_Tx_Channel  : OUT NATURAL range 0 to 15 := 0;
    Gen_Capture_Scl_Channel : OUT NATURAL range 0 to 15 := 1;
    Gen_Capture_CS_Channel  : OUT NATURAL range 0 to 15 := 0;
    Gen_Capture_CS_Enable   : OUT STD_LOGIC := '0';
    Gen_Capture_MISO_Channel : OUT NATURAL range 0 to 15 := 1;
    Gen_Capture_MISO_Enable  : OUT STD_LOGIC := '0';
    Gen_Start_Ack    : IN  STD_LOGIC := '0';
    Gen_Start_Reject : IN  STD_LOGIC := '0';
    Gen_Done_Pulse   : IN  STD_LOGIC := '0';
    Gen_Capture_Active : OUT STD_LOGIC := '0';
    Pump_Valid_Cycles   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
    Pump_Ready_Cycles   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
    Pump_Accept_Cycles  : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
    Pump_Stall_Cycles   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
    Pump_NoData_Cycles  : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
    Pump_Overflow_Count : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0')
);
END OLS_Logic_Analyzer;

ARCHITECTURE BEHAVIORAL OF OLS_Logic_Analyzer IS

  CONSTANT sub_steps    : NATURAL := 16 / Channels;
  SIGNAL OLS_Interface_Rate_Div      : NATURAL          range 1 to 500000000 := 12;
  SIGNAL OLS_Interface_Rate_Tog      : STD_LOGIC := '0';
  SIGNAL OLS_Interface_Samples       : NATURAL          range 1 to Max_Samples := Max_Samples;
  SIGNAL OLS_Interface_Start_Offset  : NATURAL          range 0 to Max_Samples := 0;
  SIGNAL OLS_Interface_Run           : STD_LOGIC := '0';
  SIGNAL OLS_Interface_Full          : STD_LOGIC := '0';
  SIGNAL index_hold_i               : STD_LOGIC := '0';
  -- FAST_SPEED never reads the pre-trigger RAM back, so the FLA must not add the
  -- pre-trigger Start_Offset to block-read addresses in that build.
  SIGNAL fla_start_offset           : NATURAL range 0 to Max_Samples := 0;
  SIGNAL OLS_Interface_Address       : NATURAL          range 0 to Max_Samples-1 := 0;
    SIGNAL OLS_Interface_Outputs       : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
    SIGNAL OLS_Interface_Inputs        : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL LA_Out : STD_LOGIC_VECTOR(15 downto 0);
  SIGNAL LA_Address       : NATURAL          range 0 to Max_Samples := 0;
  -- Block-readout response-FIFO interface (OLS_Interface <-> FLA)
  SIGNAL blk_rd_req_tog_i : STD_LOGIC := '0';
  SIGNAL blk_rd_cancel_tog_i : STD_LOGIC := '0';
  SIGNAL blk_rd_base_i    : NATURAL range 0 to Max_Samples := 0;
  SIGNAL blk_rd_count_i   : NATURAL range 0 to Max_Samples := 0;
  SIGNAL auto_renew_i     : STD_LOGIC := '0';
  SIGNAL rd_fifo_q_i      : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL rd_fifo_empty_i  : STD_LOGIC := '1';
  SIGNAL rd_fifo_rdreq_i  : STD_LOGIC := '0';
  SIGNAL live_stream_data_i  : STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
  SIGNAL live_stream_valid_i : STD_LOGIC := '0';
  SIGNAL producer_index_i : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL oldest_index_i   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL newest_index_i   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL overrun_count_i  : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pump_valid_cycles_i   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pump_ready_cycles_i   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pump_accept_cycles_i  : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pump_stall_cycles_i   : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pump_nodata_cycles_i  : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL pump_overflow_count_i : STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
  SIGNAL Gen_Load_Byte_i    : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL Gen_Load_We_i      : STD_LOGIC := '0';
  SIGNAL Gen_Start_i        : STD_LOGIC := '0';
  SIGNAL Gen_Baud_Div_i     : STD_LOGIC_VECTOR(23 downto 0) := (others => '0');
  SIGNAL Gen_Proto_i       : STD_LOGIC := '0';
  SIGNAL Gen_Busy_i         : STD_LOGIC := '0';
  SIGNAL Gen_TX_Pin_i       : NATURAL range 0 to 31 := 0;
  SIGNAL Gen_SCL_Pin_i      : NATURAL range 0 to 31 := 0;
  SIGNAL Gen_DE_Pin_i       : NATURAL range 0 to 31 := 0;
  SIGNAL Gen_DE_Enable_i    : STD_LOGIC := '0';
  SIGNAL Gen_CS_Pin_i       : NATURAL range 0 to 31 := 0;
  SIGNAL Gen_CS_Enable_i    : STD_LOGIC := '0';
  SIGNAL Gen_MISO_Pin_i     : NATURAL range 0 to 31 := 0;
  SIGNAL Gen_MISO_Enable_i  : STD_LOGIC := '0';
  SIGNAL Gen_RX_Data_i    : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL Gen_RX_Used_i    : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL Gen_RX_Re_i      : STD_LOGIC := '0';
  SIGNAL gen_i2c_rd_len_i    : NATURAL range 0 to 255 := 0;
  SIGNAL gen_i2c_dev_r_i     : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL gen_i2c_test_i      : STD_LOGIC := '0';
  SIGNAL gen_spi_test_i      : STD_LOGIC := '0';
  SIGNAL gen_repeat_i        : STD_LOGIC := '0';
  SIGNAL gen_finish_i        : STD_LOGIC := '0';
  SIGNAL gen_rs485_pair_i    : STD_LOGIC := '0';
  SIGNAL gen_accel_attach_i  : STD_LOGIC := '0';
  SIGNAL armed_i             : STD_LOGIC := '0';
  SIGNAL fast_mode_i         : STD_LOGIC := '0';
  SIGNAL narrow_enable_i     : STD_LOGIC := '0';
  SIGNAL narrow_channel_i    : NATURAL range 0 to 15 := 0;
  SIGNAL narrow_width_i      : NATURAL range 0 to 3 := 0;
  SIGNAL continuous_mode_i   : STD_LOGIC := '0';
  SIGNAL buffer_full_i       : STD_LOGIC_VECTOR(2 downto 0) := (others => '0');
  SIGNAL buffer_ack_i        : STD_LOGIC_VECTOR(2 downto 0) := (others => '0');
  SIGNAL fla_status          : STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  SIGNAL analog_enable_i     : STD_LOGIC := '0';
  SIGNAL analog_only_i       : STD_LOGIC := '0';
  SIGNAL packed_mode_i       : STD_LOGIC := '0';
  SIGNAL packed_analog_only_i : STD_LOGIC := '0';
  SIGNAL packed_pair_i : STD_LOGIC := '0';
  SIGNAL analog_decimation_i : NATURAL range 0 to 255 := 0;
  SIGNAL analog_profile_i    : STD_LOGIC_VECTOR(1 downto 0) := (others => '0');
  SIGNAL analog_channel_i    : NATURAL range 0 to 31 := 1;
  SIGNAL gen_clear_i         : STD_LOGIC := '0';
  SIGNAL pin_map_write_i     : STD_LOGIC := '0';
  SIGNAL pin_map_channel_i   : NATURAL range 0 to 15 := 0;
  SIGNAL pin_map_pin_i       : NATURAL range 0 to 31 := 0;
  SIGNAL gen_capture_tx_channel_i  : NATURAL range 0 to 15 := 0;
  SIGNAL gen_capture_scl_channel_i : NATURAL range 0 to 15 := 1;
  SIGNAL gen_capture_cs_channel_i  : NATURAL range 0 to 15 := 0;
  SIGNAL gen_capture_cs_enable_i   : STD_LOGIC := '0';
  SIGNAL gen_capture_miso_channel_i : NATURAL range 0 to 15 := 1;
  SIGNAL gen_capture_miso_enable_i  : STD_LOGIC := '0';
  SIGNAL gen_capture_active_i : STD_LOGIC := '0';
  SIGNAL gen_start_ack_i      : STD_LOGIC := '0';
  SIGNAL gen_start_reject_i   : STD_LOGIC := '0';
  SIGNAL gen_done_pulse_i     : STD_LOGIC := '0';
  COMPONENT OLS_Interface IS
  GENERIC (
      CLK_Frequency   :   INTEGER     := 12000000;    
      SAMPLE_CLK_HZ  :   INTEGER     := 200_000_000;
    Max_Samples     :   NATURAL     := 25000;
    FAST_LEVEL_MATCH :  BOOLEAN     := false
  );
  PORT (
    CLK : IN STD_LOGIC;
    FAST_CLK : IN STD_LOGIC := '0';
    Inputs_Fast  : IN  STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
    Live_Stream_Data  : IN STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
    Live_Stream_Valid : IN STD_LOGIC := '0';
    SPI_CS       : IN  STD_LOGIC := '1';
    SPI_SCK      : IN  STD_LOGIC := '0';
    SPI_MOSI     : IN  STD_LOGIC := '0';
    SPI_MISO     : OUT STD_LOGIC := 'Z';
    Interface_Mode : OUT STD_LOGIC := '1';
    Inputs       : IN  STD_LOGIC_VECTOR(31 downto 0) := (others => '0');  
    Rate_Div     : BUFFER NATURAL range 1 to 500000000 := 12; 
    Rate_Tog     : OUT STD_LOGIC := '0';
    Samples      : BUFFER NATURAL range 1 to Max_Samples   := Max_Samples;  
    Start_Offset : BUFFER NATURAL range 0 to Max_Samples   := 0;  
    Run          : BUFFER STD_LOGIC := '0'; 
    Full         : IN  STD_LOGIC := '0'; 
    Address      : BUFFER NATURAL range 0 to Max_Samples-1 := 0;
    Outputs      : IN STD_LOGIC_VECTOR(31 downto 0);
    Gen_Load_Byte : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    Gen_Load_We   : OUT STD_LOGIC := '0';
    Gen_Start     : OUT STD_LOGIC := '0';
    Gen_Baud_Div  : OUT STD_LOGIC_VECTOR(23 downto 0) := (others => '0');
  Gen_Busy      : IN  STD_LOGIC := '0';
  Gen_Fifo_Count : IN STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
  Gen_Proto     : OUT STD_LOGIC := '0';
    Gen_TX_Pin    : OUT NATURAL range 0 to 31 := 0;
    Gen_SCL_Pin   : OUT NATURAL range 0 to 31 := 0;
    Gen_DE_Pin    : OUT NATURAL range 0 to 31 := 0;
    Gen_DE_Enable : OUT STD_LOGIC := '0';
    Gen_CS_Pin    : OUT NATURAL range 0 to 31 := 0;
    Gen_CS_Enable : OUT STD_LOGIC := '0';
    Gen_MISO_Pin  : OUT NATURAL range 0 to 31 := 0;
    Gen_MISO_Enable : OUT STD_LOGIC := '0';
    Gen_I2C_Rd_Len : OUT NATURAL range 0 to 255 := 0;
   Gen_Clear      : OUT STD_LOGIC := '0';
   Gen_I2C_Dev_R  : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
     Gen_I2C_Test   : OUT STD_LOGIC := '0';
     Gen_SPI_Test   : OUT STD_LOGIC := '0';
     Gen_Repeat     : OUT STD_LOGIC := '0';
     Gen_Finish     : OUT STD_LOGIC := '0';
     Gen_RS485_Pair : OUT STD_LOGIC := '0';
     Gen_Accel_Attach : OUT STD_LOGIC := '0';
      Armed          : OUT STD_LOGIC := '0';
      Fast_Mode      : OUT STD_LOGIC := '0';
      Narrow_Enable   : OUT STD_LOGIC := '0';
      Narrow_Channel  : OUT NATURAL range 0 to 15 := 0;
      Narrow_Width    : OUT NATURAL range 0 to 3 := 0;
      Continuous_Mode : OUT STD_LOGIC := '0';
      Index_Hold : OUT STD_LOGIC := '0';
      Analog_Enable   : OUT STD_LOGIC := '0';
      Analog_Only     : OUT STD_LOGIC := '0';
      Analog_Profile  : OUT STD_LOGIC_VECTOR(1 downto 0) := (others => '0');
      Analog_Channel  : OUT NATURAL range 0 to 31 := 1;
      Packed_Mode     : OUT STD_LOGIC := '0';
      Packed_Analog_Only : OUT STD_LOGIC := '0';
      Packed_Pair : OUT STD_LOGIC := '0';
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
       Blk_Rd_Req_Tog : OUT STD_LOGIC := '0';
       Blk_Rd_Cancel_Tog : OUT STD_LOGIC := '0';
       Blk_Rd_Base    : OUT NATURAL range 0 to Max_Samples := 0;
       Blk_Rd_Count   : OUT NATURAL range 0 to Max_Samples := 0;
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
      END COMPONENT;
    COMPONENT Fast_Logic_Analyzer_SDRAM IS
  GENERIC (
      Max_Samples    : NATURAL := 4194304;
    Channels       : NATURAL range 1 to 16 := 16;
    Sim            : boolean := false;
    FAST_SPEED     : boolean := false;
    -- Full feature build by default; RawOnly is an explicit opt-out.
    FAST_RAW_BUILD : boolean := false;
    CLK_Frequency  : NATURAL := 100_000_000;
    SDRAM_CLK_HZ   : NATURAL := 166_666_667;
    SAMPLE_CLK_HZ  : NATURAL := 200_000_000;
    Write_Latency  : natural := 10;
    Read_Latency   : natural := 3;
    Page_Latency   : natural := 3;
    Max_Blk_Count  : natural := 4194304
  );
  PORT (
    CLK : IN STD_LOGIC;
    SDRAM_CLK_IN  : IN STD_LOGIC := '0';
    CLK_150     : OUT STD_LOGIC;
    Rate_Div     : IN  NATURAL range 1 to 500000000 := 12; 
    Rate_Tog     : IN  STD_LOGIC := '0';
    Samples      : IN  NATURAL range 1 to Max_Samples   := Max_Samples;  
    Start_Offset : IN  NATURAL range 0 to Max_Samples   := 0;  
    Run         : IN  STD_LOGIC := '0'; 
    Full        : OUT STD_LOGIC := '0'; 
    Inputs      : IN  STD_LOGIC_VECTOR(Channels-1 downto 0) := (others => '0');
    Address     : IN  NATURAL range 0 to Max_Samples := 0;
    Outputs     : OUT STD_LOGIC_VECTOR(15 downto 0);
    sdram_addr  : OUT std_logic_vector (11 downto 0);
    sdram_ba    : OUT std_logic_vector (1 downto 0);
    sdram_cas_n : OUT std_logic;
    sdram_dq    : INOUT std_logic_vector (15 downto 0) := (others => '0');
    sdram_dqm   : OUT std_logic_vector (1 downto 0);
    sdram_ras_n : OUT std_logic;
    sdram_we_n  : OUT std_logic;
    sdram_cke   : OUT std_logic := '1';
    sdram_cs_n  : OUT std_logic := '0';
    sdram_clk   : OUT std_logic;
    Status      : OUT STD_LOGIC_VECTOR(7 downto 0) := (others => '0');
    Armed       : IN  std_logic := '0';
    Fast_Mode   : IN  std_logic := '0';
    Narrow_Enable : IN std_logic := '0';
    Narrow_Channel : IN natural range 0 to 15 := 0;
    Narrow_Width   : IN natural range 0 to 3 := 0;
     FAST_CLK    : IN  std_logic := '0';
     Continuous_Mode : IN  std_logic := '0';
     Index_Hold : IN  std_logic := '0';
     Buffer_Full     : OUT STD_LOGIC_VECTOR(2 downto 0) := (others => '0');
     Buffer_Ack      : IN  STD_LOGIC_VECTOR(2 downto 0) := (others => '0');
    Analog_Frame_Data : IN STD_LOGIC_VECTOR(127 downto 0) := (others => '0');
    Analog_Frame_Len  : IN NATURAL range 1 to 14 := 1;
    Analog_Stream_Mode : IN STD_LOGIC := '0';
    Analog_Frame_Toggle : IN STD_LOGIC := '0';
     Packed_Mode  : IN  STD_LOGIC := '0';
     Packed_Data  : IN  STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
     Packed_Valid : IN  STD_LOGIC := '0';
     Packed_Ready : OUT STD_LOGIC := '0';
     Packed_Run_F : OUT STD_LOGIC := '0';
     Live_Stream_Data  : OUT STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
     Live_Stream_Valid : OUT STD_LOGIC := '0';
     Blk_Rd_Req_Tog : IN  STD_LOGIC := '0';
     Blk_Rd_Cancel_Tog : IN  STD_LOGIC := '0';
     Blk_Rd_Base    : IN  NATURAL range 0 to Max_Samples := 0;
     Blk_Rd_Count   : IN  NATURAL range 0 to Max_Samples := 0;
     Auto_Renew     : IN  STD_LOGIC := '0';
     Rd_Fifo_Q      : OUT STD_LOGIC_VECTOR(15 downto 0) := (others => '0');
     Rd_Fifo_Empty  : OUT STD_LOGIC := '1';
     Rd_Fifo_RdReq  : IN  STD_LOGIC := '0';
     Producer_Index : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Oldest_Index   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Newest_Index   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Overrun_Count  : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Pump_Valid_Cycles   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Pump_Ready_Cycles   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Pump_Accept_Cycles  : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Pump_Stall_Cycles   : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Pump_NoData_Cycles  : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0');
     Pump_Overflow_Count : OUT STD_LOGIC_VECTOR(31 downto 0) := (others => '0')

   );
   END COMPONENT;
  
BEGIN

  OLS_Interface_Inputs(Channels-1 downto 0) <= Inputs_Sys;

  OLS_Interface_Outputs(Channels-1 downto 0) <= LA_Out(((OLS_Interface_Address mod sub_steps + 1)*Channels)-1 downto (OLS_Interface_Address mod sub_steps)*Channels);
  LA_Address <= OLS_Interface_Address/sub_steps;
  Gen_Load_Byte <= Gen_Load_Byte_i;
  Gen_RX_Data_i   <= Gen_RX_Data;
  Gen_RX_Used_i   <= Gen_RX_Used;
  Gen_RX_Re       <= Gen_RX_Re_i;
  Gen_Load_We   <= Gen_Load_We_i;
  Gen_Start     <= Gen_Start_i;
  Gen_Baud_Div  <= Gen_Baud_Div_i;
  Gen_Busy_i    <= Gen_Busy;
  gen_start_ack_i    <= Gen_Start_Ack;
  gen_start_reject_i <= Gen_Start_Reject;
  gen_done_pulse_i   <= Gen_Done_Pulse;
  Gen_Proto <= Gen_Proto_i;
  Gen_TX_Pin  <= Gen_TX_Pin_i;
  Gen_SCL_Pin <= Gen_SCL_Pin_i;
  Gen_DE_Pin <= Gen_DE_Pin_i;
  Gen_DE_Enable <= Gen_DE_Enable_i;
  Gen_CS_Pin <= Gen_CS_Pin_i;
  Gen_CS_Enable <= Gen_CS_Enable_i;
  Gen_MISO_Pin <= Gen_MISO_Pin_i;
  Gen_MISO_Enable <= Gen_MISO_Enable_i;
  Gen_Clear      <= gen_clear_i;
  Gen_I2C_Rd_Len <= gen_i2c_rd_len_i;
  Gen_I2C_Dev_R  <= gen_i2c_dev_r_i;
  Gen_I2C_Test   <= gen_i2c_test_i;
  Gen_SPI_Test   <= gen_spi_test_i;
  Gen_Repeat     <= gen_repeat_i;
  Gen_Finish     <= gen_finish_i;
  Gen_RS485_Pair <= gen_rs485_pair_i;
  Gen_Accel_Attach <= gen_accel_attach_i;
  Armed          <= armed_i;
  Fast_Mode      <= fast_mode_i;
  Narrow_Enable  <= narrow_enable_i;
  Narrow_Channel <= narrow_channel_i;
  Analog_Enable <= analog_enable_i;
  Packed_Mode <= packed_mode_i;
  Packed_Analog_Only <= packed_analog_only_i;
  Packed_Pair <= packed_pair_i;
  Analog_Decimation <= analog_decimation_i;
  Analog_Only <= analog_only_i;
  Analog_Profile <= analog_profile_i;
  Analog_Channel <= analog_channel_i;
  Status <= fla_status;
  Continuous_Mode <= continuous_mode_i;
  Pin_Map_Write <= pin_map_write_i;
  Pin_Map_Channel <= pin_map_channel_i;
  Pin_Map_Pin <= pin_map_pin_i;
  Gen_Capture_Tx_Channel <= gen_capture_tx_channel_i;
  Gen_Capture_Scl_Channel <= gen_capture_scl_channel_i;
  Gen_Capture_CS_Channel <= gen_capture_cs_channel_i;
  Gen_Capture_CS_Enable <= gen_capture_cs_enable_i;
  Gen_Capture_MISO_Channel <= gen_capture_miso_channel_i;
  Gen_Capture_MISO_Enable <= gen_capture_miso_enable_i;
  Gen_Capture_Active <= gen_capture_active_i;
  Pump_Valid_Cycles <= pump_valid_cycles_i;
  Pump_Ready_Cycles <= pump_ready_cycles_i;
  Pump_Accept_Cycles <= pump_accept_cycles_i;
  Pump_Stall_Cycles <= pump_stall_cycles_i;
  Pump_NoData_Cycles <= pump_nodata_cycles_i;
  Pump_Overflow_Count <= pump_overflow_count_i;
  OLS_Interface1 : OLS_Interface
  GENERIC MAP (
      CLK_Frequency => CLK_Frequency,SAMPLE_CLK_HZ => SAMPLE_CLK_HZ,Max_Samples   => Max_Samples,
      FAST_LEVEL_MATCH => FAST_SPEED
  ) PORT MAP (
    CLK           => CLK,
    Inputs_Fast   => Inputs_Fast(15 downto 0),
    FAST_CLK      => FAST_CLK,
    Live_Stream_Data  => live_stream_data_i,
    Live_Stream_Valid => live_stream_valid_i,
    SPI_CS        => SPI_CS,SPI_SCK       => SPI_SCK,SPI_MOSI      => SPI_MOSI,SPI_MISO      => SPI_MISO,Interface_Mode=> Interface_Mode,Inputs        => OLS_Interface_Inputs,Rate_Div      => OLS_Interface_Rate_Div,Rate_Tog      => OLS_Interface_Rate_Tog,Samples       => OLS_Interface_Samples,Start_Offset  => OLS_Interface_Start_Offset,Run           => OLS_Interface_Run,Full          => OLS_Interface_Full,Address       => OLS_Interface_Address,Outputs       => OLS_Interface_Outputs,
    Gen_Load_Byte => Gen_Load_Byte_i,Gen_Load_We   => Gen_Load_We_i,Gen_Start     => Gen_Start_i,Gen_Baud_Div  => Gen_Baud_Div_i,Gen_Busy      => Gen_Busy_i,Gen_Fifo_Count => Gen_Fifo_Count,Gen_Proto     => Gen_Proto_i,
    Gen_TX_Pin    => Gen_TX_Pin_i,Gen_SCL_Pin   => Gen_SCL_Pin_i,
    Gen_DE_Pin    => Gen_DE_Pin_i,Gen_DE_Enable => Gen_DE_Enable_i,
    Gen_CS_Pin    => Gen_CS_Pin_i,Gen_CS_Enable => Gen_CS_Enable_i,
    Gen_MISO_Pin  => Gen_MISO_Pin_i,Gen_MISO_Enable => Gen_MISO_Enable_i,
    Gen_Clear      => gen_clear_i,
    Gen_I2C_Rd_Len => gen_i2c_rd_len_i,Gen_I2C_Dev_R  => gen_i2c_dev_r_i,    Gen_I2C_Test   => gen_i2c_test_i,
    Gen_SPI_Test   => gen_spi_test_i,
    Gen_Repeat     => gen_repeat_i,
    Gen_Finish     => gen_finish_i,
    Gen_RS485_Pair => gen_rs485_pair_i,
    Gen_Accel_Attach => gen_accel_attach_i,
    Armed          => armed_i,
    Fast_Mode      => fast_mode_i,
    Narrow_Enable  => narrow_enable_i,
    Narrow_Channel => narrow_channel_i,
    Narrow_Width   => narrow_width_i,
    Analog_Enable  => analog_enable_i,
    Analog_Only    => analog_only_i,
    Analog_Profile => analog_profile_i,
    Analog_Channel => analog_channel_i,
    Packed_Mode    => packed_mode_i,
    Packed_Analog_Only => packed_analog_only_i,
    Packed_Pair => packed_pair_i,
    Analog_Decimation => analog_decimation_i,
    Continuous_Mode => continuous_mode_i,
    Index_Hold => index_hold_i,
    Buffer_Full     => buffer_full_i,
    Buffer_Ack      => buffer_ack_i,
    Pin_Map_Write  => pin_map_write_i,
    Pin_Map_Channel => pin_map_channel_i,
    Pin_Map_Pin     => pin_map_pin_i,
    Gen_Capture_Tx_Channel => gen_capture_tx_channel_i,
    Gen_Capture_Scl_Channel => gen_capture_scl_channel_i,
    Gen_Capture_CS_Channel => gen_capture_cs_channel_i,
    Gen_Capture_CS_Enable => gen_capture_cs_enable_i,
    Gen_Capture_MISO_Channel => gen_capture_miso_channel_i,
    Gen_Capture_MISO_Enable => gen_capture_miso_enable_i,
    Gen_Capture_Active => gen_capture_active_i,
    Gen_Start_Ack      => gen_start_ack_i,
    Gen_Start_Reject   => gen_start_reject_i,
    Gen_Done_Pulse     => gen_done_pulse_i,
    Gen_RX_Data      => Gen_RX_Data_i,
    Gen_RX_Used      => Gen_RX_Used_i,
    Gen_RX_Re        => Gen_RX_Re_i,
    Blk_Rd_Req_Tog     => blk_rd_req_tog_i,
    Blk_Rd_Cancel_Tog  => blk_rd_cancel_tog_i,
    Blk_Rd_Base        => blk_rd_base_i,
    Blk_Rd_Count       => blk_rd_count_i,
    Auto_Renew         => auto_renew_i,
    Rd_Fifo_Q          => rd_fifo_q_i,
    Rd_Fifo_Empty      => rd_fifo_empty_i,
    Rd_Fifo_RdReq      => rd_fifo_rdreq_i,
    Producer_Index     => producer_index_i,
    Oldest_Index       => oldest_index_i,
    Newest_Index       => newest_index_i,
    Overrun_Count      => overrun_count_i,
    Pump_Valid_Cycles   => pump_valid_cycles_i,
    Pump_Ready_Cycles   => pump_ready_cycles_i,
    Pump_Accept_Cycles  => pump_accept_cycles_i,
    Pump_Stall_Cycles   => pump_stall_cycles_i,
    Pump_NoData_Cycles  => pump_nodata_cycles_i,
    Pump_Overflow_Count => pump_overflow_count_i

  );
  fla_start_offset <= 0 when FAST_SPEED else OLS_Interface_Start_Offset;
  Fast_Logic_Analyzer_SDRAM1 : Fast_Logic_Analyzer_SDRAM
   GENERIC MAP (
      Max_Samples  => Max_Samples,Channels     => Channels,Sim          => Sim,FAST_SPEED   => FAST_SPEED,FAST_RAW_BUILD => FAST_RAW_BUILD,CLK_Frequency => CLK_Frequency,SDRAM_CLK_HZ => SDRAM_CLK_HZ,SAMPLE_CLK_HZ => SAMPLE_CLK_HZ,
      -- OLS_Interface never asks for more than 16384 samples per stream
      -- (raw_blk_rd_count_cfg is 0..16384, a block read is 512).
      Max_Blk_Count => 16384
  ) PORT MAP (
    CLK => CLK,
    SDRAM_CLK_IN => SDRAM_CLK_IN,
    CLK_150      => open,Rate_Div     => OLS_Interface_Rate_Div,Rate_Tog     => OLS_Interface_Rate_Tog,Samples      => OLS_Interface_Samples,Start_Offset => fla_start_offset,Run          => OLS_Interface_Run,Full         => OLS_Interface_Full,Inputs       => Inputs_Fast,Address      => LA_Address,Outputs      => LA_Out,sdram_addr   => sdram_addr,sdram_ba     => sdram_ba,sdram_cas_n  => sdram_cas_n,sdram_dq     => sdram_dq,sdram_dqm    => sdram_dqm,sdram_ras_n  => sdram_ras_n,sdram_we_n   => sdram_we_n,    sdram_cke    => sdram_cke,sdram_cs_n   => sdram_cs_n,sdram_clk    => sdram_clk,
    Status       => fla_status,
    Armed        => armed_i,
    Fast_Mode    => fast_mode_i,
    Narrow_Enable => narrow_enable_i,
    Narrow_Channel => narrow_channel_i,
    Narrow_Width => narrow_width_i,
    FAST_CLK     => FAST_CLK,
    Continuous_Mode => continuous_mode_i,
    -- Freezes the pclk ring-index snapshot while a status packet is decoded.
    -- Unmapped before 2026-11-25, so the input sat at its '0' default and the
    -- hold never applied (map.rpt: "index_hold ... Stuck at GND").
    Index_Hold      => index_hold_i,
    Buffer_Full     => buffer_full_i,
    Buffer_Ack      => buffer_ack_i,
    Analog_Frame_Data => Analog_Frame_Data,
    Analog_Frame_Len  => Analog_Frame_Len,
    Analog_Stream_Mode => Analog_Stream_Mode,
    Analog_Frame_Toggle => Analog_Frame_Toggle,
    Packed_Mode  => packed_mode_i,
    Packed_Data  => Packed_Data,
    Packed_Valid => Packed_Valid,
    Packed_Ready => Packed_Ready,
    Packed_Run_F => Packed_Run_F,
    Live_Stream_Data  => live_stream_data_i,
    Live_Stream_Valid => live_stream_valid_i,
    Blk_Rd_Req_Tog    => blk_rd_req_tog_i,
    Blk_Rd_Cancel_Tog => blk_rd_cancel_tog_i,
    Blk_Rd_Base       => blk_rd_base_i,
    Blk_Rd_Count      => blk_rd_count_i,
    Auto_Renew        => auto_renew_i,
    Rd_Fifo_Q         => rd_fifo_q_i,
    Rd_Fifo_Empty     => rd_fifo_empty_i,
    Rd_Fifo_RdReq     => rd_fifo_rdreq_i,
    Producer_Index    => producer_index_i,
    Oldest_Index      => oldest_index_i,
    Newest_Index      => newest_index_i,
    Overrun_Count     => overrun_count_i,
    Pump_Valid_Cycles   => pump_valid_cycles_i,
    Pump_Ready_Cycles   => pump_ready_cycles_i,
    Pump_Accept_Cycles  => pump_accept_cycles_i,
    Pump_Stall_Cycles   => pump_stall_cycles_i,
    Pump_NoData_Cycles  => pump_nodata_cycles_i,
    Pump_Overflow_Count => pump_overflow_count_i
  );
  
END BEHAVIORAL;
