-- tb_delta_rle_backpressure: the delta->RLE readback compressor loses no
-- sample and keeps its FIFO bounded when fed as fast as in_ready allows.
--
-- capture_compressor turns 16 samples into an anchor word plus five packed
-- delta words emitted after the 16th. It reported ready in the cycle the
-- 16th sample waited in its one-sample pipe, so a sample accepted then was
-- overwritten by the move to FLUSH and lost: every following block shifted
-- by one sample. The OLS drains feed several cycles apart and never hit it.
--
-- The 2026-11-28 review also suspected the 16-word FIFO between the stages
-- could overflow (no backpressure on FLUSH). This bench measures it: at full
-- rate with every packed word different, the RLE stage (a count and a value
-- per word) still drains faster than FLUSH fills, and the FIFO peaks at 3.
--
-- Stimulus: 4,000 samples (250 blocks) with distinct small deltas, each fed
-- as a one-cycle strobe as soon as in_ready allows. Every block must come out
-- complete: 6 packed words, each as an RLE count and value = 3,000 words.
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_delta_rle_backpressure is
end entity;

architecture bench of tb_delta_rle_backpressure is
  signal clk : std_logic := '0';
  signal rst : std_logic := '1';
  signal done : boolean := false;
  signal sample_in : std_logic_vector(15 downto 0) := (others => '0');
  signal sample_valid, flush : std_logic := '0';
  signal comp_data : std_logic_vector(15 downto 0);
  signal comp_valid, busy, in_ready : std_logic;
  signal accepted, out_words : natural := 0;
  signal max_count : natural := 0;
begin
  clk <= not clk after 5 ns when not done;

  dut : entity work.delta_rle_compressor
    port map (clk => clk, rst => rst, sample_in => sample_in,
              sample_valid => sample_valid, compression_enable => '1',
              delta_mode => '1', flush => flush, comp_data => comp_data,
              comp_valid => comp_valid, busy => busy, in_ready => in_ready);

  watch : process(clk)
    alias fifo_n is <<signal .tb_delta_rle_backpressure.dut.fifo_count : natural range 0 to 16>>;
  begin
    if rising_edge(clk) then
      if fifo_n > max_count then max_count <= fifo_n; end if;
      if comp_valid = '1' then out_words <= out_words + 1; end if;
    end if;
  end process;

  stim : process
    alias fifo_dbg is <<signal .tb_delta_rle_backpressure.dut.fifo_count : natural range 0 to 16>>;
    alias dbusy_dbg is <<signal .tb_delta_rle_backpressure.dut.delta_busy : std_logic>>;
    alias rbusy_dbg is <<signal .tb_delta_rle_backpressure.dut.rle_busy : std_logic>>;
    alias freq_dbg is <<signal .tb_delta_rle_backpressure.dut.flush_request : std_logic>>;
    alias cnt_dbg is <<signal .tb_delta_rle_backpressure.dut.u_delta.sample_cnt : natural range 0 to 15>>;
    variable value : integer := 1000;
    variable k : natural := 0;
    type steps_t is array (0 to 9) of integer;
    -- distinct deltas, so consecutive packed words never match
    constant STEPS : steps_t := (1, -7, 13, -2, 9, -15, 4, 11, -9, 6);
  begin
    wait until rising_edge(clk);
    rst <= '0';
    wait until rising_edge(clk);
    -- The wrapper's contract (as the OLS_Interface drain uses it): assert
    -- sample_valid for one cycle, only while in_ready is high. in_ready is
    -- sampled mid-cycle, the value the next edge sees.
    for n in 1 to 4000 loop
      value := value + STEPS(k mod 10) + (k / 10) mod 3;
      k := k + 1;
      loop
        wait until falling_edge(clk);
        exit when in_ready = '1';
      end loop;
      sample_in <= std_logic_vector(to_unsigned(value mod 65536, 16));
      sample_valid <= '1';
      wait until rising_edge(clk);
      sample_valid <= '0';
      accepted <= n;
    end loop;
    sample_valid <= '0';
    flush <= '1'; wait until rising_edge(clk); flush <= '0';
    for i in 1 to 2000 loop
      wait until rising_edge(clk);
      exit when busy = '0';
    end loop;
    assert busy = '0' report "compressor never went idle (fifo "
      & integer'image(fifo_dbg) & ", delta_busy " & std_logic'image(dbusy_dbg)
      & ", rle_busy " & std_logic'image(rbusy_dbg) & ", flush_req "
      & std_logic'image(freq_dbg) & ", inner sample_cnt " & integer'image(cnt_dbg)
      & ", accepted " & integer'image(accepted) & ")" severity failure;
    assert max_count <= 16 report "FIFO count exceeded its depth" severity failure;
    -- every block complete: 6 packed words, each an RLE count and value
    assert out_words = (4000 / 16) * 6 * 2
      report "expected 3000 output words, got " & integer'image(out_words)
      severity failure;
    report "tb_delta_rle_backpressure PASSED (max FIFO " & integer'image(max_count)
         & ", " & integer'image(out_words) & " words)";
    done <= true;
    finish;
  end process;
end architecture;
