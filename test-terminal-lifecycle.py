#!/usr/bin/env python3
"""Check Codex's terminal modes on a private PTY, without model requests."""

import argparse
import copy
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import shlex
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time


ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('mode', choices=['direct', 'screen', 'tmux'])
parser.add_argument('action', choices=[
    'quit', 'interrupt', 'signal-interrupt', 'terminate', 'hangup', 'suspend', 'detach',
    'background-terminate',
])
parser.add_argument('--codex', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
if args.action == 'detach' and args.mode != 'screen':
    parser.error('detach tests the private GNU screen session; use screen mode')
binary = args.codex.resolve(strict=True)
out = args.output.resolve()
os.umask(0o077)
out.mkdir(parents=True, exist_ok=False)
home, work, scratch = (out / name for name in ('home', 'work', 'tmp'))
for path in (home, work, scratch):
    path.mkdir()
version = re.search(r'^SOLARIS_CODEX_VERSION=([0-9.]+)$',
                    (ROOT / 'versions.sh').read_text(), re.M)[1]
catalog = ROOT / 'build/src' / ('codex-rust-v' + version) / 'codex-rs/models-manager/models.json'
model = copy.deepcopy(json.loads(catalog.read_text())['models'][0])
model.update(slug='terminal-fixture', display_name='Terminal fixture',
             tool_mode='direct', prefer_websockets=False, use_responses_lite=False)
(out / 'catalog.json').write_text(json.dumps({'models': [model]}))
(home / 'config.toml').write_text('\n'.join([
    'model = "terminal-fixture"', 'model_provider = "terminal_fixture"',
    'model_catalog_json = ' + json.dumps(str(out / 'catalog.json')),
    'check_for_update_on_startup = false',
    '[model_providers.terminal_fixture]', 'name = "Offline terminal fixture"',
    'base_url = "http://127.0.0.1:9/v1"', 'wire_api = "responses"',
    'requires_openai_auth = false', 'request_max_retries = 0',
    'stream_max_retries = 0', '[features]', 'plugins = false', 'apps = false',
    'shell_snapshot = false', '[tui]', 'animations = false',
    '[projects.' + json.dumps(str(work)) + ']', 'trust_level = "trusted"',
    '[analytics]', 'enabled = false', '',
]))
transport = tempfile.TemporaryDirectory(prefix='modes-', dir=ROOT / 'build')
screen_dir = Path(transport.name) / 'screen'
screen_dir.mkdir()
socket = str(Path(transport.name) / 'tmux.sock')
command = ['bash', '--noprofile', '--norc', '-i']
if args.mode == 'screen':
    command = ['screen', '-c', '/dev/null', '-S', 'modes-test', *command]
elif args.mode == 'tmux':
    config = out / 'tmux.conf'
    config.write_text('set -g mouse on\nset -g status off\n')
    command = ['tmux', '-S', socket, '-f', str(config), 'new-session',
               '-s', 'modes-test', *command]
def start_terminal(command):
    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 44, 140, 0, 0))
        os.environ.update(CODEX_HOME=str(home), HOME=str(home), TERM='xterm-256color',
                          TMPDIR=str(scratch), SCREENDIR=str(screen_dir),
                          PS1='LOCAL_TEST_SHELL> ', LANG='en_US.UTF-8', LC_ALL='en_US.UTF-8')
        for key in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'CODEX_API_KEY',
                    'STY', 'TMUX', 'TMUX_PANE', 'PROMPT_COMMAND', 'BASH_ENV', 'ENV'):
            os.environ.pop(key, None)
        os.execvp(command[0], command)
    return pid, fd


pid, fd = start_terminal(command)
raw = bytearray()
mouse_modes = (1000, 1002, 1003, 1005, 1006, 1015)
shell_prompt = b'LOCAL_TEST_SHELL> '
codex_pid = None
snapshots = []


def own_codex_running():
    process = subprocess.run(
        ['/usr/bin/ps', '-p', str(codex_pid), '-o', 'uid,args'],
        capture_output=True, text=True, timeout=3,
    )
    rows = process.stdout.splitlines()
    identity = rows[-1].strip().split(None, 1) if len(rows) > 1 else []
    return (len(identity) == 2 and identity[0] == str(os.getuid())
            and identity[1].startswith(str(binary) + ' ')
            and str(work) in identity[1])


def modes():
    result = {mode: False for mode in mouse_modes}
    if args.mode == 'tmux':
        # With `set mouse on`, tmux keeps the OUTER terminal in mouse mode
        # even while its pane runs a shell. Inspect the application pane's
        # flags instead; otherwise normal tmux operation looks like a leak.
        fields = ('mouse_standard_flag', 'mouse_button_flag', 'mouse_any_flag',
                  'mouse_utf8_flag', 'mouse_sgr_flag')
        fmt = ' '.join('#{' + field + '}' for field in fields)
        values = subprocess.check_output(
            ['tmux', '-S', socket, 'display-message', '-p', '-t', 'modes-test:0.0', fmt],
            text=True, timeout=3,
        ).split()
        assert len(values) == len(fields) and all(v in ('0', '1') for v in values), values
        # Report only observable flags; tmux exposes no separate URXVT flag.
        return dict(zip((1000, 1002, 1003, 1005, 1006), (v == '1' for v in values)))
    for values, operation in re.findall(rb'\x1b\[\?([0-9;]+)([hl])', raw):
        for value in values.split(b';'):
            if int(value) in result:
                result[int(value)] = operation == b'h'
    return result


def plain(data):
    return re.sub(rb'\x1b\[[0-?]*[ -/]*[@-~]', b'', data)


def read(timeout):
    if not select.select([fd], [], [], timeout)[0]:
        return True
    try:
        data = os.read(fd, 131072)
    except OSError as error:
        if error.errno != errno.EIO:
            raise
        data = b''
    # This emulator answers only cursor-position queries, not keyboard or mouse
    # input. The private multiplexer answers its own client-side queries.
    start = max(0, len(raw) - 5)
    previous = len(raw)
    raw.extend(data)
    for match in re.finditer(rb'\x1b\[6n', raw[start:]):
        if start + match.end() > previous:
            os.write(fd, b'\x1b[1;1R')
    return bool(data)


def wait(check, timeout=15):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, 'terminal test timed out; see terminal.log'
        assert read(min(0.2, max(0, deadline - time.monotonic()))), 'early terminal EOF'


def settle():
    until = time.monotonic() + 0.3
    while time.monotonic() < until:
        assert read(0.05), 'early terminal EOF'


def stopped(label):
    state = modes()
    snapshots.append({'stage': label, 'mouse_modes': state})
    assert not any(state.values()), ('mouse reporting still enabled', label, state)
    print('PASS %s %s: mouse reporting disabled' % (args.mode, label), flush=True)


def quit_codex():
    offset = len(raw)
    os.write(fd, b'\x15/quit')
    wait(lambda: b'/quit' in raw[offset:])
    settle()
    os.write(fd, b'\r')


try:
    wait(lambda: shell_prompt in raw)
    helper = ('import os,sys; print("CODEX_PID:%d"%os.getpid(),flush=True); '
              'os.execv(sys.argv[1],sys.argv[1:])')
    launch = [sys.executable, '-c', helper, str(binary), '--no-daemon',
              '-C', str(work), '-a', 'never', '-s', 'read-only']
    os.write(fd, (shlex.join(launch) + '; printf "\\nAPP_EXIT:%d\\n" "$?"\n').encode())
    wait(lambda: re.search(rb'CODEX_PID:(\d+)', raw) is not None)
    codex_pid = int(re.search(rb'CODEX_PID:(\d+)', raw)[1])
    wait(lambda: b'Ask Codex' in raw and modes()[1003])
    settle()
    snapshots.append({'stage': 'running', 'mouse_modes': modes()})
    offset = len(raw)
    exit_marker = b'APP_EXIT'
    if args.action == 'quit':
        quit_codex()
    elif args.action == 'interrupt':
        os.write(fd, b'\x03')
        settle()
        os.write(fd, b'\x03')
    elif args.action in ('terminate', 'hangup', 'signal-interrupt'):
        sig = {'terminate': signal.SIGTERM, 'hangup': signal.SIGHUP,
               'signal-interrupt': signal.SIGINT}[args.action]
        os.kill(codex_pid, sig)
        if args.action == 'signal-interrupt':
            # Interactive bash discards the rest of the command list when
            # its foreground job dies from SIGINT, as for a real Ctrl-C.
            wait(lambda: not own_codex_running())
            settle()
            offset = len(raw)
            exit_marker = b'APP_SIGNAL_EXIT'
            os.write(fd, b'printf "\\nAPP_SIGNAL_EXIT:%d\\n" "$?"\n')
    elif args.action == 'detach':
        subprocess.run(['screen', '-S', 'modes-test', '-X', 'detach'],
                       env=dict(os.environ, SCREENDIR=str(screen_dir)), check=True)
        deadline = time.monotonic() + 5
        while read(0.1):
            assert time.monotonic() < deadline, 'screen client did not detach'
        stopped('detached')
        os.close(fd)
        os.waitpid(pid, 0)
        pid, fd = start_terminal(['screen', '-r', 'modes-test'])
        wait(lambda: modes()[1003])
        settle()
        offset = len(raw)
        quit_codex()
    else:
        os.write(fd, b'\x1a')
        wait(lambda: shell_prompt in raw[offset:])
        stopped('suspended')
        offset = len(raw)
        if args.action == 'background-terminate':
            os.write(fd, b'bg\n')
            wait(lambda: shell_prompt in raw[offset:])
            settle()
            offset = len(raw)
            exit_marker = b'APP_BACKGROUND_EXIT'
            os.write(fd, b'wait %1; printf "\\nAPP_BACKGROUND_EXIT:%d\\n" "$?"\n')
            os.kill(codex_pid, signal.SIGTERM)
        else:
            os.write(fd, b'fg\n')
            wait(lambda: modes()[1003])
            settle()
            quit_codex()
            # bash already ran the command-list tail when the foreground job
            # stopped. The resumed `fg` has its own status and prompt.
            wait(lambda: not own_codex_running())
            settle()
            offset = len(raw)
            exit_marker = b'APP_RESUMED_EXIT'
            os.write(fd, b'printf "\\nAPP_RESUMED_EXIT:%d\\n" "$?"\n')
    # tmux may repaint the shell's pre-suspend scrollback during handoff.
    # Phase-specific markers cannot match that old job-stop status.
    pattern = rb'\r?\n' + exit_marker + rb':(\d+)\r?\n'
    wait(lambda: re.search(pattern, plain(raw[offset:])) is not None)
    status = int(re.search(pattern, plain(raw[offset:]))[1])
    codex_pid = None
    stopped('exited')
    expected = {'terminate': 128 + signal.SIGTERM, 'hangup': 128 + signal.SIGHUP,
                'signal-interrupt': 128 + signal.SIGINT,
                'background-terminate': 128 + signal.SIGTERM}.get(args.action, 0)
    assert status == expected, ('exit status', status, expected)
    (out / 'result.json').write_text(json.dumps({
        'mode': args.mode, 'action': args.action, 'exit_status': status,
        'mode_source': 'tmux-pane' if args.mode == 'tmux' else 'terminal-output',
        'snapshots': snapshots,
    }, indent=2))
    print('PASS exit status %d' % status, flush=True)
finally:
    (out / 'terminal.log').write_bytes(raw)
    if codex_pid is not None:
        try:
            if own_codex_running():
                os.kill(codex_pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if args.mode == 'screen':
        subprocess.run(['screen', '-S', 'modes-test', '-X', 'quit'],
                       env=dict(os.environ, SCREENDIR=str(screen_dir)), capture_output=True)
    elif args.mode == 'tmux':
        subprocess.run(['tmux', '-S', socket, 'kill-server'], capture_output=True)
    os.close(fd)
    child, _ = os.waitpid(pid, os.WNOHANG)
    if child == 0:
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            child, _ = os.waitpid(pid, os.WNOHANG)
            if child:
                break
            time.sleep(0.05)
        else:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
    transport.cleanup()
