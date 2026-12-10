#!/usr/bin/env python3
"""Check that terminal/link patches round-trip without fuzzy or partial hunks."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
VERSION = re.search(r'^SOLARIS_CODEX_VERSION=([0-9.]+)$',
                    (ROOT / 'versions.sh').read_text(), re.M)[1]
SOURCE = ROOT / 'build/src' / ('codex-rust-v' + VERSION) / 'codex-rs'
PATCH = os.environ.get('PATCH_TOOL', '/usr/gnu/bin/patch')
CASES = (
    ('0021-tui-restore-terminal-before-solaris-termination.patch',
     ('tui/src/lib.rs', 'tui/src/terminal_signals.rs')),
    ('0022-tui-show-copyable-url-for-remote-browser-links.patch',
     ('tui/src/app/history_ui.rs',)),
)


class TerminalPatchTests(unittest.TestCase):
    def round_trip(self, patch, files):
        if not all((SOURCE / name).is_file() for name in files):
            self.skipTest('requires the prepared pinned Codex source tree')
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as temp:
            target = Path(temp)
            before = {}
            for name in files:
                path = target / 'codex-rs' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(SOURCE / name, path)
                before[name] = path.read_bytes()
            for _ in range(2):
                for reverse in (True, False):
                    cmd = [PATCH, '--batch', '--fuzz=0', '-p1', '-d', str(target),
                           '-i', str(ROOT / 'patches/codex' / patch)]
                    cmd.append('--reverse' if reverse else '--forward')
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(before, {
                    name: (target / 'codex-rs' / name).read_bytes() for name in files
                })

    def test_signal_cleanup_patch_round_trips(self):
        self.round_trip(*CASES[0])

    def test_remote_link_patch_round_trips(self):
        self.round_trip(*CASES[1])


if __name__ == '__main__':
    unittest.main()
