#!/usr/bin/env python3
"""Test the prepared Crossterm/Mio libraries through a private terminal.

No credentials or model calls are needed. Output and multiplexer sockets stay
in the explicitly supplied directory (use a disk filesystem, not Solaris /tmp).
"""
import argparse
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import tempfile
import time

project = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('mode', choices=['direct', 'screen', 'tmux'])
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--source', type=Path)
parser.add_argument('--rustc', type=Path)
parser.add_argument('--binary', type=Path)
args = parser.parse_args()
root = args.output.resolve()
root.mkdir(parents=True, exist_ok=False)
mode = args.mode
binary = str(args.binary.resolve() if args.binary else root / 'input-probe')
if not args.binary:
    versions = (project / 'versions.sh').read_text()
    version = re.search(r'^SOLARIS_CODEX_VERSION=([0-9.]+)$', versions, re.M)[1]
    rust = re.search(r'^RUST_VERSION=([0-9.]+)$', versions, re.M)[1]
    source = args.source or project / 'build/src' / ('codex-rust-v' + version) / 'codex-rs'
    deps = source / 'target/release/deps'
    compiler = args.rustc or project / 'build/toolchains' / ('rust-' + rust) / 'bin/rustc'
    def library(name):
        candidates = list(deps.glob('lib' + name + '-*.rlib'))
        if not candidates:
            parser.error('build the pinned Codex dependencies first: missing ' + name)
        return max(candidates, key=lambda path: path.stat().st_mtime)
    cmd = [str(compiler), '--edition=2021', str(project / 'tests/terminal-input-probe.rs'),
           '-L', 'dependency=' + str(deps), '--extern', 'crossterm=' + str(library('crossterm')),
           '--extern', 'futures=' + str(library('futures')), '-o', binary]
    if sys.platform == 'sunos5':
        cmd += ['--extern', 'libc=' + str(library('libc')),
                '-C', 'link-arg=-lstdc++', '-C', 'link-arg=-lssp']
    subprocess.run(cmd, check=True, env=dict(os.environ, TMPDIR=str(root)))
transport = tempfile.TemporaryDirectory(prefix='input-', dir=project / 'build')
screen_dir = Path(transport.name) / 'screen'
screen_dir.mkdir(mode=0o700)
socket = str(Path(transport.name) / 'tmux.sock')
command = [binary]
if mode == 'screen':
    command = ['screen', '-c', '/dev/null', '-S', 'input-probe', binary]
elif mode == 'tmux':
    command = ['tmux', '-S', socket, '-f', '/dev/null', 'new-session', '-s',
               'input-probe', binary]
pid, fd = pty.fork()
if pid == 0:
    os.environ.update(TERM='xterm-256color', SCREENDIR=str(screen_dir))
    for key in ('STY', 'TMUX', 'TMUX_PANE'):
        os.environ.pop(key, None)
    os.execvp(command[0], command)
fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 140, 0, 0))
output = bytearray()
transcript = bytearray()
reaped = False

def wait_for(pattern, timeout=8):
    deadline = time.monotonic() + timeout
    while not re.search(pattern, output):
        remaining = deadline - time.monotonic()
        assert remaining > 0, ('timeout', mode, pattern, bytes(output)[-1800:])
        assert select.select([fd], [], [], remaining)[0], ('timeout', mode, pattern)
        try:
            chunk = os.read(fd, 65536)
        except OSError as error:
            if error.errno == errno.EIO:
                raise AssertionError(('early EOF', bytes(output))) from error
            raise
        assert chunk, ('EOF', bytes(output))
        output.extend(chunk)
        transcript.extend(chunk)


def key_event(code, modifiers):
    return (rb'EVENT:Key\(KeyEvent \{ code: ' + re.escape(code.encode()) +
            rb', modifiers: KeyModifiers\(' + re.escape(modifiers.encode()) +
            rb'\), kind: Press,')


try:
    wait_for(rb'READY:(\d+)')
    probe_pid = int(re.search(rb'READY:(\d+)', output)[1])
    if mode == 'tmux':
        subprocess.run(['tmux', '-S', socket, 'set-option', '-g', 'mouse', 'on'],
                       check=True)
    cases = [
        (b'a', rb"EVENT:Key.*Char\('a'\)"),
        (b'\x1b[A', rb'EVENT:Key.*code: Up'),
        (b'\x1b[1;5A', rb'EVENT:Key.*code: Up.*CONTROL'),
        # Regression cases from the retired Solaris cursor-key decoder.
        (b'\x1b[1;2D', key_event('Left', 'SHIFT')),
        (b'\x1b[1;3A', key_event('Up', 'ALT')),
        (b'\x1b[1;6C', key_event('Right', 'SHIFT | CONTROL')),
        (b'\x1b[D', key_event('Left', '0x0')),
        (b'\x1bOA', key_event('Up', '0x0')),
        (b'\x1b[1;2A', key_event('Up', 'SHIFT')),
        ('ž'.encode(), "EVENT:Key.*Char\\('ž'\\)".encode()),
        (b'\x1b[<0;10;5M', rb'EVENT:Mouse.*Down\(Left\).*column: 9, row: 4'),
        (b'\x1b[<32;11;5M', rb'EVENT:Mouse.*Drag\(Left\)'),
        (b'\x1b[<0;11;5m', rb'EVENT:Mouse.*Up\(Left\)'),
        (b'\x1b[<35;12;5M', rb'EVENT:Mouse.*Moved'),
        (b'\x1b[<64;12;5M', rb'EVENT:Mouse.*ScrollUp'),
        (b'\x1b[<65;12;5M', rb'EVENT:Mouse.*ScrollDown'),
        ('\x1b[200~hello\nSolaris ž\x1b[201~'.encode(), rb'EVENT:Paste\("hello'),
    ]
    for payload, expected in cases:
        # Repeated keys must not match an event from an earlier test case.
        output.clear()
        os.write(fd, payload)
        wait_for(expected)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 42, 142, 0, 0))
    wait_for(rb'EVENT:Resize')
    for index in range(10):
        output.clear()
        os.write(fd, b'r')
        wait_for(rb'RESTARTED')
    output.clear()
    os.write(fd, b'k')
    wait_for(rb"EVENT:Key.*Char\('k'\)")
    def cpu_seconds():
        value = subprocess.check_output(['ps', '-o', 'time=', '-p', str(probe_pid)], text=True).strip()
        result = 0
        for field in value.split(':'):
            result = result * 60 + int(field)
        return result
    before = cpu_seconds()
    ready = select.select([fd], [], [], 5)[0]
    if ready:
        output.extend(os.read(fd, 65536))
    delta = cpu_seconds() - before
    assert delta <= 1, ('idle CPU too high', delta)
    print(json.dumps({'mode': mode, 'probe_pid': probe_pid,
                      'events_passed': len(cases) + 1, 'reader_restarts': 10,
                      'idle_cpu_seconds': delta}), flush=True)
    os.write(fd, b'q')
    wait_for(rb"EVENT:Key.*Char\('q'\)")
    deadline = time.monotonic() + 8
    while True:
        remaining = deadline - time.monotonic()
        assert remaining > 0, 'event reader did not shut down'
        assert select.select([fd], [], [], remaining)[0], 'event reader did not shut down'
        try:
            data = os.read(fd, 65536)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            data = b''
        if not data:
            break
        transcript.extend(data)
    _, status = os.waitpid(pid, 0)
    reaped = True
    assert os.waitstatus_to_exitcode(status) == 0, status
    print('PASS clean event-reader shutdown', flush=True)
finally:
    (root / (mode + '.log')).write_bytes(transcript)
    if mode == 'screen':
        subprocess.run(['screen', '-S', 'input-probe', '-X', 'quit'],
                       env=dict(os.environ, SCREENDIR=str(screen_dir)), capture_output=True)
    if mode == 'tmux':
        subprocess.run(['tmux', '-S', socket, 'kill-server'], capture_output=True)
    os.close(fd)
    if not reaped and os.waitpid(pid, os.WNOHANG) == (0, 0):
        os.kill(pid, signal.SIGHUP)
        os.waitpid(pid, 0)
    transport.cleanup()
