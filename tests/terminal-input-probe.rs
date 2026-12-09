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
    let mut stream = EventStream::new();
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
