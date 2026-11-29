library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;

-- Delta-packing compressor: 16 samples -> 6 words (2.67x compression).
-- Word 0: verbatim anchor.
-- Words 1..5: each packs 3 deltas (5-bit signed):
--   bits 4:0 = d0, bits 9:5 = d1, bits 14:10 = d2, bit 15 = 0.
-- Overflow (|delta| > 15): the fixed six-word format cannot represent all
-- fifteen deltas losslessly, so the block is marked invalid by suppressing
-- its packed payload. The host detects the short decode and retries raw.
-- Passthrough (compression_enable = '0'): comp_data <= sample_in;
-- comp_valid <= sample_valid.
entity capture_compressor is
  port (
    clk               : in  std_logic;
    rst               : in  std_logic;
    sample_in         : in  std_logic_vector(15 downto 0);
    sample_valid      : in  std_logic;
    compression_enable : in  std_logic;
    comp_data         : out std_logic_vector(15 downto 0) := (others => '0');
    comp_valid        : out std_logic := '0';
    busy              : out std_logic := '0';
    -- '0' while flushing packed delta words: sample_valid pulses asserted in
    -- FLUSH are silently dropped, so a paced feeder (the OLS_Interface block
    -- drain) must hold input while in_ready is low.
    in_ready          : out std_logic := '1'
  );
end capture_compressor;

architecture rtl of capture_compressor is
  type state_t is (PASSTHROUGH, ANCHOR, ACCUM, FLUSH);
  signal state : state_t := PASSTHROUGH;

  -- Accumulated deltas (15 per block), three 5-bit deltas per 15-bit word.
  -- The first two deltas of a word wait in pk_partial; the third completes
  -- the word, which is written to a five-entry block RAM (one write per
  -- word, no partial-width writes). FLUSH reads the words back one at a
  -- time. Writes happen only in ACCUM and reads only in FLUSH, so there is
  -- no read-during-write case.
  type packed_delta_array is array(0 to 4) of std_logic_vector(14 downto 0);
  signal packed_deltas : packed_delta_array := (others => (others => '0'));
  attribute ramstyle : string;
  attribute ramstyle of packed_deltas : signal is "M9K, no_rw_check";
  signal pk_partial : std_logic_vector(9 downto 0) := (others => '0');
  signal pk_sub     : natural range 0 to 2 := 0;   -- delta position in word
  signal pk_widx    : natural range 0 to 4 := 0;   -- word being filled
  signal pk_q       : std_logic_vector(14 downto 0) := (others => '0');
  -- FLUSH phase: '0' = read word out_idx, '1' = emit it.
  signal flush_ph   : std_logic := '0';
  signal delta_cnt : natural range 0 to 15 := 0;
  signal sample_cnt : natural range 0 to 15 := 0;
  signal prev : signed(15 downto 0) := (others => '0');
  signal overflow_flag : std_logic := '0';
  signal sample_pipe : std_logic_vector(15 downto 0) := (others => '0');
  signal sample_pipe_valid : std_logic := '0';

  -- FLUSH output counter: which packed word (0..4) we are emitting
  signal out_idx : natural range 0 to 5 := 0;
begin
  busy <= '1' when state = ACCUM or state = FLUSH or sample_pipe_valid = '1'
          else '0';
  -- Not ready in FLUSH, and not in the cycle the block's last (16th) sample
  -- waits in sample_pipe: a sample accepted then would be overwritten by
  -- the move to FLUSH and lost. The OLS drains pace their feeds several
  -- cycles apart and never hit this; a back-to-back feeder did.
  in_ready <= '0' when state = FLUSH
                    or (state = ACCUM and sample_pipe_valid = '1' and sample_cnt = 15)
              else '1';

  process(clk)
    -- Difference of two 16-bit signed samples needs 17 bits before
    -- saturation; keeping it at 16 bits can wrap and evade the overflow test.
    variable delta_v : signed(16 downto 0);
    variable sat5   : std_logic_vector(4 downto 0);
    variable delta_overflow : boolean;
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state <= PASSTHROUGH;
        comp_valid <= '0';
        sample_pipe_valid <= '0';
      else
        comp_valid <= '0';  -- default

        case state is

          when PASSTHROUGH =>
            sample_pipe_valid <= '0';
            if compression_enable = '1' then
              state <= ANCHOR;
              sample_cnt <= 0;
              delta_cnt <= 0;
              pk_sub <= 0;
              pk_widx <= 0;
              overflow_flag <= '0';
              -- Capture the first sample as the anchor. Passing it through
              -- here would prepend a raw word to the compressed stream.
              if sample_valid = '1' then
                comp_data <= sample_in;
                comp_valid <= '1';
                prev <= signed(sample_in);
                sample_cnt <= 1;
                state <= ACCUM;
              end if;
            else
              comp_data <= sample_in;
              comp_valid <= sample_valid;
            end if;

          -- ANCHOR: wait for the first sample, emit verbatim anchor
          when ANCHOR =>
            if sample_valid = '1' then
              comp_data <= sample_in;
              comp_valid <= '1';
              prev <= signed(sample_in);
              sample_cnt <= 1;
              delta_cnt <= 0;
              pk_sub <= 0;
              pk_widx <= 0;
              overflow_flag <= '0';
              sample_pipe_valid <= '0';
              state <= ACCUM;
            end if;

          -- ACCUM: collect samples 1..15, compute deltas, store in array
          when ACCUM =>
            if sample_valid = '1' then
              sample_pipe <= sample_in;
              sample_pipe_valid <= '1';
            elsif sample_pipe_valid = '1' then
              sample_pipe_valid <= '0';
            end if;

            if sample_pipe_valid = '1' then
              delta_v := resize(signed(sample_pipe), delta_v'length)
                         - resize(prev, delta_v'length);
              if delta_v < -15 then sat5 := "10001";
              elsif delta_v > 15 then sat5 := "01111";
              else sat5 := std_logic_vector(delta_v(4 downto 0));
              end if;
              delta_overflow := (delta_v < -15) or (delta_v > 15);
              -- Word layout: bits 4:0 = d0, 9:5 = d1, 14:10 = d2.
              case pk_sub is
                when 0 =>
                  pk_partial(4 downto 0) <= sat5;
                  pk_sub <= 1;
                when 1 =>
                  pk_partial(9 downto 5) <= sat5;
                  pk_sub <= 2;
                when others =>
                  packed_deltas(pk_widx) <= sat5 & pk_partial;
                  pk_sub <= 0;
                  if pk_widx /= 4 then
                    pk_widx <= pk_widx + 1;
                  end if;
              end case;
              prev <= signed(sample_pipe);

              if delta_overflow then
                overflow_flag <= '1';
              end if;
              if sample_cnt = 15 then
                -- Block full: an overflowed group must not look like a valid
                -- six-word block. A keyframe cannot fit alongside all fifteen
                -- deltas, so suppress the payload and let the host retry raw.
                if (overflow_flag = '1') or delta_overflow then
                  delta_cnt <= 0;
                else
                  -- delta_cnt was not incremented for this sample (the 15th
                  -- delta is at index 14).
                  delta_cnt <= delta_cnt + 1;
                end if;
                state <= FLUSH;
                out_idx <= 0;
                flush_ph <= '0';
              else
                delta_cnt <= delta_cnt + 1;
                sample_cnt <= sample_cnt + 1;
              end if;
            end if;

          -- FLUSH: emit the five packed delta words (three deltas each), two
          -- cycles per word: read the RAM, then emit the word. delta_cnt is
          -- 15 for a valid block and 0 for an overflowed one, which emits
          -- nothing (the host retries that block raw).
          when FLUSH =>
            if out_idx * 3 < delta_cnt then
              if flush_ph = '0' then
                pk_q <= packed_deltas(out_idx);
                flush_ph <= '1';
              else
                comp_data(14 downto 0) <= pk_q;
                comp_data(15) <= '0';
                comp_valid <= '1';
                out_idx <= out_idx + 1;
                flush_ph <= '0';
              end if;
            else
              -- All deltas emitted; start next block
              state <= ANCHOR;
              sample_cnt <= 0;
              delta_cnt <= 0;
              overflow_flag <= '0';
              sample_pipe_valid <= '0';
            end if;

        end case;
      end if;
    end if;
  end process;

end rtl;
