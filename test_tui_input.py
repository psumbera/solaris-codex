#!/usr/bin/env python3
"""Check native terminal input and migration of prepared keyboard-only trees."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from importlib.machinery import SourceFileLoader


ROOT = Path(__file__).resolve().parent
VERSION = re.search(r"^SOLARIS_CODEX_VERSION=([0-9.]+)$",
                    (ROOT / "versions.sh").read_text(), re.M).group(1)
SOURCE = Path(os.environ.get("CODEX_TUI_SOURCE", ROOT / "build/src" /
                            ("codex-rust-v" + VERSION) / "codex-rs"))
FILES = ("tui/src/tui.rs", "tui/src/tui/event_stream.rs",
         "tui/src/tui/alternate_screen.rs", "tui/src/terminal_capabilities.rs")
MIGRATION = SourceFileLoader("restore_tui_input", str(ROOT / "restore-tui-input.py")).load_module()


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
        return subprocess.run(
            ["python3", str(ROOT / "restore-tui-input.py"), str(self.source)],
            capture_output=True, text=True, timeout=30,
        )

    def test_terminal_rewrites_are_idempotent(self):
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        before = [(self.source / name).read_bytes() for name in FILES]
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, [(self.source / name).read_bytes() for name in FILES])

    def test_native_sources_are_not_rewritten(self):
        before = [(self.source / name).read_bytes() for name in FILES]
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, [(self.source / name).read_bytes() for name in FILES])

    def test_native_mouse_policy_and_event_reader_are_preserved(self):
        result = self.rewrite()
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.source / "tui/src/tui/alternate_screen.rs").read_text()
        method = text.split("pub(super) fn set_mouse_policy(", 1)[1].split(
            "pub(super) fn configure_input(", 1)[0]
        self.assertNotIn('#[cfg(target_os = "solaris")]', method)
        self.assertNotIn("let mouse =", method)
        capabilities = (self.source / FILES[3]).read_text()
        self.assertNotIn("solaris_keyboard_only", capabilities)
        events = (self.source / FILES[1]).read_text()
        self.assertIn("events: crossterm::event::EventStream,", events)
        self.assertNotIn("solaris_parse_event", events)
        self.assertIn("MAX_DRAG_REPORTS_PER_POLL", events)
        self.assertIn("state.source = EventBrokerState::Start;", events)
        self.assertNotIn("resetting tui event source after", events)

    def test_unknown_capability_layout_fails(self):
        path = self.source / FILES[3]
        path.write_text("// Unknown capability layout: must not be skipped.\n")
        result = self.rewrite()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected terminal input layout", result.stderr)

    def test_unknown_layout_does_not_partially_rewrite_other_files(self):
        first = self.source / FILES[0]
        text = first.read_text()
        marker = "use crossterm::event::EnableBracketedPaste;"
        first.write_text(text.replace(marker, MIGRATION.OTHER + marker, 1))
        path = self.source / FILES[3]
        path.write_text("// Unknown layout\n")
        before = [(self.source / name).read_bytes() for name in FILES]
        self.assertNotEqual(self.rewrite().returncode, 0)
        self.assertEqual(before, [(self.source / name).read_bytes() for name in FILES])

    def test_legacy_reader_is_removed_without_losing_drag_fairness(self):
        path = self.source / FILES[1]
        text = path.read_text()
        marker = "// Bound the amount of input consumed before the event loop"
        legacy = ('#[cfg(target_os = "solaris")]\n'
                  'pub struct CrosstermEventSource {\n    legacy_reader: bool,\n}\n\n')
        text = text.replace(marker, legacy + marker, 1)
        self.assertEqual(MIGRATION.restore(FILES[1], text), path.read_text())

    def test_legacy_mouse_policy_override_is_removed(self):
        path = self.source / FILES[2]
        text = path.read_text()
        marker = "pub(super) fn set_mouse_policy(&self, mouse: terminal_capabilities::MouseCapture) {\n"
        legacy = ('        #[cfg(target_os = "solaris")]\n'
                  '        let mouse = { let _ = mouse; MouseCapture::Disabled };\n')
        self.assertIn(marker, text)
        self.assertEqual(MIGRATION.restore(FILES[2], text.replace(marker, marker + legacy)), text)

    def test_legacy_cursor_modifier_helpers_are_retired(self):
        text = (self.source / FILES[1]).read_text()
        marker = "// Bound the amount of input consumed before the event loop"
        legacy = (MIGRATION.SOLARIS + "pub struct CrosstermEventSource {}\n\n" +
                  MIGRATION.SOLARIS + "fn solaris_cursor_modifiers() {}\n\n" +
                  '#[cfg(all(test, target_os = "solaris"))]\n'
                  '#[test]\nfn solaris_cursor_keys_keep_modifiers() {}\n\n')
        self.assertIn(marker, text)
        self.assertEqual(
            MIGRATION.restore(FILES[1], text.replace(marker, legacy + marker, 1)), text)


if __name__ == "__main__":
    unittest.main()
