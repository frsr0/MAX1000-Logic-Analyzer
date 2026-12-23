-- A divider write while a FAST_SPEED capture runs changes its sample rate
-- without losing or repeating a sample: Inputs counts FAST_CLK cycles, so the
-- step between two stored samples is their distance in clocks. Every step must
-- be the old divider up to one sample and the new one from there on.
library IEEE;
use IEEE.STD_LOGIC_1164.ALL;
use IEEE.numeric_std.all;
use work.sim_pkg.all;

entity tb_live_rate_change is
  generic (
    NSAMP    : natural := 1200;
    RATE_DIV : natural := 20;     -- 200 MHz / 20 = 10 MHz sample rate
    NEW_DIV  : natural := 80;
    PHASE_PS : natural := 0       -- FAST_CLK phase, and when the change lands
  );
end tb_live_rate_change;

architecture bench of tb_live_rate_change is
  signal clk      : std_logic := '0';   -- pclk / SDRAM core: 166.67 MHz (6 ns)
  signal fastclk  : std_logic := '0';   -- sample clock: 200 MHz (5 ns)
  signal rdiv       : natural range 1 to 500000000 := RATE_DIV;
  signal samples_in : natural range 1 to 3000000 := NSAMP;
  signal run, full, armed, fast_mode, rate_tog : std_logic := '0';
  signal inputs     : std_logic_vector(15 downto 0) := (others => '0');
  signal address    : natural range 0 to 3000000 := 0;
  signal outputs    : std_logic_vector(15 downto 0);

  signal sdram_addr  : std_logic_vector(11 downto 0);
  signal sdram_ba    : std_logic_vector(1 downto 0);
  signal sdram_cas_n : std_logic;
  signal sdram_cke   : std_logic;
  signal sdram_cs_n  : std_logic;
  signal sdram_dq    : std_logic_vector(15 downto 0);
  signal sdram_dqm   : std_logic_vector(1 downto 0);
  signal sdram_ras_n : std_logic;
  signal sdram_we_n  : std_logic;
  signal sdram_clk   : std_logic;
  signal status      : std_logic_vector(7 downto 0);

  type word_arr is array (natural range <>) of std_logic_vector(15 downto 0);
  signal store : word_arr(0 to NSAMP-1) := (others => (others => '0'));

begin
  -- 200 MHz and 166.67 MHz from the same time base (beat repeats every 30 ns).
  clk <= not clk after 3.0 ns;
  fastclk_gen : process
  begin
    wait for PHASE_PS * 1 ps;
    loop
      fastclk <= '1'; wait for 2.5 ns;
      fastclk <= '0'; wait for 2.5 ns;
    end loop;
  end process;

  -- Free-running input counter (one unique 16-bit value per FAST_CLK).
  process(fastclk)
  begin
    if rising_edge(fastclk) then
      inputs <= std_logic_vector(unsigned(inputs) + 1);
    end if;
  end process;

  DUT : entity work.Fast_Logic_Analyzer_SDRAM
    generic map (
      Max_Samples   => 3000000,
      Channels      => 16,
      Sim           => true,
      FAST_SPEED    => true,
      CLK_Frequency => 166666667,
      SDRAM_CLK_HZ  => 166666667,
      SAMPLE_CLK_HZ => 200000000
    )
    port map (
      CLK          => clk,
      SDRAM_CLK_IN => '0',
      CLK_150      => open,
      Rate_Div     => rdiv,
      Rate_Tog     => rate_tog,
      Samples      => samples_in,
      Start_Offset => 0,
      Run          => run,
      Full         => full,
      Inputs       => inputs,
      Address      => address,
      Outputs      => outputs,
      sdram_addr   => sdram_addr,
      sdram_ba     => sdram_ba,
      sdram_cas_n  => sdram_cas_n,
      sdram_dq     => sdram_dq,
      sdram_dqm    => sdram_dqm,
      sdram_ras_n  => sdram_ras_n,
      sdram_we_n   => sdram_we_n,
      sdram_cke    => sdram_cke,
      sdram_cs_n   => sdram_cs_n,
      sdram_clk    => sdram_clk,
      Status       => status,
      Armed        => armed,
      Fast_Mode    => fast_mode,
      FAST_CLK     => fastclk,
      Continuous_Mode => '0'
    );

  main : process
    variable d, switches : integer := 0;
    variable want : integer := RATE_DIV;
  begin
    rdiv       <= RATE_DIV;
    samples_in <= NSAMP;
    fast_mode  <= '1';
    armed      <= '1';
    wait_cycles(clk, 40);
    run <= '1';
    -- well inside the capture, at a phase the generics move about
    wait for RATE_DIV * NSAMP * 5 ns / 3 + PHASE_PS * 1 ps;
    wait until rising_edge(clk);
    rdiv <= NEW_DIV;
    wait until rising_edge(clk);
    rate_tog <= not rate_tog;
    wait_until(clk, full, '1', 10 ms, "Capture should complete (Full asserted)");
    run <= '0';
    wait_cycles(clk, 20);
    for a in 0 to NSAMP-1 loop
      address <= a;
      wait_cycles(clk, 22);
      store(a) <= outputs;
    end loop;
    wait_cycles(clk, 4);
    for a in 4 to NSAMP-1 loop
      d := (to_integer(unsigned(store(a))) - to_integer(unsigned(store(a-1)))) mod 65536;
      if want = RATE_DIV and d = NEW_DIV then
        want := NEW_DIV;
        switches := a;
      end if;
      assert d = want
        report "sample " & integer'image(a) & ": step " & integer'image(d)
               & ", expected " & integer'image(want) severity failure;
    end loop;
    assert switches > NSAMP / 4 and switches < NSAMP / 2
      report "rate changed at sample " & integer'image(switches) severity failure;
    report "PASS: rate changed at sample " & integer'image(switches);
    std.env.finish;
    wait;
  end process;

end bench;
