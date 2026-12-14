#!/usr/bin/env python3
"""Check Unicode cell placement inside a private Solaris screen or tmux session."""

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unicodedata


def at(row, column, text):
    return f"\x1b[{row};{column}H{text}"


def check(args, scratch):
    # A TUI can print a run and then update just one cell by coordinate. When
    # the multiplexer assigns an extra cell to a glyph, the update overwrites
    # the wrong character or breaks the glyph. Do not normalize whitespace.
    bullet_width = 2 if args.cjk else 1
    # Screen's hardcopy does not serialize its internal composed cells.
    # Use a precomposed accent there; tmux capture-pane can check both forms.
    accent = "Café" if args.mode == "screen" else "Cafe\u0301"
    if args.cjk:
        # Keep the accented sample unambiguous in the CJK mode test.
        accent = "čajů"
    output = "\x1b[2J" + "".join([
        at(1, 1, "• "),
        at(1, bullet_width + 2, "Bullet stays on the left"),
        at(2, 1, "I’m "),
        at(2, bullet_width + 4, "continuing"),
        at(3, 1, "界 "),
        at(3, 4, "wide CJK stays intact"),
        at(4, 1, accent + " "),
        at(4, 6, "accent stays intact"),
        at(6, 1, "WIDTH_PROBE_READY"),
    ])
    expected = ["• Bullet stays on the left", "I’m continuing",
                "界 wide CJK stays intact",
                unicodedata.normalize("NFC", accent) + " accent stays intact"]
    command = [sys.executable, "-c",
               "import os, signal; os.write(1, " + repr(output.encode()) + "); signal.pause()"]
    env = dict(os.environ, LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8",
               TERM="xterm-256color", TMPDIR=str(scratch))
    for key in ("TMUX", "TMUX_PANE", "STY", "WINDOW"):
        env.pop(key, None)
    name = "width-probe"
    if args.mode == "screen":
        env["SCREENDIR"] = str(scratch)
        config = scratch / "screenrc"
        config.write_text(f"cjkwidth {'on' if args.cjk else 'off'}\n")
        start = [args.binary, "-U", "-c", str(config), "-dmS", name, *command]
        control = [args.binary, "-S", name, "-p", "0", "-X"]
        snapshot = scratch / "hardcopy.txt"
        capture = control + ["hardcopy", str(snapshot)]
        stop = control + ["quit"]
    else:
        control = [args.binary, "-u", "-S", str(scratch / "tmux.sock")]
        start = control + ["-f", "/dev/null", "new-session", "-d", "-s", name,
                           "-x", "80", "-y", "24", shlex.join(command)]
        capture = control + ["capture-pane", "-p", "-t", name + ":0.0"]
        stop = control + ["kill-server"]

    def run(cmd, **kwargs):
        return subprocess.run(cmd, env=env, capture_output=True, timeout=5, **kwargs)

    try:
        run(start, check=True)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = run(capture)
            if args.mode == "screen":
                data = snapshot.read_bytes() if snapshot.is_file() else b""
            else:
                data = result.stdout
            if b"WIDTH_PROBE_READY" in data:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(f"probe did not start: {result.stderr!r}")
        lines = unicodedata.normalize("NFC", data.decode()).splitlines()
        # A CJK-width glyph still appears once in a text capture.
        actual = [line.rstrip() for line in lines[:4]]
        assert actual == expected, f"{args.mode}: expected {expected!r}, got {actual!r}"
        print(f"PASS {args.mode}: punctuation, wide CJK, and accented text")
    finally:
        run(stop)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("screen", "tmux"))
    parser.add_argument("--binary", type=lambda path: str(Path(path).resolve(strict=True)))
    parser.add_argument("--cjk", action="store_true", help="also honor screen's cjkwidth on")
    args = parser.parse_args()
    if args.cjk and args.mode != "screen":
        parser.error("--cjk requires screen")
    args.binary = args.binary or args.mode
    build = Path(__file__).resolve().parent / "build"
    build.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="width-", dir=build) as temp:
        check(args, Path(temp))
