"""The hygiene check must catch the damage repaired in 5cea93d, and only that."""
from pathlib import Path

import pytest

import check_source_hygiene as hyg

DC1 = chr(0x11)

# Each line below is a real damaged line from 5cea93d (raw DC1 shown as {DC1}).
JOINED = [
    "self.image_generation, self.image_features =             _proto.image_features_from_metadata(meta)\n",
    "with patch('a.B', 64),                 patch('a.C', 32):\n    pass\n",
]
CLEAN = [
    "CMD_RESET           = 0x00\n",                       # aligned constant table
    "x = 1          # aligned comment\n",
    "ROWS = [\n    (\"[ARM]\",              b'1'),\n]\n",    # alignment inside brackets
    "a = (b,\n             c)\n",
    "s = 'text            with spaces'\n",
    "self.a, self.b = \\\n    f(meta)\n",                  # an intact continuation
]


@pytest.mark.parametrize("source", JOINED)
def test_joined_continuation_is_flagged(source):
    issues = hyg.joined_continuations(source)
    assert issues and "lost line continuation" in issues[0][2]


@pytest.mark.parametrize("source", CLEAN)
def test_alignment_and_intact_code_pass(source):
    assert hyg.joined_continuations(source) == []


def test_untokenizable_python_is_flagged():
    issues = hyg.joined_continuations("x = (1,\n")
    assert issues and "does not tokenize" in issues[0][2]


def test_raw_control_byte_is_flagged():
    text = f'req + b"{DC1}" * 4\nok\n'
    assert hyg.control_chars(text) == [(1, 9, "control character U+0011")]


@pytest.mark.parametrize("ch", ["\x0c", "\x00", "\x7f", "\x1b"])
def test_other_control_characters_are_flagged(ch):
    assert hyg.control_chars(f"a{ch}b") == [(1, 2, f"control character U+{ord(ch):04X}")]


def test_tab_cr_lf_pass():
    assert hyg.control_chars("a\tb\r\nc\n") == []


def test_check_file_runs_python_checks_only_on_python():
    joined = JOINED[0].encode()
    assert hyg.check_file(Path("x.py"), joined)
    assert hyg.check_file(Path("x.md"), joined) == []
    assert hyg.check_file(Path("x.md"), f"a{DC1}".encode()) == [
        "x.md:1:2: control character U+0011"]


def test_utf16_files_are_decoded():
    data = "ok\n".encode("utf-16")
    assert hyg.check_file(Path("log.txt"), data) == []


def test_main_on_explicit_paths(tmp_path, capsys):
    bad = tmp_path / "bad.py"
    bad.write_text(JOINED[0], encoding="utf-8")
    good = tmp_path / "good.py"
    good.write_text("x = 1\n", encoding="utf-8")
    assert hyg.main([str(good)]) == 0
    assert hyg.main([str(bad)]) == 1
    assert "lost line continuation" in capsys.readouterr().out


def test_tracked_files_includes_new_unignored_files(tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    for name in ("new.py", "ignored.py", "proj.qpf", "data.csv", "blob.bin"):
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
    names = sorted(p.name for p in hyg.tracked_files(tmp_path))
    assert names == ["data.csv", "new.py", "proj.qpf"]
