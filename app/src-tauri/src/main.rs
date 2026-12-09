// Jarvis desktop shell (Tauri v2). The UI never calls tools or the Claude API directly:
// it only talks to the core daemon over an authenticated loopback WebSocket.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::PathBuf;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

#[derive(Serialize)]
struct CoreConnection {
    host: String,
    port: u16,
    token: String,
}

fn core_home(app: &AppHandle) -> Result<PathBuf, String> {
    if let Ok(dir) = std::env::var("JARVIS_HOME") {
        return Ok(PathBuf::from(dir));
    }
    // Matches platformdirs.user_data_dir("Jarvis", appauthor=False): %LOCALAPPDATA%\Jarvis
    app.path()
        .local_data_dir()
        .map(|p| p.join("Jarvis"))
        .map_err(|e| e.to_string())
}

/// Reads the session file the core writes on every launch (port + per-launch token).
#[tauri::command]
fn core_connection(app: AppHandle) -> Result<CoreConnection, String> {
    let path = core_home(&app)?.join("session.json");
    let text = std::fs::read_to_string(&path).map_err(|e| format!("Core is not running ({e})"))?;
    let value: serde_json::Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    Ok(CoreConnection {
        host: value["host"].as_str().unwrap_or("127.0.0.1").to_string(),
        port: value["port"].as_u64().unwrap_or(8765) as u16,
        token: value["token"].as_str().unwrap_or_default().to_string(),
    })
}

fn main() {
    // Defaults from spec 6.7 / 6.6. Note: Alt+Space can clash with PowerToys Run.
    let toggle_bar = Shortcut::new(Some(Modifiers::ALT), Code::Space);
    let kill_switch = Shortcut::new(
        Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT),
        Code::KeyX,
    );

    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(move |app, shortcut, event| {
                    if event.state() != ShortcutState::Pressed {
                        return;
                    }
                    if shortcut == &kill_switch {
                        let _ = app.emit("kill-switch", ());
                    } else if shortcut == &toggle_bar {
                        if let Some(window) = app.get_webview_window("main") {
                            if window.is_visible().unwrap_or(false) && window.is_focused().unwrap_or(false) {
                                let _ = window.hide();
                            } else {
                                let _ = window.show();
                                let _ = window.set_focus();
                            }
                        }
                    }
                })
                .build(),
        )
        .setup(move |app| {
            let shortcuts = app.global_shortcut();
            if let Err(err) = shortcuts.register(toggle_bar) {
                eprintln!("could not register command bar hotkey: {err}");
            }
            if let Err(err) = shortcuts.register(kill_switch) {
                eprintln!("could not register kill switch hotkey: {err}");
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![core_connection])
        .run(tauri::generate_context!())
        .expect("error while running Jarvis");
}
