mod config;
mod services;

use config::{load_config, save_config, DesktopConfig};
use services::{ServiceManager, ServiceSnapshot};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Manager, State, WindowEvent,
};

#[tauri::command]
fn get_services_state(mgr: State<'_, ServiceManager>) -> Vec<ServiceSnapshot> {
    mgr.snapshots()
}

#[tauri::command]
fn start_service(mgr: State<'_, ServiceManager>, service_id: String) -> Result<ServiceSnapshot, String> {
    mgr.start_service(&service_id)
}

#[tauri::command]
fn stop_service(mgr: State<'_, ServiceManager>, service_id: String) -> Result<(), String> {
    mgr.stop_service(&service_id)
}

#[tauri::command]
fn restart_service(mgr: State<'_, ServiceManager>, service_id: String) -> Result<ServiceSnapshot, String> {
    mgr.start_service(&service_id)
}

#[tauri::command]
fn get_service_logs(mgr: State<'_, ServiceManager>, service_id: String) -> Vec<String> {
    mgr.get_logs(&service_id)
}

#[tauri::command]
fn clear_service_logs(mgr: State<'_, ServiceManager>, service_id: String) {
    mgr.clear_logs(&service_id);
}

#[tauri::command]
fn get_config(mgr: State<'_, ServiceManager>) -> DesktopConfig {
    mgr.get_config()
}

#[tauri::command]
fn update_config(mgr: State<'_, ServiceManager>, cfg: DesktopConfig) -> Result<DesktopConfig, String> {
    save_config(&cfg)?;
    mgr.update_config(cfg.clone());
    Ok(cfg)
}

#[tauri::command]
fn sync_hf_db(mgr: State<'_, ServiceManager>) -> Result<String, String> {
    let out = mgr.sync_hf_db()?;
    // Reiniciar el visor para cargar la nueva base
    let _ = mgr.start_service("viewer");
    Ok(out)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let initial_cfg = load_config();
    let manager = ServiceManager::new(initial_cfg.clone());
    let manager_for_setup = manager.clone();
    let manager_for_exit = manager.clone();

    tauri::Builder::default()
        .manage(manager)
        .invoke_handler(tauri::generate_handler![
            get_services_state,
            start_service,
            stop_service,
            restart_service,
            get_service_logs,
            clear_service_logs,
            get_config,
            update_config,
            sync_hf_db,
        ])
        .setup(move |app| {
            // Arrancar servicios automáticos en segundo plano
            let _ = manager_for_setup.start_service("viewer");
            if initial_cfg.iusgraph_mcp_autostart {
                let _ = manager_for_setup.start_service("iusgraph_mcp");
            }
            if initial_cfg.spij_mcp_autostart {
                let _ = manager_for_setup.start_service("spij_mcp");
            }

            // Construir menú del System Tray
            let show_item = MenuItem::with_id(app, "show", "Abrir IusGraph", true, None::<&str>)?;
            let restart_item = MenuItem::with_id(app, "restart_all", "Reiniciar visor y servicios", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Salir (detener servicios)", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &restart_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("IusGraph Desktop — Servicios jurídicos locales")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                    }
                    "restart_all" => {
                        let mgr = app.state::<ServiceManager>();
                        let cfg = mgr.get_config();
                        let _ = mgr.start_service("viewer");
                        if cfg.iusgraph_mcp_autostart {
                            let _ = mgr.start_service("iusgraph_mcp");
                        }
                        if cfg.spij_mcp_autostart {
                            let _ = mgr.start_service("spij_mcp");
                        }
                    }
                    "quit" => {
                        let mgr = app.state::<ServiceManager>();
                        mgr.stop_all();
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        if let Some(win) = tray.app_handle().get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.unminimize();
                            let _ = win.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            let _tray = tray_builder.build(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let mgr = window.state::<ServiceManager>();
                if mgr.get_config().minimize_to_tray {
                    api.prevent_close();
                    let _ = window.hide();
                } else {
                    mgr.stop_all();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("Error inicializando IusGraph Desktop")
        .run(move |_app, event| {
            if let tauri::RunEvent::Exit = event {
                manager_for_exit.stop_all();
            }
        });
}
