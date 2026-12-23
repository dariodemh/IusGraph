mod config;
mod services;

use config::{load_config, save_config, DesktopConfig};
use serde::Serialize;
use services::{ServiceManager, ServiceSnapshot, StorageInfo};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, State, WindowEvent,
};
use tauri_plugin_updater::UpdaterExt;

#[derive(Debug, Clone, Serialize)]
struct UpdateInfo {
    version: String,
    current_version: String,
    body: Option<String>,
}

// Fuera del hilo de la ventana: pregunta por la red local cómo está el SPIJ
#[tauri::command(async)]
fn get_services_state(mgr: State<'_, ServiceManager>) -> Vec<ServiceSnapshot> {
    mgr.snapshots()
}

#[tauri::command(async)]
fn start_service(mgr: State<'_, ServiceManager>, service_id: String) -> Result<ServiceSnapshot, String> {
    mgr.start_service(&service_id)
}

#[tauri::command(async)]
fn stop_service(mgr: State<'_, ServiceManager>, service_id: String) -> Result<(), String> {
    mgr.stop_service(&service_id)
}

#[tauri::command(async)]
fn restart_service(mgr: State<'_, ServiceManager>, service_id: String) -> Result<ServiceSnapshot, String> {
    mgr.start_service(&service_id)
}

#[tauri::command]
async fn activar_spij(mgr: State<'_, ServiceManager>) -> Result<ServiceSnapshot, String> {
    let mgr = mgr.inner().clone();
    tauri::async_runtime::spawn_blocking(move || mgr.activar_spij())
        .await
        .map_err(|e| format!("Error interno al activar el SPIJ: {e}"))?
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
    let prev = mgr.get_config();
    save_config(&cfg)?;
    mgr.update_config(cfg.clone());
    if prev.offline_graph_enabled != cfg.offline_graph_enabled || prev.db_path != cfg.db_path {
        let _ = mgr.start_service("viewer");
    }
    Ok(cfg)
}

#[tauri::command]
async fn sync_hf_db(mgr: State<'_, ServiceManager>) -> Result<String, String> {
    let mgr_owned = mgr.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let out = mgr_owned.sync_hf_db()?;
        // Reiniciar el visor para activar inmediatamente la base offline descargada
        let _ = mgr_owned.start_service("viewer");
        Ok(out)
    })
    .await
    .map_err(|e| format!("Error interno al descargar grafo offline: {e}"))?
}

#[tauri::command]
fn get_storage_info(mgr: State<'_, ServiceManager>) -> StorageInfo {
    mgr.storage_info()
}

#[tauri::command]
fn clear_local_data(mgr: State<'_, ServiceManager>, remove_db: bool, remove_cache: bool) -> Result<String, String> {
    mgr.clear_local_data(remove_db, remove_cache)
}

#[tauri::command]
fn get_app_version(app: AppHandle) -> String {
    app.package_info().version.to_string()
}

#[tauri::command]
async fn check_for_updates(app: AppHandle) -> Result<Option<UpdateInfo>, String> {
    let updater = app
        .updater()
        .map_err(|e| format!("Actualizador no disponible: {e}"))?;
    match updater.check().await {
        Ok(Some(update)) => Ok(Some(UpdateInfo {
            version: update.version.clone(),
            current_version: update.current_version.clone(),
            body: update.body.clone(),
        })),
        Ok(None) => Ok(None),
        Err(e) => Err(format!("No se pudo verificar actualizaciones: {e}")),
    }
}

#[tauri::command]
async fn install_update(app: AppHandle, mgr: State<'_, ServiceManager>) -> Result<(), String> {
    let updater = app
        .updater()
        .map_err(|e| format!("Actualizador no disponible: {e}"))?;
    let Some(update) = updater
        .check()
        .await
        .map_err(|e| format!("Error buscando actualización: {e}"))?
    else {
        return Err("Ya tienes la última versión instalada.".to_string());
    };

    // Detener procesos sidecar antes de instalar para evitar archivos bloqueados en Windows
    mgr.stop_all();

    update
        .download_and_install(|_, _| {}, || {})
        .await
        .map_err(|e| format!("Error instalando actualización: {e}"))?;

    app.restart();
}

/// Dentro del AppImage las variables apuntan a las bibliotecas empaquetadas; el navegador debe usar las del sistema.
#[cfg(all(unix, not(target_os = "macos")))]
pub(crate) fn entorno_del_sistema(cmd: &mut std::process::Command) {
    let Ok(dir) = std::env::var("APPDIR") else { return };
    if dir.is_empty() {
        return;
    }
    for (clave, valor) in std::env::vars() {
        if !valor.contains(&dir) || clave == "APPDIR" {
            continue;
        }
        let resto: Vec<&str> = valor.split(':').filter(|p| !p.is_empty() && !p.contains(&dir)).collect();
        if resto.is_empty() {
            cmd.env_remove(&clave);
        } else {
            cmd.env(&clave, resto.join(":"));
        }
    }
}

/// Abre una página en el navegador del usuario. Solo http(s): nunca archivos ni otros programas.
#[tauri::command]
fn abrir_enlace(url: String) -> Result<(), String> {
    let valida = (url.starts_with("https://") || url.starts_with("http://"))
        && !url.chars().any(|c| c.is_whitespace() || c.is_control() || c == '"');
    if !valida {
        return Err("Dirección no admitida.".into());
    }
    #[cfg(target_os = "windows")]
    let mut cmd = {
        let mut c = std::process::Command::new("rundll32");
        c.arg("url.dll,FileProtocolHandler");
        c
    };
    #[cfg(target_os = "macos")]
    let mut cmd = std::process::Command::new("open");
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut cmd = {
        let mut c = std::process::Command::new("xdg-open");
        entorno_del_sistema(&mut c);
        c
    };
    cmd.arg(&url).spawn().map(|_| ()).map_err(|e| e.to_string())
}

fn focus_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let initial_cfg = load_config();
    let manager = ServiceManager::new(initial_cfg.clone());
    let manager_for_setup = manager.clone();
    let manager_for_exit = manager.clone();

    let mut builder = tauri::Builder::default();

    // Debe registrarse ANTES que cualquier otro plugin para abortar segundas instancias
    // antes de inicializar ventanas, tray o procesos sidecar.
    #[cfg(desktop)]
    {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            focus_main_window(app);
        }));
    }

    builder
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .manage(manager)
        .invoke_handler(tauri::generate_handler![
            get_services_state,
            start_service,
            stop_service,
            restart_service,
            activar_spij,
            get_service_logs,
            clear_service_logs,
            get_config,
            update_config,
            sync_hf_db,
            get_storage_info,
            clear_local_data,
            get_app_version,
            check_for_updates,
            install_update,
            abrir_enlace,
        ])
        .setup(move |app| {
            // Arrancar el visor SIEMPRE en modo bajo demanda por defecto (sin descargar iusgraph.db).
            // Solo usa modo offline y auto-sincronización si el usuario lo activó explícitamente en Ajustes.
            let mgr_bg = manager_for_setup.clone();
            let cfg_bg = initial_cfg.clone();
            std::thread::spawn(move || {
                let _ = mgr_bg.start_service("viewer");
                if cfg_bg.iusgraph_mcp_autostart && cfg_bg.offline_graph_enabled && mgr_bg.has_local_db() {
                    let _ = mgr_bg.start_service("iusgraph_mcp");
                }
                if cfg_bg.spij_mcp_autostart {
                    let _ = mgr_bg.start_service("spij_mcp");
                }
                // Auto-sincronización silenciosa por ETag SOLO si el usuario habilitó el modo offline en Ajustes
                std::thread::sleep(std::time::Duration::from_secs(8));
                loop {
                    let cur = mgr_bg.get_config();
                    if cur.offline_graph_enabled && mgr_bg.has_local_db() {
                        if let Ok(true) = mgr_bg.sync_hf_db_if_changed() {
                            let _ = mgr_bg.start_service("viewer");
                        }
                    }
                    std::thread::sleep(std::time::Duration::from_secs(900));
                }
            });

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
                        focus_main_window(app);
                    }
                    "restart_all" => {
                        let mgr = app.state::<ServiceManager>();
                        let cfg = mgr.get_config();
                        let _ = mgr.start_service("viewer");
                        if cfg.iusgraph_mcp_autostart && cfg.offline_graph_enabled && mgr.has_local_db() {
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
                        focus_main_window(tray.app_handle());
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            // En Linux el icono depende de una biblioteca que no todos los escritorios traen: sin ella, la app abre igual
            if let Err(e) = tray_builder.build(app) {
                eprintln!("[iusgraph] Sin icono en la barra del sistema: {e}");
            }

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
        .run(move |app, event| {
            match event {
                tauri::RunEvent::Exit => {
                    manager_for_exit.stop_all();
                }
                #[cfg(target_os = "macos")]
                tauri::RunEvent::Reopen {
                    has_visible_windows: false,
                    ..
                } => {
                    focus_main_window(app);
                }
                _ => {
                    let _ = app;
                }
            }
        });
}
