#!/usr/bin/env python3
"""Retire the keyboard-only Solaris rewrites in an already prepared tree.

Fresh upstream sources are left untouched. Migration is limited to the four
files owned by the old terminal-input helper; unrelated Solaris patches and
the Cargo build cache are preserved. Validate every file before writing any.
"""

from pathlib import Path
import re
import sys


FILES = ("tui/src/tui.rs", "tui/src/tui/event_stream.rs",
         "tui/src/tui/alternate_screen.rs", "tui/src/terminal_capabilities.rs")
SOLARIS = '#[cfg(target_os = "solaris")]\n'
OTHER = '#[cfg(not(target_os = "solaris"))]\n'


def restore(name, text):
    if name.endswith("/tui.rs"):
        for item in ("DisableBracketedPaste", "DisableFocusChange", "EnableBracketedPaste"):
            text = text.replace(OTHER + "use crossterm::event::" + item,
                                "use crossterm::event::" + item)
        text = text.replace('#[cfg(all(not(windows), not(target_os = "solaris")))]',
                            '#[cfg(not(windows))]')
        if "SessionCapabilities::solaris_keyboard_only()" in text:
            start = text.index("fn set_modes()")
            end = text.index("\n}\n", start) + 3
            text = text[:start] + SET_MODES + text[end:]
        text = text.replace("    " + OTHER + "    if let Err(err) = execute!(stdout(), DisableBracketedPaste)",
                            "    if let Err(err) = execute!(stdout(), DisableBracketedPaste)")
        text = text.replace("    " + OTHER + "    let _ = execute!(stdout(), DisableFocusChange);",
                            "    let _ = execute!(stdout(), DisableFocusChange);")
        text = text.replace('#[cfg(all(unix, not(target_os = "solaris")))]\n    let startup_probe',
                            '#[cfg(unix)]\n    let startup_probe')
        text = text.replace('\n    ' + SOLARIS + '    let startup_probe = crate::terminal_probe::StartupProbe::default();\n', '')
        required = ("fn set_modes()", "execute!(stdout(), EnableBracketedPaste)?;",
                    "let options = keyboard_modes::enable_keyboard_enhancement(&mut stdout());",
                    "crate::terminal_probe::startup(")
    elif name.endswith("event_stream.rs"):
        for item in ("use std::time::Duration;", "use crossterm::event::KeyCode;",
                     "use crossterm::event::KeyEvent;", "use crossterm::event::KeyEventKind;",
                     "use crossterm::event::KeyModifiers;", "use tokio::sync::mpsc;"):
            text = text.replace(SOLARIS + item + "\n", "")
        for item in ("pub struct CrosstermEventSource", "impl Default for CrosstermEventSource",
                     "impl EventSource for CrosstermEventSource"):
            text = text.replace(OTHER + item, item)
        start = text.find(SOLARIS + "pub struct CrosstermEventSource")
        if start >= 0:
            end_marker = "// Bound the amount of input consumed before the event loop"
            end = text.index(end_marker, start)
            text = text[:start] + text[end:]
        text = re.sub(r'                #\[cfg\(target_os = "solaris"\)\]\n'
                      r'                let key_event = crossterm::event::KeyEvent \{\n'
                      r'                    kind: KeyEventKind::Press,\n'
                      r'                    \.\.key_event\n                };\n\n', '', text)
        required = ("events: crossterm::event::EventStream,",
                    "let events = crossterm::event::EventStream::new();",
                    "return Poll::Ready(None);")
    elif name.endswith("alternate_screen.rs"):
        text = text.replace(SOLARIS + "use crate::terminal_capabilities::MouseCapture;\n", "")
        text = text.replace("        " + OTHER + "        let mouse_capture", "        let mouse_capture")
        text = re.sub(r'        #\[cfg\(target_os = "solaris"\)\]\n'
                      r'(?:        //[^\n]*\n)+        let mouse_capture = MouseCapture::Disabled;\n', '', text)
        text = text.replace('!cfg!(any(windows, target_os = "solaris"))', '!cfg!(windows)')
        text = text.replace('!cfg!(windows)\n                && !keyboard_modes::keyboard_enhancement_disabled()',
                            '!cfg!(windows) && !keyboard_modes::keyboard_enhancement_disabled()')
        text = text.replace("        " + SOLARIS +
                            "        let mouse = { let _ = mouse; MouseCapture::Disabled };\n", "")
        text = text.replace("        " + OTHER + "        match keyboard_restore", "        match keyboard_restore")
        text = text.replace("        " + SOLARIS + "        let _ = keyboard_restore;\n", "")
        start = text.find('#[cfg(all(test, target_os = "solaris"))]\nmod solaris_tests {')
        if start >= 0:
            end = text.index('#[cfg(test)]\n#[path = "alternate_screen_tests.rs"]', start)
            text = text[:start] + text[end:]
        required = ("let mouse_capture = keyboard_modes::enable_keyboard_enhancement(writer).mouse_capture;",
                    "pub(super) fn set_mouse_policy(", "match keyboard_restore {")
    else:
        text = text.replace("    " + SOLARIS +
                            "    pub(crate) fn solaris_keyboard_only() -> Self {\n"
                            "        Self { mouse_capture: MouseCapture::Disabled, virtual_image_base: None }\n"
                            "    }\n\n", "")
        required = ("impl SessionCapabilities {", "pub(crate) fn virtual_image_base(",
                    "pub(crate) fn detect_web_link_display()")
    if any(marker not in text for marker in required) or 'target_os = "solaris"' in text or 'solaris_' in text:
        raise ValueError("unexpected terminal input layout: " + name)
    return text


SET_MODES = '''fn set_modes() -> Result<terminal_capabilities::SessionCapabilities> {
    ensure_virtual_terminal_processing()?;

    execute!(stdout(), EnableBracketedPaste)?;

    enable_raw_mode()?;
    #[cfg(windows)]
    windows_console::set_input_record_mode()?;
    // Enable keyboard enhancement flags so modifiers for keys like Enter are disambiguated.
    // chat_composer.rs is using a keyboard event listener to enter for any modified keys
    // to create a new line that require this.
    // Some terminals (notably legacy Windows consoles) do not support
    // keyboard enhancement flags. Attempt to enable them, but continue
    // gracefully if unsupported.
    let options = keyboard_modes::enable_keyboard_enhancement(&mut stdout());

    #[cfg(not(windows))]
    let _ = execute!(stdout(), EnableFocusChange);
    #[cfg(windows)]
    let _ = execute!(stdout(), DisableFocusChange);
    Ok(options)
}
'''


def main(source):
    prepared = []
    for name in FILES:
        path = source / name
        before = path.read_text(encoding="utf-8")
        prepared.append((path, before, restore(name, before)))
    for path, before, after in prepared:
        if before != after:
            path.write_text(after, encoding="utf-8")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(str(error))
