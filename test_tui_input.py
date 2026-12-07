#!/usr/bin/env python3
"""Check Solaris terminal rewrites against the prepared pinned sources."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
VERSION = re.search(r"^SOLARIS_CODEX_VERSION=([0-9.]+)$",
                    (ROOT / "versions.sh").read_text(), re.M).group(1)
SOURCE = Path(os.environ.get("CODEX_TUI_SOURCE", ROOT / "build/src" /
                            ("codex-rust-v" + VERSION) / "codex-rs"))
FILES = ("tui/src/tui.rs", "tui/src/tui/event_stream.rs",
         "tui/src/tui/alternate_screen.rs", "tui/src/terminal_capabilities.rs")


@unittest.skipUnless(all((SOURCE / name).is_file() for name in FILES),
                     "requires the pinned Codex source tree")
class TerminalInputTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "build").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "build")
        self.source = Path(self.temp.name)
        for name in FILES:
            target = self.source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / name, target)

    def tearDown(self):
        self.temp.cleanup()

    def rewrite(self):
        name = "patch_tui_solaris_terminal_input"
        function = (ROOT / "build-codex.sh").read_text().split(
            name + "() {", 1)[1].split("\nv8_install_matches_pin()", 1)[0]
        return subprocess.run(
            ["bash", "-c", name + "() {" + function + "\n" + name],
            env=dict(os.environ, CODEX_SRC_DIR=str(self.source)),
            capture_output=True, text=True, timeout=30,
        )

    def test_terminal_rewrites_are_idempotent(self):
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        before = [(self.source / name).read_bytes() for name in FILES]
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, [(self.source / name).read_bytes() for name in FILES])

    def test_mouse_cannot_be_reenabled_by_session_updates(self):
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.source / "tui/src/tui/alternate_screen.rs").read_text()
        method = text.split("pub(super) fn set_mouse_policy(", 1)[1].split(
            "pub(super) fn configure_input(", 1)[0]
        self.assertIn('#[cfg(target_os = "solaris")]', method)
        self.assertIn("MouseCapture::Disabled", method)
        capabilities = (self.source / FILES[3]).read_text()
        self.assertIn("fn solaris_keyboard_only() -> Self", capabilities)
        self.assertIn("virtual_image_base: None", capabilities)
        events = (self.source / FILES[1]).read_text()
        self.assertIn("solaris input receiver dropped", events)
        self.assertIn("state.source = EventBrokerState::Start;", events)
        self.assertNotIn("resetting tui event source after", events)

    def test_unknown_capability_layout_fails(self):
        path = self.source / FILES[3]
        path.write_text("// Unknown capability layout: must not be skipped.\n")
        result = self.rewrite()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("failed to patch terminal_capabilities.rs", result.stderr)


if __name__ == "__main__":
    unittest.main()
