//! Fedorautil GUI: cliente de escritorio en Rust + iced (modo oscuro) para el
//! motor de Fedorautil.
//!
//! Uso:
//!   fedorautil-gui                     arranca el backend (`fedorautil web`) y abre la GUI
//!   fedorautil-gui --url URL?token=…   usa un `fedorautil web --no-shutdown` ya abierto
//!   fedorautil-gui --check [--url …]   prueba de humo sin ventana (conecta, lee estado y plan)

mod api;
mod app;
mod icons;
mod theme;

use std::process::exit;

const USAGE: &str = "\
fedorautil-gui — GUI en Rust + iced (modo oscuro) para Fedorautil

USO:
    fedorautil-gui [OPCIONES]

OPCIONES:
    --url URL        Conecta a un backend ya iniciado:
                     http://127.0.0.1:PUERTO/?token=…
                     (si se omite, la GUI arranca `fedorautil web --no-browser --no-shutdown`)
    --check          Modo sin ventana: conecta, lee /api/state y calcula un plan de prueba
    -h, --help       Muestra esta ayuda

VARIABLES DE ENTORNO:
    FEDORAUTIL_BACKEND   Comando alternativo para arrancar el backend
                         (por defecto: `fedorautil web --no-browser --port 0 --no-shutdown`,
                          con `python3 -m fedorautil …` como alternativa para el checkout)
";

#[derive(Debug, Clone)]
struct Cli {
    url: Option<String>,
    check: bool,
}

fn parse_args<I>(args: I) -> Result<Cli, String>
where
    I: IntoIterator<Item = String>,
{
    let mut url = None;
    let mut check = false;
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--url" => {
                let value = args.next().ok_or_else(|| "--url necesita un valor".to_string())?;
                url = Some(value);
            }
            "--check" => check = true,
            "-h" | "--help" => {
                println!("{USAGE}");
                exit(0);
            }
            other => return Err(format!("Argumento desconocido: {other}")),
        }
    }
    Ok(Cli { url, check })
}

fn main() -> iced::Result {
    let cli = match parse_args(std::env::args().skip(1)) {
        Ok(cli) => cli,
        Err(err) => {
            eprintln!("Error: {err}\n\n{USAGE}");
            exit(2);
        }
    };

    if cli.check {
        match run_check(cli.url) {
            Ok(()) => exit(0),
            Err(err) => {
                eprintln!("check falló: {err}");
                exit(1);
            }
        }
    }

    app::run(cli.url)
}

/// Prueba de humo sin ventana: usa exactamente el mismo cliente HTTP que la GUI.
fn run_check(url: Option<String>) -> Result<(), String> {
    let info = api::connect(url)?;
    let backend = api::Backend::from_info(info);
    let state = api::fetch_state(&backend.base, &backend.cookie)?;
    let features = state.tweaks.iter().filter(|t| t.section == "features").count();
    let tweaks = state.tweaks.iter().filter(|t| t.section == "tweaks").count();
    println!(
        "Fedorautil {} · {} · {} (soporte: {})",
        state.version,
        state.distro.os_name,
        state.distro.desktop_label,
        if state.distro.supported { "sí" } else { "no" }
    );
    println!(
        "apps: {} · features: {} · tweaks: {} · presets: {} · puede deshacer: {}",
        state.apps.len(),
        features,
        tweaks,
        state.presets.len(),
        state.can_undo
    );
    let ids = vec!["firefox".to_string()];
    let plan = api::post_plan(&backend.base, &backend.cookie, "install", &ids, "auto")
        .map_err(|err| err.message)?;
    let steps: Vec<&str> = plan.steps.iter().map(|step| step.id.as_str()).collect();
    println!(
        "plan «install firefox»: {} paso(s) pendiente(s) · {}",
        plan.pending_count,
        steps.join(" → ")
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parsea_argumentos() {
        let cli = parse_args(["--url".to_string(), "http://127.0.0.1:1/?token=x".to_string()]).unwrap();
        assert_eq!(cli.url.as_deref(), Some("http://127.0.0.1:1/?token=x"));
        assert!(!cli.check);
        let cli = parse_args(["--check".to_string()]).unwrap();
        assert!(cli.check);
        assert!(cli.url.is_none());
        assert!(parse_args(["--url".to_string()]).is_err());
        assert!(parse_args(["--nope".to_string()]).is_err());
    }
}
