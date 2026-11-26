library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;

-- delta_calc : per-channel anchor capture + signed delta width analyser
-- ---------------------------------------------------------------------------
-- Front end of the analog bit-packing pipeline. Samples arrive one at a time,
-- tagged with the source ADC channel (0..3), in the natural interleaved order
-- produced by the ADC_Controller round-robin. For each sample this block:
--
--   1. captures the FIRST sample of each channel in the 16-sample interleaved
--      frame as a verbatim per-channel anchor,
--   2. subtracts the previous sample *of that same channel* for the remaining
--      samples in the frame to form a signed delta (adjacent-sample
--      difference), saturated to signed 11 bits, and
--   3. tracks the maximum signed bit-width required by those emitted deltas so
--      the downstream packer knows how many bits per sample it must reserve.
--
-- Each packed analog frame therefore represents 16 interleaved ADC samples as
-- 4 verbatim anchors (one per channel) plus 12 deltas (3 more samples per
-- channel). This avoids the v1 "first sample from zero" offset problem while
-- keeping the stream self-contained.
--
-- Pipelining (4 stages) for the 200.4 MHz FAST_CLK domain
-- -------------------------------------------------------
-- A silicon-accurate fit on the 10M08 (C8) showed the flat single-cycle path
-- channel-mux -> 13-bit subtract -> saturate -> width priority-scan -> max-fold
-- at ~12.6 ns (~79 MHz). It is split across three register stages, each a short
-- slice of that chain:
--   S1: capture sample/prev for the selected channel
--   S2: 13-bit subtract -> diff
--   S3: saturate(diff) -> delta   ||  req_width(diff) -> width   (parallel)
--   S4: fold width into the running block max; emit delta + block result
-- delta_out and block_width/block_done are produced together in S4, so the
-- packer's "block_done coincident with the last delta" contract is preserved;
-- only the input->output latency grows (by 2 cycles), which is immaterial at
-- ADC sample rates. Synchronous reset, single clock enable, no comb loops.
--
entity delta_calc is
  generic (
    BLOCK_SAMPLES : positive := 12   -- emitted deltas per packed block (4 ch x 3)
  );
  port (
    clk          : in  std_logic;
    rst          : in  std_logic;                       -- synchronous, active high
    clk_en       : in  std_logic := '1';                -- global clock enable
    sample_in    : in  std_logic_vector(11 downto 0);   -- raw 12-bit ADC code
    sample_ch    : in  std_logic_vector(1 downto 0);    -- source channel 0..3
    sample_valid : in  std_logic;                       -- strobe: sample_in valid

    -- Anchor write port into the packer's two-bank anchor RAM: each anchor
    -- sample is written to (bank, channel) as it arrives. The bank toggles
    -- every frame, so the packer can still be emitting the previous block's
    -- anchors from the other bank. anchor_bank names the bank of the block
    -- that block_done/anchor_valid complete.
    anchor_we    : out std_logic := '0';
    anchor_waddr : out std_logic_vector(2 downto 0) := (others => '0'); -- bank & ch
    anchor_wdata : out std_logic_vector(11 downto 0) := (others => '0');
    anchor_bank  : out std_logic := '0';
    anchor_valid : out std_logic := '0';                -- pulses with block_done

    delta_out    : out std_logic_vector(10 downto 0) := (others => '0'); -- signed 11-bit
    delta_valid  : out std_logic := '0';                -- delta_out valid this cycle
    block_width  : out std_logic_vector(3 downto 0) := (others => '0');  -- max bits/sample 1..11
    block_done   : out std_logic := '0'                 -- pulses with the last delta of a block
  );
end delta_calc;

architecture rtl of delta_calc is
  constant CHANNELS      : natural := 4;
  constant FRAME_SAMPLES : natural := BLOCK_SAMPLES + CHANNELS;

  -- One "previous sample" per ADC channel, in block RAM. Each sample reads
  -- its channel's entry (registered into prev1) and the new value is
  -- written one cycle later (prev_wr_*), so a read and a write of the same
  -- entry never share a cycle unless two samples arrive on consecutive
  -- FAST_CLK cycles, which ADC-rate samples never do (asserted below). The
  -- RAM is not cleared by rst: every channel present in a profile appears
  -- among a frame's first CHANNELS samples (the anchor phase, which emits no
  -- delta), so its entry is written before any delta reads it.
  type prev_array is array(0 to 3) of std_logic_vector(11 downto 0);
  signal prev : prev_array := (others => (others => '0'));
  attribute ramstyle : string;
  attribute ramstyle of prev : signal is "M9K, no_rw_check";
  signal prev_wr_en   : std_logic := '0';
  signal prev_wr_ch   : natural range 0 to 3 := 0;
  signal prev_wr_data : std_logic_vector(11 downto 0) := (others => '0');
  signal count   : natural range 0 to FRAME_SAMPLES-1 := 0;  -- samples into current frame
  -- Separates first-frame anchor routing from the wide rolling sample count.
  -- This one-bit phase avoids putting the count compare in the anchor data
  -- register enable path at 200 MHz.
  signal anchor_phase : std_logic := '1';
  -- Anchor RAM bank of the frame now arriving, and its copy piped with the
  -- frame's last sample down to block_done.
  signal fbank  : std_logic := '0';
  signal bank1, bank2, bank3 : std_logic := '0';
  signal run_max : unsigned(3 downto 0) := (others => '0');  -- running max width (S3)

  -- S1 -> S2 pipeline registers
  signal sample1 : unsigned(11 downto 0) := (others => '0');
  signal prev1   : unsigned(11 downto 0) := (others => '0');
  signal v1      : std_logic := '0';
  signal first1  : std_logic := '0';
  signal last1   : std_logic := '0';

  -- S1b: one more register after the prev RAM. prev1 is the M9K output,
  -- which arrives a RAM clock-to-output after the edge; feeding it straight
  -- into the 13-bit subtract left too little of the 5 ns FAST_CLK period.
  -- The rest of stage 1 is delayed with it.
  signal sample1b : unsigned(11 downto 0) := (others => '0');
  signal prev1b   : unsigned(11 downto 0) := (others => '0');
  signal v1b, first1b, last1b, bank1b : std_logic := '0';

  -- S2 -> S3 pipeline registers
  signal diff1   : signed(12 downto 0) := (others => '0');
  signal v2      : std_logic := '0';
  signal first2  : std_logic := '0';
  signal last2   : std_logic := '0';

  -- S3 -> S4 pipeline registers
  signal dsat2   : std_logic_vector(10 downto 0) := (others => '0');
  signal w2      : unsigned(3 downto 0) := (others => '0');
  signal v3      : std_logic := '0';
  signal first3  : std_logic := '0';
  signal last3   : std_logic := '0';

  -- Minimum signed bit-width (1..11) needed to hold the 13-bit delta once
  -- saturated to 11 bits. Fixed 12-iteration priority scan from the MSB down
  -- (a static LUT tree), capped at 11 so an out-of-range transient maps to the
  -- saturated value's width. Result equals req_width of the saturated delta.
  function req_width_c(d : signed(12 downto 0)) return unsigned is
    variable w : unsigned(3 downto 0) := to_unsigned(1, 4);
    variable s : std_logic := d(12);   -- sign bit
  begin
    for i in 11 downto 0 loop
      if d(i) /= s then
        if i + 2 > 11 then
          w := to_unsigned(11, 4);
        else
          w := to_unsigned(i + 2, 4);
        end if;
        exit;
      end if;
    end loop;
    return w;
  end function;

begin

  process(clk)
    variable ch   : integer range 0 to 3;
    variable wmax : unsigned(3 downto 0);
  begin
    if rising_edge(clk) then
      if rst = '1' then
        count       <= 0;
        anchor_phase <= '1';
        run_max     <= (others => '0');
        v1 <= '0'; v1b <= '0'; v2 <= '0';
        anchor_valid <= '0';
        delta_valid <= '0';
        block_done  <= '0';
        delta_out   <= (others => '0');
        block_width <= (others => '0');
        anchor_we   <= '0';
        fbank       <= '0';
        prev_wr_en  <= '0';
      elsif clk_en = '1' then

        -- Delayed prev write for the sample taken last cycle (see prev).
        if prev_wr_en = '1' then
          prev(prev_wr_ch) <= prev_wr_data;
        end if;
        prev_wr_en <= sample_valid;

        -- ---------------- Stage 1: channel-relative subtract ----------------
        anchor_we <= '0';
        if sample_valid = '1' then
          ch    := to_integer(unsigned(sample_ch));
          if anchor_phase = '1' then
            anchor_we    <= '1';
            anchor_waddr <= fbank & sample_ch;
            anchor_wdata <= sample_in;
          end if;
          if count = FRAME_SAMPLES - 1 then
            bank1 <= fbank;                   -- this frame's bank, to block_done
            fbank <= not fbank;               -- next frame writes the other bank
          end if;
          sample1 <= unsigned(sample_in);
          -- synthesis translate_off
          assert prev_wr_en = '0'
            report "delta_calc: samples on consecutive cycles (prev RAM collision)"
            severity error;
          -- synthesis translate_on
          prev1   <= unsigned(prev(ch));
          prev_wr_ch   <= ch;
          prev_wr_data <= sample_in;
          if count < CHANNELS then
            v1 <= '0';                        -- anchors replace the first 4 deltas
          else
            v1 <= '1';
          end if;
          if count = CHANNELS then first1 <= '1'; else first1 <= '0'; end if;
          if count = FRAME_SAMPLES - 1 then last1 <= '1'; else last1 <= '0'; end if;
          if count = FRAME_SAMPLES - 1 then count <= 0; else count <= count + 1; end if;
          if count = CHANNELS - 1 then
            anchor_phase <= '0';
          elsif count = FRAME_SAMPLES - 1 then
            anchor_phase <= '1';
          end if;
        else
          v1 <= '0';
        end if;

        -- ------- Stage 1b: register the prev RAM output (see prev1b) ------
        prev1b   <= prev1;
        sample1b <= sample1;
        v1b      <= v1;
        first1b  <= first1;
        last1b   <= last1;
        bank1b   <= bank1;

        -- ------- Stage 2: select prev/ch sample pair into the subtract stage
        if v1b = '1' then
          diff1 <= signed(resize(sample1b, 13))
                   - signed(resize(prev1b, 13));
          v2     <= '1';
          first2 <= first1b;
          last2  <= last1b;
          bank2  <= bank1b;
        else
          v2 <= '0';
        end if;

        -- ------- Stage 3: saturate and width, in parallel from diff1 --------
        if v2 = '1' then
          if diff1 > 1023 then
            dsat2 <= std_logic_vector(to_signed(1023, 11));
          elsif diff1 < -1024 then
            dsat2 <= std_logic_vector(to_signed(-1024, 11));
          else
            dsat2 <= std_logic_vector(diff1(10 downto 0));
          end if;
          w2     <= req_width_c(diff1);
          v3     <= '1';
          first3 <= first2;
          last3  <= last2;
          bank3  <= bank2;
        else
          v3 <= '0';
        end if;

        -- ---------------- Stage 4: fold block max, emit ---------------------
        anchor_valid <= '0';
        if v3 = '1' then
          delta_out   <= dsat2;
          delta_valid <= '1';

          if first3 = '1' then
            wmax := w2;                        -- first sample resets the window
          elsif w2 > run_max then
            wmax := w2;
          else
            wmax := run_max;
          end if;

          if last3 = '1' then
            anchor_valid <= '1';
            anchor_bank  <= bank3;
            block_width <= std_logic_vector(wmax);
            block_done  <= '1';
            run_max     <= (others => '0');
          else
            run_max     <= wmax;
            block_done  <= '0';
          end if;
        else
          delta_valid <= '0';
          block_done  <= '0';
        end if;

      end if;
    end if;
  end process;

end rtl;
