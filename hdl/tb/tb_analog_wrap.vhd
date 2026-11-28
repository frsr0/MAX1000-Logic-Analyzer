-- Round trip of the analog packing pipeline (delta_calc -> analog_packer)
-- with steps no 11-bit delta can hold.
--
-- Image generation 8 made the deltas wrap modulo 4096 (width up to 12)
-- instead of saturating to signed 11 bits. Saturation lost any step over
-- 1023 codes between two samples of one channel until the next block's
-- anchor; on the board a full-scale square wave read 3071 for up to three
-- samples after each falling edge.
--
-- Stimulus, 16 frames of 16 interleaved samples (channel = sample mod 4):
--   frames 0..3 : calm (constants and a +3 ramp), so small widths appear
--   frames 4..15: ch0 a 0/4095 square wave, ch1 a +1500 ramp that wraps,
--                 ch2 12-bit pseudo-random codes, ch3 100/3000 steps
-- The emitted words are decoded here the way the host does (anchors, then
-- W-bit deltas added modulo 4096) and every sample must match exactly. The
-- run must also see blocks at width 12 and below it.
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;
use std.env.all;

entity tb_analog_wrap is
end tb_analog_wrap;

architecture bench of tb_analog_wrap is
  constant PERIOD   : time := 5 ns;
  constant FRAMES   : natural := 16;
  constant NSAMPLES : natural := FRAMES * 16;
  constant SPACING  : natural := 40;   -- fast clocks between ADC samples

  signal clk  : std_logic := '0';
  signal rst  : std_logic := '1';
  signal done : boolean := false;

  signal smp_data  : std_logic_vector(11 downto 0) := (others => '0');
  signal smp_ch    : std_logic_vector(1 downto 0) := (others => '0');
  signal smp_valid : std_logic := '0';

  signal anc_we    : std_logic;
  signal anc_waddr : std_logic_vector(2 downto 0);
  signal anc_wdata : std_logic_vector(11 downto 0);
  signal anc_bank  : std_logic;
  signal a_v       : std_logic;
  signal d_out     : std_logic_vector(11 downto 0);
  signal d_v       : std_logic;
  signal b_w       : std_logic_vector(3 downto 0);
  signal b_d       : std_logic;

  signal out_data  : std_logic_vector(15 downto 0);
  signal out_valid : std_logic;
  signal out_ready : std_logic := '1';

  type code_array is array(0 to NSAMPLES - 1) of natural range 0 to 4095;
  type word_array is array(0 to 4095) of std_logic_vector(15 downto 0);
  signal words   : word_array := (others => (others => '0'));
  signal n_words : natural := 0;

  function stimulus return code_array is
    variable c    : code_array;
    variable lfsr : unsigned(11 downto 0) := x"ACE";
    variable ramp : natural := 700;
    variable lane : natural;
    variable ch   : natural;
  begin
    for k in 0 to NSAMPLES - 1 loop
      ch   := k mod 4;
      lane := k / 4;                 -- this channel's sample index
      if k < 4 * 16 then
        c(k) := (1000 * ch + 3 * lane) mod 4096;
      else
        case ch is
          when 0 =>
            if lane mod 2 = 0 then c(k) := 0; else c(k) := 4095; end if;
          when 1 =>
            ramp := (ramp + 1500) mod 4096;
            c(k) := ramp;
          when 2 =>
            lfsr := lfsr(10 downto 0) & (lfsr(11) xor lfsr(10) xor lfsr(9) xor lfsr(3));
            c(k) := to_integer(lfsr);
          when others =>
            if lane mod 2 = 0 then c(k) := 100; else c(k) := 3000; end if;
        end case;
      end if;
    end loop;
    return c;
  end function;

  constant EXPECTED : code_array := stimulus;

begin
  clk <= not clk after PERIOD / 2 when not done;

  u_delta : entity work.delta_calc
    port map(clk => clk, rst => rst, clk_en => '1',
             sample_in => smp_data, sample_ch => smp_ch, sample_valid => smp_valid,
             anchor_we => anc_we, anchor_waddr => anc_waddr,
             anchor_wdata => anc_wdata, anchor_bank => anc_bank,
             anchor_valid => a_v,
             delta_out => d_out, delta_valid => d_v,
             block_width => b_w, block_done => b_d);

  u_pack : entity work.analog_packer
    port map(clk => clk, rst => rst, clk_en => '1',
             delta_in => d_out, delta_valid => d_v,
             anchor_we => anc_we, anchor_waddr => anc_waddr,
             anchor_wdata => anc_wdata, anchor_bank => anc_bank,
             anchor_valid => a_v,
             block_width => b_w, block_done => b_d,
             out_data => out_data, out_valid => out_valid, out_ready => out_ready,
             busy => open, in_ready => open);

  -- Collect every emitted word.
  collect : process(clk)
  begin
    if rising_edge(clk) then
      if out_valid = '1' and out_ready = '1' then
        words(n_words) <= out_data;
        n_words <= n_words + 1;
      end if;
    end if;
  end process;

  main : process
    variable errs   : natural := 0;
    variable idx    : natural;
    variable s      : natural;
    variable hdr    : std_logic_vector(15 downto 0);
    variable w      : natural;
    variable npay   : natural;
    variable acc    : unsigned(179 downto 0);
    variable dbits  : unsigned(11 downto 0);
    variable prev   : code_array;
    variable code   : natural;
    variable ch     : natural;
    variable max_w  : natural := 0;
    variable min_w  : natural := 15;
    variable blocks : natural := 0;
  begin
    wait for PERIOD * 4;
    wait until rising_edge(clk);
    rst <= '0';

    for k in 0 to NSAMPLES - 1 loop
      for i in 1 to SPACING - 1 loop
        wait until rising_edge(clk);
        smp_valid <= '0';
      end loop;
      wait until rising_edge(clk);
      smp_data  <= std_logic_vector(to_unsigned(EXPECTED(k), 12));
      smp_ch    <= std_logic_vector(to_unsigned(k mod 4, 2));
      smp_valid <= '1';
    end loop;
    wait until rising_edge(clk);
    smp_valid <= '0';
    for i in 1 to 400 loop
      wait until rising_edge(clk);
    end loop;

    -- Decode as the host does.
    idx := 0;
    s   := 0;
    while s < NSAMPLES loop
      if idx + 5 > n_words then
        report "stream ended at sample " & integer'image(s) severity error;
        errs := errs + 1;
        exit;
      end if;
      hdr := words(idx);
      if hdr(15) /= '0' or hdr(10) /= '1' or hdr(9 downto 0) /= "0000000000" then
        report "bad header " & to_hstring(unsigned(hdr)) & " at word " &
               integer'image(idx) severity error;
        errs := errs + 1;
        exit;
      end if;
      w := to_integer(unsigned(hdr(14 downto 11)));
      if w > 12 then
        report "width " & integer'image(w) & " over 12" severity error;
        errs := errs + 1;
      end if;
      if w > max_w then max_w := w; end if;
      if w < min_w then min_w := w; end if;
      blocks := blocks + 1;
      for a in 0 to 3 loop
        code := to_integer(unsigned(words(idx + 1 + a)(11 downto 0)));
        prev(a) := code;
        if code /= EXPECTED(s) then
          report "anchor " & integer'image(s) & ": got " & integer'image(code) &
                 " expected " & integer'image(EXPECTED(s)) severity error;
          errs := errs + 1;
        end if;
        s := s + 1;
      end loop;
      idx  := idx + 5;
      npay := (12 * w + 14) / 15;
      acc  := (others => '0');
      for p in 0 to npay - 1 loop
        acc(15 * p + 14 downto 15 * p) := unsigned(words(idx + p)(14 downto 0));
      end loop;
      idx := idx + npay;
      for k in 0 to 11 loop
        dbits := (others => '0');
        for b in 0 to 11 loop
          if w = 0 then
            dbits(b) := '0';
          elsif b < w then
            dbits(b) := acc(k * w + b);
          else
            dbits(b) := acc(k * w + w - 1);   -- sign extension
          end if;
        end loop;
        ch := k mod 4;
        prev(ch) := (prev(ch) + to_integer(dbits)) mod 4096;
        if prev(ch) /= EXPECTED(s) then
          report "sample " & integer'image(s) & " (W=" & integer'image(w) &
                 "): got " & integer'image(prev(ch)) & " expected " &
                 integer'image(EXPECTED(s)) severity error;
          errs := errs + 1;
        end if;
        s := s + 1;
      end loop;
    end loop;

    if max_w /= 12 then
      report "no width-12 block (max " & integer'image(max_w) & ")" severity error;
      errs := errs + 1;
    end if;
    if min_w >= 12 then
      report "no block below width 12" severity error;
      errs := errs + 1;
    end if;
    if idx /= n_words then
      report integer'image(n_words - idx) & " words left over" severity error;
      errs := errs + 1;
    end if;

    if errs = 0 then
      report "=== TB PASSED: " & integer'image(NSAMPLES) & " samples in " &
             integer'image(blocks) & " blocks (widths " & integer'image(min_w) &
             ".." & integer'image(max_w) & ") decode exactly ===";
    else
      report "=== TB FAILED: " & integer'image(errs) & " errors ===" severity error;
    end if;
    done <= true;
    wait for PERIOD;
    if errs = 0 then
      std.env.finish;
    else
      std.env.stop(1);
    end if;
  end process;
end bench;
