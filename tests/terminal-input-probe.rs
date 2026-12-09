use crossterm::{
    event::{
        DisableBracketedPaste, DisableFocusChange, DisableMouseCapture, EnableBracketedPaste,
        EnableFocusChange, EnableMouseCapture, Event, EventStream, KeyCode,
    },
    execute, terminal,
};
use futures::{executor::block_on, StreamExt};
use std::io::{self, Write};

fn main() -> io::Result<()> {
    terminal::enable_raw_mode()?;
    let result = run();
    let _ = execute!(
        io::stdout(),
        DisableMouseCapture,
        DisableBracketedPaste,
        DisableFocusChange
    );
    let _ = terminal::disable_raw_mode();
    result
}

fn run() -> io::Result<()> {
    #[cfg(target_os = "solaris")]
    let stdio_flags = [descriptor_flags(0), descriptor_flags(1)];
    let mut stream = EventStream::new();
    #[cfg(target_os = "solaris")]
    {
        assert_eq!(descriptor_flags(0), stdio_flags[0], "stdin flags changed");
        assert_eq!(descriptor_flags(1), stdio_flags[1], "stdout flags changed");
        let private_reader = (3..128).any(|fd| unsafe {
            libc::isatty(fd) == 1 && descriptor_flags(fd) & libc::O_NONBLOCK != 0
        });
        assert!(private_reader, "no independent nonblocking terminal reader");
    }
    execute!(
        io::stdout(),
        EnableMouseCapture,
        EnableBracketedPaste,
        EnableFocusChange
    )?;
    println!("READY:{}\r", std::process::id());
    io::stdout().flush()?;
    block_on(async {
        while let Some(event) = stream.next().await {
            let event = event?;
            println!("EVENT:{event:?}\r");
            io::stdout().flush()?;
            if matches!(event, Event::Key(key) if key.code == KeyCode::Char('q')) {
                break;
            }
            if matches!(event, Event::Key(key) if key.code == KeyCode::Char('r')) {
                drop(stream);
                stream = EventStream::new();
                println!("RESTARTED\r");
                io::stdout().flush()?;
            }
        }
        Ok(())
    })
}

#[cfg(target_os = "solaris")]
fn descriptor_flags(fd: i32) -> i32 {
    // This only observes descriptor flags; it never changes the terminal.
    unsafe { libc::fcntl(fd, libc::F_GETFL) }
}
