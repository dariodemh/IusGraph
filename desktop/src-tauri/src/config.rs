use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

/// Buzón del servidor global que convierte las propuestas aprobadas en pull requests al repo.
pub const BUZON_PROPUESTAS_URL: &str = "https://mcp.iusgraph.dariomorales.com/propuestas";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct DesktopConfig {
    pub minimize_to_tray: bool,
    /// Modo offline explícito: si es false (por defecto), el visor SIEMPRE opera bajo demanda
    /// desde Hugging Face sin descargar `iusgraph.db`. Solo se activa desde Ajustes.
    pub offline_graph_enabled: bool,
    pub viewer_port: u16,
    pub iusgraph_mcp_port: u16,
    pub iusgraph_mcp_autostart: bool,
    /// Obsoleto desde v0.5.4 (el relay de IusGraph no existe; se usa el servidor global). Se conserva por compatibilidad.
    pub iusgraph_mcp_use_relay: bool,
    pub iusgraph_relay_url: String,
    pub spij_mcp_port: u16,
    pub spij_mcp_autostart: bool,
    pub spij_relay_url: String,
    pub spij_usuario: String,
    pub spij_clave: String,
    /// API-KEY personal de BCN LeyChile (Chile); se pasa al motor como IUSGRAPH_BCN_API_KEY.
    pub bcn_api_key: String,
    /// URL personal del servidor MCP global (…/mcp?u=…): la devuelve el servidor al registrar `bcn_api_key`.
    pub mcp_url_personal: String,
    pub python_path: String,
    pub node_path: String,
    pub workspace_dir: String,
    pub db_path: String,
    pub spij_dir: String,
}

impl Default for DesktopConfig {
    fn default() -> Self {
        let workspace = detect_workspace_dir();
        let python = detect_python_path(&workspace);
        let db = detect_db_path(&workspace);
        let spij = detect_spij_dir(&workspace);

        Self {
            // En Linux no siempre hay barra del sistema donde volver a encontrar la app
            minimize_to_tray: !cfg!(target_os = "linux"),
            offline_graph_enabled: false,
            viewer_port: 8766,
            iusgraph_mcp_port: 8767,
            iusgraph_mcp_autostart: false,
            iusgraph_mcp_use_relay: false,
            iusgraph_relay_url: String::new(),
            spij_mcp_port: 3000,
            spij_mcp_autostart: false,
            spij_relay_url: "https://spijmcp.dariomorales.com".to_string(),
            spij_usuario: String::new(),
            spij_clave: String::new(),
            bcn_api_key: String::new(),
            mcp_url_personal: String::new(),
            python_path: python,
            node_path: "node".to_string(),
            workspace_dir: workspace.to_string_lossy().to_string(),
            db_path: db,
            spij_dir: spij,
        }
    }
}

pub fn app_data_dir() -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            return PathBuf::from(local).join("IusGraph");
        }
    }
    if let Ok(home) = std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")) {
        return PathBuf::from(home).join(".iusgraph");
    }
    PathBuf::from(".iusgraph")
}

pub fn config_file_path() -> PathBuf {
    app_data_dir().join("desktop_config.json")
}

pub fn load_config() -> DesktopConfig {
    let path = config_file_path();
    let mut cfg = if let Ok(raw) = fs::read_to_string(&path) {
        serde_json::from_str::<DesktopConfig>(&raw).unwrap_or_default()
    } else {
        DesktopConfig::default()
    };

    // Rellenar rutas autodetectadas si están vacías o ya no existen
    let defaults = DesktopConfig::default();
    if cfg.workspace_dir.trim().is_empty() || !Path::new(&cfg.workspace_dir).exists() {
        cfg.workspace_dir = defaults.workspace_dir;
    }
    if cfg.python_path.trim().is_empty() || (cfg.python_path != "python" && !Path::new(&cfg.python_path).exists()) {
        cfg.python_path = defaults.python_path;
    }
    if cfg.db_path.trim().is_empty() || !Path::new(&cfg.db_path).exists() {
        cfg.db_path = defaults.db_path;
    }
    if cfg.spij_dir.trim().is_empty() || !Path::new(&cfg.spij_dir).exists() {
        cfg.spij_dir = defaults.spij_dir;
    }
    cfg
}

pub fn save_config(cfg: &DesktopConfig) -> Result<(), String> {
    let path = config_file_path();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("No se pudo crear directorio de config: {e}"))?;
    }
    let body = serde_json::to_string_pretty(cfg).map_err(|e| format!("Error serializando config: {e}"))?;
    fs::write(&path, body).map_err(|e| format!("No se pudo guardar config: {e}"))?;
    Ok(())
}

pub fn detect_sidecar_path() -> Option<PathBuf> {
    #[cfg(target_os = "windows")]
    let bin_name = "iusgraph-engine.exe";
    #[cfg(not(target_os = "windows"))]
    let bin_name = "iusgraph-engine";

    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let bundled = dir.join(bin_name);
            if bundled.exists() {
                return Some(bundled);
            }
            // En desarrollo (`cargo tauri dev`), buscar en `src-tauri/binaries/`
            let mut cur = Some(dir);
            for _ in 0..5 {
                if let Some(d) = cur {
                    let bins_dir = d.join("binaries");
                    if let Ok(entries) = fs::read_dir(&bins_dir) {
                        for entry in entries.flatten() {
                            let name = entry.file_name().to_string_lossy().to_string();
                            if name.starts_with("iusgraph-engine") && entry.path().is_file() {
                                return Some(entry.path());
                            }
                        }
                    }
                    cur = d.parent();
                }
            }
        }
    }
    None
}

fn detect_workspace_dir() -> PathBuf {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd.clone());
        if let Some(p) = cwd.parent() {
            candidates.push(p.to_path_buf());
            if let Some(gp) = p.parent() {
                candidates.push(gp.to_path_buf());
            }
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        let mut cur = exe.parent();
        for _ in 0..6 {
            if let Some(dir) = cur {
                candidates.push(dir.to_path_buf());
                cur = dir.parent();
            }
        }
    }
    for cand in candidates {
        if cand.join("pyproject.toml").exists() && cand.join("src").join("iusgraph").exists() {
            return cand;
        }
    }
    let data = app_data_dir();
    let _ = fs::create_dir_all(&data);
    data
}

fn detect_python_path(workspace: &Path) -> String {
    #[cfg(target_os = "windows")]
    let venv_py = workspace.join(".venv").join("Scripts").join("python.exe");
    #[cfg(not(target_os = "windows"))]
    let venv_py = workspace.join(".venv").join("bin").join("python");

    if venv_py.exists() {
        return venv_py.to_string_lossy().to_string();
    }
    "python".to_string()
}

fn detect_db_path(workspace: &Path) -> String {
    let dist_db = workspace.join("dist").join("iusgraph.db");
    if dist_db.exists() {
        return dist_db.to_string_lossy().to_string();
    }
    let app_db = app_data_dir().join("iusgraph.db");
    app_db.to_string_lossy().to_string()
}

/// Carpeta del conector del SPIJ que instala la propia app (con su Node incluido).
pub fn spij_propio_dir() -> PathBuf {
    app_data_dir().join("spij")
}

pub fn tiene_spij(dir: &str) -> bool {
    !dir.trim().is_empty() && Path::new(dir).join("src").join("server.js").exists()
}

pub fn detect_spij_dir(workspace: &Path) -> String {
    // 0. El que instala esta app
    let mut candidates: Vec<PathBuf> = vec![spij_propio_dir()];
    // 1. Instalación de SPIJ MCP (instalador Inno Setup, trae runtime\node.exe)
    #[cfg(target_os = "windows")]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            candidates.push(PathBuf::from(local).join("Programs").join("SPIJ-MCP"));
        }
    }
    // 2. Repo hermano del workspace (modo desarrollo)
    if let Some(parent) = workspace.parent() {
        candidates.push(parent.join("spijmcp"));
    }
    // 3. Ubicaciones habituales de clones en la carpeta del usuario
    let home = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME"));
    if let Ok(home) = home {
        let home = PathBuf::from(home);
        for base in [
            home.join("Documents").join("GitHub"),
            home.join("Documentos").join("GitHub"),
            home.join("GitHub"),
            home.join("Documents"),
            home.clone(),
        ] {
            candidates.push(base.join("spijmcp"));
        }
    }
    for cand in candidates {
        if cand.join("src").join("server.js").exists() {
            return cand.to_string_lossy().to_string();
        }
    }
    String::new()
}

/// Node para lanzar SPIJ MCP: si la carpeta trae su propio runtime (instalador),
/// se usa ese; si no, el configurado (por defecto "node" del PATH).
pub fn resolve_spij_node(cfg: &DesktopConfig) -> String {
    if cfg.node_path.trim().is_empty() || cfg.node_path == "node" {
        let exe = if cfg!(target_os = "windows") { "node.exe" } else { "node" };
        let bundled = Path::new(&cfg.spij_dir).join("runtime").join(exe);
        if bundled.exists() {
            return bundled.to_string_lossy().to_string();
        }
        return "node".to_string();
    }
    cfg.node_path.clone()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_config_is_strictly_on_demand() {
        let cfg = DesktopConfig::default();
        assert!(!cfg.offline_graph_enabled);
        assert!(!cfg.iusgraph_mcp_autostart);
    }

    #[test]
    fn legacy_config_without_offline_flag_defaults_to_on_demand() {
        let raw = r#"{"minimize_to_tray": true, "iusgraph_mcp_autostart": true}"#;
        let cfg: DesktopConfig = serde_json::from_str(raw).expect("valid legacy config");
        assert!(!cfg.offline_graph_enabled);
    }
}
