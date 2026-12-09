#!/usr/bin/env python3
"""Verify that an idle resume picker starts without any terminal input.

Uses a private, credential-free CODEX_HOME and no model requests. Run with
direct, screen, or tmux; --output must be a new directory on a disk filesystem.
"""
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
import signal
import subprocess
import sys
import tempfile
import termios
import struct
import time


project = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('mode', choices=['direct', 'screen', 'tmux'])
parser.add_argument('--codex', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--catalog', type=Path)
parser.add_argument('--scrollback', action='store_true')
parser.add_argument('--timeout', type=float, default=10)
args = parser.parse_args()
binary = args.codex.resolve(strict=True)
version = re.search(r'^SOLARIS_CODEX_VERSION=([0-9.]+)$',
                    (project / 'versions.sh').read_text(), re.M)[1]
catalog_path = args.catalog or (project / 'build/src' / ('codex-rust-v' + version) /
                                'codex-rs/models-manager/models.json')
os.umask(0o077)
out = args.output.resolve()
out.mkdir(parents=True, exist_ok=False)
home, work, scratch = (out / name for name in ('home', 'work', 'tmp'))
for path in (home, work, scratch):
    path.mkdir()
catalog = json.loads(catalog_path.read_text())
model = copy.deepcopy(catalog['models'][0])
model.update(slug='resume-fixture', display_name='Resume fixture', tool_mode='direct',
             prefer_websockets=False, use_responses_lite=False)
(out / 'catalog.json').write_text(json.dumps({'models': [model]}))
(home / 'config.toml').write_text('\n'.join([
    'model = "resume-fixture"', 'model_provider = "resume_fixture"',
    'model_catalog_json = ' + json.dumps(str(out / 'catalog.json')),
    'check_for_update_on_startup = false',
    '[model_providers.resume_fixture]', 'name = "Offline resume fixture"',
    'base_url = "http://127.0.0.1:9/v1"', 'wire_api = "responses"',
    'requires_openai_auth = false', 'request_max_retries = 0',
    'stream_max_retries = 0', '[features]', 'plugins = false', 'apps = false',
    'shell_snapshot = false', '[tui]', 'animations = false',
    '[projects.' + json.dumps(str(work)) + ']', 'trust_level = "trusted"',
    '[analytics]', 'enabled = false', '',
]))
command = [str(binary), '-C', str(work), '-a', 'never', '-s', 'read-only']
if args.scrollback:
    command.append('--no-alt-screen')
command.append('resume')
# Model a shell prompt below the first row. No keyboard/focus/mouse bytes are
# sent to the program. A multiplexer answers its own normal terminal queries.
command = [sys.executable, '-c',
           'import os,sys; os.write(1,b"previous terminal output\\n"*6); '
           'os.execv(sys.argv[1],sys.argv[1:])', *command]
transport = tempfile.TemporaryDirectory(prefix='resume-', dir=project / 'build')
screen_dir = Path(transport.name) / 'screen'
screen_dir.mkdir()
socket = str(Path(transport.name) / 'tmux.sock')
if args.mode == 'screen':
    command = ['screen', '-c', '/dev/null', '-S', 'resume-test', *command]
elif args.mode == 'tmux':
    command = ['tmux', '-S', socket, '-f', '/dev/null', 'new-session',
               '-s', 'resume-test', *command]
pid, fd = pty.fork()
if pid == 0:
    fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 44, 140, 0, 0))
    os.environ.update(CODEX_HOME=str(home), TERM='xterm-256color',
                      TMPDIR=str(scratch), SCREENDIR=str(screen_dir),
                      LANG='en_US.UTF-8', LC_ALL='en_US.UTF-8',
                      NO_PROXY='localhost,127.0.0.1,::1', no_proxy='localhost,127.0.0.1,::1')
    for key in ('OPENAI_API_KEY', 'OPENAI_BASE_URL', 'CODEX_API_KEY', 'STY', 'TMUX', 'TMUX_PANE'):
        os.environ.pop(key, None)
    os.execvp(command[0], command)
raw = bytearray()
started = time.monotonic()
reaped = False
exit_status = None


def read_output(timeout):
    if not select.select([fd], [], [], timeout)[0]:
        return True
    try:
        data = os.read(fd, 131072)
    except OSError as error:
        if error.errno != errno.EIO:
            raise
        data = b''
    raw.extend(data)
    return bool(data)


def plain_output():
    return re.sub(rb'\x1b\[[0-?]*[ -/]*[@-~]', b'', raw)


try:
    while b'Resume a previous session' not in plain_output():
        remaining = args.timeout - (time.monotonic() - started)
        assert remaining > 0, 'resume picker stayed blank without input; see terminal.log'
        assert read_output(remaining), 'Codex exited before showing the resume picker'
    elapsed = time.monotonic() - started
    print('PASS %s: resume picker visible without input in %.3fs' % (args.mode, elapsed), flush=True)
    # Input is allowed only after the startup assertion above has passed.
    os.write(fd, b'\x03')
    deadline = time.monotonic() + 8
    second_interrupt = False
    while read_output(0.25):
        remaining = deadline - time.monotonic()
        if remaining < 6 and not second_interrupt:
            os.write(fd, b'\x03')
            second_interrupt = True
        assert remaining > 0, 'resume picker did not exit after Ctrl-C'
    _, status = os.waitpid(pid, 0)
    reaped = True
    exit_status = os.waitstatus_to_exitcode(status)
    assert exit_status == 0, ('resume picker exit status', exit_status)
    (out / 'result.json').write_text(json.dumps({
        'mode': args.mode, 'scrollback': args.scrollback,
        'startup_seconds': elapsed, 'input_before_picker': False,
        'exit_status': exit_status,
    }, indent=2))
    print('PASS clean resume-picker exit', flush=True)
finally:
    (out / 'terminal.log').write_bytes(raw)
    if args.mode == 'screen':
        subprocess.run(['screen', '-S', 'resume-test', '-X', 'quit'],
                       env=dict(os.environ, SCREENDIR=str(screen_dir)), capture_output=True)
    elif args.mode == 'tmux':
        subprocess.run(['tmux', '-S', socket, 'kill-server'], capture_output=True)
    os.close(fd)
    if not reaped:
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
