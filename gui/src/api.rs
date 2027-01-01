//! Cliente HTTP del backend de Fedorautil (servidor local `fedorautil web`) y
//! gestión del proceso del servidor cuando la GUI lo arranca por su cuenta.
//!
//! Todo el bloqueo (ureq, lectura de stdout del hijo) se hace en hilos aparte
//! desde la capa de la GUI; este módulo es síncrono y fácil de probar.

// Los structs reflejan el JSON del backend; algunos campos se conservan para
// documentar el contrato aunque la GUI todavía no los pinte.
#![allow(dead_code)]

use serde::Deserialize;
use serde_json::json;
use std::fmt;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

fn default_true() -> bool {
    true
}

// ------------------------------------------------------------------ modelos
// Reflejo (parcial) del JSON que sirve `GET /api/state`. Serde ignora campos
// desconocidos, así que el backend puede crecer sin romper la GUI.

#[derive(Debug, Clone, Deserialize, Default)]
pub struct Distro {
    #[serde(default)]
    pub os_name: String,
    #[serde(default)]
    pub version_id: String,
    #[serde(default)]
    pub variant_id: String,
    #[serde(default)]
    pub desktop: String,
    #[serde(default)]
    pub desktop_label: String,
    #[serde(default)]
    pub supported: bool,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub is_atomic: bool,
    #[serde(default)]
    pub dnf: Option<String>,
    #[serde(default)]
    pub has_flatpak: bool,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct AppItem {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub package: String,
    #[serde(default)]
    pub requires: Vec<String>,
    #[serde(default)]
    pub desktops: Vec<String>,
    #[serde(default)]
    pub risk: String,
    #[serde(default)]
    pub installed: bool,
    #[serde(default)]
    pub installed_dnf: bool,
    #[serde(default)]
    pub dnf_package: String,
    #[serde(default)]
    pub dnf_ok: bool,
    #[serde(default)]
    pub dnf_requires: Vec<String>,
    #[serde(default = "default_true")]
    pub desktop_ok: bool,
    #[serde(default)]
    pub impact: Vec<String>,
    #[serde(default)]
    pub detect_error: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct TweakItem {
    pub id: String,
    pub title: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub section: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub desktops: Vec<String>,
    #[serde(default)]
    pub root: bool,
    #[serde(default)]
    pub risk: String,
    #[serde(default)]
    pub requires: Vec<String>,
    #[serde(default)]
    pub relogin: bool,
    #[serde(default)]
    pub reboot: bool,
    #[serde(default = "default_true")]
    pub revertible: bool,
    #[serde(default)]
    pub revert_hint: String,
    #[serde(default)]
    pub impact: Vec<String>,
    #[serde(default)]
    pub applied: bool,
    #[serde(default = "default_true")]
    pub available: bool,
    #[serde(default)]
    pub detect_error: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct Preset {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub apps: Vec<String>,
    #[serde(default)]
    pub tweak_ids: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct Labels {
    #[serde(default)]
    pub categories: std::collections::HashMap<String, String>,
    #[serde(default)]
    pub desktops: std::collections::HashMap<String, String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct HistoryRecord {
    #[serde(default)]
    pub job_id: String,
    #[serde(default)]
    pub ts: String,
    #[serde(default)]
    pub action: String,
    #[serde(default)]
    pub ids: Vec<String>,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct CleanupInfo {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub summary: String,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct StateResponse {
    #[serde(default)]
    pub version: String,
    #[serde(default)]
    pub distro: Distro,
    #[serde(default)]
    pub apps: Vec<AppItem>,
    #[serde(default)]
    pub tweaks: Vec<TweakItem>,
    #[serde(default)]
    pub presets: Vec<Preset>,
    #[serde(default)]
    pub labels: Labels,
    #[serde(default)]
    pub impact_labels: std::collections::HashMap<String, String>,
    #[serde(default)]
    pub history: Vec<HistoryRecord>,
    #[serde(default)]
    pub can_undo: bool,
    #[serde(default)]
    pub cleanup: Option<CleanupInfo>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct Step {
    #[serde(default)]
    pub op: String,
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub detail: String,
    #[serde(default)]
    pub root: bool,
    #[serde(default)]
    pub skip: bool,
    #[serde(default)]
    pub skip_reason: String,
    #[serde(default)]
    pub risk: String,
    #[serde(default)]
    pub relogin: bool,
    #[serde(default)]
    pub reboot: bool,
    #[serde(default)]
    pub impact: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct Plan {
    #[serde(default)]
    pub action: String,
    #[serde(default)]
    pub ids: Vec<String>,
    #[serde(default)]
    pub steps: Vec<Step>,
    #[serde(default)]
    pub warnings: Vec<String>,
    #[serde(default)]
    pub notes: Vec<String>,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub pending_count: usize,
    #[serde(default)]
    pub needs_root: bool,
    #[serde(default)]
    pub relogin: bool,
    #[serde(default)]
    pub reboot: bool,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct RecordStep {
    #[serde(default)]
    pub op: String,
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
pub struct JobRecord {
    #[serde(default)]
    pub job_id: String,
    #[serde(default)]
    pub action: String,
    #[serde(default)]
    pub ids: Vec<String>,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub error_kind: Option<String>,
    #[serde(default)]
    pub steps: Vec<RecordStep>,
    #[serde(default)]
    pub relogin: bool,
    #[serde(default)]
    pub reboot: bool,
    #[serde(default)]
    pub log_file: Option<String>,
}

/// Evento SSE de `/api/jobs/<id>/events` (JSONL con `type` como discriminante).
#[derive(Debug, Clone, Deserialize, Default)]
pub struct JobEvent {
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default)]
    pub message: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub ok: Option<bool>,
    #[serde(default)]
    pub record: Option<JobRecord>,
}

impl JobEvent {
    pub fn is_terminal(&self) -> bool {
        self.kind == "finished"
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ApiError {
    pub message: String,
    pub kind: String,
    pub status: u16,
}

impl ApiError {
    pub fn internal(message: String) -> Self {
        Self { message, kind: "internal".into(), status: 0 }
    }

    pub fn connection(message: String) -> Self {
        Self { message, kind: "connection".into(), status: 0 }
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.message)
    }
}

#[derive(Debug, Deserialize)]
struct ErrorBody {
    #[serde(default)]
    error: String,
    #[serde(default)]
    kind: String,
}

/// Convierte una respuesta de error del backend en `ApiError`.
pub fn parse_api_error(status: u16, body: &str) -> ApiError {
    match serde_json::from_str::<ErrorBody>(body) {
        Ok(parsed) if !parsed.error.is_empty() => ApiError {
            message: parsed.error,
            kind: if parsed.kind.is_empty() { "error".into() } else { parsed.kind },
            status,
        },
        _ => ApiError { message: format!("Error HTTP {status} del backend."), kind: "error".into(), status },
    }
}

// ------------------------------------------------------------- backend hijo

#[derive(Clone)]
pub struct BackendInfo {
    pub base: String,
    pub cookie: String,
    pub child: Option<Arc<Mutex<Child>>>,
}

impl fmt::Debug for BackendInfo {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("BackendInfo")
            .field("base", &self.base)
            .field("has_child", &self.child.is_some())
            .finish()
    }
}

/// Backend conectado. Si la GUI arrancó el servidor, lo mata al destruirse.
pub struct Backend {
    pub base: String,
    pub cookie: String,
    child: Option<Arc<Mutex<Child>>>,
}

impl Backend {
    pub fn from_info(info: BackendInfo) -> Self {
        Self { base: info.base, cookie: info.cookie, child: info.child }
    }
}

impl Drop for Backend {
    fn drop(&mut self) {
        if let Some(child) = self.child.as_ref() {
            if let Ok(mut child) = child.lock() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

/// Busca la raíz de un checkout de Fedorautil en el cwd o junto al ejecutable.
/// No se usa `CARGO_MANIFEST_DIR`: en un binario descargado de CI apunta a la
/// ruta del runner que lo compiló y no existe en la máquina del usuario.
fn find_repo_root() -> Option<PathBuf> {
    let mut starts: Vec<PathBuf> = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        starts.push(cwd);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            starts.push(dir.to_path_buf());
        }
    }
    for start in starts {
        for dir in start.ancestors() {
            if dir.join("pyproject.toml").is_file()
                && dir.join("fedorautil").join("__main__.py").is_file()
            {
                return Some(dir.to_path_buf());
            }
        }
    }
    None
}

fn backend_candidates() -> Vec<(String, Vec<String>, Option<PathBuf>)> {
    if let Ok(custom) = std::env::var("FEDORAUTIL_BACKEND") {
        let parts: Vec<String> = custom.split_whitespace().map(str::to_string).collect();
        if let Some((program, rest)) = parts.split_first() {
            return vec![(program.clone(), rest.to_vec(), None)];
        }
    }
    let web_args = ["web", "--no-browser", "--port", "0", "--no-shutdown"];
    let repo_root = find_repo_root();
    vec![
        ("fedorautil".to_string(), web_args.iter().map(|s| s.to_string()).collect(), None),
        (
            "python3".to_string(),
            std::iter::once("-m".to_string())
                .chain(std::iter::once("fedorautil".to_string()))
                .chain(web_args.iter().map(|s| s.to_string()))
                .collect(),
            repo_root,
        ),
    ]
}

/// Busca una URL `http://...?token=...` en una línea de la salida del backend.
pub fn extract_url(line: &str) -> Option<String> {
    let start = line.find("http://")?;
    let rest = &line[start..];
    let end = rest.find(char::is_whitespace).unwrap_or(rest.len());
    let url = rest[..end].trim_end_matches(['.', ',', ')']);
    if url.contains("token=") {
        Some(url.to_string())
    } else {
        None
    }
}

/// Arranca `fedorautil web --no-browser --port 0 --no-shutdown` y devuelve la URL
/// con token que imprime en stdout (y el proceso hijo para poder pararlo).
pub fn spawn_backend() -> Result<(String, Child), String> {
    let mut last_error = String::from("no se encontró ningún comando de backend");
    for (program, args, cwd) in backend_candidates() {
        let mut command = Command::new(&program);
        command
            .args(&args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());
        if let Some(dir) = &cwd {
            command.current_dir(dir);
        }
        let mut child = match command.spawn() {
            Ok(child) => child,
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
                last_error = format!("«{program}» no está en PATH");
                continue;
            }
            Err(err) => {
                last_error = format!("no se pudo ejecutar «{program}»: {err}");
                continue;
            }
        };
        let Some(stdout) = child.stdout.take() else {
            let _ = child.kill();
            last_error = "el backend no expone stdout".into();
            continue;
        };
        let (tx, rx) = mpsc::channel::<String>();
        let program_name = program.clone();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();
            loop {
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) => break,
                    Ok(_) => {
                        if tx.send(line.clone()).is_err() {
                            // Nadie escucha ya: drenar el resto para no bloquear al hijo.
                            let mut sink = String::new();
                            while reader.read_line(&mut sink).map(|n| n > 0).unwrap_or(false) {
                                sink.clear();
                            }
                            break;
                        }
                    }
                    Err(err) => {
                        eprintln!(
                            "fedorautil-gui: no se pudo leer la salida de «{program_name}»: {err}"
                        );
                        break;
                    }
                }
            }
        });
        let deadline = Instant::now() + Duration::from_secs(25);
        let mut url: Option<String> = None;
        loop {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                break;
            }
            match rx.recv_timeout(remaining) {
                Ok(line) => {
                    if let Some(found) = extract_url(&line) {
                        url = Some(found);
                        break;
                    }
                }
                Err(RecvTimeoutError::Timeout) => break,
                Err(RecvTimeoutError::Disconnected) => break,
            }
        }
        if let Some(url) = url {
            drop(rx);
            return Ok((url, child));
        }
        drop(rx);
        let _ = child.kill();
        let _ = child.wait();
        last_error = format!(
            "«{program}» terminó sin imprimir la URL del servidor (¿fedorautil instalado? ¿ejecutado como root?)"
        );
    }
    Err(format!(
        "No se pudo iniciar el backend de Fedorautil: {last_error}. \
         Instala Fedorautil o ejecuta la GUI desde la raíz del repositorio."
    ))
}

// ----------------------------------------------------------- URL y cliente

/// Extrae `(base, token)` de `http://127.0.0.1:PUERTO/?token=...`.
pub fn parse_backend_url(url: &str) -> Result<(String, String), String> {
    let url = url.trim();
    let (base, query) = url
        .split_once('?')
        .ok_or_else(|| "La URL del backend debe incluir ?token=…".to_string())?;
    let base = base.trim_end_matches('/').to_string();
    let local = base.starts_with("http://127.0.0.1:") || base.starts_with("http://localhost:");
    if !local {
        return Err("La URL del backend debe apuntar a http://127.0.0.1:PUERTO o http://localhost:PUERTO.".into());
    }
    let token = query
        .split('&')
        .find_map(|pair| pair.strip_prefix("token="))
        .filter(|value| !value.is_empty())
        .ok_or_else(|| "La URL del backend no contiene el token.".to_string())?;
    if token.chars().any(char::is_whitespace) {
        return Err("Token de backend inválido.".into());
    }
    Ok((base, token.to_string()))
}

fn agent(timeout: Option<Duration>) -> ureq::Agent {
    let mut builder = ureq::Agent::config_builder()
        .http_status_as_error(false)
        .max_redirects(0);
    if let Some(timeout) = timeout {
        builder = builder.timeout_global(Some(timeout));
    }
    builder.build().into()
}

fn json_body(response: &mut ureq::http::Response<ureq::Body>) -> String {
    response.body_mut().read_to_string().unwrap_or_default()
}

/// Obtiene la cookie `fau_session` canjeando el token de la URL.
pub fn login(base: &str, token: &str) -> Result<String, String> {
    let agent = agent(Some(Duration::from_secs(20)));
    let url = format!("{base}/?token={token}");
    let mut response = agent
        .get(&url)
        .call()
        .map_err(|err| format!("No se pudo conectar con el backend: {err}"))?;
    let status = response.status().as_u16();
    if status == 200 {
        // El servidor redirige siempre tras canjear el token; un 200 aquí
        // significa que la URL no era la esperada.
        return Err("El backend no devolvió la cookie de sesión (¿URL sin token?).".into());
    }
    if status != 302 && status != 303 && status != 307 {
        let body = json_body(&mut response);
        let err = parse_api_error(status, &body);
        return Err(format!("No se pudo iniciar sesión en el backend: {}", err.message));
    }
    let header = response
        .headers()
        .get("set-cookie")
        .and_then(|value| value.to_str().ok())
        .unwrap_or("");
    let cookie = header.split(';').next().unwrap_or("").trim().to_string();
    if !cookie.starts_with("fau_session=") || cookie.len() <= "fau_session=".len() {
        return Err("El backend no devolvió una cookie de sesión válida.".into());
    }
    Ok(cookie)
}

pub fn connect(url: Option<String>) -> Result<BackendInfo, String> {
    let (url, child) = match url {
        Some(url) => (url, None),
        None => {
            let (url, child) = spawn_backend()?;
            (url, Some(Arc::new(Mutex::new(child))))
        }
    };
    let (base, token) = parse_backend_url(&url)?;
    let cookie = match login(&base, &token) {
        Ok(cookie) => cookie,
        Err(err) => {
            if let Some(child) = child {
                if let Ok(mut child) = child.lock() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
            return Err(err);
        }
    };
    Ok(BackendInfo { base, cookie, child })
}

/// `GET /api/state` (puede tardar: el backend ejecuta detecciones del sistema).
pub fn fetch_state(base: &str, cookie: &str) -> Result<StateResponse, String> {
    let agent = agent(Some(Duration::from_secs(90)));
    let mut response = agent
        .get(&format!("{base}/api/state"))
        .header("Cookie", cookie)
        .call()
        .map_err(|err| format!("No se pudo conectar con el backend: {err}"))?;
    let status = response.status().as_u16();
    let body = json_body(&mut response);
    if status != 200 {
        return Err(parse_api_error(status, &body).message);
    }
    serde_json::from_str(&body).map_err(|err| format!("Respuesta inesperada de /api/state: {err}"))
}

fn post_json(
    base: &str,
    cookie: &str,
    path: &str,
    body: &serde_json::Value,
) -> Result<(u16, String), String> {
    let agent = agent(Some(Duration::from_secs(90)));
    let mut response = agent
        .post(&format!("{base}{path}"))
        .header("Cookie", cookie)
        .header("X-FAU", "1")
        .header("Content-Type", "application/json")
        .send_json(body)
        .map_err(|err| format!("No se pudo conectar con el backend: {err}"))?;
    let status = response.status().as_u16();
    let text = json_body(&mut response);
    Ok((status, text))
}

/// `POST /api/plan`: calcula el plan sin ejecutar nada.
pub fn post_plan(
    base: &str,
    cookie: &str,
    action: &str,
    ids: &[String],
    source: &str,
) -> Result<Plan, ApiError> {
    let (status, text) = post_json(
        base,
        cookie,
        "/api/plan",
        &json!({ "action": action, "ids": ids, "source": source }),
    )
    .map_err(ApiError::connection)?;
    if status == 200 {
        serde_json::from_str(&text).map_err(|err| ApiError::internal(format!("Plan inválido del backend: {err}")))
    } else {
        Err(parse_api_error(status, &text))
    }
}

#[derive(Debug, Clone)]
pub enum JobStart {
    Noop(Plan),
    Started { job_id: String, plan: Plan },
}

#[derive(Debug, Deserialize)]
struct JobStartRaw {
    #[serde(default)]
    job_id: Option<String>,
    #[serde(default)]
    noop: bool,
    #[serde(default)]
    plan: Option<Plan>,
}

/// `POST /api/jobs`: arranca el trabajo en el backend y devuelve su id.
pub fn start_job(
    base: &str,
    cookie: &str,
    action: &str,
    ids: &[String],
    source: &str,
) -> Result<JobStart, ApiError> {
    let (status, text) = post_json(
        base,
        cookie,
        "/api/jobs",
        &json!({ "action": action, "ids": ids, "source": source }),
    )
    .map_err(ApiError::connection)?;
    if status == 202 || status == 200 {
        let raw: JobStartRaw = serde_json::from_str(&text)
            .map_err(|err| ApiError::internal(format!("Respuesta inválida de /api/jobs: {err}")))?;
        let plan = raw.plan.unwrap_or_default();
        if raw.noop {
            Ok(JobStart::Noop(plan))
        } else if let Some(job_id) = raw.job_id {
            Ok(JobStart::Started { job_id, plan })
        } else {
            Err(ApiError::internal("El backend no devolvió job_id.".into()))
        }
    } else {
        Err(parse_api_error(status, &text))
    }
}

/// Parsea una línea SSE (`data: {...}`) en un `JobEvent`.
pub fn parse_sse_line(line: &str) -> Option<JobEvent> {
    let data = line.strip_prefix("data:")?;
    let data = data.strip_prefix(' ').unwrap_or(data).trim();
    if data.is_empty() {
        return None;
    }
    serde_json::from_str(data).ok()
}

/// Lee `/api/jobs/<id>/events` en bloque (la conexión se cierra al terminar el
/// trabajo). Llama a `on_event` por cada evento; si devuelve `false` o el evento
/// es terminal, deja de leer.
pub fn read_job_events(
    base: &str,
    cookie: &str,
    job_id: &str,
    mut on_event: impl FnMut(JobEvent) -> bool,
) -> Result<(), String> {
    let agent = agent(None);
    let url = format!("{base}/api/jobs/{job_id}/events");
    let mut response = agent
        .get(&url)
        .header("Cookie", cookie)
        .call()
        .map_err(|err| format!("Se perdió la conexión con el backend: {err}"))?;
    let status = response.status().as_u16();
    if status != 200 {
        let body = json_body(&mut response);
        return Err(parse_api_error(status, &body).message);
    }
    let mut reader = BufReader::new(response.body_mut().as_reader());
    let mut buffer = Vec::new();
    let mut saw_terminal = false;
    loop {
        buffer.clear();
        let read = reader
            .read_until(b'\n', &mut buffer)
            .map_err(|err| format!("Error leyendo eventos del trabajo: {err}"))?;
        if read == 0 {
            break;
        }
        let line = String::from_utf8_lossy(&buffer);
        let line = line.trim_end_matches(['\r', '\n']);
        if let Some(event) = parse_sse_line(line) {
            let terminal = event.is_terminal();
            saw_terminal = saw_terminal || terminal;
            let keep_going = on_event(event);
            if terminal || !keep_going {
                break;
            }
        }
    }
    if !saw_terminal {
        return Err("La conexión con el trabajo terminó antes de recibir «finished».".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parsea_url_del_backend() {
        let (base, token) = parse_backend_url("  http://127.0.0.1:43123/?token=abc_DEF-123  ").unwrap();
        assert_eq!(base, "http://127.0.0.1:43123");
        assert_eq!(token, "abc_DEF-123");
        let (base, token) = parse_backend_url("http://localhost:8080?token=xyz&otra=1").unwrap();
        assert_eq!(base, "http://localhost:8080");
        assert_eq!(token, "xyz");
    }

    #[test]
    fn rechaza_urls_invalidas() {
        assert!(parse_backend_url("http://127.0.0.1:8080/").is_err());
        assert!(parse_backend_url("http://example.com:8080/?token=x").is_err());
        assert!(parse_backend_url("https://127.0.0.1:8080/?token=x").is_err());
        assert!(parse_backend_url("http://127.0.0.1:8080/?token=").is_err());
        assert!(parse_backend_url("http://127.0.0.1:8080/?token=a b").is_err());
    }

    #[test]
    fn extrae_url_de_la_salida_del_servidor() {
        let line = "  http://127.0.0.1:39281/?token=Zx9-_abc\n";
        assert_eq!(extract_url(line).unwrap(), "http://127.0.0.1:39281/?token=Zx9-_abc");
        assert!(extract_url("Fedorautil web está listo.").is_none());
        assert!(extract_url("  http://127.0.0.1:1234/").is_none());
        assert_eq!(
            extract_url("abre http://127.0.0.1:1/?token=t.").unwrap(),
            "http://127.0.0.1:1/?token=t"
        );
    }

    #[test]
    fn parsea_lineas_sse() {
        let line = r#"data: {"type":"step_started","title":"Instalar Firefox","op":"app.install","id":"firefox"}"#;
        let event = parse_sse_line(line).unwrap();
        assert_eq!(event.kind, "step_started");
        assert_eq!(event.title, "Instalar Firefox");
        assert!(!event.is_terminal());
        assert!(parse_sse_line(": ping").is_none());
        assert!(parse_sse_line("data: no-json").is_none());
        assert!(parse_sse_line("").is_none());

        let finished = r#"data:{"type":"finished","ok":true,"record":{"job_id":"j1","action":"cleanup","ids":[],"status":"ok","error":null,"steps":[{"op":"maintenance.cleanup","id":"cleanup","title":"Limpieza","ok":true}],"relogin":false,"reboot":false,"log_file":"/tmp/x.log"}}"#;
        let event = parse_sse_line(finished).unwrap();
        assert!(event.is_terminal());
        assert_eq!(event.ok, Some(true));
        let record = event.record.unwrap();
        assert_eq!(record.status, "ok");
        assert_eq!(record.steps[0].id, "cleanup");
        assert_eq!(record.log_file.as_deref(), Some("/tmp/x.log"));
    }

    #[test]
    fn parsea_errores_de_la_api() {
        let err = parse_api_error(400, r#"{"error":"Tweak desconocido","kind":"plan"}"#);
        assert_eq!(err.message, "Tweak desconocido");
        assert_eq!(err.kind, "plan");
        assert_eq!(err.status, 400);
        let err = parse_api_error(502, "texto plano");
        assert_eq!(err.kind, "error");
        assert!(err.message.contains("502"));
    }

    #[test]
    fn deserializa_estado_minimo_y_completo() {
        let minimal: StateResponse = serde_json::from_str("{}").unwrap();
        assert_eq!(minimal.version, "");
        assert!(minimal.apps.is_empty());
        assert!(minimal.distro.supported == false);

        let json = r#"{
            "version": "0.1.0",
            "distro": {"os_name":"Fedora Linux 44","version_id":"44","variant_id":"KDE","desktop":"kde",
                       "desktop_label":"KDE Plasma","supported":true,"reason":"","is_atomic":false,
                       "dnf":"dnf5","has_flatpak":true},
            "apps": [{"id":"firefox","name":"Firefox","summary":"Navegador","category":"internet",
                      "source":"flatpak","package":"org.mozilla.firefox","requires":["feature.flathub"],
                      "desktops":[],"copr":"","risk":"low","installed":false,"desktop_ok":true,
                      "impact":["packages"]}],
            "tweaks": [{"id":"kde.baloo","title":"Desactivar Baloo","summary":"x","section":"tweaks",
                        "category":"rendimiento","desktops":["kde"],"root":false,"risk":"low","requires":[],
                        "relogin":false,"reboot":false,"revertible":true,"revert_hint":"","impact":["desktop"],
                        "applied":false,"available":true}],
            "presets": [{"id":"gaming","name":"Gaming","summary":"juegos","apps":["steam"],
                         "features":[],"tweaks":[],"tweaks_by_desktop":{},"tweak_ids":["systemd.wait-online"]}],
            "labels": {"categories":{"internet":"Internet"},"desktops":{"kde":"KDE Plasma"}},
            "impact_labels": {"packages":"Paquetes"},
            "history": [{"job_id":"j1","ts":"2026-01-01T00:00:00+00:00","action":"cleanup","ids":[],
                         "status":"ok","error":null}],
            "can_undo": true,
            "cleanup": {"id":"cleanup","title":"Limpieza del sistema","summary":"Limpia caché"}
        }"#;
        let state: StateResponse = serde_json::from_str(json).unwrap();
        assert_eq!(state.distro.dnf.as_deref(), Some("dnf5"));
        assert_eq!(state.apps[0].requires, vec!["feature.flathub"]);
        assert!(!state.tweaks[0].root);
        assert_eq!(state.presets[0].tweak_ids, vec!["systemd.wait-online"]);
        assert_eq!(state.cleanup.unwrap().title, "Limpieza del sistema");
        assert!(state.can_undo);
    }

    #[test]
    fn plan_y_job_start_se_deserializan() {
        let plan_json = r#"{"action":"install","ids":["firefox"],
            "steps":[{"op":"tweak.apply","id":"feature.flathub","title":"Habilitar Flathub","detail":"x",
                      "root":true,"skip":false,"skip_reason":"","risk":"low","category":"repositorios",
                      "relogin":false,"reboot":false,"requires":[],"impact":["packages","repos"]},
                     {"op":"app.install","id":"firefox","title":"Instalar Firefox","detail":"flatpak install ...",
                      "root":true,"skip":false,"skip_reason":"","risk":"low","category":"internet",
                      "relogin":false,"reboot":false,"requires":["feature.flathub"],"impact":["packages"]}],
            "warnings":[],"notes":[],"pending_count":2,"needs_root":true,"relogin":false,"reboot":false}"#;
        let plan: Plan = serde_json::from_str(plan_json).unwrap();
        assert_eq!(plan.pending_count, 2);
        assert!(plan.needs_root);
        assert_eq!(plan.steps[1].id, "firefox");

        let raw: JobStartRaw = serde_json::from_str(r#"{"job_id":"20260101-abc","plan":{}}"#).unwrap();
        assert!(!raw.noop);
        assert_eq!(raw.job_id.as_deref(), Some("20260101-abc"));
    }
}
