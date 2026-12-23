use crate::config::{app_data_dir, detect_sidecar_path, detect_spij_dir, save_config, spij_propio_dir, tiene_spij, DesktopConfig};
use serde::Serialize;
use std::collections::{HashMap, VecDeque};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[cfg(unix)]
use std::os::unix::process::CommandExt as UnixCommandExt;

/// Mata el proceso y todos sus descendientes. El motor empaquetado con PyInstaller
/// (--onefile) corre como lanzador + proceso hijo; matar solo el lanzador deja al
/// hijo huérfano ocupando el puerto y bloqueando archivos.
fn kill_process_tree(child: &mut Child) {
    let pid = child.id();
    #[cfg(target_os = "windows")]
    {
        let _ = Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/T", "/F"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .status();
    }
    #[cfg(unix)]
    {
        // El hijo se lanza en su propio grupo de procesos (pgid == pid)
        let _ = Command::new("kill")
            .args(["-TERM", &format!("-{pid}")])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
        thread::sleep(std::time::Duration::from_millis(400));
        let _ = Command::new("kill")
            .args(["-KILL", &format!("-{pid}")])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

const MAX_LOG_LINES: usize = 300;

/// Lo que el conector del SPIJ cuenta de sí mismo en su panel local.
#[derive(Debug, Clone, PartialEq)]
struct EstadoSpij {
    url: String,
    conectado: bool,
    detalle: String,
    suscriptor: bool,
}

fn leer_estado_spij(cuerpo: &str) -> Option<EstadoSpij> {
    let d: serde_json::Value = serde_json::from_str(cuerpo).ok()?;
    let texto = |k: &str| d.get(k).and_then(|v| v.as_str()).unwrap_or("").to_string();
    let url = texto("urlMcp");
    // Otro programa podría estar en ese puerto: solo vale la respuesta que trae una dirección del SPIJ
    if !url.contains("/u/") {
        return None;
    }
    Some(EstadoSpij {
        url,
        conectado: texto("relayEstado") == "conectado",
        detalle: texto("relayDetalle"),
        suscriptor: texto("modo") == "suscriptor",
    })
}

fn preguntar_estado_spij(puerto: u16) -> Option<EstadoSpij> {
    let espera = std::time::Duration::from_millis(400);
    let mut s = TcpStream::connect_timeout(&SocketAddr::from(([127, 0, 0, 1], puerto)), espera).ok()?;
    s.set_read_timeout(Some(espera * 3)).ok()?;
    s.set_write_timeout(Some(espera)).ok()?;
    // HTTP/1.0: la respuesta llega entera y sin trozos, y la conexión se cierra al terminar
    write!(s, "GET /ui/api/estado HTTP/1.0\r\nHost: 127.0.0.1:{puerto}\r\nConnection: close\r\n\r\n").ok()?;
    let mut crudo = Vec::new();
    s.take(64 * 1024).read_to_end(&mut crudo).ok()?;
    let texto = String::from_utf8_lossy(&crudo);
    leer_estado_spij(texto.split_once("\r\n\r\n")?.1)
}

/// Puerto del conector del SPIJ que la persona tenga abierto por su cuenta (su app propia lo anota al arrancar).
fn puerto_spij_ajeno() -> Option<u16> {
    let home = std::env::var("USERPROFILE").or_else(|_| std::env::var("HOME")).ok()?;
    let crudo = std::fs::read_to_string(Path::new(&home).join(".spij-mcp").join("ui-state.json")).ok()?;
    let d: serde_json::Value = serde_json::from_str(&crudo).ok()?;
    u16::try_from(d.get("port")?.as_u64()?).ok()
}

/// Si la app se cierra de golpe, el conector se apaga solo en vez de quedar suelto con la dirección tomada.
fn guardian_node(app: u32) -> String {
    format!("data:text/javascript,setInterval(()=>{{try{{process.kill({app},0)}}catch(e){{if(e.code==='ESRCH')process.exit(0)}}}},2000).unref()")
}

/// El puerto preferido o, si otro programa lo ocupa, uno libre.
fn puerto_disponible(preferido: u16) -> u16 {
    if TcpListener::bind(("127.0.0.1", preferido)).is_ok() {
        return preferido;
    }
    TcpListener::bind(("127.0.0.1", 0)).and_then(|l| l.local_addr()).map(|a| a.port()).unwrap_or(preferido)
}

#[derive(Debug, Clone, Serialize)]
pub struct StorageInfo {
    pub offline_graph_enabled: bool,
    pub effective_mode: String, // "ondemand" | "offline"
    pub db_path: String,
    pub db_exists: bool,
    pub db_bytes: u64,
    pub cache_bytes: u64,
    pub cache_files: usize,
}

fn cache_dir_for(cfg: &DesktopConfig) -> PathBuf {
    let db = Path::new(&cfg.db_path);
    db.parent()
        .filter(|p| !p.as_os_str().is_empty())
        .map(|p| p.join("web_cache"))
        .unwrap_or_else(|| app_data_dir().join("web_cache"))
}

fn dir_stats(dir: &Path) -> (u64, usize) {
    let mut bytes = 0u64;
    let mut files = 0usize;
    if let Ok(entries) = std::fs::read_dir(dir) {
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                let (b, f) = dir_stats(&path);
                bytes += b;
                files += f;
            } else if let Ok(meta) = entry.metadata() {
                bytes += meta.len();
                files += 1;
            }
        }
    }
    (bytes, files)
}

#[derive(Debug, Clone, Serialize)]
pub struct ServiceSnapshot {
    pub id: String,
    pub name: String,
    pub description: String,
    pub status: String, // "stopped" | "starting" | "running" | "error"
    pub local_url: String,
    pub public_url: Option<String>,
    pub pid: Option<u32>,
    pub last_error: Option<String>,
    pub available: bool,
    /// Lo abrió otra app: aquí se usa, pero no se apaga.
    pub externo: bool,
    pub detalle: String,
    pub suscriptor: bool,
}

struct ManagedService {
    id: String,
    name: String,
    description: String,
    status: String,
    local_url: String,
    public_url: Option<String>,
    last_error: Option<String>,
    child: Option<Child>,
    /// Puerto real, que puede no ser el preferido si estaba ocupado.
    puerto: Option<u16>,
    logs: VecDeque<String>,
}

impl ManagedService {
    fn new(id: &str, name: &str, description: &str, local_url: String) -> Self {
        Self {
            id: id.to_string(),
            name: name.to_string(),
            description: description.to_string(),
            status: "stopped".to_string(),
            local_url,
            public_url: None,
            last_error: None,
            child: None,
            puerto: None,
            logs: VecDeque::with_capacity(MAX_LOG_LINES),
        }
    }

    fn push_log(&mut self, line: String) {
        if self.logs.len() >= MAX_LOG_LINES {
            self.logs.pop_front();
        }
        // Detectar URL fija del relay automáticamente en los logs
        if let Some(url) = extract_relay_url(&line) {
            self.public_url = Some(url);
        }
        if line.contains("estado=conectado") || line.contains("IusGraph Viewer activo") || line.contains("Uvicorn running") || line.contains("URL fija") {
            if self.status == "starting" {
                self.status = "running".to_string();
            }
        }
        self.logs.push_back(line);
    }

    fn refresh_exit_state(&mut self) {
        if let Some(child) = self.child.as_mut() {
            match child.try_wait() {
                Ok(Some(code)) => {
                    let msg = format!("[supervisor] Proceso finalizado con código {code}");
                    self.push_log(msg.clone());
                    self.status = if code.success() { "stopped".to_string() } else { "error".to_string() };
                    if !code.success() {
                        self.last_error = Some(msg);
                    }
                    self.child = None;
                }
                Ok(None) => {}
                Err(e) => {
                    self.last_error = Some(format!("Error monitoreando proceso: {e}"));
                }
            }
        }
    }
}

fn extract_relay_url(line: &str) -> Option<String> {
    for token in line.split_whitespace() {
        let cleaned = token
            .trim_matches(|c: char| matches!(c, '"' | '\'' | ',' | ';' | ')' | '(' | '[' | ']'))
            .trim_start_matches("url=");
        if (cleaned.starts_with("https://") || cleaned.starts_with("http://"))
            && cleaned.contains("/u/")
            && cleaned.ends_with("/mcp")
        {
            return Some(cleaned.to_string());
        }
    }
    None
}

#[derive(Clone)]
pub struct ServiceManager {
    inner: Arc<Mutex<HashMap<String, ManagedService>>>,
    config: Arc<Mutex<DesktopConfig>>,
}

impl ServiceManager {
    pub fn new(cfg: DesktopConfig) -> Self {
        let mut map = HashMap::new();
        map.insert(
            "viewer".to_string(),
            ManagedService::new(
                "viewer",
                "IusGraph Visor",
                "Visor interactivo de grafos (funciona bajo demanda por defecto; el modo offline completo es opcional en Ajustes).",
                format!("http://127.0.0.1:{}", cfg.viewer_port),
            ),
        );
        map.insert(
            "iusgraph_mcp".to_string(),
            ManagedService::new(
                "iusgraph_mcp",
                "IusGraph MCP",
                "Servidor MCP local (requiere descargar el grafo offline en Ajustes). Para Claude web, ChatGPT o Gemini usa el servidor global sin descargas.",
                format!("http://127.0.0.1:{}/mcp", cfg.iusgraph_mcp_port),
            ),
        );
        map.insert(
            "spij_mcp".to_string(),
            ManagedService::new(
                "spij_mcp",
                "SPIJ MCP",
                "Conector local del SPIJ (usa tu propia IP, cuenta suscriptora y carpeta Descargas/SPIJ).",
                format!("http://127.0.0.1:{}/mcp", cfg.spij_mcp_port),
            ),
        );

        Self {
            inner: Arc::new(Mutex::new(map)),
            config: Arc::new(Mutex::new(cfg)),
        }
    }

    pub fn get_config(&self) -> DesktopConfig {
        self.config.lock().unwrap().clone()
    }

    pub fn update_config(&self, cfg: DesktopConfig) {
        let mut guard = self.config.lock().unwrap();
        *guard = cfg.clone();
        drop(guard);

        let mut services = self.inner.lock().unwrap();
        if let Some(s) = services.get_mut("viewer") {
            s.local_url = format!("http://127.0.0.1:{}", cfg.viewer_port);
        }
        if let Some(s) = services.get_mut("iusgraph_mcp") {
            s.local_url = format!("http://127.0.0.1:{}/mcp", cfg.iusgraph_mcp_port);
        }
        if let Some(s) = services.get_mut("spij_mcp") {
            s.local_url = format!("http://127.0.0.1:{}/mcp", cfg.spij_mcp_port);
        }
    }

    /// Si la carpeta del SPIJ falta o se borró, vuelve a buscarla: así aparece apenas se instala, sin reiniciar la app.
    fn config_con_spij(&self) -> DesktopConfig {
        let mut guard = self.config.lock().unwrap();
        if !tiene_spij(&guard.spij_dir) {
            guard.spij_dir = detect_spij_dir(Path::new(&guard.workspace_dir));
        }
        guard.clone()
    }

    /// (estado, si es de otra app). Pregunta por la red local, así que nunca se llama con los servicios bloqueados.
    fn estado_spij(&self) -> (Option<EstadoSpij>, bool) {
        let propio = self.inner.lock().unwrap().get("spij_mcp").and_then(|s| s.child.as_ref().and(s.puerto));
        match propio {
            Some(p) => (preguntar_estado_spij(p), false),
            None => (puerto_spij_ajeno().and_then(preguntar_estado_spij), true),
        }
    }

    pub fn snapshots(&self) -> Vec<ServiceSnapshot> {
        let cfg = self.config_con_spij();
        let (spij, ajeno) = self.estado_spij();
        let mut services = self.inner.lock().unwrap();
        let order = ["viewer", "iusgraph_mcp", "spij_mcp"];
        let mut out = Vec::new();
        for id in order {
            if let Some(s) = services.get_mut(id) {
                s.refresh_exit_state();
                let available = match id {
                    "spij_mcp" => tiene_spij(&cfg.spij_dir),
                    _ => true,
                };
                let spij = spij.as_ref().filter(|_| id == "spij_mcp");
                // Entre la pregunta y este momento pudo encenderse el propio: entonces lo ajeno ya no cuenta
                let externo = spij.is_some() && ajeno && s.child.is_none();
                if let (Some(e), Some(_)) = (spij, s.child.as_ref()) {
                    s.status = if e.conectado { "running" } else { "starting" }.to_string();
                    s.public_url = Some(e.url.clone());
                }
                out.push(ServiceSnapshot {
                    id: s.id.clone(),
                    name: s.name.clone(),
                    description: s.description.clone(),
                    status: match spij {
                        Some(e) if externo => if e.conectado { "running" } else { "starting" }.to_string(),
                        _ => s.status.clone(),
                    },
                    local_url: s.local_url.clone(),
                    public_url: spij.map(|e| e.url.clone()).or_else(|| s.public_url.clone()),
                    pid: s.child.as_ref().map(|c| c.id()),
                    last_error: s.last_error.clone(),
                    available: available || externo,
                    externo,
                    detalle: spij.map(|e| e.detalle.clone()).unwrap_or_default(),
                    suscriptor: spij.is_some_and(|e| e.suscriptor),
                });
            }
        }
        out
    }

    pub fn get_logs(&self, service_id: &str) -> Vec<String> {
        let mut services = self.inner.lock().unwrap();
        if let Some(s) = services.get_mut(service_id) {
            s.refresh_exit_state();
            return s.logs.iter().cloned().collect();
        }
        Vec::new()
    }

    pub fn clear_logs(&self, service_id: &str) {
        let mut services = self.inner.lock().unwrap();
        if let Some(s) = services.get_mut(service_id) {
            s.logs.clear();
        }
    }

    fn build_engine_command(&self, cfg: &DesktopConfig, args: &[&str]) -> Command {
        let work_dir = if Path::new(&cfg.workspace_dir).exists() {
            Path::new(&cfg.workspace_dir).to_path_buf()
        } else {
            let data = app_data_dir();
            let _ = std::fs::create_dir_all(&data);
            data
        };

        if let Some(sidecar) = detect_sidecar_path() {
            let mut c = Command::new(sidecar);
            c.current_dir(&work_dir)
                .env("PYTHONUNBUFFERED", "1")
                .env("IUSGRAPH_PADRE", std::process::id().to_string())
                .env("PYTHONIOENCODING", "utf-8")
                .args(args);
            c
        } else {
            let mut c = Command::new(&cfg.python_path);
            c.current_dir(&work_dir)
                .env("PYTHONUNBUFFERED", "1")
                .env("IUSGRAPH_PADRE", std::process::id().to_string())
                .env("PYTHONIOENCODING", "utf-8");
            if matches!(args.first(), Some(&"sync-db") | Some(&"instalar-spij")) {
                let ep = work_dir.join("desktop").join("sidecar").join("entrypoint.py");
                c.arg(ep).args(args);
            } else {
                c.args(["-m", "iusgraph.cli"]).args(args);
            }
            c
        }
    }

    pub fn has_local_db(&self) -> bool {
        let cfg = self.get_config();
        match std::fs::metadata(Path::new(&cfg.db_path)) {
            Ok(meta) => meta.len() >= 4096,
            Err(_) => false,
        }
    }

    pub fn storage_info(&self) -> StorageInfo {
        let cfg = self.get_config();
        let db = Path::new(&cfg.db_path);
        let db_bytes = std::fs::metadata(db).map(|m| m.len()).unwrap_or(0);
        let db_exists = db_bytes >= 4096;
        let cache_dir = cache_dir_for(&cfg);
        let (cache_bytes, cache_files) = dir_stats(&cache_dir);
        let effective_mode = if cfg.offline_graph_enabled && db_exists {
            "offline".to_string()
        } else {
            "ondemand".to_string()
        };
        StorageInfo {
            offline_graph_enabled: cfg.offline_graph_enabled,
            effective_mode,
            db_path: cfg.db_path.clone(),
            db_exists,
            db_bytes,
            cache_bytes,
            cache_files,
        }
    }

    pub fn clear_local_data(&self, remove_db: bool, remove_cache: bool) -> Result<String, String> {
        let mut cfg = self.get_config();
        let db = Path::new(&cfg.db_path).to_path_buf();
        let cache_dir = cache_dir_for(&cfg);

        let _ = self.stop_service("viewer");
        if remove_db {
            let _ = self.stop_service("iusgraph_mcp");
        }

        let mut partes: Vec<String> = Vec::new();
        if remove_cache && cache_dir.exists() {
            std::fs::remove_dir_all(&cache_dir)
                .map_err(|e| format!("No se pudo limpiar caché local: {e}"))?;
            partes.push("caché bajo demanda limpiado".to_string());
        }
        if remove_db {
            if db.exists() {
                std::fs::remove_file(&db)
                    .map_err(|e| format!("No se pudo eliminar iusgraph.db: {e}"))?;
                let etag = db.with_extension("etag");
                let _ = std::fs::remove_file(etag);
                partes.push("grafo offline eliminado (modo bajo demanda activo)".to_string());
            }
            if cfg.offline_graph_enabled {
                cfg.offline_graph_enabled = false;
                let _ = save_config(&cfg);
                self.update_config(cfg);
            }
        }

        let _ = self.start_service("viewer");
        if partes.is_empty() {
            Ok("No había archivos locales por limpiar.".to_string())
        } else {
            Ok(format!("Listo: {}.", partes.join(" y ")))
        }
    }

    pub fn start_service(&self, service_id: &str) -> Result<ServiceSnapshot, String> {
        // Detener si ya estaba corriendo
        self.stop_service(service_id)?;

        if service_id == "spij_mcp" && puerto_spij_ajeno().and_then(preguntar_estado_spij).is_some() {
            // Ya está encendido desde su propia app: dos a la vez se pelearían por la misma dirección
            return self.snapshots().into_iter().find(|s| s.id == service_id).ok_or_else(|| "Servicio no encontrado".to_string());
        }

        let cfg = self.config_con_spij();
        let puerto_spij = puerto_disponible(cfg.spij_mcp_port);
        let viewer_port = cfg.viewer_port.to_string();
        let mcp_port = cfg.iusgraph_mcp_port.to_string();
        let cache_dir_str = cache_dir_for(&cfg).to_string_lossy().to_string();
        let use_offline_viewer = cfg.offline_graph_enabled && self.has_local_db();
        let mut cmd = match service_id {
            "viewer" => {
                if use_offline_viewer {
                    self.build_engine_command(
                        &cfg,
                        &[
                            "ui",
                            "--db",
                            &cfg.db_path,
                            "--host",
                            "127.0.0.1",
                            "--port",
                            &viewer_port,
                            "--no-browser",
                        ],
                    )
                } else {
                    self.build_engine_command(
                        &cfg,
                        &[
                            "ui",
                            "--on-demand",
                            "--cache-dir",
                            &cache_dir_str,
                            "--host",
                            "127.0.0.1",
                            "--port",
                            &viewer_port,
                            "--no-browser",
                        ],
                    )
                }
            }
            "iusgraph_mcp" => {
                if !self.has_local_db() {
                    return Err("El MCP local requiere descargar primero el grafo completo en Ajustes → Modo de datos del grafo (o usa el servidor MCP global sin descargas).".to_string());
                }
                let args: Vec<&str> = vec![
                    "mcp",
                    "--db",
                    &cfg.db_path,
                    "--transport",
                    "streamable-http",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    &mcp_port,
                ];
                // Sin relay: para clientes web se usa el servidor global (GLOBAL_MCP_URL).
                let mut c = self.build_engine_command(&cfg, &args);
                // Lo que el usuario aprueba se envía como propuesta (pull request) al repo vía el buzón del servidor global.
                c.env("IUSGRAPH_ESCRITURA", "propuestas");
                c.env("IUSGRAPH_BUZON_URL", crate::config::BUZON_PROPUESTAS_URL);
                if !cfg.bcn_api_key.trim().is_empty() {
                    c.env("IUSGRAPH_BCN_API_KEY", cfg.bcn_api_key.trim());
                }
                c
            }
            "spij_mcp" => {
                if !tiene_spij(&cfg.spij_dir) {
                    return Err("El SPIJ todavía no está instalado. Actívalo en «Conectar mi IA».".to_string());
                }
                let mut c = Command::new(crate::config::resolve_spij_node(&cfg));
                // El panel del conector, sin ventana: reintenta solo si no hay internet y no toca el portapapeles
                c.current_dir(&cfg.spij_dir)
                    .args(["--import", &guardian_node(std::process::id())])
                    .arg(Path::new(&cfg.spij_dir).join("src").join("server.js"))
                    .args(["--port", &puerto_spij.to_string(), "--host", "127.0.0.1"]);
                if !cfg.spij_relay_url.trim().is_empty() {
                    c.args(["--ui", "--minimized", "--relay", cfg.spij_relay_url.trim()]);
                } else {
                    c.arg("--http");
                }
                #[cfg(all(unix, not(target_os = "macos")))]
                crate::entorno_del_sistema(&mut c);
                if !cfg.spij_usuario.trim().is_empty() {
                    c.env("SPIJ_USUARIO", cfg.spij_usuario.trim());
                }
                if !cfg.spij_clave.trim().is_empty() {
                    c.env("SPIJ_CLAVE", cfg.spij_clave.trim());
                }
                c
            }
            _ => return Err(format!("Servicio desconocido: {service_id}")),
        };

        cmd.stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(target_os = "windows")]
        {
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        #[cfg(unix)]
        {
            cmd.process_group(0);
        }

        let mut child = cmd.spawn().map_err(|e| format!("No se pudo iniciar {service_id}: {e}"))?;
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        {
            let mut services = self.inner.lock().unwrap();
            if let Some(s) = services.get_mut(service_id) {
                s.child = Some(child);
                s.status = "running".to_string();
                if service_id == "spij_mcp" {
                    s.puerto = Some(puerto_spij);
                    s.local_url = format!("http://127.0.0.1:{puerto_spij}/mcp");
                    if !cfg.spij_relay_url.trim().is_empty() {
                        s.status = "starting".to_string(); // encendido es cuando ya se puede usar desde la IA
                    }
                }
                s.last_error = None;
                s.public_url = None;
                s.push_log(format!("[supervisor] Iniciando {}...", s.name));
            }
        }

        if let Some(out) = stdout {
            let map_clone = Arc::clone(&self.inner);
            let sid = service_id.to_string();
            thread::spawn(move || {
                let reader = BufReader::new(out);
                for line in reader.lines().map_while(Result::ok) {
                    if let Ok(mut guard) = map_clone.lock() {
                        if let Some(s) = guard.get_mut(&sid) {
                            s.push_log(line);
                        }
                    }
                }
            });
        }

        if let Some(err) = stderr {
            let map_clone = Arc::clone(&self.inner);
            let sid = service_id.to_string();
            thread::spawn(move || {
                let reader = BufReader::new(err);
                for line in reader.lines().map_while(Result::ok) {
                    if let Ok(mut guard) = map_clone.lock() {
                        if let Some(s) = guard.get_mut(&sid) {
                            s.push_log(line);
                        }
                    }
                }
            });
        }

        self.snapshots()
            .into_iter()
            .find(|s| s.id == service_id)
            .ok_or_else(|| "Servicio no encontrado".to_string())
    }

    pub fn stop_service(&self, service_id: &str) -> Result<(), String> {
        let mut services = self.inner.lock().unwrap();
        if let Some(s) = services.get_mut(service_id) {
            if let Some(mut child) = s.child.take() {
                kill_process_tree(&mut child);
                s.push_log("[supervisor] Servicio detenido.".to_string());
            }
            s.status = "stopped".to_string();
            s.public_url = None;
        }
        Ok(())
    }

    /// Instala o pone al día el conector del SPIJ y lo enciende. El avance queda en sus registros («PROGRESO 40»).
    pub fn activar_spij(&self) -> Result<ServiceSnapshot, String> {
        let cfg = self.config_con_spij();
        let propio = spij_propio_dir();
        // Una copia que puso la persona (su instalador, su carpeta) se usa tal cual
        if !tiene_spij(&cfg.spij_dir) || Path::new(&cfg.spij_dir) == propio {
            self.stop_service("spij_mcp")?;
            if let Err(motivo) = self.instalar_spij(&cfg, &propio) {
                // Sin internet, lo que ya estaba instalado sigue sirviendo
                if !tiene_spij(&propio.to_string_lossy()) {
                    return Err(motivo);
                }
            }
        }
        self.start_service("spij_mcp")
    }

    fn instalar_spij(&self, cfg: &DesktopConfig, destino: &Path) -> Result<(), String> {
        let mut cmd = self.build_engine_command(cfg, &["instalar-spij", "--dest", &destino.to_string_lossy()]);
        cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
        #[cfg(target_os = "windows")]
        cmd.creation_flags(CREATE_NO_WINDOW);
        let mut child = cmd.spawn().map_err(|e| format!("No se pudo iniciar la instalación: {e}"))?;
        let mut motivo = String::new();
        if let Some(out) = child.stdout.take() {
            for linea in BufReader::new(out).lines().map_while(Result::ok) {
                if let Some(m) = linea.strip_prefix("MOTIVO: ") {
                    motivo = m.to_string();
                }
                if let Some(s) = self.inner.lock().unwrap().get_mut("spij_mcp") {
                    s.push_log(linea);
                }
            }
        }
        let bien = child.wait().map(|c| c.success()).unwrap_or(false);
        if bien {
            Ok(())
        } else if motivo.is_empty() {
            Err("La instalación se interrumpió. Vuelve a intentarlo.".to_string())
        } else {
            Err(motivo)
        }
    }

    pub fn stop_all(&self) {
        let ids: Vec<String> = {
            let services = self.inner.lock().unwrap();
            services.keys().cloned().collect()
        };
        for id in ids {
            let _ = self.stop_service(&id);
        }
    }

    pub fn sync_hf_db(&self) -> Result<String, String> {
        let cfg = self.get_config();
        let mut cmd = self.build_engine_command(&cfg, &["sync-db", "--dest", &cfg.db_path]);
        #[cfg(target_os = "windows")]
        {
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        let output = cmd.output().map_err(|e| format!("Error ejecutando sync HF: {e}"))?;
        let text = format!(
            "{}{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        if output.status.success() {
            let mut updated_cfg = cfg;
            if !updated_cfg.offline_graph_enabled {
                updated_cfg.offline_graph_enabled = true;
                let _ = save_config(&updated_cfg);
                self.update_config(updated_cfg);
            }
            Ok(text.trim().to_string())
        } else {
            Err(text.trim().to_string())
        }
    }

    pub fn sync_hf_db_if_changed(&self) -> Result<bool, String> {
        let cfg = self.get_config();
        let mut cmd = self.build_engine_command(&cfg, &["sync-db", "--dest", &cfg.db_path, "--if-changed"]);
        #[cfg(target_os = "windows")]
        {
            cmd.creation_flags(CREATE_NO_WINDOW);
        }
        let output = cmd.output().map_err(|e| format!("Error verificando actualización HF: {e}"))?;
        let text = format!(
            "{}{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        if !output.status.success() {
            return Err(text.trim().to_string());
        }
        let updated = text.contains("ACTUALIZADA:");
        if updated {
            let mut services = self.inner.lock().unwrap();
            if let Some(s) = services.get_mut("viewer") {
                s.push_log(format!("[auto-sync] {}", text.trim()));
            }
        }
        Ok(updated)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn el_estado_del_spij_se_lee_de_su_panel() {
        let e = leer_estado_spij(r#"{"ok":true,"modo":"suscriptor","urlMcp":"https://x.pe/u/abc/mcp","relayEstado":"conectado","relayDetalle":""}"#).unwrap();
        assert!(e.conectado && e.suscriptor);
        assert_eq!(e.url, "https://x.pe/u/abc/mcp");
        assert!(!leer_estado_spij(r#"{"urlMcp":"https://x.pe/u/abc/mcp","relayEstado":"reconectando"}"#).unwrap().conectado);
    }

    #[test]
    fn otro_programa_en_el_puerto_no_pasa_por_el_spij() {
        assert_eq!(leer_estado_spij(r#"{"ok":true}"#), None);
        assert_eq!(leer_estado_spij("<html></html>"), None);
    }

    #[test]
    fn con_el_puerto_ocupado_se_usa_otro() {
        let ocupado = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let p = ocupado.local_addr().unwrap().port();
        assert_ne!(puerto_disponible(p), p);
    }
}
