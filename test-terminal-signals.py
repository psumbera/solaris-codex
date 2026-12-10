#!/usr/bin/env python3
"""Check production signal cleanup, guard drops and original signal status."""

import argparse
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys


root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--source', type=Path)
args = parser.parse_args()
versions = (root / 'versions.sh').read_text()
version = re.search(r'^SOLARIS_CODEX_VERSION=([0-9.]+)$', versions, re.M)[1]
rust = re.search(r'^RUST_VERSION=([0-9.]+)$', versions, re.M)[1]
source = args.source or root / 'build/src' / ('codex-rust-v' + version) / 'codex-rs'
out = args.output.resolve()
out.mkdir(parents=True, exist_ok=False)
shutil.copyfile(source / 'tui/src/terminal_signals.rs', out / 'terminal_signals.rs')
shutil.copyfile(root / 'tests/terminal-signals-probe.rs', out / 'probe.rs')
deps = source / 'target/release/deps'


def library(name):
    return max(deps.glob('lib' + name + '-*.rlib'), key=lambda p: p.stat().st_mtime)


binary = out / 'probe'
cmd = [str(root / 'build/toolchains' / ('rust-' + rust) / 'bin/rustc'),
       '--edition=2024', str(out / 'probe.rs'), '-L', 'dependency=' + str(deps),
       '--extern', 'tokio=' + str(library('tokio')),
       '--extern', 'libc=' + str(library('libc')), '-o', str(binary)]
if sys.platform == 'sunos5':
    cmd += ['-C', 'link-arg=-lstdc++', '-C', 'link-arg=-lssp']
subprocess.run(cmd, check=True, env=dict(os.environ, TMPDIR=str(out)))
result = subprocess.run([str(binary), 'result'], capture_output=True, timeout=5, check=True)
assert result.stdout == b'RESULT:42\n', result
print('PASS normal result is preserved', flush=True)
for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
    with subprocess.Popen([str(binary), 'pending'], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, stdin=subprocess.DEVNULL) as child:
        try:
            assert select.select([child.stdout], [], [], 5)[0], 'probe did not start'
            assert child.stdout.readline() == b'READY\n'
            os.kill(child.pid, sig)
            output, error = child.communicate(timeout=5)
            assert child.returncode == -sig, (sig, child.returncode, output, error)
            assert output == b'DROPPED\nCLEANED\n', (sig, output, error)
            print('PASS %s: guards dropped, cleanup ran, signal status preserved' %
                  signal.Signals(sig).name, flush=True)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
