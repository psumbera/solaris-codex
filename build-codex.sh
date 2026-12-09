#!/usr/bin/env bash

set -euo pipefail

# shellcheck source=common.sh
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

# This wrapper fetches upstream sources and applies two classes of Solaris
# adjustments:
# 1. versioned upstream-source patch series in patches/codex and patches/v8
# 2. post-vendor scripted rewrites for crates whose .cargo-checksum.json must
#    be refreshed after cargo vendor
#
# Keep the scripted rewrites idempotent: maintainers routinely rerun the full
# wrapper while validating a new Codex pin, and the repo is meant to remain
# understandable without the chat history that produced the Solaris fixes.

patch_vendored_nix_termios() {
  local nix_root termios_rs checksum_json
  local found=0
  for nix_root in "${CODEX_VENDOR_DIR}"/nix*; do
    termios_rs=${nix_root}/src/sys/termios.rs
    [[ -f "${termios_rs}" ]] || continue
    found=1
    checksum_json=${nix_root}/.cargo-checksum.json

    [[ -f "${checksum_json}" ]] || die "missing vendored nix checksum: ${checksum_json}"

    python3 - "${termios_rs}" "${checksum_json}" <<'PY'
from pathlib import Path
import hashlib
import json
import sys

termios_rs = Path(sys.argv[1])
checksum_json = Path(sys.argv[2])

text = termios_rs.read_text()
changed = False

replacements = [
    ("        #[cfg(any(freebsdlike, solarish))]\n        VERASE2,\n",
     "        #[cfg(freebsdlike)]\n        VERASE2,\n"),
    ("        #[cfg(any(bsd, solarish))]\n        VSTATUS,\n",
     "        #[cfg(bsd)]\n        VSTATUS,\n"),
]

for old, new in replacements:
    if old in text:
        text = text.replace(old, new, 1)
        changed = True
    elif new not in text and old.replace("solarish", 'target_os = "illumos"') not in text:
        raise SystemExit(f"failed to patch nix termios cfg block: {old!r}")

if changed:
    termios_rs.write_text(text)

digest = hashlib.sha256(termios_rs.read_bytes()).hexdigest()
data = json.loads(checksum_json.read_text())
data["files"]["src/sys/termios.rs"] = digest
serialized = json.dumps(data, separators=(",", ":"))
if checksum_json.read_text() != serialized:
    checksum_json.write_text(serialized)
PY
  done
  [[ ${found} == 1 ]] || die "missing vendored nix termios sources"
}

patch_vendored_mxc() {
  local mxc_root=${CODEX_VENDOR_DIR}/mxc-sdk
  [[ -f "${mxc_root}/.cargo-checksum.json" ]] || die "missing vendored mxc-sdk"

  python3 - "${mxc_root}" <<'PY'
from pathlib import Path
import hashlib
import json
import sys

root = Path(sys.argv[1])
checksums = root / ".cargo-checksum.json"
data = json.loads(checksums.read_text())
replacements = {
    "src/core/mxc_engine/dispatch.rs": [(
        "    crate::mxc_engine::run::log_policy_hash(request, logger);",
        '    #[cfg(any(target_os = "windows", target_os = "linux", target_os = "macos"))]\n'
        "    crate::mxc_engine::run::log_policy_hash(request, logger);",
        3,
    )],
    "src/core/mxc_common/telemetry/correlation_state.rs": [(
        '#[cfg(unix)]\nfn try_lock_file(file: &fs::File) -> bool {',
        '#[cfg(target_os = "solaris")]\n'
        'fn try_lock_file(file: &fs::File) -> bool {\n'
        '    // Rust uses fcntl on Solaris, where libc does not expose flock.\n'
        '    file.try_lock().is_ok()\n'
        '}\n\n'
        '#[cfg(all(unix, not(target_os = "solaris")))]\n'
        'fn try_lock_file(file: &fs::File) -> bool {',
        1,
    )],
}
for name, changes in replacements.items():
    path = root / name
    text = path.read_text()
    for old, new, count in changes:
        if text.count(new) == count:
            continue
        if text.count(old) != count:
            raise SystemExit(f"failed to patch mxc-sdk: {name}")
        text = text.replace(old, new)
    if text != path.read_text():
        path.write_text(text)
    data["files"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
serialized = json.dumps(data, separators=(",", ":"))
if checksums.read_text() != serialized:
    checksums.write_text(serialized)
PY
}

patch_vendored_tree_sitter_endian() {
  local tree_sitter_root=${CODEX_VENDOR_DIR}/tree-sitter
  local endian_h=${tree_sitter_root}/src/portable/endian.h
  local checksum_json=${tree_sitter_root}/.cargo-checksum.json

  [[ -f "${endian_h}" ]] || die "missing vendored tree-sitter endian header: ${endian_h}"
  [[ -f "${checksum_json}" ]] || die "missing vendored tree-sitter checksum: ${checksum_json}"

  python3 - "${endian_h}" "${checksum_json}" <<'PY2'
from pathlib import Path
import hashlib
import json
import sys

endian_h = Path(sys.argv[1])
checksum_json = Path(sys.argv[2])
text = endian_h.read_text()
changed = False

old = """#else

#    error platform not supported

#endif
"""
new = """#elif defined(__sun)

#    include <sys/byteorder.h>

#    if defined(_BIG_ENDIAN)

#        define htobe16(x) (x)
#        define htole16(x) BSWAP_16(x)
#        define be16toh(x) (x)
#        define le16toh(x) BSWAP_16(x)

#        define htobe32(x) (x)
#        define htole32(x) BSWAP_32(x)
#        define be32toh(x) (x)
#        define le32toh(x) BSWAP_32(x)

#        define htobe64(x) (x)
#        define htole64(x) BSWAP_64(x)
#        define be64toh(x) (x)
#        define le64toh(x) BSWAP_64(x)

#    elif defined(_LITTLE_ENDIAN)

#        define htobe16(x) BSWAP_16(x)
#        define htole16(x) (x)
#        define be16toh(x) BSWAP_16(x)
#        define le16toh(x) (x)

#        define htobe32(x) BSWAP_32(x)
#        define htole32(x) (x)
#        define be32toh(x) BSWAP_32(x)
#        define le32toh(x) (x)

#        define htobe64(x) BSWAP_64(x)
#        define htole64(x) (x)
#        define be64toh(x) BSWAP_64(x)
#        define le64toh(x) (x)

#    else

#        error byte order not supported

#    endif

#else

#    error platform not supported

#endif
"""

if new in text:
    pass
elif old in text:
    text = text.replace(old, new, 1)
    changed = True
elif '__sun' not in text:
    raise SystemExit('failed to patch tree-sitter endian header')

if changed:
    endian_h.write_text(text)

digest = hashlib.sha256(endian_h.read_bytes()).hexdigest()
data = json.loads(checksum_json.read_text())
data['files']['src/portable/endian.h'] = digest
serialized = json.dumps(data, separators=(',', ':'))
if checksum_json.read_text() != serialized:
    checksum_json.write_text(serialized)
PY2
}

patch_vendored_fslock() {
  local fslock_root=${CODEX_VENDOR_DIR}/fslock
  local unix_rs=${fslock_root}/src/unix.rs
  local checksum_json=${fslock_root}/.cargo-checksum.json

  [[ -f "${unix_rs}" ]] || die "missing vendored fslock source: ${unix_rs}"
  [[ -f "${checksum_json}" ]] || die "missing vendored fslock checksum: ${checksum_json}"

  python3 - "${unix_rs}" "${checksum_json}" <<'PY2'
from pathlib import Path
import hashlib
import json
import sys

unix_rs = Path(sys.argv[1])
checksum_json = Path(sys.argv[2])
text = unix_rs.read_text()
changed = False

old = """/// Tries to lock a file and blocks until it is possible to lock.
pub fn lock(fd: FileDesc) -> Result<(), Error> {
    let res = unsafe { libc::flock(fd, libc::LOCK_EX) };
    if res >= 0 {
        Ok(())
    } else {
        Err(Error::last_os_error())
    }
}

/// Tries to lock a file but returns as soon as possible if already locked.
pub fn try_lock(fd: FileDesc) -> Result<bool, Error> {
    let res = unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) };
    if res >= 0 {
        Ok(true)
    } else {
        let err = errno();
        if err == libc::EWOULDBLOCK || err == libc::EINTR {
            Ok(false)
        } else {
            Err(Error::from_raw_os_error(err as i32))
        }
    }
}

/// Unlocks the file.
pub fn unlock(fd: FileDesc) -> Result<(), Error> {
    let res = unsafe { libc::flock(fd, libc::LOCK_UN) };
    if res >= 0 {
        Ok(())
    } else {
        Err(Error::last_os_error())
    }
}
"""
new = """#[cfg(not(target_os = \"solaris\"))]
/// Tries to lock a file and blocks until it is possible to lock.
pub fn lock(fd: FileDesc) -> Result<(), Error> {
    let res = unsafe { libc::flock(fd, libc::LOCK_EX) };
    if res >= 0 {
        Ok(())
    } else {
        Err(Error::last_os_error())
    }
}

#[cfg(target_os = \"solaris\")]
fn solaris_flock(fd: FileDesc, cmd: libc::c_int, lock_type: libc::c_short) -> Result<(), Error> {
    let mut lock: libc::flock = unsafe { core::mem::zeroed() };
    lock.l_type = lock_type;
    lock.l_whence = libc::SEEK_SET as libc::c_short;
    lock.l_start = 0;
    lock.l_len = 0;

    let res = unsafe { libc::fcntl(fd, cmd, &lock) };
    if res >= 0 {
        Ok(())
    } else {
        Err(Error::last_os_error())
    }
}

#[cfg(target_os = \"solaris\")]
/// Tries to lock a file and blocks until it is possible to lock.
pub fn lock(fd: FileDesc) -> Result<(), Error> {
    solaris_flock(fd, libc::F_SETLKW, libc::F_WRLCK as libc::c_short)
}

#[cfg(not(target_os = \"solaris\"))]
/// Tries to lock a file but returns as soon as possible if already locked.
pub fn try_lock(fd: FileDesc) -> Result<bool, Error> {
    let res = unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) };
    if res >= 0 {
        Ok(true)
    } else {
        let err = errno();
        if err == libc::EWOULDBLOCK || err == libc::EINTR {
            Ok(false)
        } else {
            Err(Error::from_raw_os_error(err as i32))
        }
    }
}

#[cfg(target_os = \"solaris\")]
/// Tries to lock a file but returns as soon as possible if already locked.
pub fn try_lock(fd: FileDesc) -> Result<bool, Error> {
    match solaris_flock(fd, libc::F_SETLK, libc::F_WRLCK as libc::c_short) {
        Ok(()) => Ok(true),
        Err(err) => match err.raw_os_error() {
            Some(code) if code == libc::EAGAIN || code == libc::EACCES || code == libc::EINTR => Ok(false),
            _ => Err(err),
        },
    }
}

#[cfg(not(target_os = \"solaris\"))]
/// Unlocks the file.
pub fn unlock(fd: FileDesc) -> Result<(), Error> {
    let res = unsafe { libc::flock(fd, libc::LOCK_UN) };
    if res >= 0 {
        Ok(())
    } else {
        Err(Error::last_os_error())
    }
}

#[cfg(target_os = \"solaris\")]
/// Unlocks the file.
pub fn unlock(fd: FileDesc) -> Result<(), Error> {
    solaris_flock(fd, libc::F_SETLK, libc::F_UNLCK as libc::c_short)
}
"""

if old in text:
    text = text.replace(old, new, 1)
    changed = True
elif 'solaris_flock(' not in text:
    raise SystemExit('failed to patch fslock unix.rs')

if changed:
    unix_rs.write_text(text)

digest = hashlib.sha256(unix_rs.read_bytes()).hexdigest()
data = json.loads(checksum_json.read_text())
data['files']['src/unix.rs'] = digest
checksum_json.write_text(json.dumps(data, separators=(',', ':')))
PY2
}

patch_vendored_onig_sys_alloca() {
  local onig_root=${CODEX_VENDOR_DIR}/onig_sys
  local regint_h=${onig_root}/oniguruma/src/regint.h
  local checksum_json=${onig_root}/.cargo-checksum.json

  [[ -f "${regint_h}" ]] || die "missing vendored onig_sys header: ${regint_h}"
  [[ -f "${checksum_json}" ]] || die "missing vendored onig_sys checksum: ${checksum_json}"

  python3 - "${regint_h}" "${checksum_json}" <<'PY2'
from pathlib import Path
import hashlib
import json
import sys

regint_h = Path(sys.argv[1])
checksum_json = Path(sys.argv[2])
text = regint_h.read_text()
changed = False

old = """#if defined(HAVE_ALLOCA_H)
#include <alloca.h>
#endif
"""
new = """#if defined(HAVE_ALLOCA_H) || defined(__sun)
#include <alloca.h>
#endif
"""

if old in text:
    text = text.replace(old, new, 1)
    changed = True
elif new not in text:
    raise SystemExit("failed to patch onig_sys regint.h")

if changed:
    regint_h.write_text(text)

digest = hashlib.sha256(regint_h.read_bytes()).hexdigest()
data = json.loads(checksum_json.read_text())
data["files"]["oniguruma/src/regint.h"] = digest
checksum_json.write_text(json.dumps(data, separators=(",", ":")))
PY2
}

patch_vendored_crossterm() {
  local crate_root=${CODEX_VENDOR_DIR}/crossterm
  local cache_stamp=${CODEX_SRC_DIR}/target/.solaris-crossterm-input.sha256
  local content_hash cached_hash=
  [[ -f "${crate_root}/.cargo-checksum.json" ]] || die "missing vendored crossterm"

  python3 - "${crate_root}" <<'PY'
from pathlib import Path
import hashlib
import json
import sys

root = Path(sys.argv[1])
replacements = {
    "Cargo.toml": (
        '    "stdio",\n    "termios",\n',
        '    "stdio",\n    "termios",\n    "fs",\n',
    ),
    "src/event/source/unix/mio.rs": (
        "    pub fn new() -> io::Result<Self> {\n"
        "        UnixInternalEventSource::from_file_descriptor(tty_fd()?)\n"
        "    }\n",
        "    pub fn new() -> io::Result<Self> {\n"
        "        let input = tty_fd()?;\n"
        '        #[cfg(target_os = "solaris")]\n'
        "        let input = nonblocking_tty(input)?;\n"
        "        UnixInternalEventSource::from_file_descriptor(input)\n"
        "    }\n",
    ),
}
helper = '''// Event ports may report readiness after terminal probes consumed the reply.
// Never let that stale notification turn a zero-timeout poll into a blocking read.
// A dup shares file status flags with stdin and possibly stdout: reopen the same
// terminal instead, so probes cannot clear our O_NONBLOCK and writes stay blocking.
#[cfg(target_os = "solaris")]
fn nonblocking_tty(input: FileDesc<'static>) -> io::Result<FileDesc<'static>> {
    use std::ffi::OsStr;
    use std::fs::OpenOptions;
    use std::os::unix::ffi::OsStrExt;
    use std::os::unix::fs::OpenOptionsExt;
    #[cfg(feature = "libc")]
    use std::os::fd::IntoRawFd;

    // input remains alive while the borrowed descriptor is used.
    let fd = unsafe { rustix::fd::BorrowedFd::borrow_raw(input.raw_fd()) };
    let name = rustix::termios::ttyname(fd, Vec::new())?;
    let flags = rustix::fs::OFlags::NONBLOCK | rustix::fs::OFlags::NOCTTY;
    let reader = OpenOptions::new()
        .read(true)
        .custom_flags(flags.bits() as i32)
        .open(OsStr::from_bytes(name.to_bytes()))?;
    #[cfg(feature = "libc")]
    return Ok(FileDesc::new(reader.into_raw_fd(), true));
    #[cfg(not(feature = "libc"))]
    Ok(FileDesc::Owned(reader.into()))
}

'''
checksums = root / ".cargo-checksum.json"
data = json.loads(checksums.read_text(encoding="utf-8"))
prepared = []
for name, (old, new) in replacements.items():
    path = root / name
    before = path.read_text(encoding="utf-8")
    after = before
    if new not in after:
        if after.count(old) != 1:
            raise SystemExit("unknown crossterm layout: " + name)
        after = after.replace(old, new, 1)
    if name.endswith("mio.rs") and helper not in after:
        marker = "impl UnixInternalEventSource {\n"
        if after.count(marker) != 1 or "fn nonblocking_tty(" in after:
            raise SystemExit("unknown crossterm input helper layout")
        after = after.replace(marker, helper + marker, 1)
    prepared.append((path, before, after))
    data["files"][name] = hashlib.sha256(after.encode()).hexdigest()
for path, before, after in prepared:
    if before != after:
        path.write_text(after, encoding="utf-8")
serialized = json.dumps(data, separators=(",", ":"))
if checksums.read_text(encoding="utf-8") != serialized:
    checksums.write_text(serialized, encoding="utf-8")
PY

  # Registry sources are immutable to Cargo: changed vendor files alone do not
  # invalidate an already compiled crate. Clean this package once per content.
  content_hash=$(python3 - "${crate_root}" <<'PY'
from pathlib import Path
import hashlib
import sys

root = Path(sys.argv[1])
digest = hashlib.sha256()
for name in ("Cargo.toml", "src/event/source/unix/mio.rs"):
    digest.update(name.encode() + b"\0" + (root / name).read_bytes())
print(digest.hexdigest())
PY
)
  [[ ! -f "${cache_stamp}" ]] || cached_hash=$(<"${cache_stamp}")
  if [[ "${cached_hash}" != "${content_hash}" ]]; then
    log "Invalidating cached crossterm artifacts after terminal reader update"
    (cd "${CODEX_SRC_DIR}" && "${CARGO}" clean --offline -p crossterm --release)
    mkdir -p "$(dirname "${cache_stamp}")"
    printf '%s\n' "${content_hash}" > "${cache_stamp}"
  fi
}

patch_vendored_mio_event_ports() {
  local mio_root=${CODEX_VENDOR_DIR}/mio
  local checksum_json=${mio_root}/.cargo-checksum.json
  local event_ports_rs=${mio_root}/src/sys/unix/selector/event_ports.rs
  local base_patch=${TOP}/patches/mio/0001-selector-use-solaris-event-ports.patch
  local cache_stamp=${CODEX_SRC_DIR}/target/.solaris-mio-event-ports.sha256
  local patch_stamp=${mio_root}/.solaris-mio-patch-series.sha256
  local event_ports_hash
  local cached_hash=
  local patch_series_hash
  local cached_patch_series_hash=
  local patch

  [[ -d "${mio_root}" ]] || die "missing vendored mio source: ${mio_root}"
  [[ -f "${checksum_json}" ]] || die "missing vendored mio checksum: ${checksum_json}"

  patch_series_hash=$(python3 - "${TOP}/patches/mio" <<'PY2'
from pathlib import Path
import hashlib
import sys

digest = hashlib.sha256()
for path in sorted(Path(sys.argv[1]).glob("*.patch")):
    digest.update(path.name.encode())
    digest.update(b"\0")
    digest.update(path.read_bytes())
print(digest.hexdigest())
PY2
)
  if [[ -f "${patch_stamp}" ]]; then
    cached_patch_series_hash=$(<"${patch_stamp}")
  fi

  if [[ "${cached_patch_series_hash}" == "${patch_series_hash}" ]]; then
    log "Already applied vendored mio Solaris patch series"
  else
    if [[ ! -f "${event_ports_rs}" ]]; then
      [[ -f "${base_patch}" ]] || die "missing mio Solaris event ports patch: ${base_patch}"
      log "Applying vendored mio $(basename "${base_patch}")"
      (
        cd "${mio_root}"
        "${PATCH_TOOL}" --batch --forward --fuzz=0 -p1 < "${base_patch}"
      ) || die "failed to apply vendored mio patch: ${base_patch}"
    fi

    [[ -f "${event_ports_rs}" ]] || die "vendored mio Solaris event ports source was not created"

    # Newer Mio revisions may already contain the base event-ports
    # implementation. Apply Solaris correctness fixes independently so they are
    # also used when the base patch is unnecessary.
    for patch in "${TOP}/patches/mio"/*.patch; do
      [[ -e "${patch}" ]] || continue
      [[ "${patch}" == "${base_patch}" ]] && continue
      if (
        cd "${mio_root}"
        "${PATCH_TOOL}" --dry-run --batch --forward --fuzz=0 -p1 < "${patch}" >/dev/null 2>&1
      ); then
        log "Applying vendored mio $(basename "${patch}")"
        (
          cd "${mio_root}"
          "${PATCH_TOOL}" --batch --forward --fuzz=0 -p1 < "${patch}"
        )
      elif (
        cd "${mio_root}"
        "${PATCH_TOOL}" --dry-run --batch --forward --fuzz=0 -R -p1 < "${patch}" >/dev/null 2>&1
      ); then
        log "Already applied vendored mio $(basename "${patch}")"
      else
        die "failed to apply vendored mio patch: ${patch}"
      fi
    done
    printf '%s\n' "${patch_series_hash}" > "${patch_stamp}"
  fi

  [[ -f "${event_ports_rs}" ]] || die "vendored mio Solaris event ports source was not created"

  python3 - "${mio_root}" "${checksum_json}" <<'PY2'
from pathlib import Path
import hashlib
import json
import sys

root = Path(sys.argv[1])
checksum_json = Path(sys.argv[2])
paths = [
    "src/poll.rs",
    "src/sys/unix/mod.rs",
    "src/sys/unix/selector/event_ports.rs",
]
for waker in ("src/sys/unix/waker/event_ports.rs", "src/sys/unix/waker/selector.rs"):
    if (root / waker).is_file():
        paths.append(waker)
        break
else:
    raise SystemExit("missing vendored mio selector-backed waker source")

data = json.loads(checksum_json.read_text())
files = data.setdefault("files", {})
for rel in paths:
    path = root / rel
    if not path.is_file():
        raise SystemExit(f"missing vendored mio file: {path}")
    files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
serialized = json.dumps(data, separators=(",", ":"))
if checksum_json.read_text() != serialized:
    checksum_json.write_text(serialized)
PY2

  # Cargo assumes registry sources are immutable and can retain a stale Mio
  # artifact after a vendored source patch changes. Invalidate only when the
  # patched selector content changes so ordinary rebuilds keep their cache.
  event_ports_hash=$(python3 - "${event_ports_rs}" <<'PY2'
from pathlib import Path
import hashlib
import sys

print(hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest())
PY2
)
  if [[ -f "${cache_stamp}" ]]; then
    cached_hash=$(<"${cache_stamp}")
  fi
  if [[ "${cached_hash}" != "${event_ports_hash}" ]]; then
    log "Invalidating cached mio artifacts after Solaris selector update"
    (
      cd "${CODEX_SRC_DIR}"
      "${CARGO}" clean -p mio --release
    )
    mkdir -p "$(dirname "${cache_stamp}")"
    printf '%s\n' "${event_ports_hash}" > "${cache_stamp}"
  fi
}

patch_tui_solaris_terminal_input() {
  # Fresh trees use upstream Crossterm; migrate only cached keyboard-only trees.
  python3 "${TOP}/restore-tui-input.py" "${CODEX_SRC_DIR}"
}

v8_install_matches_pin() {
  local stamp=${V8_INSTALL_DIR}/.source-ref
  local current expected

  [[ -f "${V8_INSTALL_DIR}/lib/librusty_v8.a" ]] || return 1
  [[ -f "${V8_INSTALL_DIR}/share/src_binding.rs" ]] || return 1
  [[ -f "${stamp}" ]] || return 1

  current=$(<"${stamp}")
  expected=$(v8_source_identity)
  [[ "${current}" == "${expected}" ]]
}

refresh_cached_rusty_v8_archive() {
  local cached_dir=${CODEX_SRC_DIR}/target/release/gn_out/obj
  local cached_archive=${cached_dir}/librusty_v8.a
  local cached_stamp=${cached_dir}/.source-ref
  local target_dir=${CODEX_SRC_DIR}/target/release
  local v8_rlib=
  local current=
  local desired
  local refresh=0

  desired=$(v8_source_identity)

  [[ -f "${cached_archive}" ]] || return 0

  [[ ! -f "${cached_stamp}" ]] || current=$(<"${cached_stamp}")

  if ! cmp -s "${V8_INSTALL_DIR}/lib/librusty_v8.a" "${cached_archive}" ||
     [[ "${current}" != "${desired}" ]]; then
    refresh=1
  fi

  for v8_rlib in "${target_dir}"/deps/libv8-*.rlib; do
    [[ -e "${v8_rlib}" ]] || continue
    if [[ -f "${cached_stamp}" && "${v8_rlib}" -ot "${cached_stamp}" ]]; then
      refresh=1
      break
    fi
  done

  if (( refresh )); then
    log "Refreshing cargo cached librusty_v8.a"
    rm -f "${target_dir}/deps/libv8-"*.rlib
    rm -f "${target_dir}/deps/libv8-"*.rmeta
    rm -f "${target_dir}/deps/v8-"*.d
    rm -rf "${target_dir}/build/v8-"*
    rm -rf "${target_dir}/.fingerprint/v8-"*
    mkdir -p "${cached_dir}"
    cp "${V8_INSTALL_DIR}/lib/librusty_v8.a" "${cached_archive}"
    v8_source_identity > "${cached_stamp}"
  fi
}



check_supported_host
prepare_rust
prepare_protoc
build_env_common

if [[ ${SOLARIS_CODEX_WITH_V8} == 1 ]]; then
  v8_install_matches_pin || bash "${TOP}/build-v8.sh"
fi

ensure_codex_source
apply_patch_series "${CODEX_REPO_DIR}" "${TOP}/patches/codex"
patch_tui_solaris_terminal_input
vendor_rust_sources "${CODEX_SRC_DIR}" "${CODEX_VENDOR_DIR}" "" unlocked

# Apply the remaining Solaris vendored-crate rewrites after cargo vendor.
# These stay scripted because each change must also refresh the vendored
# crate checksum metadata in .cargo-checksum.json.
patch_vendored_nix_termios
patch_vendored_mxc
patch_vendored_tree_sitter_endian
patch_vendored_fslock
patch_vendored_onig_sys_alloca
patch_vendored_crossterm
patch_vendored_mio_event_ports

if [[ ${SOLARIS_CODEX_WITH_V8} == 1 ]]; then
  export GN="${GN_INSTALL_DIR}/bin/gn"
  export RUSTY_V8_ARCHIVE="${V8_INSTALL_DIR}/lib/librusty_v8.a"
  export RUSTY_V8_SRC_BINDING_PATH="${V8_INSTALL_DIR}/share/src_binding.rs"
fi
export CARGO_PROFILE_RELEASE_LTO=false
export CARGO_PROFILE_RELEASE_DEBUG=none
export CARGO_PROFILE_RELEASE_STRIP=symbols
# The upstream release profile's default opt/codegen settings can spend hours
# in LLVM on large Codex crates on Solaris. Keep the installed binary stripped
# and optimized, but use a profile that reliably finishes on the build hosts.
export CARGO_PROFILE_RELEASE_OPT_LEVEL=${CARGO_PROFILE_RELEASE_OPT_LEVEL:-1}
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=${CARGO_PROFILE_RELEASE_CODEGEN_UNITS:-16}
export RUSTFLAGS="${RUSTFLAGS:+${RUSTFLAGS} }-C link-arg=-lstdc++ -C link-arg=-lssp"
export LD_OPTIONS=
export LD_EXEC_OPTIONS=
export LD_PIE_OPTIONS=
export LD_SHARED_OPTIONS=

codex_executables=(codex)
if [[ ${SOLARIS_CODEX_WITH_V8} == 1 ]]; then
  refresh_cached_rusty_v8_archive
  codex_executables+=(codex-code-mode-host)
fi

jobs=${SOLARIS_CODEX_JOBS:-4}
jobs=$(printf %s "${jobs}" | tr -cd '0-9')
[[ -n "${jobs}" ]] || jobs=4

log "Building ${codex_executables[*]} for ${RUST_TRIPLE} with ${jobs} jobs"
(
  cd "${CODEX_SRC_DIR}"
  # Avoid carrying Solaris local dynamic symbol names in the installed binary.
  "${CARGO}" rustc --release --offline -j "${jobs}" -p codex-cli --bin codex -- \
    -C link-arg=-z -C link-arg=noldynsym
  if [[ ${SOLARIS_CODEX_WITH_V8} == 1 ]]; then
    "${CARGO}" rustc --release --offline -j "${jobs}" \
      -p codex-code-mode-host --bin codex-code-mode-host -- \
      -C link-arg=-z -C link-arg=noldynsym
  fi
)

codex_install_dir="${CODEX_INSTALL_DIR}/bin"
mkdir -p "${codex_install_dir}"
for codex_executable in "${codex_executables[@]}"; do
  (
    codex_install_tmp=$(mktemp "${codex_install_dir}/.${codex_executable}.XXXXXX")
    trap 'rm -f "${codex_install_tmp}"' EXIT
    cp -p "${CODEX_SRC_DIR}/target/release/${codex_executable}" "${codex_install_tmp}"
    mv -f "${codex_install_tmp}" "${codex_install_dir}/${codex_executable}"
  )
done

log "Installed ${codex_executables[*]} to ${codex_install_dir}"
