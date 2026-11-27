-- Multi-channel narrow packing through the real FLA, SDRAM controller and the
-- strict pin model, in continuous (Live) mode:
--   * Narrow_Width 0..3 packs 16 / L samples of L = 1, 2, 4, 8 adjacent
--     channels into each word; sample k sits at bits k*L+L-1 .. k*L with
--     lane j (channel base+j) at bit k*L+j.
--   * The group is aligned to L: an unaligned Narrow_Channel selects the
--     group that contains it (channel 5 at L=4 -> CH4-7).
--   * Every sample tick is packed exactly once: no drops, word count =
--     ticks * L / 16.
-- Each case drives the selected group with an L-bit counter that advances
-- every FAST_CLK and every other input with the complement of that counter.
-- Consecutive samples must then step by exactly RATE_DIV (mod 2^L); a wrong
-- group reads the complement (steps by -RATE_DIV), a wrong lane order or
-- sample order breaks the step, and a lost or repeated tick shifts it.
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;
use work.sim_pkg.all;

entity narrow_width_case is
  generic (
    NAME     : string;
    RATE_DIV : natural;
    WIDTH    : natural range 0 to 3;   -- log2 lanes
    CHANNEL  : natural range 0 to 15;  -- as written by the host (may be unaligned)
    WIN_FAST : natural                 -- measurement window in FAST_CLK cycles
  );
  port (clk, fastclk, pclk, pclk_model : in std_logic; done : out std_logic := '0');
end narrow_width_case;

architecture bench of narrow_width_case is
  constant MAXS  : natural := 4194304;
  constant LANES : natural := 2 ** WIDTH;
  constant PER_WORD : natural := 16 / LANES;
  constant BASE  : natural := (CHANNEL / LANES) * LANES;
  constant MODV  : natural := 2 ** LANES;
  signal rdiv : natural range 1 to 500000000 := RATE_DIV;
  signal run, full, armed, fast_mode : std_logic := '0';
  signal inputs  : std_logic_vector(15 downto 0) := (others => '0');
  signal cnt     : unsigned(7 downto 0) := (others => '0');
  signal address : natural range 0 to MAXS := 0;
  signal outputs : std_logic_vector(15 downto 0);
  signal sdram_addr : std_logic_vector(11 downto 0);
  signal sdram_ba   : std_logic_vector(1 downto 0);
  signal sdram_cas_n, sdram_cke, sdram_cs_n, sdram_ras_n, sdram_we_n, sdram_clk : std_logic;
  signal sdram_dq   : std_logic_vector(15 downto 0);
  signal sdram_dqm  : std_logic_vector(1 downto 0);
  signal status     : std_logic_vector(7 downto 0);
  signal producer_idx : std_logic_vector(31 downto 0);
  signal drop_reg : std_logic_vector(31 downto 0);
  signal monitor_on : boolean := false;
  signal words_seen : natural := 0;
  signal errors     : natural := 0;
begin
  process(fastclk)
    variable v : std_logic_vector(15 downto 0);
  begin
    if rising_edge(fastclk) then
      cnt <= cnt + 1;
      for i in 0 to 15 loop
        if i >= BASE and i < BASE + LANES then
          v(i) := cnt(i - BASE);
        else
          v(i) := not cnt(i mod LANES);
        end if;
      end loop;
      inputs <= v;
    end if;
  end process;

  DUT : entity work.Fast_Logic_Analyzer_SDRAM
    generic map (Max_Samples=>MAXS, Channels=>16, Sim=>false, FAST_SPEED=>true,
      CLK_Frequency=>166666667, SDRAM_CLK_HZ=>166666667, SAMPLE_CLK_HZ=>200000000)
    port map (CLK=>clk, SDRAM_CLK_IN=>pclk, CLK_150=>open, Rate_Div=>rdiv,
      Samples=>MAXS, Start_Offset=>0, Run=>run, Full=>full, Inputs=>inputs,
      Address=>address, Outputs=>outputs, sdram_addr=>sdram_addr, sdram_ba=>sdram_ba,
      sdram_cas_n=>sdram_cas_n, sdram_dq=>sdram_dq, sdram_dqm=>sdram_dqm,
      sdram_ras_n=>sdram_ras_n, sdram_we_n=>sdram_we_n, sdram_cke=>sdram_cke,
      sdram_cs_n=>sdram_cs_n, sdram_clk=>sdram_clk, Status=>status,
      Armed=>armed, Fast_Mode=>fast_mode, FAST_CLK=>fastclk, Continuous_Mode=>'1',
      Narrow_Enable=>'1', Narrow_Channel=>CHANNEL, Narrow_Width=>WIDTH,
      Producer_Index=>producer_idx, Pump_Valid_Cycles=>drop_reg);

  SDRAM : entity work.sdram_pin_model
    generic map (CL=>3, STRICT=>true, FAIL_ON_VIOLATION=>true)
    port map (clk=>pclk_model, cke=>sdram_cke, cs_n=>sdram_cs_n, ras_n=>sdram_ras_n,
      cas_n=>sdram_cas_n, we_n=>sdram_we_n, ba=>sdram_ba, addr=>sdram_addr,
      dqm=>sdram_dqm, dq=>sdram_dq);

  obs : block
    alias afwr  is <<signal ^.dut.afifo_wr : std_logic>>;
    alias afdat is <<signal ^.dut.afifo_wdata : std_logic_vector(15 downto 0)>>;
  begin
    -- Check every word the packer pushes into the capture FIFO.
    checker : process(fastclk)
      variable have_prev : boolean := false;
      variable prev, v   : natural;
      variable nwords    : natural := 0;
      variable nerr      : natural := 0;
    begin
      if rising_edge(fastclk) then
        if afwr = '1' and run = '1' then
          nwords := nwords + 1;
          -- The first two words may hold pipeline fill from before the run.
          if nwords > 2 then
            for k in 0 to PER_WORD - 1 loop
              v := to_integer(unsigned(afdat(k * LANES + LANES - 1 downto k * LANES)));
              if have_prev and v /= (prev + RATE_DIV) mod MODV then
                if nerr < 5 then
                  report NAME & ": word " & integer'image(nwords) & " sample " &
                         integer'image(k) & " = " & integer'image(v) & ", expected " &
                         integer'image((prev + RATE_DIV) mod MODV) &
                         " (word " & to_hstring(afdat) & ")" severity error;
                end if;
                nerr := nerr + 1;
              end if;
              prev := v;
              have_prev := true;
            end loop;
          end if;
          if monitor_on then
            words_seen <= words_seen + 1;
          end if;
          errors <= nerr;
        end if;
      end if;
    end process;
  end block;

  main : process
    variable pi0, pi1, d1 : natural;
    variable ticks, words, expect_w : integer;
  begin
    wait_cycles(pclk, 900000);
    fast_mode <= '1'; armed <= '1';
    wait_cycles(clk, 40);
    run <= '1';
    wait_cycles(fastclk, 5000);          -- let the pump settle
    pi0 := to_integer(unsigned(producer_idx));
    monitor_on <= true;
    wait_cycles(fastclk, WIN_FAST);
    monitor_on <= false;
    pi1 := to_integer(unsigned(producer_idx));
    d1  := to_integer(unsigned(drop_reg(15 downto 0)));
    ticks := WIN_FAST / RATE_DIV;
    words := pi1 - pi0;
    expect_w := ticks / PER_WORD;
    report NAME & ": " & integer'image(ticks) & " ticks -> producer +" & integer'image(words) &
           " words (expect " & integer'image(expect_w) & "), FIFO writes " &
           integer'image(words_seen) & ", dropped " & integer'image(d1) &
           ", sample errors " & integer'image(errors);
    assert words_seen > 100
      report NAME & ": too few words observed" severity failure;
    assert errors = 0
      report NAME & ": packed samples do not step by RATE_DIV" severity failure;
    assert d1 = 0
      report NAME & ": dropped words in narrow capture" severity failure;
    assert abs(words - expect_w) <= 3 and abs(words_seen - expect_w) <= 3
      report NAME & ": word count must be ticks * lanes / 16" severity failure;
    done <= '1';
    wait;
  end process;
end bench;

library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use work.sim_pkg.all;

entity tb_narrow_width is
end tb_narrow_width;

architecture bench of tb_narrow_width is
  constant N : natural := 6;
  signal clk, fastclk, pclk, pclk_model : std_logic := '0';
  signal done : std_logic_vector(N - 1 downto 0);
begin
  clk    <= not clk    after 4990 ps;
  fastclk <= not fastclk after 2495 ps;
  pclk   <= not pclk   after 2994 ps;
  pclk_model <= transport pclk after 1.5 ns;

  -- one channel at 200 MS/s (regression for the original narrow mode)
  c0 : entity work.narrow_width_case generic map (NAME => "w1_ch3_div1", RATE_DIV => 1, WIDTH => 0, CHANNEL => 3, WIN_FAST => 64000)
    port map (clk, fastclk, pclk, pclk_model, done(0));
  -- two channels, unaligned 15 -> CH14-15, 200 MS/s
  c1 : entity work.narrow_width_case generic map (NAME => "w2_ch15_div1", RATE_DIV => 1, WIDTH => 1, CHANNEL => 15, WIN_FAST => 64000)
    port map (clk, fastclk, pclk, pclk_model, done(1));
  -- four channels, unaligned 5 -> CH4-7, 66.7 MS/s
  c2 : entity work.narrow_width_case generic map (NAME => "w4_ch5_div3", RATE_DIV => 3, WIDTH => 2, CHANNEL => 5, WIN_FAST => 64000)
    port map (clk, fastclk, pclk, pclk_model, done(2));
  -- four channels CH0-3 at 200 MS/s
  c3 : entity work.narrow_width_case generic map (NAME => "w4_ch0_div1", RATE_DIV => 1, WIDTH => 2, CHANNEL => 0, WIN_FAST => 64000)
    port map (clk, fastclk, pclk, pclk_model, done(3));
  -- eight channels, unaligned 9 -> CH8-15, 40 MS/s
  c4 : entity work.narrow_width_case generic map (NAME => "w8_ch9_div5", RATE_DIV => 5, WIDTH => 3, CHANNEL => 9, WIN_FAST => 64000)
    port map (clk, fastclk, pclk, pclk_model, done(4));
  -- eight channels CH0-7 at 200 MS/s (100 M words/s, the raw-100 pump rate)
  c5 : entity work.narrow_width_case generic map (NAME => "w8_ch0_div1", RATE_DIV => 1, WIDTH => 3, CHANNEL => 0, WIN_FAST => 64000)
    port map (clk, fastclk, pclk, pclk_model, done(5));

  finish : process
  begin
    wait until done = (done'range => '1') for 20 ms;
    assert done = (done'range => '1') report "not every case completed" severity failure;
    report "tb_narrow_width: ALL PASS";
    std.env.finish;
    wait;
  end process;
end bench;
