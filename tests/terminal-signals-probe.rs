//! Link the actual signal module against cached dependencies, without the TUI.

#[path = "terminal_signals.rs"]
mod terminal_signals;

fn restore_terminal_before_fatal_exit() {
    println!("CLEANED");
}

struct Guard;

impl Drop for Guard {
    fn drop(&mut self) {
        println!("DROPPED");
    }
}

fn main() {
    let result_case = std::env::args().nth(1).as_deref() == Some("result");
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime")
        .block_on(async {
            if result_case {
                let result = terminal_signals::run(async { 42 }).await.expect("result");
                println!("RESULT:{result}");
            } else {
                terminal_signals::run(async {
                    let _guard = Guard;
                    println!("READY");
                    std::future::pending::<()>().await;
                })
                .await
                .expect("signal handlers");
                panic!("a signal must not resume a dropped UI");
            }
        });
}
