library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;

-- analog_packer : anchor+delta bit-packer for the analog stream
-- ---------------------------------------------------------------------------
-- Back end of the analog compression pipeline. It buffers one block of
-- BLOCK_SAMPLES (12) signed 12-bit deltas plus 4 verbatim channel anchors
-- from delta_calc, then serialises them into the fixed 16-bit output word
-- stream using the "Analog Packed Block Frame" format (bit 15 = '0' on every
-- word):
--
--   Word 0   (Header) : bit15='0', bits[14:11] = 4-bit width index W
--                        (bits per packed delta, 0..12),
--                        bit10 = 1 => 4 inline verbatim anchors follow,
--                        bits[9:0] = reserved (0).
--   Word 1..4 (Anchor): bit15='0', bits[11:0] = channel 0..3 first sample.
--   Word 5..N (Payload): bit15='0', bits[14:0] = 12 signed W-bit deltas
--                        packed contiguously LSB-first into 15-bit slots.
--
-- The 4-bit width index spans the full 1..12-bit range delta_calc can request
-- (12 since image generation 8, when deltas became modulo 4096),
-- so every emitted delta round-trips bit-exact. W = 0 (a perfectly flat tail
-- after the anchors) emits header + anchors only.
--
-- Structure (tuned for the 200.4 MHz FAST_CLK domain)
-- ---------------------------------------------------
-- A silicon-accurate fit on the 10M08 (C8) showed the single-cycle pack path
-- overran ~8 ns. Two things caused it and both are removed here:
--   * the sample buffer is captured linearly during FILL and replayed by index
--     during packing, avoiding both a large per-cycle shift network and any
--     synchronous-read RAM latency, and
--   * the per-sample mask (2^W - 1) is precomputed once per block, so only ONE
--     barrel shift (the chunk placement) is ever on a datapath.
-- Packing is a 3-stage micro-sequence per sample:
--   LOAD : chunk = buf(TOP) AND mask
--   SHIFT: chunk_shift = chunk << held
--   ACC  : acc = acc OR chunk_shift; emit low 15 bits when >= 15 queued
-- so each cycle carries only one heavy transform. Three cycles/sample is still
-- immaterial: blocks are spaced far apart at ADC sample rates, and in_ready
-- holds the (slow) feeder off during a pack.
--
-- Output handshake: standard valid/ready. out_valid holds a stable out_data
-- until out_ready; the engine only advances when the slot is free
-- (out_valid='0' or out_ready='1'), so a full FIFO stalls packing without ever
-- dropping a word. in_ready is high only in FILL. Synchronous reset, single
-- clock enable, registered outputs, no combinational loops.
entity analog_packer is
  generic (
    BLOCK_SAMPLES : positive := 12;  -- deltas per block (matches delta_calc)
    MAX_WIDTH     : positive := 12   -- >= 12 for lossless (4-bit header holds 0..15)
  );
  port (
    clk         : in  std_logic;
    rst         : in  std_logic;                     -- synchronous, active high
    clk_en      : in  std_logic := '1';              -- global clock enable

    -- Delta input (from delta_calc)
    delta_in    : in  std_logic_vector(11 downto 0); -- signed 12-bit, mod 4096
    delta_valid : in  std_logic;                     -- delta_in valid
    -- Anchor RAM write port (from delta_calc) and the bank holding the
    -- anchors of the block that block_done completes.
    anchor_we    : in  std_logic;
    anchor_waddr : in  std_logic_vector(2 downto 0);  -- bank & channel
    anchor_wdata : in  std_logic_vector(11 downto 0);
    anchor_bank  : in  std_logic;
    anchor_valid : in std_logic;                     -- anchors valid with block_done
    block_width : in  std_logic_vector(3 downto 0);  -- max bits/sample for the block
    block_done  : in  std_logic;                     -- pulses with the block's last delta

    -- 16-bit output word stream (valid/ready)
    out_data    : out std_logic_vector(15 downto 0) := (others => '0');
    out_valid   : out std_logic := '0';
    out_ready   : in  std_logic := '1';

    busy        : out std_logic := '0';              -- packing a block
    in_ready    : out std_logic := '1'               -- can accept a delta (FILL only)
  );
end analog_packer;

architecture rtl of analog_packer is

  -- Accumulator holds up to 14 residual bits + one MAX_WIDTH chunk before emit.
  constant ACC_W : positive := 15 + MAX_WIDTH;

  type state_t is (FILL, EMIT_HEADER, EMIT_ANCHOR_LOAD, EMIT_ANCHOR,
                   PACK_LOAD, PACK_SAMPLE, PACK_MASK, PACK_SHIFT, PACK_ACC, PACK_COMMIT,
                   DRAIN);
  signal state : state_t := FILL;

  type buf_array is array(0 to BLOCK_SAMPLES-1) of std_logic_vector(11 downto 0);
  signal buf   : buf_array := (others => (others => '0'));
  -- FILL and PACK are disjoint states: the buffer is never read and written
  -- on the same cycle.  Tell Quartus it may use the native M9K behaviour
  -- instead of adding read-during-write bypass muxes around this tiny RAM.
  attribute ramstyle : string;
  attribute ramstyle of buf : signal is "M9K, no_rw_check";
  -- Two-bank anchor RAM (bank & channel), written by delta_calc as each
  -- anchor sample arrives. delta_calc alternates banks per frame, so the
  -- next frame's anchors land in the other bank while this block's are
  -- still being emitted; a read and a write never address the same entry
  -- unless emission falls a whole frame behind, which already loses that
  -- frame's deltas (FILL is not accepting).
  type anchor_ram_t is array(0 to 7) of std_logic_vector(11 downto 0);
  signal anc_ram  : anchor_ram_t := (others => (others => '0'));
  attribute ramstyle of anc_ram : signal is "M9K, no_rw_check";
  signal anc_bank_r : std_logic := '0';                                -- bank of this block
  signal anc_q      : std_logic_vector(11 downto 0) := (others => '0'); -- registered read
  -- anc_q is the M9K output (a RAM clock-to-output after the edge); register
  -- it once more before it reaches pending_data_r at 200 MHz, as buf's read
  -- is (sample_r -> sample_hold_r). EMIT_ANCHOR_LOAD waits two cycles for it.
  signal anc_q2     : std_logic_vector(11 downto 0) := (others => '0');
  signal anc_wait   : std_logic := '0';

  signal w_lat    : unsigned(3 downto 0) := (others => '0');           -- latched block width
  signal mask_lat : unsigned(MAX_WIDTH-1 downto 0) := (others => '0'); -- precomputed 2^W-1
  signal acc      : unsigned(ACC_W-1 downto 0) := (others => '0');
  signal held     : natural range 0 to 14 := 0;                        -- bits queued in acc
  -- Keep the phase-local indexes separate.  Reusing one wide counter for
  -- fill, anchor selection, and payload replay made Quartus build a large
  -- state-dependent mux around the 200 MHz counter feedback path.  It also
  -- left the fill index at the final payload slot after DRAIN, preventing a
  -- second packed block from starting at buf(0).
  signal fill_count   : natural range 0 to BLOCK_SAMPLES-1 := 0;
  signal anchor_count : unsigned(1 downto 0) := (others => '0');
  signal pack_count   : natural range 0 to BLOCK_SAMPLES-1 := 0;

  -- LOAD -> SHIFT -> ACC pipeline registers
  signal sample_r : unsigned(11 downto 0) := (others => '0'); -- registered buffer read
  signal chunk_r  : unsigned(MAX_WIDTH-1 downto 0) := (others => '0'); -- masked delta
  signal hs_r     : natural range 0 to 14 := 0;                       -- shift amount for it
  signal emit_r   : std_logic := '0';                                 -- this sample fills a word
  signal chunk_shift_r : unsigned(ACC_W-1 downto 0) := (others => '0');
  signal sample_hold_r : unsigned(11 downto 0) := (others => '0');    -- extra register stage for RAM output
  signal pack_last_r : std_logic := '0';                              -- latched end-of-block flag
  signal pack_commit_r : std_logic := '0';                            -- advance pack_count/state next cycle

  signal out_valid_r : std_logic := '0';
  signal pending_data_r  : std_logic_vector(15 downto 0) := (others => '0');
  signal pending_valid_r : std_logic := '0';

begin

  -- Anchor RAM: write port from delta_calc, registered read of the current
  -- block's (bank, channel) entry (see EMIT_ANCHOR_LOAD).
  anchor_ram_proc: process(clk)
  begin
    if rising_edge(clk) then
      if anchor_we = '1' then
        anc_ram(to_integer(unsigned(anchor_waddr))) <= anchor_wdata;
      end if;
      anc_q <= anc_ram(to_integer(unsigned(std_logic_vector'(anc_bank_r & std_logic_vector(anchor_count)))));
      anc_q2 <= anc_q;
    end if;
  end process;

  busy      <= '0' when state = FILL else '1';
  in_ready  <= '1' when state = FILL else '0';
  out_valid <= out_valid_r;

  process(clk)
    variable m13  : unsigned(12 downto 0);
    variable wi   : integer range 0 to MAX_WIDTH;
    variable nacc : unsigned(ACC_W-1 downto 0);
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state     <= FILL;
        held      <= 0;
        fill_count   <= 0;
        anchor_count <= (others => '0');
        anc_wait     <= '0';
        pack_count   <= 0;
        acc       <= (others => '0');
        out_valid_r <= '0';
        pending_valid_r <= '0';
        pack_last_r <= '0';
        pack_commit_r <= '0';
      elsif clk_en = '1' then
        -- Move pending data into the external output only when that register
        -- is empty.  Deliberately do not refill on the same edge as a ready
        -- acceptance: this keeps downstream backpressure off the output-data
        -- timing path while the pending slot absorbs the bubble.
        if out_valid_r = '1' and out_ready = '1' then
          out_valid_r <= '0';
        elsif out_valid_r = '0' and pending_valid_r = '1' then
          out_data <= pending_data_r;
          out_valid_r <= '1';
          pending_valid_r <= '0';
        end if;

        case state is

          -- FILL: shift each delta into the buffer. block_done arrives with the
          -- last (BLOCK_SAMPLES-th) delta, which is buffered at fill_count.
          when FILL =>
            if delta_valid = '1' then
              buf(fill_count) <= delta_in;
              if block_done = '1' and anchor_valid = '1' then
                assert unsigned(block_width) <= MAX_WIDTH
                  report "analog_packer: block_width exceeds MAX_WIDTH"
                  severity error;
                assert fill_count = BLOCK_SAMPLES - 1
                  report "analog_packer: block_done before BLOCK_SAMPLES buffered"
                  severity error;
                w_lat  <= unsigned(block_width);
                anc_bank_r <= anchor_bank;
                held   <= 0;
                fill_count   <= 0;
                anchor_count <= (others => '0');
                acc    <= (others => '0');
                state  <= EMIT_HEADER;
              elsif fill_count < BLOCK_SAMPLES - 1 then
                fill_count <= fill_count + 1;
              end if;
            end if;

          -- EMIT_HEADER: present the header and precompute the block mask
          -- (2^W - 1) once, off the per-sample datapath.
          when EMIT_HEADER =>
            if pending_valid_r = '0' then
              pending_data_r <= '0' & std_logic_vector(w_lat) & '1' & "0000000000";
              pending_valid_r <= '1';
              m13 := shift_left(to_unsigned(1, 13), to_integer(w_lat)) - 1;
              mask_lat <= resize(m13, MAX_WIDTH);
              state <= EMIT_ANCHOR_LOAD;
            end if;

          -- Two cycles for the anchor RAM read: anc_q latches the entry at
          -- (anc_bank_r, anchor_count) on the first edge and anc_q2 copies it
          -- on the second; both hold while EMIT_ANCHOR waits for the output
          -- slot (the address is stable).
          when EMIT_ANCHOR_LOAD =>
            if anc_wait = '0' then
              anc_wait <= '1';
            else
              anc_wait <= '0';
              state <= EMIT_ANCHOR;
            end if;

          when EMIT_ANCHOR =>
            if pending_valid_r = '0' then
              pending_data_r <= "0000" & anc_q2;
              pending_valid_r <= '1';
              if anchor_count = "11" then
                pack_count <= 0;
                if w_lat = 0 then
                  state <= FILL;             -- flat block: anchors only after header
                else
                  state <= PACK_LOAD;
                end if;
              else
                anchor_count <= anchor_count + 1;
                state <= EMIT_ANCHOR_LOAD;
              end if;
            end if;

          -- PACK_LOAD: issue the sample-buffer read and register its result.
          -- Keeping the inferred M9K read on its own edge prevents the RAM
          -- output plus mask cone from landing on chunk_r in one fast_clk cycle.
          when PACK_LOAD =>
            wi      := to_integer(w_lat);
            sample_r <= unsigned(buf(pack_count));
            hs_r    <= held;
            if pack_count = BLOCK_SAMPLES - 1 then
              pack_last_r <= '1';
            else
              pack_last_r <= '0';
            end if;
            if held + wi >= 15 then
              emit_r <= '1';
              held   <= held + wi - 15;
            else
              emit_r <= '0';
              held   <= held + wi;
            end if;
            state <= PACK_SAMPLE;

          when PACK_SAMPLE =>
            sample_hold_r <= sample_r;
            state <= PACK_MASK;

          -- PACK_MASK: apply the precomputed width mask after the buffered
          -- sample has been captured, leaving only the shift for the next edge.
          when PACK_MASK =>
            chunk_r <= sample_hold_r and resize(mask_lat, sample_hold_r'length);
            state <= PACK_SHIFT;

          -- PACK_SHIFT: perform the variable shift into a staging register so
          -- PACK_ACC only sees an accumulator OR + emit decision.
          when PACK_SHIFT =>
            chunk_shift_r <= shift_left(resize(chunk_r, ACC_W), hs_r);
            state <= PACK_ACC;

          -- PACK_ACC: merge the pre-shifted chunk into the accumulator; emit a
          -- payload word when this sample completed 15 queued bits.
          when PACK_ACC =>
            nacc := acc or chunk_shift_r;
            if emit_r = '1' then
              if pending_valid_r = '0' then
                pending_data_r <= '0' & std_logic_vector(nacc(14 downto 0));
                pending_valid_r <= '1';
                acc <= resize(nacc(ACC_W-1 downto 15), ACC_W);
                pack_commit_r <= '1';
                state <= PACK_COMMIT;
              end if;
            else
              acc <= nacc;
              pack_commit_r <= '1';
              state <= PACK_COMMIT;
            end if;

          when PACK_COMMIT =>
            if pack_commit_r = '1' then
              pack_commit_r <= '0';
              if pack_last_r = '1' then
                state <= DRAIN;
              else
                pack_count <= pack_count + 1;
                state  <= PACK_LOAD;
              end if;
            end if;

          -- DRAIN: flush any residual partial payload word (< 15 bits held).
          -- pending_data_r is loaded whenever the pending slot is free: the
          -- residual word does not depend on held, so only the "a word is
          -- needed" decision, pending_valid_r, held and the state stay gated on
          -- it. That keeps held off the pending_data_r enable/data cone.
          -- fill_count needs no clear here: FILL already zeroed it at
          -- block_done, and DRAIN is only reachable after a full block.
          when DRAIN =>
            if pending_valid_r = '0' then
              pending_data_r <= '0' & std_logic_vector(acc(14 downto 0));
            end if;
            if held > 0 then
              if pending_valid_r = '0' then
                pending_valid_r <= '1';
                held  <= 0;
                state <= FILL;
              end if;
            else
              state <= FILL;
            end if;

        end case;
      end if;
    end if;
  end process;

end rtl;
