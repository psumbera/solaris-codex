# OpenAI Codex CLI for Oracle Solaris 11.4

Build and run the OpenAI Codex CLI on Oracle Solaris 11.4 x64 and SPARC. This
standalone Solaris Codex build wrapper fetches pinned upstream sources, applies
the required Solaris-specific patches, and builds Codex together with its
native dependencies.

This repo fetches and builds pinned versions of:

1. `gn`
2. `v8-solaris` (`librusty_v8.a` + `src_binding.rs`)
3. [`openai/codex`](https://github.com/openai/codex)

Current support status:

- Solaris x64 (`uname -p` reports `i386`): full build, including V8 and
  `codex-code-mode-host`.
- Solaris SPARC (`uname -p` reports `sparc`): native 64-bit `codex` with direct
  tool calls. GN, V8, and the code-mode host are not built or installed.
  Code-mode configuration flags and model metadata cannot activate code mode
  on this architecture. Node.js is not required.

Use a separate checkout/build directory for each architecture; build output
and installed toolchains must not be shared between x64 and SPARC.

The wrapper keeps its own build state under:

- `build/downloads`
- `build/toolchains`
- `build/src`
- `build/install`
- `support/src_binding_prebuilt.rs`

## Normal Use

```sh
cd solaris-codex
bash build-codex.sh
```

`build-codex.sh` is the main entry point. It:

1. checks that the host is Solaris x64 or SPARC
2. downloads the pinned Rust toolchain into `build/toolchains`
3. fetches the pinned GN, V8, and Codex sources into `build/src`
4. vendors the Rust crate dependencies needed for V8 and Codex
5. installs the pinned `bindgen-cli` helper needed by the V8 GN build
6. builds and installs `gn`
7. builds and installs `v8-solaris`
8. builds and installs `codex` and, on x64, its code-mode host

On SPARC, steps involving GN, V8, and its bindgen helper are skipped. Rust,
native protoc, and the CLI's remaining native dependencies are still required.

Installed artifacts end up in:

- `build/install/gn/bin/gn`
- `build/install/v8/lib/librusty_v8.a`
- `build/install/v8/share/src_binding.rs`
- `build/install/codex/bin/codex`
- `build/install/codex/bin/codex-code-mode-host`

On x64, Codex enables the separate code-mode host by default. Keep
`codex-code-mode-host` beside `codex` when copying or packaging this build.

Quick verification:

```sh
build/install/gn/bin/gn --version
ls -l build/install/v8/lib/librusty_v8.a
build/install/codex/bin/codex --version
build/install/codex/bin/codex-code-mode-host --help
```

On SPARC, verify only `codex --version`; the GN, V8 and host paths above are
not installed. To run the local integration fixture on either architecture:

```sh
python3.13 smoke-tools.py \
  --codex "$PWD/build/install/codex/bin/codex" \
  --catalog "$PWD/build/src/codex-rust-v0.177.4/codex-rs/models-manager/models.json" \
  --output "$PWD/build/smoke-results"
```

Add `--expect-v8` on x64. Use a new output directory for each run. The fixture
uses a local fake model server to verify file edits, shell execution and saved
sessions; on x64 it also executes JavaScript through V8. It requires no
credentials and disables unrelated plugin downloads. It runs fixed commands
in its scratch directory with sandboxing disabled, so it does not validate
Solaris sandbox enforcement.

The fixture also advertises experimental literature search and checks that
direct `web.run` keeps its reserved schema while nested Code Mode retains the
capability. Add `--responses-lite` to repeat the checks using `additional_tools`
declarations rather than the classic Responses `tools` field. This also checks
resuming a session with a legacy rejected declaration, without rewriting its
saved history. CI runs both request encodings.

To test the final installed binary's SQLite startup on Solaris NFS, add
`--nfs-root "$HOME/.codex-testing"` (an existing NFS directory) and use
a new local output directory name. The fixture creates isolated NFS
`CODEX_HOME` directories and checks fresh databases, existing WAL snapshots,
and data committed only to WAL. It verifies migrations, preserved data,
DELETE journal mode, and absence of WAL/SHM sidecars after each tool turn.
It retains all fixtures for inspection and does not use real credentials.

Patch syntax is validated with Git before GNU patch applies any series;
incorrect hunk lengths can otherwise silently omit changes even with zero
fuzz. Run `python3.13 -m unittest test_patch_series.py test_vendor_patches.py`
to check that gate and the checksum-aware dependency adjustments.

On x64, `python3 -m unittest test_v8_headers.py` compiles the prepared V8
memory header with both current and legacy Solaris `int8_t` typedefs. Older
Solaris headers alias `int8_t` to `char`, which otherwise creates duplicate
unaligned-read overloads. The tests also reproduce the unpatched failure;
the distinct-type test is skipped on systems without the typedef switch.
GitHub CI runs these checks and the deterministic tool smoke tests, then
packages both `codex` and `codex-code-mode-host` together.

## Monitoring Running Sessions

`codex-status.py` shows this user's running Codex TUI sessions without a
shared app-server daemon or access to Codex's SQLite databases:

```sh
python3.13 codex-status.py
python3.13 codex-status.py --watch 5
python3.13 codex-status.py --json
```

The monitor obtains the executable, working directory and open rollout files
from Solaris `/proc`. It uses only rollout metadata and lifecycle event types;
it does not print prompts, responses, titles or tool contents. `WORKING` means
the latest turn started and has not recorded completion, while `IDLE` means
the process is alive and its latest turn completed or was aborted. The `LAST`
column shows the age of the most recent rollout write, which helps identify a
possibly stalled `WORKING` session. Approval and user-input waits remain
`WORKING` because their turn is still active.

Only processes owned by the invoking user are reported. This avoids the
permissions and privacy problems associated with inspecting other users'
process descriptors and session files. Because the monitor never opens
SQLite, it adds no database locks and works with both local and NFS-backed
`CODEX_HOME` directories.

## Notes

- Rust is downloaded only once into `build/toolchains`.
- Rust stays pinned to 1.95.0: Rust 1.98 removed Solaris `File` locking
  ([rust-lang/rust#157509](https://github.com/rust-lang/rust/pull/157509)).
  Updating the compiler needs a replacement that preserves synchronization;
  ignoring unsupported locks would break startup and concurrent sessions.
- The wrapper selects the official Rust standalone installer for
  `x86_64-pc-solaris` or `sparcv9-sun-solaris` from the native host architecture.
- The pinned Codex source is the upstream `openai/codex` release tag
  `rust-v0.177.4`, built from its `codex-rs/` workspace.
- Set `SOLARIS_CODEX_PROXY_SETUP=/path/to/proxy.sh` if your host needs an
  environment hook before downloads.
- The codex build clears inherited Solaris `LD_*` hardening variables because
  they broke the final Rust link with Solaris `ld`.

## Solaris-specific Codex Workarounds

The wrapper builds upstream Codex mostly as-is, but Solaris still needs a small
patch series under `patches/codex/` before vendoring:

- `0001-process-hardening-enable-solaris-runtime-hardening.patch` adds Solaris
  to the existing Unix runtime hardening path so Codex clears `LD_*` at startup
  and disables core dumps the same way it already does on the BSD targets.
- `0002-tui-disable-unsupported-clipboard-backends-on-solaris.patch` disables
  native clipboard image and text paths that have no maintained Solaris backend
  and leaves the SSH and OSC 52 text-copy path available.
- `0004-config-host-name-use-solaris-ai-canonname-fallback.patch` supplies the
  Solaris `AI_CANONNAME` value that the Rust `libc` crate does not expose.
- `0005-state-use-rollback-journal-on-solaris.patch` keeps Codex state
  databases in SQLite WAL mode on local Solaris filesystems, while using
  rollback journals on NFS-backed homes to avoid `-shm` mmap failures. It extends
  upstream's shared filesystem probe and enables upstream's exclusive, staged
  WAL conversion on Solaris without requiring managed configuration. Migration
  staging honors `TMPDIR`; point it at local disk rather than a large RAM disk.
- `0006-arg0-tolerate-solaris-stale-temp-cleanup.patch` keeps stale arg0 temp
  cleanup best-effort when Solaris/NFS reports non-empty directory races during
  startup.
- `0007-app-server-daemon-use-fcntl-locks-on-solaris.patch` replaces
  unsupported `flock(2)` daemon lifecycle locks with Solaris `fcntl(2)` locks.
- `0008-http-client-honor-no-proxy-before-system-proxy.patch` enables Codex's
  route-aware system-proxy policy by default on Solaris so shared HTTP clients
  honor `NO_PROXY`/`no_proxy` without reqwest system proxy autodetection.
- `0010-exec-server-drain-fs-helper-output-concurrently.patch` keeps large
  filesystem-helper responses from blocking on a full stdout pipe.
- `0012-sandbox-filesystem-helpers-with-solaris-ppriv.patch` uses the shared
  platform launcher for Solaris filesystem helpers and checks every path in
  metadata batches. General commands retain their existing approval handling;
  unsupported managed-network enforcement is rejected.
- `0014-features-disable-daemon-auto-start-on-solaris.patch` keeps ordinary
  TUI startup in embedded mode because this distribution does not install the
  complete standalone package tree required for daemon bootstrap.
- `0015-shell-snapshot-use-platform-waitid-pid-type.patch` passes the native
  `id_t` to `waitid(2)` when observing shell snapshot captures and testing
  PTY child lifecycle handling on Solaris.
- `0016-pty-observe-error-readiness-on-slave-close.patch` lets asynchronous
  PTY I/O observe error readiness as well as readable/writable events. Solaris
  can report only `POLLERR` when the slave closes; without it, output draining
  can remain pending after the child exits. An idle-slave-close regression
  covers this case without relying on a final buffered output wakeup. On
  termination, it also releases the master after aborting I/O, so a killed
  Solaris child cannot remain stuck closing a full STREAMS terminal.
- `0017-pty-test-check-closed-descriptor-after-shell-exec.patch` checks excluded
  descriptors after shell-private descriptors have been closed by exec,
  avoiding false failures from Solaris `/dev/fd` and shell behavior.
- `0018-tools-preserve-reserved-web-run-schema.patch` omits experimental
  literature search from the reserved model-visible `web.run` declaration.
  Without this compatibility adjustment, GPT-6.2 rejects every turn on the
  SPARC direct-tools path. Ordinary web search remains available, and nested
  Code Mode tools retain their complete schema and model-gated capabilities.
  Previously saved declarations are normalized only in outgoing requests,
  allowing failed sessions to resume without rewriting their saved history.
  The same error can occur on x64 with direct tools; see upstream
  [issue #59782](https://github.com/openai/codex/issues/59782).
- `0019-feedback-keep-rust-195-ring-buffer-support.patch` preserves bounded
  feedback logs without `VecDeque::retain_back`, which is unavailable in the
  pinned Rust 1.95 toolchain. Tests cover partial, wrapped, and zero-capacity
  buffers as well as oversized and empty writes.
- `0020-rust-195-explicit-lifetime-and-range-types.patch` explicitly names the
  static lifetime of a tool-catalog string constant and uses the file-link
  range type supported by Rust 1.95, with checked borrowed-slice offsets in
  place of newer substring APIs. Wire values and link offsets stay unchanged;
  tests cover Unicode boundaries and repeated identical links.

The TUI uses upstream Crossterm input on Solaris, including mouse events,
bracketed paste, focus, resizing, and terminal capability probes. The old
keyboard-only reader and forced mouse-disable workaround are retired now that
the pinned Crossterm and patched Mio combination supports native terminal input.
Fullscreen mode can handle selection and file-preview clicks; scrollback mode
leaves gestures to the terminal. The upstream tmux mouse policy is preserved.
The upstream reader preserves cursor-key modifiers, restoring Shift-Left and
Alt-Up for editing queued inputs; the retired decoder discarded these modifiers.
GNU screen can still discard OSC 8 web hyperlinks independently of mouse input.

Some Solaris GNU screen and tmux builds lose spaces or displace bullets around
Unicode punctuation. The multiplexer treats those characters as double-width
via Solaris `wcwidth()`, while Codex and the outer terminal treat them as
single-width. In screen 5.0.2 this happens even with `cjkwidth off`. The same
Codex binary renders correctly in a direct terminal or in a multiplexer built
with utf8proc for character widths.

- GNU screen 5.0.2: apply
  [the optional screen patch](patches/screen/0001-use-utf8proc-for-unicode-width.patch),
  regenerate `config.h.in` and `configure` with `autoheader` and `autoconf`,
  then configure with `--enable-utf8proc`. Use `cjkwidth off` for terminals that
  display ambiguous characters as narrow. With a pristine 5.0.2 tarball on
  Solaris, the build also needs `-D__EXTENSIONS__ -D_sun -D_sun_` in `CPPFLAGS`
  for existing Solaris header/PAM checks; keep equivalent packaging fixes.
- tmux 3.6b: use its existing `--enable-utf8proc` configure option. Make
  `libutf8proc` discoverable via `PKG_CONFIG_PATH`, or supply
  `LIBUTF8PROC_CFLAGS` and `LIBUTF8PROC_LIBS`.

Both were tested with utf8proc 2.12.0. Keep the usual Solaris package flags and
link against the native 64-bit library. Start a **new multiplexer session/server**
with the rebuilt binary; reattaching leaves the old server in use. Codex does
not rebuild or install the multiplexers. To test a candidate without touching
existing sessions:

```sh
python3.13 test-multiplexer-width.py screen --binary /path/to/screen
python3.13 test-multiplexer-width.py tmux --binary /path/to/tmux
```

Over SSH, clicking a web link shows its full URL with a **Copy URL** action
instead of trying to launch a browser on the server. An explicit `BROWSER`
setting retains server-side browser launching. Failed browser launches also
show this fallback. Copying uses the existing clipboard worker and does not
claim successful delivery when the terminal cannot confirm it. File previews
and thread links retain their existing routing.

In Apple's Terminal, toggle **View > Allow Mouse Reporting** with Command-R
when you want native text selection and Command-C copying; enable it again
for Codex mouse controls. Command-double-click opens a visible full URL on
the Mac. A label with a hidden destination may not survive GNU screen, which
is why the fallback displays the URL itself. See Apple's
[mouse reporting](https://support.apple.com/guide/terminal/trmlc69728a5/mac)
and [keyboard shortcuts](https://support.apple.com/guide/terminal/trmlshtcts/mac).

On Solaris, catchable SIGTERM, SIGHUP, and SIGINT termination runs terminal
cleanup before re-raising the original signal. Background jobs that already
released the terminal terminate without writing into the foreground shell.
SIGKILL and a severed terminal connection cannot guarantee terminal cleanup.

The vendored Crossterm Solaris event reader reopens the input terminal with an
independent nonblocking descriptor. Event-port readiness can be stale after
startup probes consume terminal replies; reading a blocking descriptor could
otherwise freeze `codex resume` until another input event arrives. Reopening
instead of duplicating stdin keeps stdout blocking and prevents probe cleanup
from clearing the reader's nonblocking flag. Mio permits spurious readiness;
this fixes the caller's blocking read, not Tokio or Mio. The wrapper refreshes
vendor checksums and invalidates only cached Crossterm artifacts when this
patch changes.

Check signal guard ordering and full terminal lifecycle behavior without
credentials or model requests:

```sh
python3 test-terminal-signals.py --output "$PWD/build/signal-guards"
python3 test-terminal-lifecycle.py direct terminate \
  --codex "$PWD/build/install/codex/bin/codex" \
  --output "$PWD/build/terminal-terminate"
python3 test-terminal-lifecycle.py screen detach \
  --codex "$PWD/build/install/codex/bin/codex" \
  --output "$PWD/build/terminal-detach"
```

Use a new output directory each time. Lifecycle checks also support `quit`,
`interrupt` (typed Ctrl-C), `signal-interrupt` (SIGINT), `hangup`, `suspend`,
and `background-terminate`. They verify that mouse reporting was enabled
while running and disabled when returning to the shell, including suspend
and GNU screen detach/reattach. CI runs direct and GNU screen lifecycle cases.
The optional `tmux` mode checks pane flags, since tmux may correctly retain
outer-terminal mouse capture for its own controls after Codex exits.

Before vendoring, `patch_tui_solaris_terminal_input()` runs
`restore-tui-input.py` to migrate the four files rewritten in older cached
source trees, preserving unrelated patches and compiled dependencies. Fresh
upstream files are unchanged. `python3 -m unittest test_tui_input.py` checks
native event and mouse policies, migration idempotence, and rejection of an
unknown source layout before any file is rewritten.

After building the pinned dependencies, exercise the actual Crossterm event
reader through isolated PTYs (no login or LLM requests):

```sh
python3 test-terminal-input.py direct --output "$PWD/build/input-direct"
python3 test-terminal-input.py screen --output "$PWD/build/input-screen"
python3 test-terminal-input.py tmux --output "$PWD/build/input-tmux"
```

Use a new output directory for each run. These checks cover keyboard and mouse
events, Shift/Alt cursor modifiers (including Shift-Left and Alt-Up for editing
queued messages), bracketed Unicode paste, resize, reader drop/restart, and idle CPU.
Only private screen sessions and a private tmux socket are used.

Check resume startup without sending any keyboard, focus, or mouse input:

```sh
python3 test-resume-startup.py screen \
  --codex "$PWD/build/install/codex/bin/codex" \
  --output "$PWD/build/resume-no-input"
```

The resume check uses an empty private profile with no credentials or model
requests. It also supports `direct`, `tmux`, and `--scrollback`. Input is sent
only after the picker is visible, to verify clean exit. CI installs GNU screen
and runs direct-terminal input and resume checks plus the GNU screen resume test.

After `cargo vendor`, `build-codex.sh` still applies the remaining Solaris
vendored-crate rewrites in place:

- `patch_vendored_nix_termios()`
- `patch_vendored_mxc()`
- `patch_vendored_tree_sitter_endian()`
- `patch_vendored_fslock()`
- `patch_vendored_onig_sys_alloca()`
- `patch_vendored_crossterm()`
- `patch_vendored_mio_event_ports()`

Those helpers remain scripted because they also update vendored crate
`.cargo-checksum.json`, which makes static patch files awkward to maintain.
The Mio 1.2.4 crate selected by Codex already includes the base event-ports
implementation from `https://github.com/tokio-rs/mio/pull/1962`, so the wrapper
does not reapply that base patch. The fallback polling fix is the production
change from `https://github.com/tokio-rs/mio/pull/2005` at commit `c045606`.
It retains bounded `poll(2)` fallback for readiness that Solaris event ports
can lose. Follow-up patches coalesce repeated event-port wakeups and preserve
bounded writable re-notification across consecutive zero-timeout polls. The
latter is required when Tokio clears cached write readiness and continues
polling without blocking; without it, network writes can stall while the
runtime spins on Solaris.
Checksum handling supports both the older event-port waker file and the shared
selector-backed waker used by newer Mio releases.

## Maintainer Notes

### Updating pinned refs

Pinned upstream refs live in `versions.sh`:

- `GN_GIT_URL`
- `GN_GIT_REF`
- `V8_GIT_URL`
- `V8_GIT_REF`
- `CODEX_GIT_URL`
- `CODEX_GIT_REF`

You can override any of these temporarily with environment variables, but the
normal published workflow is still just:

```sh
bash build-codex.sh
```

The wrapper intentionally does not hardcode host-local absolute paths so the
repository can be published on GitHub and reused on another Solaris system.

If you are refreshing this wrapper for a newer Codex pin, review the
`patches/codex/*.patch` series first. Those are the versioned upstream-source
Solaris workarounds and are the most likely places to need source-shape
updates. After that, check the remaining `patch_vendored_*` helpers in
`build-codex.sh`, because those still patch vendored crates and refresh
`.cargo-checksum.json`.

If you want to warm all fetches and vendored crates ahead of time, you can use:

```sh
bash prepare-sources.sh
```

- The wrapper keeps patch files in `patches/`.
- The V8 patch set still applies against the fetched `rusty_v8` source tree and
  its vendored dependencies.
