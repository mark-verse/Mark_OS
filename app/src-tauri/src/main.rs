// Jarvis desktop shell (Tauri v2). The UI never calls tools or the Claude API directly:
// it only talks to the core daemon over an authenticated loopback WebSocket.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::PathBuf;

use serde::Serialize;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, WindowEvent};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const TRAY_ID: &str = "jarvis";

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

fn show_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Hides the window when it is in front; otherwise brings it to the front.
fn toggle_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        if window.is_visible().unwrap_or(false) && window.is_focused().unwrap_or(false) {
            let _ = window.hide();
        } else {
            show_window(app);
        }
    }
}

/// The window reports the assistant's state, so hovering the tray icon shows it.
#[tauri::command]
fn set_tray_status(app: AppHandle, status: String) -> Result<(), String> {
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let text: String = status.chars().take(60).collect();
        tray.set_tooltip(Some(format!("Jarvis: {text}"))).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Tray menu: show or hide, Stop (the kill switch), Settings, Quit. A left click shows or hides the window.
fn build_tray(app: &tauri::App) -> tauri::Result<()> {
    let toggle = MenuItem::with_id(app, "toggle", "Show or hide Jarvis", true, None::<&str>)?;
    let stop = MenuItem::with_id(app, "stop", "Stop everything  (Ctrl+Alt+Shift+X)", true, None::<&str>)?;
    let settings = MenuItem::with_id(app, "settings", "Settings", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Jarvis", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&toggle, &stop, &settings, &separator, &quit])?;

    let mut tray = TrayIconBuilder::with_id(TRAY_ID)
        .tooltip("Jarvis: idle")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "toggle" => toggle_window(app),
            "stop" => {
                let _ = app.emit("kill-switch", ());
            }
            "settings" => {
                show_window(app);
                let _ = app.emit("open-settings", ());
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_window(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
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
                        toggle_window(app);
                    }
                })
                .build(),
        )
        .setup(move |app| {
            build_tray(app)?;
            let shortcuts = app.global_shortcut();
            if let Err(err) = shortcuts.register(toggle_bar) {
                eprintln!("could not register command bar hotkey: {err}");
            }
            if let Err(err) = shortcuts.register(kill_switch) {
                eprintln!("could not register kill switch hotkey: {err}");
            }
            Ok(())
        })
        // Closing the window keeps Jarvis running in the tray; Quit in the tray menu exits.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![core_connection, set_tray_status])
        .run(tauri::generate_context!())
        .expect("error while running Jarvis");
}
