#!/usr/bin/env python3
"""Fail on source damage that compiles and passes tests anyway.

Shell heredocs on some hosts have silently rewritten sources: a
backslash-newline continuation was dropped (the next line, with its
indentation, joined the line above) and escapes such as "\\x11" landed as raw
control bytes.  Python still ran, every test still passed, and the damage
spread across sessions (repaired in 5cea93d).  This check catches both:

* control characters (C0 other than tab/LF/CR, and DEL) in any tracked text
  file;
* in Python, a run of 8+ spaces between two tokens on one line, outside any
  bracket, that is not alignment before "=" or a comment: the signature of a
  joined backslash continuation (inside brackets Python continues lines
  without a backslash, so a gap there is only alignment);
* Python that does not tokenize at all.

Run from anywhere inside the repository:  python scripts/check_source_hygiene.py
"""
from __future__ import annotations

import io
import subprocess
import sys
import tokenize
from pathlib import Path

TEXT_SUFFIXES = {
    ".py", ".vhd", ".vhdl", ".v", ".sv", ".tcl", ".sdc", ".qsf", ".qpf",
    ".ps1", ".bat", ".cmd", ".sh", ".md", ".ts", ".tsx", ".js", ".jsx",
    ".mjs", ".cjs", ".css", ".html", ".json", ".yml", ".yaml", ".toml",
    ".txt", ".csv", ".ini", ".cfg",
}
ALLOWED_CONTROL = {"\t", "\n", "\r"}
JOIN_GAP = 8


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig", errors="replace")


def control_chars(text: str) -> list[tuple[int, int, str]]:
    """(line, column, description) for each disallowed control character."""
    found = []
    # split("\n"), not splitlines(): splitlines() breaks on form feed and the
    # other control characters this is looking for, so would never see them.
    for lineno, line in enumerate(text.split("\n"), start=1):
        for col, ch in enumerate(line, start=1):
            if (ch < " " and ch not in ALLOWED_CONTROL) or ch == "\x7f":
                found.append((lineno, col, f"control character U+{ord(ch):04X}"))
    return found


def joined_continuations(source: str) -> list[tuple[int, int, str]]:
    """(line, column, description) for each suspicious mid-line space run."""
    found = []
    prev = None
    depth = 0
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, SyntaxError) as exc:
        return [(1, 1, f"does not tokenize: {exc}")]
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE,
            tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
    for tok in tokens:
        if (prev is not None and depth == 0 and tok.type not in skip
                and not (tok.type == tokenize.OP and tok.string == "=")
                and tok.start[0] == prev.end[0]
                and tok.start[1] - prev.end[1] >= JOIN_GAP):
            gap = tok.line[prev.end[1]:tok.start[1]]
            found.append((tok.start[0], prev.end[1] + 1,
                          f"{len(gap)} spaces mid-line (lost line continuation?)"))
        if tok.type == tokenize.OP:
            if tok.string in "([{":
                depth += 1
            elif tok.string in ")]}":
                depth = max(0, depth - 1)
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev = tok
    return found


def check_file(path: Path, data: bytes) -> list[str]:
    text = _decode(data)
    issues = control_chars(text)
    if path.suffix == ".py":
        issues += joined_continuations(text)
    return [f"{path}:{line}:{col}: {msg}" for line, col, msg in issues]


def tracked_files(root: Path) -> list[Path]:
    """Tracked files plus untracked ones git does not ignore: a damaged new
    file should fail here before it is committed, not after."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root, check=True, capture_output=True).stdout
    return [Path(p) for p in out.decode("utf-8").split("\0")
            if p and Path(p).suffix.lower() in TEXT_SUFFIXES]


def main(argv: list[str] | None = None) -> int:
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"],
                               check=True, capture_output=True,
                               text=True).stdout.strip())
    paths = [Path(p) for p in argv] if argv else tracked_files(root)
    problems = []
    for rel in paths:
        full = rel if rel.is_absolute() else root / rel
        if full.is_file():
            problems += check_file(rel, full.read_bytes())
    for line in problems:
        print(line)
    print(f"source hygiene: {len(paths)} files checked, {len(problems)} problems",
          file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
