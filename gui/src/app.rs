//! Aplicación iced de Fedorautil (modo oscuro).
//!
//! La GUI es un cliente del backend local de Fedorautil (`fedorautil web`):
//! todo el trabajo real (catálogo, planes, helper root, backups) sigue en el
//! motor Python. Aquí solo se pinta el estado, se pide el plan, se confirma y
//! se muestra el log en vivo por SSE.

use crate::api::{
    self, ApiError, AppItem, Backend, BackendInfo, JobEvent, JobRecord, JobStart, Plan, Preset,
    StateResponse, Step, TweakItem,
};
use crate::icons::{self, Icon};
use crate::theme;
use iced::alignment::{Horizontal, Vertical};
use iced::font::{Font, Weight};
use iced::keyboard::{self, Key};
use iced::widget::{
    button, column, container, horizontal_space, scrollable, text, text_input, Space,
};
use iced::{Border, Color, Element, Length, Subscription, Task};
use std::collections::BTreeSet;

// ------------------------------------------------------------------- modelo

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tab {
    Apps,
    Features,
    Tweaks,
    Settings,
}

impl Tab {
    pub const ALL: [Tab; 4] = [Tab::Apps, Tab::Features, Tab::Tweaks, Tab::Settings];

    pub fn label(self) -> &'static str {
        match self {
            Tab::Apps => "Instalar",
            Tab::Features => "Features",
            Tab::Tweaks => "Tweaks",
            Tab::Settings => "Ajustes",
        }
    }

    pub fn browser_index(self) -> Option<usize> {
        match self {
            Tab::Apps => Some(0),
            Tab::Features => Some(1),
            Tab::Tweaks => Some(2),
            Tab::Settings => None,
        }
    }

    /// Metáfora sencilla y consistente para cada pestaña.
    pub fn icon(self) -> Icon {
        match self {
            Tab::Apps => Icon::Download,
            Tab::Features => Icon::Cube,
            Tab::Tweaks => Icon::Sliders,
            Tab::Settings => Icon::Gear,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum LogKind {
    Step,
    Output,
    Cmd,
    Ok,
    Err,
}

#[derive(Debug, Clone)]
struct LogLine {
    kind: LogKind,
    text: String,
}

#[derive(Debug)]
enum Dialog {
    Confirm {
        action: String,
        ids: Vec<String>,
        plan: Plan,
    },
    Job {
        job_id: Option<String>,
        plan: Plan,
        action: String,
        status: String,
        started: usize,
        total: usize,
        logs: Vec<LogLine>,
    },
    Result(JobRecord),
    Message {
        title: String,
        body: String,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Phase {
    Connecting,
    Ready,
    Failed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Shortcut {
    Search,
    Up,
    Down,
    Activate,
    Apply,
    Method,
    Undo,
    Tab(usize),
}

#[derive(Debug, Clone)]
pub enum Message {
    Connected(Result<BackendInfo, String>),
    RetryConnect,
    StateLoaded(Result<StateResponse, String>),
    ReloadPressed,
    TabSelected(Tab),
    SearchChanged(usize, String),
    InstallMethod(String),
    ItemClicked(usize, String),
    ApplyPressed,
    UndoPressed,
    PresetApply(String),
    Maintenance(String),
    Shortcut(Shortcut),
    PlanReady {
        action: String,
        ids: Vec<String>,
        result: Result<Plan, ApiError>,
    },
    ConfirmCancel,
    ConfirmAccept,
    JobStart(Result<JobStart, ApiError>),
    JobEvent(JobEvent),
    JobStreamError(String),
    DialogClose,
    Escape,
}

#[derive(Debug)]
struct JobStreamItem {
    event: Option<JobEvent>,
    error: Option<String>,
}

// ---------------------------------------------------------- estado de la app

pub struct App {
    url: Option<String>,
    phase: Phase,
    failure: String,
    backend: Option<Backend>,
    state: Option<StateResponse>,
    tab: Tab,
    install_source: String,
    search: [String; 3],
    selected: [BTreeSet<String>; 3],
    highlight: [Option<String>; 3],
    busy: bool,
    reloading: bool,
    notice: Option<String>,
    dialog: Option<Dialog>,
}

impl App {
    fn boot(url: Option<String>) -> (Self, Task<Message>) {
        let app = App {
            url: url.clone(),
            phase: Phase::Connecting,
            failure: String::new(),
            backend: None,
            state: None,
            tab: Tab::Apps,
            install_source: "auto".into(),
            search: Default::default(),
            selected: Default::default(),
            highlight: Default::default(),
            busy: false,
            reloading: false,
            notice: None,
            dialog: None,
        };
        (app, task_connect(url))
    }

    pub fn theme(&self) -> iced::Theme {
        theme::dark_theme()
    }

    // ------------------------------------------------------------ tareas async
    fn backend_parts(&self) -> Option<(String, String)> {
        self.backend.as_ref().map(|b| (b.base.clone(), b.cookie.clone()))
    }

    fn supported(&self) -> bool {
        self.state.as_ref().map(|s| s.distro.supported).unwrap_or(false)
    }

    fn reload(&mut self) -> Task<Message> {
        if self.busy || self.reloading {
            return Task::none();
        }
        let Some((base, cookie)) = self.backend_parts() else {
            return Task::none();
        };
        self.reloading = true;
        task_load_state(base, cookie)
    }

    fn start_plan_request(&mut self, action: &str, ids: Vec<String>, source: String) -> Task<Message> {
        if self.busy {
            return Task::none();
        }
        if !self.supported() {
            let reason = self
                .state
                .as_ref()
                .map(|s| s.distro.reason.clone())
                .filter(|r| !r.is_empty())
                .unwrap_or_else(|| "Sistema no soportado.".to_string());
            self.dialog = Some(Dialog::Message { title: "Sistema no soportado".into(), body: reason });
            return Task::none();
        }
        let Some((base, cookie)) = self.backend_parts() else {
            return Task::none();
        };
        self.busy = true;
        self.notice = None;
        self.dialog = None;
        task_plan(base, cookie, action.to_string(), ids, source)
    }

    // ---------------------------------------------------------------- update
    pub fn update(&mut self, message: Message) -> Task<Message> {
        match message {
            Message::Connected(Ok(info)) => {
                let backend = Backend::from_info(info);
                let (base, cookie) = (backend.base.clone(), backend.cookie.clone());
                self.backend = Some(backend);
                self.phase = Phase::Ready;
                self.reloading = true;
                self.failure.clear();
                task_load_state(base, cookie)
            }
            Message::Connected(Err(err)) => {
                self.phase = Phase::Failed;
                self.failure = err;
                Task::none()
            }
            Message::RetryConnect => {
                self.phase = Phase::Connecting;
                self.failure.clear();
                task_connect(self.url.clone())
            }
            Message::StateLoaded(Ok(state)) => {
                self.state = Some(state);
                self.phase = Phase::Ready;
                self.reloading = false;
                self.failure.clear();
                self.prune_selections();
                Task::none()
            }
            Message::StateLoaded(Err(err)) => {
                self.reloading = false;
                if self.state.is_some() {
                    self.dialog = Some(Dialog::Message {
                        title: "No se pudo recargar el estado".into(),
                        body: err,
                    });
                } else {
                    self.phase = Phase::Failed;
                    self.failure = err;
                }
                Task::none()
            }
            Message::ReloadPressed => self.reload(),
            Message::TabSelected(tab) => {
                if !self.busy {
                    self.tab = tab;
                    self.notice = None;
                }
                Task::none()
            }
            Message::SearchChanged(idx, value) => {
                if let Some(slot) = self.search.get_mut(idx) {
                    *slot = value;
                }
                self.notice = None;
                Task::none()
            }
            Message::InstallMethod(method) => {
                self.set_install_method(&method);
                Task::none()
            }
            Message::Shortcut(shortcut) => self.handle_shortcut(shortcut),
            Message::ItemClicked(idx, id) => {
                self.on_item_clicked(idx, &id);
                Task::none()
            }
            Message::ApplyPressed => self.on_apply_pressed(),
            Message::UndoPressed => self.start_plan_request("undo", Vec::new(), "auto".into()),
            Message::PresetApply(id) => self.start_plan_request("preset", vec![id], "auto".into()),
            Message::Maintenance(code) => match code.as_str() {
                "update:dnf" => self.start_plan_request("update", vec!["dnf".into()], "auto".into()),
                "update:flatpak" => self.start_plan_request("update", vec!["flatpak".into()], "auto".into()),
                "update:all" => self.start_plan_request("update", Vec::new(), "auto".into()),
                "cleanup" => self.start_plan_request("cleanup", Vec::new(), "auto".into()),
                _ => Task::none(),
            },
            Message::PlanReady { action, ids, result } => {
                self.busy = false;
                match result {
                    Ok(plan) => {
                        if plan.pending_count == 0 {
                            self.dialog = Some(Dialog::Message {
                                title: "Nada que hacer".into(),
                                body: noop_text(&plan),
                            });
                        } else {
                            self.dialog = Some(Dialog::Confirm { action, ids, plan });
                        }
                    }
                    Err(err) => {
                        self.dialog = Some(Dialog::Message {
                            title: "No se puede continuar".into(),
                            body: err.message,
                        });
                    }
                }
                Task::none()
            }
            Message::ConfirmCancel => {
                self.dialog = None;
                self.busy = false;
                Task::none()
            }
            Message::ConfirmAccept => self.on_confirm_accept(),
            Message::JobStart(result) => {
                match result {
                    Ok(JobStart::Started { job_id, plan }) => {
                        if let Some(Dialog::Job { job_id: slot, total, status, .. }) = self.dialog.as_mut() {
                            *slot = Some(job_id);
                            *total = plan.pending_count.max(1);
                            *status = "Conectando con el trabajo…".into();
                        } else {
                            self.dialog = Some(Dialog::Job {
                                job_id: Some(job_id),
                                total: plan.pending_count.max(1),
                                action: plan.action.clone(),
                                plan,
                                status: "Iniciando…".into(),
                                started: 0,
                                logs: Vec::new(),
                            });
                        }
                        Task::none()
                    }
                    Ok(JobStart::Noop(plan)) => {
                        self.busy = false;
                        self.dialog = Some(Dialog::Message {
                            title: "Nada que hacer".into(),
                            body: noop_text(&plan),
                        });
                        Task::none()
                    }
                    Err(err) => {
                        self.busy = false;
                        self.dialog = Some(Dialog::Message {
                            title: "No se pudo iniciar el trabajo".into(),
                            body: err.message,
                        });
                        Task::none()
                    }
                }
            }
            Message::JobEvent(event) => {
                let event_task = self.on_job_event(event);
                let snap: Task<Message> = iced::widget::scrollable::snap_to(
                    iced::widget::scrollable::Id::new("job-log"),
                    iced::widget::scrollable::RelativeOffset { x: 0.0, y: 1.0 },
                );
                Task::batch([event_task, snap])
            }
            Message::JobStreamError(err) => {
                self.busy = false;
                self.dialog = Some(Dialog::Message {
                    title: "Conexión perdida".into(),
                    body: format!("{err}\n\nPuedes revisar el resultado con «fedorautil history» en una terminal."),
                });
                self.reload()
            }
            Message::DialogClose => {
                if matches!(self.dialog, Some(Dialog::Message { .. }) | Some(Dialog::Result(_))) {
                    self.dialog = None;
                }
                self.notice = None;
                Task::none()
            }
            Message::Escape => {
                match &self.dialog {
                    Some(Dialog::Confirm { .. }) => {
                        self.dialog = None;
                        self.busy = false;
                    }
                    Some(Dialog::Message { .. }) | Some(Dialog::Result(_)) => {
                        self.dialog = None;
                    }
                    _ => {}
                }
                Task::none()
            }
        }
    }

    fn set_install_method(&mut self, method: &str) {
        if self.busy || (method != "auto" && method != "dnf") {
            return;
        }
        if self.install_source != method {
            self.install_source = method.to_string();
            self.prune_selections();
            self.notice = None;
        }
    }

    fn toggle_install_method(&mut self) {
        if self.busy || self.tab != Tab::Apps {
            return;
        }
        let next = if self.install_source == "dnf" { "auto" } else { "dnf" };
        self.set_install_method(next);
    }

    fn filtered_ids(&self, idx: usize) -> Vec<String> {
        let query = self.search[idx].trim().to_lowercase();
        let Some(state) = &self.state else {
            return Vec::new();
        };
        match idx {
            0 => state
                .apps
                .iter()
                .filter(|app| matches_query(&query, &app_haystack(app)))
                .map(|app| app.id.clone())
                .collect(),
            _ => {
                let section = if idx == 1 { "features" } else { "tweaks" };
                state
                    .tweaks
                    .iter()
                    .filter(|tweak| {
                        tweak.section == section && matches_query(&query, &tweak_haystack(tweak))
                    })
                    .map(|tweak| tweak.id.clone())
                    .collect()
            }
        }
    }

    fn move_highlight(&mut self, delta: i32) {
        let Some(idx) = self.tab.browser_index() else {
            return;
        };
        let ids = self.filtered_ids(idx);
        if ids.is_empty() {
            return;
        }
        let current = self.highlight[idx]
            .as_deref()
            .and_then(|id| ids.iter().position(|candidate| candidate == id));
        let next = match (current, delta >= 0) {
            (Some(i), true) => (i + 1).min(ids.len() - 1),
            (Some(i), false) => i.saturating_sub(1),
            (None, true) => 0,
            (None, false) => ids.len() - 1,
        };
        self.highlight[idx] = Some(ids[next].clone());
        self.notice = None;
    }

    fn handle_shortcut(&mut self, shortcut: Shortcut) -> Task<Message> {
        if self.dialog.is_some() {
            let confirm = matches!(self.dialog, Some(Dialog::Confirm { .. }));
            let closable = matches!(
                self.dialog,
                Some(Dialog::Result(_)) | Some(Dialog::Message { .. })
            );
            let activate = matches!(shortcut, Shortcut::Activate | Shortcut::Apply);
            if activate && confirm {
                return self.on_confirm_accept();
            }
            if activate && closable {
                self.dialog = None;
            }
            return Task::none();
        }
        if self.busy {
            return Task::none();
        }
        match shortcut {
            Shortcut::Search => {
                iced::widget::text_input::focus(iced::widget::text_input::Id::new("search"))
            }
            Shortcut::Up => {
                self.move_highlight(-1);
                Task::none()
            }
            Shortcut::Down => {
                self.move_highlight(1);
                Task::none()
            }
            Shortcut::Activate => {
                if let Some(idx) = self.tab.browser_index() {
                    let id = self.highlight[idx]
                        .clone()
                        .or_else(|| self.filtered_ids(idx).into_iter().next());
                    if let Some(id) = id {
                        self.on_item_clicked(idx, &id);
                    }
                }
                Task::none()
            }
            Shortcut::Apply => self.on_apply_pressed(),
            Shortcut::Method => {
                self.toggle_install_method();
                Task::none()
            }
            Shortcut::Undo => {
                if self.state.as_ref().map(|s| s.can_undo).unwrap_or(false) {
                    return self.start_plan_request("undo", Vec::new(), "auto".into());
                }
                Task::none()
            }
            Shortcut::Tab(index) => {
                if let Some(tab) = Tab::ALL.get(index).copied() {
                    self.tab = tab;
                    self.notice = None;
                }
                Task::none()
            }
        }
    }

    fn on_item_clicked(&mut self, idx: usize, id: &str) {
        if self.busy || idx > 2 {
            return;
        }
        let available = self
            .state
            .as_ref()
            .map(|state| match idx {
                0 => state
                    .apps
                    .iter()
                    .find(|a| a.id == id)
                    .map(|a| a.desktop_ok && (self.install_source != "dnf" || a.dnf_ok))
                    .unwrap_or(false),
                1 => state
                    .tweaks
                    .iter()
                    .find(|t| t.id == id && t.section == "features")
                    .map(|t| t.available)
                    .unwrap_or(false),
                _ => state
                    .tweaks
                    .iter()
                    .find(|t| t.id == id && t.section == "tweaks")
                    .map(|t| t.available)
                    .unwrap_or(false),
            })
            .unwrap_or(false);
        if !available {
            return;
        }
        self.highlight[idx] = Some(id.to_string());
        if !self.selected[idx].remove(id) {
            self.selected[idx].insert(id.to_string());
        }
        self.notice = None;
    }

    fn on_apply_pressed(&mut self) -> Task<Message> {
        if self.busy {
            return Task::none();
        }
        let Some(idx) = self.tab.browser_index() else {
            return Task::none();
        };
        let ids: Vec<String> = self.selected[idx].iter().cloned().collect();
        if ids.is_empty() {
            self.notice = Some("Marca al menos un elemento con un clic antes de aplicar.".into());
            return Task::none();
        }
        let action = if idx == 0 { "install" } else { "apply" };
        let source = if idx == 0 { self.install_source.clone() } else { "auto".into() };
        self.start_plan_request(action, ids, source)
    }

    fn on_confirm_accept(&mut self) -> Task<Message> {
        let Some(Dialog::Confirm { action, ids, plan }) = self.dialog.take() else {
            return Task::none();
        };
        let Some((base, cookie)) = self.backend_parts() else {
            self.busy = false;
            return Task::none();
        };
        let total = plan.pending_count.max(1);
        let source = if plan.source.is_empty() { "auto".to_string() } else { plan.source.clone() };
        self.dialog = Some(Dialog::Job {
            job_id: None,
            total,
            action: plan.action.clone(),
            plan,
            status: "Iniciando trabajo…".into(),
            started: 0,
            logs: Vec::new(),
        });
        self.busy = true;
        task_start_job(base, cookie, action, ids, source)
    }

    fn on_job_event(&mut self, event: JobEvent) -> Task<Message> {
        let mut finished_record: Option<JobRecord> = None;
        if let Some(Dialog::Job { status, started, total, logs, .. }) = self.dialog.as_mut() {
            match event.kind.as_str() {
                "step_started" => {
                    *started += 1;
                    *status = format!("Paso {} de {}: {}", *started, (*total).max(1), event.title);
                    logs.push(LogLine { kind: LogKind::Step, text: format!("→ {}", event.title) });
                }
                "log" => {
                    for line in event.message.lines() {
                        let kind = if line.starts_with("$ ") { LogKind::Cmd } else { LogKind::Output };
                        logs.push(LogLine { kind, text: line.to_string() });
                    }
                }
                "step_finished" => {
                    if event.ok.unwrap_or(false) {
                        logs.push(LogLine { kind: LogKind::Ok, text: "  ✓ listo".into() });
                    } else {
                        logs.push(LogLine {
                            kind: LogKind::Err,
                            text: format!("  ✗ {}", event.error.unwrap_or_else(|| "error".into())),
                        });
                    }
                    logs.push(LogLine { kind: LogKind::Output, text: String::new() });
                }
                "finished" => {
                    if event.ok.unwrap_or(false) {
                        *status = "Terminado.".into();
                    } else {
                        *status = "Terminado con errores.".into();
                    }
                    finished_record = Some(event.record.unwrap_or_else(|| JobRecord {
                        status: "failed".into(),
                        error: Some("El backend no devolvió el resultado del trabajo.".into()),
                        error_kind: Some("error".into()),
                        ..JobRecord::default()
                    }));
                }
                _ => {}
            }
        }
        if let Some(record) = finished_record {
            self.busy = false;
            for set in &mut self.selected {
                set.clear();
            }
            self.dialog = Some(Dialog::Result(record));
            if let Some((base, cookie)) = self.backend_parts() {
                self.reloading = true;
                return task_load_state(base, cookie);
            }
        }
        Task::none()
    }

    fn prune_selections(&mut self) {
        let Some(state) = &self.state else {
            return;
        };
        let valid_apps: BTreeSet<&str> = state
            .apps
            .iter()
            .filter(|a| a.desktop_ok && (self.install_source != "dnf" || a.dnf_ok))
            .map(|a| a.id.as_str())
            .collect();
        let valid_features: BTreeSet<&str> = state
            .tweaks
            .iter()
            .filter(|t| t.section == "features" && t.available)
            .map(|t| t.id.as_str())
            .collect();
        let valid_tweaks: BTreeSet<&str> = state
            .tweaks
            .iter()
            .filter(|t| t.section == "tweaks" && t.available)
            .map(|t| t.id.as_str())
            .collect();
        let valid = [valid_apps, valid_features, valid_tweaks];
        for idx in 0..3 {
            self.selected[idx].retain(|id| valid[idx].contains(id.as_str()));
            let keep = self.highlight[idx]
                .as_deref()
                .map(|id| valid[idx].contains(id))
                .unwrap_or(false);
            if !keep {
                self.highlight[idx] = None;
            }
        }
    }

    // ---------------------------------------------------------- suscripciones
    pub fn subscription(&self) -> Subscription<Message> {
        let mut subs: Vec<Subscription<Message>> = vec![keyboard::on_key_press(shortcut_key)];
        if let (Some(Dialog::Job { job_id: Some(job_id), .. }), Some(backend)) = (&self.dialog, &self.backend) {
            subs.push(job_subscription(
                backend.base.clone(),
                backend.cookie.clone(),
                job_id.clone(),
            ));
        }
        Subscription::batch(subs)
    }

    // -------------------------------------------------------------------- view
    pub fn view(&self) -> Element<'_, Message> {
        // Con un diálogo abierto se muestra solo el diálogo a pantalla completa
        // (sin apilarlo sobre la vista principal): en el renderer por CPU
        // (tiny-skia) las capas semitransparentes del stack dejaban artefactos
        // al pasar de un diálogo a otro.
        if self.phase == Phase::Ready && self.dialog.is_some() {
            return container(self.view_overlay())
                .width(Length::Fill)
                .height(Length::Fill)
                .style(theme::root)
                .into();
        }
        let content: Element<'_, Message> = match self.phase {
            Phase::Connecting => centered_message(
                "Iniciando Fedorautil…",
                "Arrancando el motor y detectando el sistema. La primera detección puede tardar unos segundos.",
            ),
            Phase::Failed => self.view_failed(),
            Phase::Ready => self.view_ready(),
        };
        container(content).width(Length::Fill).height(Length::Fill).style(theme::root).into()
    }

    fn view_failed(&self) -> Element<'_, Message> {
        let panel = container(
            column![
                iced::widget::row![
                    icon_tile(Icon::Warning, 22.0, 40.0, theme::DANGER, theme::DANGER_SOFT, 10.0),
                    text("No se pudo iniciar Fedorautil").size(20).color(theme::TEXT).font(bold_font()),
                ]
                .spacing(12)
                .align_y(Vertical::Center),
                text(&self.failure).size(14).color(theme::MUTED).width(Length::Fill),
                text("Comprueba que el motor esté instalado (`fedorautil --version`) o ejecuta la GUI desde la raíz del repositorio. También puedes pasar --url http://127.0.0.1:PUERTO/?token=… con un `fedorautil web --no-browser --no-shutdown` ya abierto.")
                    .size(13)
                    .color(theme::MUTED)
                    .width(Length::Fill),
                primary_btn_icon(Icon::Refresh, "Reintentar", Some(Message::RetryConnect)),
            ]
            .spacing(12),
        )
        .padding(24)
        .width(Length::Fixed(680.0))
        .style(theme::panel);
        container(panel).center(Length::Fill).into()
    }

    fn view_ready(&self) -> Element<'_, Message> {
        let mut content = column![self.view_header(), self.view_tabs()].spacing(0).width(Length::Fill).height(Length::Fill);
        if let Some(state) = &self.state {
            if !state.distro.supported {
                let banner = container(
                    iced::widget::row![
                        icons::icon(Icon::Warning, 16.0, theme::WARN),
                        text(format!(
                            "Sistema no soportado — {} Las acciones están deshabilitadas.",
                            state.distro.reason
                        ))
                        .size(13)
                        .color(theme::WARN)
                        .width(Length::Fill),
                    ]
                    .spacing(8)
                    .align_y(Vertical::Center),
                )
                .padding([8, 12])
                .width(Length::Fill)
                .style(theme::banner(theme::WARN_SOFT, theme::WARN, theme::WARN));
                content = content.push(container(banner).padding([12, 16]).width(Length::Fill));
            }
        }
        let body: Element<'_, Message> = match self.tab {
            Tab::Apps => self.view_browser(0),
            Tab::Features => self.view_browser(1),
            Tab::Tweaks => self.view_browser(2),
            Tab::Settings => self.view_settings(),
        };
        content = content.push(container(body).width(Length::Fill).height(Length::Fill));
        content = content.push(self.view_footer());
        content.into()
    }

    fn view_header(&self) -> Element<'_, Message> {
        let subtitle = match &self.state {
            Some(state) => format!("{}, {}", state.distro.os_name, state.distro.desktop_label),
            None => "Conectando con el motor…".to_string(),
        };
        let version = self.state.as_ref().map(|s| format!("v{}", s.version)).unwrap_or_default();
        let reload_enabled = !self.reloading && !self.busy && self.backend.is_some();
        let reload_label = if self.reloading { "Recargando…" } else { "Recargar" };
        let reload_color = if reload_enabled { theme::TEXT } else { theme::MUTED };
        let header = iced::widget::row![
            icons::app_mark(36.0),
            column![
                text("Fedorautil").size(18).color(theme::TEXT).font(bold_font()),
                text(subtitle).size(12).color(theme::MUTED),
            ]
            .spacing(2),
            horizontal_space(),
            text(version).size(12).color(theme::MUTED).font(Font::MONOSPACE),
            button(icons::icon_label(Icon::Refresh, reload_label, 16.0, reload_color, 13.0))
                .padding([8, 12])
                .style(theme::secondary_button)
                .on_press_maybe(reload_enabled.then_some(Message::ReloadPressed)),
        ]
        .spacing(12)
        .align_y(Vertical::Center)
        .padding([12, 16])
        .width(Length::Fill);
        column![container(header).width(Length::Fill).style(theme::bar), divider()].into()
    }

    fn view_tabs(&self) -> Element<'_, Message> {
        let mut tabs = iced::widget::row![].spacing(4).align_y(Vertical::Center).padding([8, 16]);
        for tab in Tab::ALL {
            let selected = self.tab == tab;
            let color = if selected { theme::ACCENT } else { theme::MUTED };
            let content = iced::widget::row![
                icons::icon(tab.icon(), 16.0, color),
                text(tab.label()).size(14).color(color).font(theme::medium_font()),
            ]
            .spacing(8)
            .align_y(Vertical::Center);
            let press = if self.busy || selected { None } else { Some(Message::TabSelected(tab)) };
            tabs = tabs.push(
                button(content)
                    .padding([8, 12])
                    .style(theme::tab_button(selected))
                    .on_press_maybe(press),
            );
        }
        column![container(tabs).width(Length::Fill).style(theme::bar), divider()].into()
    }

    // ------------------------------------------------------------- navegador
    fn view_browser(&self, idx: usize) -> Element<'_, Message> {
        let Some(state) = &self.state else {
            return centered_message("Cargando…", "Esperando el estado del sistema.");
        };
        let query = self.search[idx].trim().to_lowercase();
        let selected = &self.selected[idx];

        let mut rows: Vec<Element<'_, Message>> = Vec::new();
        let mut details: Option<Element<'_, Message>> = None;
        let shown: usize;
        let total: usize;

        match idx {
            0 => {
                let filtered: Vec<&AppItem> = state
                    .apps
                    .iter()
                    .filter(|app| matches_query(&query, &app_haystack(app)))
                    .collect();
                total = state.apps.len();
                shown = filtered.len();
                let hl = effective_highlight(self.highlight[idx].as_deref(), filtered.iter().map(|a| a.id.as_str()))
                    .map(str::to_string);
                for app in &filtered {
                    let is_hl = hl.as_deref() == Some(app.id.as_str());
                    rows.push(app_row(
                        state,
                        app,
                        selected.contains(&app.id),
                        is_hl,
                        &self.install_source,
                    ));
                }
                if let Some(hl_id) = &hl {
                    if let Some(app) = filtered.iter().find(|a| &a.id == hl_id) {
                        details = Some(app_details(state, app, &self.install_source));
                    }
                }
            }
            _ => {
                let section = if idx == 1 { "features" } else { "tweaks" };
                let all: Vec<&TweakItem> = state.tweaks.iter().filter(|t| t.section == section).collect();
                let filtered: Vec<&TweakItem> = all
                    .iter()
                    .copied()
                    .filter(|t| matches_query(&query, &tweak_haystack(t)))
                    .collect();
                total = all.len();
                shown = filtered.len();
                let hl = effective_highlight(self.highlight[idx].as_deref(), filtered.iter().map(|t| t.id.as_str()))
                    .map(str::to_string);
                for tweak in &filtered {
                    let is_hl = hl.as_deref() == Some(tweak.id.as_str());
                    rows.push(tweak_row(state, tweak, idx, selected.contains(&tweak.id), is_hl));
                }
                if let Some(hl_id) = &hl {
                    if let Some(tweak) = filtered.iter().find(|t| &t.id == hl_id) {
                        details = Some(tweak_details(state, tweak, idx));
                    }
                }
            }
        }

        let placeholder = match idx {
            0 => "Buscar aplicaciones…",
            1 => "Buscar features…",
            _ => "Buscar tweaks…",
        };
        let search = text_input(placeholder, &self.search[idx])
            .id(iced::widget::text_input::Id::new("search"))
            .on_input(move |value| Message::SearchChanged(idx, value))
            .on_submit(Message::Shortcut(Shortcut::Activate))
            .padding(8)
            .size(14)
            .width(Length::Fill)
            .style(theme::input);
        let count_label = text(format!("{shown} de {total}"))
            .size(12)
            .color(theme::MUTED)
            .font(Font::MONOSPACE);
        let toolbar = iced::widget::row![icons::icon(Icon::Search, 16.0, theme::MUTED), search, count_label]
            .spacing(8)
            .align_y(Vertical::Center)
            .width(Length::Fill);

        let list: Element<'_, Message> = if rows.is_empty() {
            container(
                iced::widget::row![
                    icons::icon(Icon::Search, 16.0, theme::MUTED),
                    text("Sin resultados").size(13).color(theme::MUTED),
                ]
                .spacing(8)
                .align_y(Vertical::Center),
            )
            .padding(12)
            .into()
        } else {
            scrollable(column(rows).spacing(4).width(Length::Fill)).height(Length::Fill).into()
        };

        let mut left_col = column![].spacing(8).width(Length::Fill).height(Length::Fill);
        if idx == 0 {
            left_col = left_col.push(method_switch(&self.install_source));
        }
        left_col = left_col.push(toolbar).push(Space::new(0, 4)).push(list);
        let left = container(left_col)
            .padding(16)
            .width(Length::FillPortion(3))
            .height(Length::Fill)
            .style(theme::panel);

        let details_element: Element<'_, Message> = details.unwrap_or_else(empty_details);
        let right = container(scrollable(container(details_element).padding(4).width(Length::Fill)).height(Length::Fill))
            .padding(16)
            .width(Length::FillPortion(2))
            .height(Length::Fill)
            .style(theme::panel);

        iced::widget::row![left, right]
            .spacing(16)
            .padding(16)
            .width(Length::Fill)
            .height(Length::Fill)
            .into()
    }

    // --------------------------------------------------------------- ajustes
    fn view_settings(&self) -> Element<'_, Message> {
        let Some(state) = &self.state else {
            return centered_message("Cargando…", "Esperando el estado del sistema.");
        };
        let distro = &state.distro;
        let supported = distro.supported;
        let enabled = !self.busy && supported;

        // Sistema
        let mut info = column![].spacing(8).width(Length::Fill);
        let info_rows: [(Icon, &str, String, Color); 8] = [
            (Icon::Info, "Versión", format!("Fedorautil {}", state.version), theme::TEXT),
            (Icon::Display, "Sistema", distro.os_name.clone(), theme::TEXT),
            (
                Icon::Cube,
                "Edición",
                if distro.variant_id.is_empty() { "—".into() } else { distro.variant_id.clone() },
                theme::TEXT,
            ),
            (Icon::Sidebar, "Escritorio", distro.desktop_label.clone(), theme::TEXT),
            (
                Icon::Cube,
                "DNF",
                distro.dnf.clone().unwrap_or_else(|| "no encontrado".into()),
                theme::TEXT,
            ),
            (
                Icon::Layers,
                "Flatpak",
                if distro.has_flatpak { "instalado".into() } else { "no instalado".into() },
                theme::TEXT,
            ),
            (Icon::Lock, "Atómica", if distro.is_atomic { "sí".into() } else { "no".into() }, theme::TEXT),
            (
                Icon::CheckCircle,
                "Soporte",
                if supported { "sí".into() } else { format!("no — {}", distro.reason) },
                if supported { theme::OK } else { theme::WARN },
            ),
        ];
        for (glyph, label, value, color) in info_rows {
            info = info.push(field_row(glyph, label, value, color));
        }
        let system_card = card(Icon::Display, "Sistema", info.into());

        // Presets
        let mut presets_col = column![].spacing(12).width(Length::Fill);
        if state.presets.is_empty() {
            presets_col = presets_col.push(text("No hay presets definidos").size(13).color(theme::MUTED));
        }
        for (index, preset) in state.presets.iter().enumerate() {
            if index > 0 {
                presets_col = presets_col.push(divider());
            }
            presets_col = presets_col.push(preset_box(preset, enabled));
        }
        let presets_card = card(Icon::Layers, "Presets", presets_col.into());

        // Mantenimiento
        let mut maint = column![].spacing(8).width(Length::Fill);
        let actions: [(Icon, &str, Option<Message>); 4] = [
            (
                Icon::Cube,
                "Actualizar paquetes del sistema (DNF)",
                enabled.then(|| Message::Maintenance("update:dnf".into())),
            ),
            (
                Icon::Layers,
                "Actualizar aplicaciones Flatpak",
                enabled.then(|| Message::Maintenance("update:flatpak".into())),
            ),
            (
                Icon::Refresh,
                "Actualizar todo (DNF + Flatpak)",
                enabled.then(|| Message::Maintenance("update:all".into())),
            ),
            (
                Icon::Trash,
                "Limpiar el sistema",
                enabled.then(|| Message::Maintenance("cleanup".into())),
            ),
        ];
        for (glyph, label, msg) in actions {
            maint = maint.push(action_button_icon(glyph, label, msg));
        }
        if let Some(cleanup) = &state.cleanup {
            if !cleanup.summary.is_empty() {
                maint = maint.push(
                    iced::widget::row![
                        icons::icon(Icon::Info, 14.0, theme::MUTED),
                        text(cleanup.summary.clone()).size(12).color(theme::MUTED).width(Length::Fill),
                    ]
                    .spacing(8),
                );
            }
        }
        if state.can_undo {
            maint = maint.push(action_button_icon(
                Icon::Undo,
                "Deshacer el último cambio",
                enabled.then_some(Message::UndoPressed),
            ));
        }
        let maintenance_card = card(Icon::Sliders, "Mantenimiento", maint.into());

        // Historial
        let mut history = column![].spacing(12).width(Length::Fill);
        if state.history.is_empty() {
            history = history.push(text("Sin trabajos en el historial").size(13).color(theme::MUTED));
        }
        for rec in state.history.iter().take(8) {
            let ok = rec.status == "ok";
            let mark = icons::icon(
                if ok { Icon::CheckCircle } else { Icon::XCircle },
                16.0,
                if ok { theme::OK } else { theme::DANGER },
            );
            let ids = if rec.ids.is_empty() { "—".to_string() } else { rec.ids.join(", ") };
            let mut entry = column![
                iced::widget::row![
                    mark,
                    text(format!("{}: {}", action_label(&rec.action), ids))
                        .size(13)
                        .color(theme::TEXT)
                        .width(Length::Fill),
                ]
                .spacing(8)
                .align_y(Vertical::Center),
                text(format!("{} ({})", rec.ts, rec.job_id))
                    .size(11)
                    .color(theme::MUTED)
                    .font(Font::MONOSPACE),
            ]
            .spacing(2)
            .width(Length::Fill);
            if let Some(err) = &rec.error {
                entry = entry.push(text(err.clone()).size(12).color(theme::DANGER).width(Length::Fill));
            }
            history = history.push(entry);
        }
        let history_card = card(Icon::List, "Historial reciente", history.into());

        let content = column![system_card, presets_card, maintenance_card, history_card]
            .spacing(16)
            .width(Length::Fill);
        scrollable(container(content).padding(16).width(Length::Fill))
            .height(Length::Fill)
            .width(Length::Fill)
            .into()
    }

    fn view_footer(&self) -> Element<'_, Message> {
        let supported = self.supported();
        let mut status = if let Some(notice) = &self.notice {
            notice.clone()
        } else if self.busy {
            "Trabajando…".to_string()
        } else if let Some(idx) = self.tab.browser_index() {
            let total = match (&self.state, idx) {
                (Some(state), 0) => state.apps.len(),
                (Some(state), 1) => state.tweaks.iter().filter(|t| t.section == "features").count(),
                (Some(state), _) => state.tweaks.iter().filter(|t| t.section == "tweaks").count(),
                _ => 0,
            };
            let method = if idx == 0 {
                if self.install_source == "dnf" {
                    "DNF confiable: "
                } else {
                    "Catálogo: "
                }
            } else {
                ""
            };
            format!(
                "{method}{} de {} seleccionados (/: buscar, Ctrl+Enter: aplicar)",
                self.selected[idx].len(),
                total
            )
        } else {
            "Elige un preset, una acción de mantenimiento o deshaz el último cambio".to_string()
        };
        if !supported && self.state.is_some() {
            status = format!(
                "Sistema no soportado: {}",
                self.state.as_ref().map(|s| s.distro.reason.clone()).unwrap_or_default()
            );
        }

        let mut right: Vec<Element<'_, Message>> = Vec::new();
        if self.state.as_ref().map(|s| s.can_undo).unwrap_or(false) {
            let msg = if self.busy || !supported { None } else { Some(Message::UndoPressed) };
            right.push(action_button_icon(Icon::Undo, "Deshacer último cambio", msg));
        }
        if let Some(idx) = self.tab.browser_index() {
            let enabled = !self.selected[idx].is_empty() && supported && !self.busy;
            let label = if idx == 0 {
                if self.install_source == "dnf" {
                    "Instalar con DNF"
                } else {
                    "Instalar seleccionados"
                }
            } else {
                "Aplicar seleccionados"
            };
            let glyph = if idx == 0 { Icon::Download } else { Icon::Check };
            let color = if enabled { theme::BG } else { theme::MUTED };
            right.push(
                button(
                    iced::widget::row![icons::icon(glyph, 16.0, color), text(label).size(14).color(color).font(theme::medium_font())]
                        .spacing(8)
                        .align_y(Vertical::Center),
                )
                .padding([8, 16])
                .style(theme::primary_button)
                .on_press_maybe(enabled.then_some(Message::ApplyPressed))
                .into(),
            );
        }

        let mut bar = iced::widget::row![text(status).size(12).color(theme::MUTED).width(Length::Fill)]
            .spacing(8)
            .align_y(Vertical::Center);
        for element in right {
            bar = bar.push(element);
        }
        column![
            divider(),
            container(bar.padding([12, 16]).width(Length::Fill))
                .width(Length::Fill)
                .style(theme::bar),
        ]
        .width(Length::Fill)
        .into()
    }

    // --------------------------------------------------------------- diálogos
    fn view_overlay(&self) -> Element<'_, Message> {
        let Some(dialog) = &self.dialog else {
            return Space::new(0, 0).into();
        };
        match dialog {
            Dialog::Confirm { action, plan, .. } => {
                let pending = plan.steps.iter().filter(|s| !s.skip).count();
                let skipped = plan.steps.len() - pending;
                let steps_label = if pending == 1 {
                    "1 paso a ejecutar".to_string()
                } else {
                    format!("{pending} pasos a ejecutar")
                };
                let omitted = if skipped > 0 {
                    format!(", {skipped} {}", if skipped == 1 { "omitido" } else { "omitidos" })
                } else {
                    String::new()
                };
                let subtitle = format!("{}: {}{}", action_label(action), steps_label, omitted);
                let mut body = column![].spacing(12).width(Length::Fill);
                for step in &plan.steps {
                    body = body.push(step_box(self.state.as_ref(), step));
                }
                if !plan.notes.is_empty() {
                    let mut notes = column![].spacing(8).width(Length::Fill);
                    for note in &plan.notes {
                        notes = notes.push(
                            iced::widget::row![
                                icons::icon(Icon::Info, 16.0, theme::MUTED),
                                text(note.clone()).size(12).color(theme::MUTED).width(Length::Fill),
                            ]
                            .spacing(8),
                        );
                    }
                    body = body.push(notes);
                }
                if !plan.warnings.is_empty() {
                    let mut warnings = column![].spacing(8).width(Length::Fill);
                    for warning in &plan.warnings {
                        warnings = warnings.push(
                            iced::widget::row![
                                icons::icon(Icon::Warning, 16.0, theme::WARN),
                                text(warning.clone()).size(13).color(theme::WARN).width(Length::Fill),
                            ]
                            .spacing(8)
                            .align_y(Vertical::Top),
                        );
                    }
                    body = body.push(
                        container(warnings)
                            .padding(12)
                            .width(Length::Fill)
                            .style(theme::banner(theme::WARN_SOFT, theme::WARN, theme::WARN)),
                    );
                }
                if pending > 0 {
                    let mut notices: Vec<(Icon, &'static str)> = Vec::new();
                    if plan.needs_root {
                        notices.push((
                            Icon::Lock,
                            "Se pedirá autenticación de administrador (polkit o terminal) una sola vez para los pasos root.",
                        ));
                    } else {
                        notices.push((
                            Icon::Info,
                            "Todos los pasos se ejecutan con tu usuario; no hace falta contraseña.",
                        ));
                    }
                    if plan.relogin {
                        notices.push((Icon::Logout, "Al terminar tendrás que cerrar sesión y volver a entrar."));
                    }
                    if plan.reboot {
                        notices.push((Icon::Power, "Al terminar tendrás que reiniciar el sistema."));
                    }
                    let mut col = column![].spacing(8).width(Length::Fill);
                    for (glyph, notice) in notices {
                        col = col.push(
                            iced::widget::row![
                                icons::icon(glyph, 16.0, theme::ACCENT_STRONG),
                                text(notice).size(12).color(theme::ACCENT_STRONG).width(Length::Fill),
                            ]
                            .spacing(8)
                            .align_y(Vertical::Top),
                        );
                    }
                    body = body.push(
                        container(col)
                            .padding(12)
                            .width(Length::Fill)
                            .style(theme::banner(theme::ACCENT_SOFT, theme::ACCENT, theme::ACCENT_STRONG)),
                    );
                }
                let extra_h = if plan.notes.is_empty() { 0.0 } else { 32.0 }
                    + if plan.warnings.is_empty() { 0.0 } else { 48.0 }
                    + if pending > 0 { 60.0 } else { 0.0 };
                let body_h = (plan.steps.len() as f32 * 72.0 + extra_h).clamp(96.0, 360.0);
                let buttons = vec![
                    secondary_btn_icon(Icon::Close, "Cancelar", Some(Message::ConfirmCancel)),
                    primary_btn_icon(Icon::Check, "Aplicar", Some(Message::ConfirmAccept)),
                ];
                compact_dialog(
                    Icon::List,
                    theme::ACCENT,
                    theme::ACCENT_SOFT,
                    "Confirmar plan".into(),
                    Some(subtitle),
                    scrollable(body).height(Length::Fixed(body_h)).into(),
                    buttons,
                    820.0,
                )
            }
            Dialog::Job { plan, action, status, started: _, total, logs, .. } => {
                let _ = (plan, total);
                let mut log_col = column![].spacing(4).width(Length::Fill);
                if logs.is_empty() {
                    log_col = log_col.push(
                        iced::widget::row![
                            icons::icon(Icon::Play, 16.0, theme::LOG_CMD),
                            text("Esperando salida del trabajo…")
                                .size(12)
                                .color(theme::LOG_CMD)
                                .font(Font::MONOSPACE),
                        ]
                        .spacing(8)
                        .align_y(Vertical::Center),
                    );
                }
                for entry in logs.iter() {
                    let color = match entry.kind {
                        LogKind::Step => theme::LOG_STEP,
                        LogKind::Ok => theme::LOG_OK,
                        LogKind::Err => theme::LOG_ERROR,
                        LogKind::Cmd => theme::LOG_CMD,
                        LogKind::Output => theme::LOG_TEXT,
                    };
                    let font = if matches!(entry.kind, LogKind::Step | LogKind::Err) {
                        Font { weight: Weight::Semibold, ..Font::MONOSPACE }
                    } else {
                        Font::MONOSPACE
                    };
                    log_col = log_col.push(
                        text(entry.text.clone())
                            .size(12)
                            .color(color)
                            .font(font)
                            .width(Length::Fill),
                    );
                }
                let log_area = container(
                    scrollable(container(log_col).padding(12).width(Length::Fill))
                        .id(iced::widget::scrollable::Id::new("job-log"))
                        .height(Length::Fill),
                )
                .width(Length::Fill)
                .height(Length::Fill)
                .style(theme::log_panel);
                full_dialog(
                    Icon::Play,
                    theme::ACCENT,
                    theme::ACCENT_SOFT,
                    action_label(action).to_string(),
                    Some(status.clone()),
                    log_area.into(),
                    Vec::new(),
                )
            }
            Dialog::Result(record) => view_result(record),
            Dialog::Message { title, body } => small_dialog(title.clone(), body.clone()),
        }
    }
}

// ------------------------------------------------------------------ helpers

fn bold_font() -> Font {
    theme::semibold_font()
}

fn plural(n: usize, singular: &str, plural: &str) -> String {
    format!("{n} {}", if n == 1 { singular } else { plural })
}

fn method_switch<'a>(current: &str) -> Element<'a, Message> {
    let mut row = iced::widget::row![text("Instalar con").size(12).color(theme::MUTED)]
        .spacing(8)
        .align_y(Vertical::Center);
    for (value, label) in [("auto", "Catálogo"), ("dnf", "DNF confiable")] {
        let selected = current == value;
        row = row.push(
            button(
                text(label)
                    .size(12)
                    .color(if selected { theme::ACCENT } else { theme::MUTED }),
            )
            .padding([4, 10])
            .style(theme::tab_button(selected))
            .on_press_maybe(if selected {
                None
            } else {
                Some(Message::InstallMethod(value.to_string()))
            }),
        );
    }
    row.into()
}

fn app_haystack(app: &AppItem) -> String {
    format!(
        "{} {} {} {} {} {} {} {} {}",
        app.id,
        app.name,
        app.summary,
        app.category,
        app.source,
        app.package,
        app.dnf_package,
        app.requires.join(" "),
        app.dnf_requires.join(" ")
    )
    .to_lowercase()
}

fn tweak_haystack(tweak: &TweakItem) -> String {
    format!(
        "{} {} {} {} {}",
        tweak.id,
        tweak.title,
        tweak.summary,
        tweak.category,
        tweak.requires.join(" ")
    )
    .to_lowercase()
}

/// Búsqueda por tokens (todos deben aparecer en el texto en minúsculas).
pub fn matches_query(query: &str, haystack_lower: &str) -> bool {
    let query = query.trim().to_lowercase();
    if query.is_empty() {
        return true;
    }
    query.split_whitespace().all(|token| haystack_lower.contains(token))
}

fn effective_highlight<'a>(current: Option<&str>, ids: impl Iterator<Item = &'a str> + Clone) -> Option<&'a str> {
    if let Some(current) = current {
        if let Some(found) = ids.clone().find(|id| *id == current) {
            return Some(found);
        }
    }
    ids.into_iter().next()
}

pub fn action_label(action: &str) -> &'static str {
    match action {
        "install" => "Instalar aplicaciones",
        "remove" => "Desinstalar aplicaciones",
        "apply" => "Aplicar tweaks y features",
        "revert" => "Revertir tweaks y features",
        "update" => "Actualizar el sistema",
        "preset" => "Aplicar preset",
        "undo" => "Deshacer un trabajo",
        "cleanup" => "Limpieza del sistema",
        _ => "Trabajo",
    }
}

pub fn risk_label(risk: &str) -> &'static str {
    match risk {
        "medium" => "medio",
        "high" => "alto",
        _ => "bajo",
    }
}

pub fn noop_text(plan: &Plan) -> String {
    let mut lines = vec!["El sistema ya está en el estado deseado.".to_string()];
    for step in &plan.steps {
        if step.skip {
            lines.push(format!("- {}: {}", step.title, step.skip_reason));
        }
    }
    lines.join("\n")
}

fn category_label(state: &StateResponse, category: &str) -> String {
    state.labels.categories.get(category).cloned().unwrap_or_else(|| category.to_string())
}

fn desktop_label(state: &StateResponse, desktop: &str) -> String {
    state.labels.desktops.get(desktop).cloned().unwrap_or_else(|| desktop.to_string())
}

fn impact_text(state: &StateResponse, impact: &[String]) -> String {
    if impact.is_empty() {
        return "—".to_string();
    }
    impact
        .iter()
        .map(|item| state.impact_labels.get(item).cloned().unwrap_or_else(|| item.clone()).to_lowercase())
        .collect::<Vec<_>>()
        .join(", ")
}

fn risk_badge<'a>(risk: &str) -> Element<'a, Message> {
    if risk == "high" {
        badge_icon(
            Icon::Warning,
            format!("riesgo {}", risk_label(risk)),
            theme::DANGER_SOFT,
            theme::DANGER,
        )
    } else {
        badge_icon(
            Icon::Warning,
            format!("riesgo {}", risk_label(risk)),
            theme::WARN_SOFT,
            theme::WARN,
        )
    }
}

/// Metadato inline (icono + texto en color semántico), sin píldora ni fondo.
fn badge_with<'a>(glyph: Option<Icon>, label: impl Into<String>, _bg: Color, fg: Color) -> Element<'a, Message> {
    let mut content = iced::widget::row![].spacing(4).align_y(Vertical::Center);
    if let Some(glyph) = glyph {
        content = content.push(icons::icon(glyph, 12.0, fg));
    }
    content = content.push(text(label.into()).size(12).color(fg));
    content.into()
}

fn badge<'a>(label: impl Into<String>, bg: Color, fg: Color) -> Element<'a, Message> {
    badge_with(None, label, bg, fg)
}

fn badge_icon<'a>(glyph: Icon, label: impl Into<String>, bg: Color, fg: Color) -> Element<'a, Message> {
    badge_with(Some(glyph), label, bg, fg)
}

/// Icono dentro de un cuadrado redondeado del color de fondo indicado.
/// Mantiene el mismo padding y radio en toda la app (cabeceras, pasos, etc.).
fn icon_tile<'a>(
    glyph: Icon,
    glyph_size: f32,
    tile: f32,
    fg: Color,
    bg: Color,
    radius: f32,
) -> Element<'a, Message> {
    container(icons::icon(glyph, glyph_size, fg))
        .center(Length::Fixed(tile))
        .style(move |_theme| container::Style {
            text_color: Some(fg),
            background: Some(bg.into()),
            border: Border::default().rounded(radius),
            ..container::Style::default()
        })
        .into()
}

fn divider<'a>() -> Element<'a, Message> {
    container(Space::new(Length::Fill, 1))
        .width(Length::Fill)
        .height(Length::Fixed(1.0))
        .style(|_| container::Style {
            background: Some(theme::BORDER.into()),
            ..container::Style::default()
        })
        .into()
}

fn empty_details<'a>() -> Element<'a, Message> {
    container(
        column![
            icons::icon(Icon::Sidebar, 32.0, theme::MUTED),
            text("Selecciona un elemento para ver sus detalles").size(14).color(theme::MUTED),
        ]
        .spacing(12)
        .align_x(Horizontal::Center)
        .width(Length::Fill),
    )
    .padding([32, 16])
    .width(Length::Fill)
    .into()
}

fn centered_message<'a>(title: &'a str, body: &'a str) -> Element<'a, Message> {
    container(
        column![
            icons::app_mark(40.0),
            text(title).size(20).color(theme::TEXT).font(bold_font()),
            container(text(body).size(14).color(theme::MUTED))
                .width(Length::Fixed(520.0))
                .align_x(Horizontal::Center),
        ]
        .spacing(12)
        .align_x(Horizontal::Center),
    )
    .center(Length::Fill)
    .into()
}

fn field_row<'a>(glyph: Icon, label: &'a str, value: String, color: Color) -> Element<'a, Message> {
    iced::widget::row![
        icons::icon(glyph, 16.0, theme::MUTED),
        text(label).size(13).color(theme::MUTED).width(Length::Fixed(104.0)),
        text(value).size(13).color(color).width(Length::Fill),
    ]
    .spacing(8)
    .into()
}

fn app_row<'a>(
    state: &'a StateResponse,
    app: &'a AppItem,
    selected: bool,
    highlighted: bool,
    method: &str,
) -> Element<'a, Message> {
    let available = app.desktop_ok && (method != "dnf" || app.dnf_ok);
    let installed = if method == "dnf" { app.installed_dnf } else { app.installed };
    let mut title_row = iced::widget::row![text(&app.name)
        .size(14)
        .color(if available { theme::TEXT } else { theme::MUTED })
        .font(theme::medium_font())]
    .spacing(8)
    .align_y(Vertical::Center);
    if installed {
        let label = if method == "dnf" { "instalado (DNF)" } else { "instalado" };
        title_row = title_row.push(badge_icon(Icon::Check, label, theme::OK_SOFT, theme::OK));
    }
    if !available {
        let label = if !app.desktop_ok { "no disponible aquí" } else { "sin DNF confiable" };
        title_row = title_row.push(badge_icon(Icon::Display, label, theme::WARN_SOFT, theme::WARN));
    }
    if !app.risk.is_empty() && app.risk != "low" {
        title_row = title_row.push(risk_badge(&app.risk));
    }
    let mark = icons::icon(
        if selected { Icon::CheckCircle } else { Icon::Circle },
        18.0,
        if selected {
            theme::ACCENT
        } else if available {
            theme::MUTED
        } else {
            theme::BORDER_STRONG
        },
    );
    let source_label = if method == "dnf" && app.dnf_ok { "DNF confiable" } else { app.source.as_str() };
    let subtitle = format!("{} ({})", category_label(state, &app.category), source_label);
    let content = iced::widget::row![
        mark,
        column![title_row, text(subtitle).size(12).color(theme::MUTED)].spacing(2).width(Length::Fill),
    ]
    .spacing(12)
    .align_y(Vertical::Center)
    .width(Length::Fill);
    button(content)
        .width(Length::Fill)
        .padding([8, 12])
        .style(theme::item_button(highlighted, available))
        .on_press_maybe(available.then(|| Message::ItemClicked(0, app.id.clone())))
        .into()
}

fn tweak_row<'a>(
    state: &'a StateResponse,
    tweak: &'a TweakItem,
    idx: usize,
    selected: bool,
    highlighted: bool,
) -> Element<'a, Message> {
    let available = tweak.available;
    let mut title_row = iced::widget::row![text(&tweak.title)
        .size(14)
        .color(if available { theme::TEXT } else { theme::MUTED })
        .font(theme::medium_font())]
    .spacing(8)
    .align_y(Vertical::Center);
    if tweak.applied {
        title_row = title_row.push(badge_icon(Icon::Check, "aplicado", theme::OK_SOFT, theme::OK));
    }
    if tweak.root {
        title_row = title_row.push(badge_icon(Icon::Lock, "root", theme::ACCENT_SOFT, theme::ACCENT));
    }
    if !available && !tweak.desktops.is_empty() {
        let names = tweak.desktops.iter().map(|d| desktop_label(state, d)).collect::<Vec<_>>().join(" / ");
        title_row = title_row.push(badge_icon(Icon::Display, format!("solo {names}"), theme::WARN_SOFT, theme::WARN));
    }
    if !tweak.risk.is_empty() && tweak.risk != "low" {
        title_row = title_row.push(risk_badge(&tweak.risk));
    }
    let mark = icons::icon(
        if selected { Icon::CheckCircle } else { Icon::Circle },
        18.0,
        if selected {
            theme::ACCENT
        } else if available {
            theme::MUTED
        } else {
            theme::BORDER_STRONG
        },
    );
    let kind = if idx == 1 { "feature" } else { "tweak" };
    let subtitle = format!("{} ({})", tweak.category, kind);
    let content = iced::widget::row![
        mark,
        column![title_row, text(subtitle).size(12).color(theme::MUTED)].spacing(2).width(Length::Fill),
    ]
    .spacing(12)
    .align_y(Vertical::Center)
    .width(Length::Fill);
    button(content)
        .width(Length::Fill)
        .padding([8, 12])
        .style(theme::item_button(highlighted, available))
        .on_press_maybe(available.then(|| Message::ItemClicked(idx, tweak.id.clone())))
        .into()
}

fn app_details<'a>(state: &'a StateResponse, app: &'a AppItem, method: &str) -> Element<'a, Message> {
    let installed = if method == "dnf" { app.installed_dnf } else { app.installed };
    let (status, status_color) = if !app.desktop_ok {
        ("No disponible en este escritorio".to_string(), theme::WARN)
    } else if method == "dnf" && !app.dnf_ok {
        ("Sin paquete DNF confiable".to_string(), theme::WARN)
    } else if installed {
        (
            if method == "dnf" { "Instalado (DNF)" } else { "Instalado" }.to_string(),
            theme::OK,
        )
    } else {
        (
            if method == "dnf" { "No instalado (DNF)" } else { "No instalado" }.to_string(),
            theme::MUTED,
        )
    };
    let package_name = if method == "dnf" && app.dnf_ok { app.dnf_package.as_str() } else { app.package.as_str() };
    let source_label = if method == "dnf" { "dnf" } else { app.source.as_str() };
    let requires = if method == "dnf" { &app.dnf_requires } else { &app.requires };
    let mut fields = column![
        field_row(Icon::CheckCircle, "Estado", status, status_color),
        field_row(
            Icon::Lock,
            "Método",
            if method == "dnf" {
                "DNF confiable (Fedora/RPM Fusion)".to_string()
            } else {
                "Catálogo".to_string()
            },
            theme::TEXT,
        ),
        field_row(Icon::Tag, "Categoría", category_label(state, &app.category), theme::TEXT),
        field_row(Icon::Warning, "Riesgo", risk_label(&app.risk).to_string(), theme::TEXT),
        field_row(Icon::Wrench, "Toca", impact_text(state, &app.impact), theme::TEXT),
        field_row(
            Icon::Link,
            "Requiere",
            if requires.is_empty() { "—".to_string() } else { requires.join(", ") },
            theme::TEXT,
        ),
        field_row(
            Icon::Cube,
            "DNF",
            if app.dnf_ok {
                app.dnf_package.clone()
            } else {
                "No disponible (solo Flatpak)".to_string()
            },
            theme::TEXT,
        ),
    ]
    .spacing(8)
    .width(Length::Fill);
    if let Some(err) = &app.detect_error {
        fields = fields.push(field_row(Icon::Warning, "Aviso", err.clone(), theme::WARN));
    }
    column![
        text(&app.name).size(20).color(theme::TEXT).font(bold_font()).width(Length::Fill),
        text(format!("{} / {} / {}", app.id, source_label, package_name))
            .size(12)
            .color(theme::MUTED)
            .font(Font::MONOSPACE)
            .width(Length::Fill),
        text(&app.summary).size(14).color(theme::TEXT).width(Length::Fill),
        fields,
    ]
    .spacing(12)
    .width(Length::Fill)
    .into()
}

fn tweak_details<'a>(state: &'a StateResponse, tweak: &'a TweakItem, idx: usize) -> Element<'a, Message> {
    let available = tweak.available;
    let (status, status_color) = if !available {
        ("No disponible en este escritorio".to_string(), theme::WARN)
    } else if tweak.applied {
        ("Aplicado".to_string(), theme::OK)
    } else {
        ("No aplicado".to_string(), theme::MUTED)
    };
    let mut fields = column![
        field_row(Icon::CheckCircle, "Estado", status, status_color),
        field_row(
            Icon::Lock,
            "Nivel",
            if tweak.root { "root (pide autenticación)" } else { "usuario (sin contraseña)" }.to_string(),
            theme::TEXT,
        ),
        field_row(Icon::Warning, "Riesgo", risk_label(&tweak.risk).to_string(), theme::TEXT),
        field_row(Icon::Wrench, "Toca", impact_text(state, &tweak.impact), theme::TEXT),
    ]
    .spacing(8)
    .width(Length::Fill);
    if !tweak.desktops.is_empty() {
        let names = tweak.desktops.iter().map(|d| desktop_label(state, d)).collect::<Vec<_>>().join(" / ");
        fields = fields.push(field_row(Icon::Display, "Escritorio", names, theme::TEXT));
    }
    fields = fields.push(field_row(
        Icon::Link,
        "Requiere",
        if tweak.requires.is_empty() { "—".to_string() } else { tweak.requires.join(", ") },
        theme::TEXT,
    ));
    if tweak.relogin {
        fields = fields.push(field_row(
            Icon::Logout,
            "Sesión",
            "Hay que cerrar sesión y volver a entrar".into(),
            theme::TEXT,
        ));
    }
    if tweak.reboot {
        fields = fields.push(field_row(
            Icon::Power,
            "Reinicio",
            "Hay que reiniciar el sistema".into(),
            theme::TEXT,
        ));
    }
    fields = fields.push(field_row(
        Icon::Undo,
        "Reversible",
        if tweak.revertible { "Sí".into() } else { "No automáticamente".into() },
        if tweak.revertible { theme::TEXT } else { theme::WARN },
    ));
    if let Some(err) = &tweak.detect_error {
        fields = fields.push(field_row(Icon::Warning, "Aviso", err.clone(), theme::WARN));
    }
    let kind = if idx == 1 { "feature" } else { "tweak" };
    let mut details = column![
        text(&tweak.title).size(20).color(theme::TEXT).font(bold_font()).width(Length::Fill),
        text(format!("{} / {} / {}", tweak.id, tweak.category, kind))
            .size(12)
            .color(theme::MUTED)
            .font(Font::MONOSPACE)
            .width(Length::Fill),
        text(&tweak.summary).size(14).color(theme::TEXT).width(Length::Fill),
        fields,
    ]
    .spacing(12)
    .width(Length::Fill);
    if !tweak.revertible && !tweak.revert_hint.is_empty() {
        details = details.push(
            iced::widget::row![
                icons::icon(Icon::Info, 14.0, theme::MUTED),
                text(tweak.revert_hint.clone()).size(12).color(theme::MUTED).width(Length::Fill),
            ]
            .spacing(8)
            .align_y(Vertical::Top),
        );
    }
    details.into()
}

fn card<'a>(glyph: Icon, title: &'a str, content: Element<'a, Message>) -> Element<'a, Message> {
    container(
        column![
            iced::widget::row![
                icons::icon(glyph, 18.0, theme::ACCENT),
                text(title).size(16).color(theme::TEXT).font(bold_font()),
            ]
            .spacing(8)
            .align_y(Vertical::Center),
            divider(),
            content,
        ]
        .spacing(12)
        .width(Length::Fill),
    )
    .padding(16)
    .width(Length::Fill)
    .style(theme::panel)
    .into()
}

fn preset_box<'a>(preset: &'a Preset, enabled: bool) -> Element<'a, Message> {
    let action = secondary_btn_icon(
        Icon::Play,
        "Aplicar",
        enabled.then(|| Message::PresetApply(preset.id.clone())),
    );
    let meta = format!(
        "{}, {}",
        plural(preset.apps.len(), "app", "apps"),
        plural(preset.tweak_ids.len(), "ajuste", "ajustes")
    );
    column![
        iced::widget::row![
            text(&preset.name).size(15).color(theme::TEXT).font(bold_font()),
            horizontal_space(),
            action,
        ]
        .spacing(12)
        .align_y(Vertical::Center)
        .width(Length::Fill),
        text(&preset.summary).size(13).color(theme::MUTED).width(Length::Fill),
        text(meta).size(12).color(theme::MUTED),
    ]
    .spacing(8)
    .width(Length::Fill)
    .into()
}

/// Icono y colores para la ficha de cada paso del plan según su operación.
fn step_icon(op: &str) -> (Icon, Color, Color) {
    match op {
        "app.install" => (Icon::Download, theme::ACCENT, theme::ACCENT_SOFT),
        "app.remove" => (Icon::Trash, theme::ACCENT, theme::ACCENT_SOFT),
        "tweak.apply" => (Icon::Sliders, theme::ACCENT, theme::ACCENT_SOFT),
        "tweak.revert" => (Icon::Undo, theme::ACCENT, theme::ACCENT_SOFT),
        "update.dnf" => (Icon::Cube, theme::ACCENT, theme::ACCENT_SOFT),
        "update.flatpak" => (Icon::Layers, theme::ACCENT, theme::ACCENT_SOFT),
        "maintenance.cleanup" => (Icon::Trash, theme::ACCENT, theme::ACCENT_SOFT),
        _ => (Icon::Play, theme::ACCENT, theme::ACCENT_SOFT),
    }
}

fn step_box<'a>(state: Option<&'a StateResponse>, step: &'a Step) -> Element<'a, Message> {
    let (glyph, fg, _bg) = if step.skip {
        (Icon::Minus, theme::MUTED, theme::PANEL_ALT)
    } else {
        step_icon(&step.op)
    };
    let tile = icons::icon(glyph, 18.0, fg);
    let mut head = iced::widget::row![text(&step.title)
        .size(14)
        .color(if step.skip { theme::MUTED } else { theme::TEXT })
        .font(bold_font())]
    .spacing(8)
    .align_y(Vertical::Center);
    if step.skip {
        head = head.push(badge(format!("omitido: {}", step.skip_reason), theme::PANEL, theme::MUTED));
    } else {
        if step.root {
            head = head.push(badge_icon(Icon::Lock, "root", theme::ACCENT_SOFT, theme::ACCENT));
        }
        if !step.risk.is_empty() && step.risk != "low" {
            head = head.push(risk_badge(&step.risk));
        }
        if step.relogin {
            head = head.push(badge_icon(Icon::Logout, "cerrar sesión", theme::WARN_SOFT, theme::WARN));
        }
        if step.reboot {
            head = head.push(badge_icon(Icon::Power, "reiniciar", theme::WARN_SOFT, theme::WARN));
        }
        if !step.impact.is_empty() {
            if let Some(state) = state {
                head = head.push(badge(
                    format!("toca: {}", impact_text(state, &step.impact)),
                    theme::PANEL_HOVER,
                    theme::MUTED,
                ));
            }
        }
    }
    let mut col = column![head].spacing(4).width(Length::Fill);
    if !step.skip && !step.detail.is_empty() {
        let mono = step.op.starts_with("app.") || step.op.starts_with("update.");
        let mut detail = text(&step.detail).size(12).color(theme::MUTED).width(Length::Fill);
        if mono {
            detail = detail.font(Font::MONOSPACE);
        }
        col = col.push(detail);
    }
    let style: fn(&iced::Theme) -> container::Style = if step.skip { theme::panel_alt } else { theme::card };
    container(
        iced::widget::row![tile, col]
            .spacing(12)
            .align_y(Vertical::Top)
            .width(Length::Fill),
    )
    .padding(12)
    .width(Length::Fill)
    .style(style)
    .into()
}

fn primary_btn_icon<'a>(glyph: Icon, label: &'a str, msg: Option<Message>) -> Element<'a, Message> {
    let enabled = msg.is_some();
    let color = if enabled { theme::BG } else { theme::MUTED };
    button(
        iced::widget::row![icons::icon(glyph, 16.0, color), text(label).size(14).color(color).font(theme::medium_font())]
            .spacing(8)
            .align_y(Vertical::Center),
    )
    .padding([8, 16])
    .style(theme::primary_button)
    .on_press_maybe(msg)
    .into()
}

fn secondary_btn_icon<'a>(glyph: Icon, label: &'a str, msg: Option<Message>) -> Element<'a, Message> {
    let enabled = msg.is_some();
    let color = if enabled { theme::TEXT } else { theme::MUTED };
    button(
        iced::widget::row![icons::icon(glyph, 16.0, color), text(label).size(14).color(color).font(theme::medium_font())]
            .spacing(8)
            .align_y(Vertical::Center),
    )
    .padding([8, 12])
    .style(theme::secondary_button)
    .on_press_maybe(msg)
    .into()
}

fn action_button_icon<'a>(glyph: Icon, label: &'a str, msg: Option<Message>) -> Element<'a, Message> {
    secondary_btn_icon(glyph, label, msg)
}

fn dialog_head<'a>(
    glyph: Icon,
    icon_fg: Color,
    icon_bg: Color,
    title: String,
    subtitle: Option<String>,
) -> Element<'a, Message> {
    let mut title_col =
        column![text(title).size(20).color(theme::TEXT).font(bold_font()).width(Length::Fill)].spacing(4);
    if let Some(subtitle) = subtitle {
        title_col = title_col.push(text(subtitle).size(13).color(theme::MUTED).width(Length::Fill));
    }
    iced::widget::row![icon_tile(glyph, 20.0, 40.0, icon_fg, icon_bg, 10.0), title_col]
        .spacing(12)
        .align_y(Vertical::Center)
        .width(Length::Fill)
        .into()
}

/// Diálogo de altura fija para el log en vivo (el cuerpo ocupa el resto).
fn full_dialog<'a>(
    glyph: Icon,
    icon_fg: Color,
    icon_bg: Color,
    title: String,
    subtitle: Option<String>,
    body: Element<'a, Message>,
    buttons: Vec<Element<'a, Message>>,
) -> Element<'a, Message> {
    let head = dialog_head(glyph, icon_fg, icon_bg, title, subtitle);
    let footer = iced::widget::row(buttons).spacing(12).align_y(Vertical::Center);
    let inner = column![
        head,
        container(body).width(Length::Fill).height(Length::Fill),
        container(footer).width(Length::Fill).align_x(Horizontal::Right),
    ]
    .spacing(16)
    .width(Length::Fill)
    .height(Length::Fill);
    let panel = container(inner)
        .padding(20)
        .width(Length::Fixed(820.0))
        .height(Length::Fixed(480.0))
        .style(theme::dialog);
    overlay_wrap(panel.into())
}

/// Diálogo compacto que se ajusta a su contenido.
fn compact_dialog<'a>(
    glyph: Icon,
    icon_fg: Color,
    icon_bg: Color,
    title: String,
    subtitle: Option<String>,
    body: Element<'a, Message>,
    buttons: Vec<Element<'a, Message>>,
    width: f32,
) -> Element<'a, Message> {
    let head = dialog_head(glyph, icon_fg, icon_bg, title, subtitle);
    let footer = iced::widget::row(buttons).spacing(12).align_y(Vertical::Center);
    let inner = column![
        head,
        body,
        container(footer).width(Length::Fill).align_x(Horizontal::Right),
    ]
    .spacing(16)
    .width(Length::Fill);
    let panel = container(inner)
        .padding(20)
        .width(Length::Fixed(width))
        .style(theme::dialog);
    overlay_wrap(panel.into())
}

/// Tono del icono para los diálogos informativos: aviso para errores o
/// bloqueos, información para el resto.
fn message_tone(title: &str) -> (Icon, Color, Color) {
    let lower = title.to_lowercase();
    let warning = lower.contains("no se") || lower.contains("soportado") || lower.contains("conexión") || lower.contains("perdió");
    if warning {
        (Icon::Warning, theme::WARN, theme::WARN_SOFT)
    } else {
        (Icon::Info, theme::ACCENT, theme::ACCENT_SOFT)
    }
}

fn small_dialog<'a>(title: String, body: String) -> Element<'a, Message> {
    let (glyph, fg, bg) = message_tone(&title);
    compact_dialog(
        glyph,
        fg,
        bg,
        title,
        None,
        text(body).size(14).color(theme::MUTED).width(Length::Fill).into(),
        vec![primary_btn_icon(Icon::Check, "Cerrar", Some(Message::DialogClose))],
        560.0,
    )
}

fn overlay_wrap(panel: Element<'_, Message>) -> Element<'_, Message> {
    container(panel)
        .padding(32)
        .width(Length::Fill)
        .height(Length::Fill)
        .align_x(Horizontal::Center)
        .align_y(Vertical::Center)
        .into()
}

fn view_result<'a>(record: &'a JobRecord) -> Element<'a, Message> {
    let ok = record.status == "ok";
    let mut body = column![].spacing(12).width(Length::Fill);
    body = body.push(
        text(if ok { "Trabajo completado" } else { "Trabajo fallido" })
            .size(16)
            .color(if ok { theme::OK } else { theme::DANGER })
            .font(bold_font())
            .width(Length::Fill),
    );
    if !ok {
        body = body.push(
            text(record.error.clone().unwrap_or_else(|| "error desconocido".into()))
                .size(13)
                .color(theme::DANGER)
                .width(Length::Fill),
        );
    }
    body = body.push(
        text(format!("Trabajo {}", record.job_id))
            .size(12)
            .color(theme::MUTED)
            .font(Font::MONOSPACE)
            .width(Length::Fill),
    );
    if record.steps.is_empty() {
        body = body.push(text("Sin pasos registrados").size(13).color(theme::MUTED));
    } else {
        let mut steps = column![].spacing(8).width(Length::Fill);
        for step in &record.steps {
            let color = if step.ok { theme::OK } else { theme::DANGER };
            let glyph = if step.ok { Icon::CheckCircle } else { Icon::XCircle };
            let mut text_col =
                column![text(step.title.clone()).size(13).color(theme::TEXT).width(Length::Fill)].spacing(2);
            if !step.ok {
                if let Some(err) = &step.error {
                    text_col = text_col.push(text(err.clone()).size(12).color(theme::DANGER).width(Length::Fill));
                }
            }
            steps = steps.push(
                iced::widget::row![icons::icon(glyph, 16.0, color), text_col]
                    .spacing(8)
                    .align_y(Vertical::Top)
                    .width(Length::Fill),
            );
        }
        let steps_h = (record.steps.len() as f32 * 32.0).clamp(40.0, 280.0);
        body = body.push(
            scrollable(steps)
                .height(Length::Fixed(steps_h))
                .width(Length::Fill),
        );
    }
    if ok && record.relogin {
        body = body.push(notice_box(
            Icon::Logout,
            "Cierra sesión y vuelve a entrar para aplicar los cambios de grupos.",
            theme::WARN_SOFT,
            theme::WARN,
            theme::WARN,
        ));
    }
    if ok && record.reboot {
        body = body.push(notice_box(
            Icon::Power,
            "Reinicia el sistema para terminar.",
            theme::WARN_SOFT,
            theme::WARN,
            theme::WARN,
        ));
    }
    if let Some(log) = &record.log_file {
        body = body.push(
            iced::widget::row![
                icons::icon(Icon::List, 16.0, theme::MUTED),
                text(format!("Log completo: {log}"))
                    .size(12)
                    .color(theme::MUTED)
                    .font(Font::MONOSPACE)
                    .width(Length::Fill),
            ]
            .spacing(8)
            .align_y(Vertical::Center),
        );
    }
    let buttons = vec![primary_btn_icon(Icon::Check, "Cerrar", Some(Message::DialogClose))];
    let (glyph, fg, bg) = if ok {
        (Icon::CheckCircle, theme::OK, theme::OK_SOFT)
    } else {
        (Icon::XCircle, theme::DANGER, theme::DANGER_SOFT)
    };
    let subtitle = if record.ids.is_empty() {
        action_label(&record.action).to_string()
    } else {
        format!("{}: {}", action_label(&record.action), record.ids.join(", "))
    };
    compact_dialog(glyph, fg, bg, "Resultado".into(), Some(subtitle), body.into(), buttons, 620.0)
}

fn notice_box<'a>(glyph: Icon, message: &'a str, bg: Color, border: Color, fg: Color) -> Element<'a, Message> {
    container(
        iced::widget::row![
            icons::icon(glyph, 16.0, fg),
            text(message).size(12).color(fg).width(Length::Fill),
        ]
        .spacing(8)
        .align_y(Vertical::Center),
    )
    .padding(12)
    .width(Length::Fill)
    .style(theme::banner(bg, border, fg))
    .into()
}

// --------------------------------------------------------------- tareas/subs

fn task_connect(url: Option<String>) -> Task<Message> {
    Task::perform(
        async move {
            tokio::task::spawn_blocking(move || api::connect(url))
                .await
                .unwrap_or_else(|err| Err(format!("Tarea interna falló: {err}")))
        },
        Message::Connected,
    )
}

fn task_load_state(base: String, cookie: String) -> Task<Message> {
    Task::perform(
        async move {
            tokio::task::spawn_blocking(move || api::fetch_state(&base, &cookie))
                .await
                .unwrap_or_else(|err| Err(format!("Tarea interna falló: {err}")))
        },
        Message::StateLoaded,
    )
}

fn task_plan(
    base: String,
    cookie: String,
    action: String,
    ids: Vec<String>,
    source: String,
) -> Task<Message> {
    let action_for_future = action.clone();
    let ids_for_future = ids.clone();
    let source_for_future = source.clone();
    Task::perform(
        async move {
            tokio::task::spawn_blocking(move || {
                api::post_plan(
                    &base,
                    &cookie,
                    &action_for_future,
                    &ids_for_future,
                    &source_for_future,
                )
            })
            .await
            .unwrap_or_else(|err| Err(ApiError::internal(format!("Tarea interna falló: {err}"))))
        },
        move |result| Message::PlanReady { action: action.clone(), ids: ids.clone(), result },
    )
}

fn task_start_job(
    base: String,
    cookie: String,
    action: String,
    ids: Vec<String>,
    source: String,
) -> Task<Message> {
    Task::perform(
        async move {
            tokio::task::spawn_blocking(move || {
                api::start_job(&base, &cookie, &action, &ids, &source)
            })
            .await
            .unwrap_or_else(|err| Err(ApiError::internal(format!("Tarea interna falló: {err}"))))
        },
        Message::JobStart,
    )
}

fn shortcut_key(key: Key, modifiers: keyboard::Modifiers) -> Option<Message> {
    let ctrl = modifiers.control();
    match key {
        Key::Named(keyboard::key::Named::Escape) => Some(Message::Escape),
        Key::Named(keyboard::key::Named::ArrowUp) if !ctrl => Some(Message::Shortcut(Shortcut::Up)),
        Key::Named(keyboard::key::Named::ArrowDown) if !ctrl => Some(Message::Shortcut(Shortcut::Down)),
        Key::Named(keyboard::key::Named::Enter) if ctrl => Some(Message::Shortcut(Shortcut::Apply)),
        Key::Named(keyboard::key::Named::Enter) => Some(Message::Shortcut(Shortcut::Activate)),
        Key::Character(c) => {
            let s = c.to_string();
            if ctrl {
                if s.eq_ignore_ascii_case("m") {
                    Some(Message::Shortcut(Shortcut::Method))
                } else if s.eq_ignore_ascii_case("z") {
                    Some(Message::Shortcut(Shortcut::Undo))
                } else if s.eq_ignore_ascii_case("f") {
                    Some(Message::Shortcut(Shortcut::Search))
                } else if s == "1" {
                    Some(Message::Shortcut(Shortcut::Tab(0)))
                } else if s == "2" {
                    Some(Message::Shortcut(Shortcut::Tab(1)))
                } else if s == "3" {
                    Some(Message::Shortcut(Shortcut::Tab(2)))
                } else if s == "4" {
                    Some(Message::Shortcut(Shortcut::Tab(3)))
                } else {
                    None
                }
            } else if s == "/" {
                Some(Message::Shortcut(Shortcut::Search))
            } else {
                None
            }
        }
        _ => None,
    }
}

fn job_subscription(base: String, cookie: String, job_id: String) -> Subscription<Message> {
    use iced::futures::SinkExt;

    Subscription::run_with_id(
        ("fedorautil-job", job_id.clone()),
        iced::stream::channel(256, move |mut output| async move {
            let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<JobStreamItem>();
            let base = base.clone();
            let cookie = cookie.clone();
            let job_id = job_id.clone();
            let reader = tokio::task::spawn_blocking(move || {
                let tx_events = tx.clone();
                let result = api::read_job_events(&base, &cookie, &job_id, move |event| {
                    tx_events.send(JobStreamItem { event: Some(event), error: None }).is_ok()
                });
                if let Err(err) = result {
                    let _ = tx.send(JobStreamItem { event: None, error: Some(err) });
                }
            });
            while let Some(item) = rx.recv().await {
                let terminal = match &item {
                    JobStreamItem { event: Some(event), .. } => event.is_terminal(),
                    _ => true,
                };
                let message = match item {
                    JobStreamItem { event: Some(event), .. } => Message::JobEvent(event),
                    JobStreamItem { error: Some(err), .. } => Message::JobStreamError(err),
                    _ => continue,
                };
                if output.send(message).await.is_err() {
                    break;
                }
                if terminal {
                    break;
                }
            }
            let _ = reader.await;
        }),
    )
}

pub fn run(url: Option<String>) -> iced::Result {
    iced::application("Fedorautil", App::update, App::view)
        .theme(App::theme)
        .subscription(App::subscription)
        .default_font(theme::body_font())
        .font(theme::INTER_REGULAR)
        .font(theme::INTER_MEDIUM)
        .font(theme::INTER_SEMIBOLD)
        .font(theme::INTER_BOLD)
        .window(iced::window::Settings {
            size: iced::Size::new(1220.0, 800.0),
            min_size: Some(iced::Size::new(900.0, 600.0)),
            ..Default::default()
        })
        .centered()
        .run_with(move || App::boot(url))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plan_with_steps(steps: Vec<Step>) -> Plan {
        let pending = steps.iter().filter(|s| !s.skip).count();
        Plan { action: "install".into(), steps, pending_count: pending, needs_root: true, ..Plan::default() }
    }

    #[test]
    fn busqueda_por_tokens_en_minusculas() {
        let hay = "firefox org.mozilla.firefox navegador web internet";
        assert!(matches_query("", hay));
        assert!(matches_query("fire", hay));
        assert!(matches_query("navegador internet", hay));
        assert!(matches_query("FIREFOX Web", hay));
        assert!(!matches_query("firefox torrent", hay));
        assert!(!matches_query("zzz", hay));
    }

    #[test]
    fn resumen_de_plan_sin_pasos_pendientes() {
        let plan = plan_with_steps(vec![
            Step { id: "feature.flathub".into(), title: "Flathub".into(), skip: true, skip_reason: "Ya está aplicado".into(), ..Step::default() },
            Step { id: "firefox".into(), title: "Instalar Firefox".into(), skip: true, skip_reason: "Ya está instalado".into(), ..Step::default() },
        ]);
        let message = noop_text(&plan);
        assert!(message.contains("estado deseado"));
        assert!(message.contains("Flathub: Ya está aplicado"));
        assert!(message.contains("Instalar Firefox: Ya está instalado"));
    }

    #[test]
    fn etiquetas_de_accion_y_riesgo() {
        assert_eq!(action_label("install"), "Instalar aplicaciones");
        assert_eq!(action_label("cleanup"), "Limpieza del sistema");
        assert_eq!(action_label("otra"), "Trabajo");
        assert_eq!(risk_label("low"), "bajo");
        assert_eq!(risk_label("medium"), "medio");
        assert_eq!(risk_label("high"), "alto");
    }

    #[test]
    fn tonos_de_mensaje_e_iconos_de_paso() {
        assert_eq!(message_tone("Nada que hacer").0, Icon::Info);
        assert_eq!(message_tone("No se puede continuar").0, Icon::Warning);
        assert_eq!(message_tone("Conexión perdida").0, Icon::Warning);
        assert_eq!(step_icon("app.install").0, Icon::Download);
        assert_eq!(step_icon("tweak.apply").0, Icon::Sliders);
        assert_eq!(step_icon("update.flatpak").0, Icon::Layers);
        assert_eq!(step_icon("maintenance.cleanup").0, Icon::Trash);
    }

    #[test]
    fn highlight_efectivo() {
        let ids = ["a", "b", "c"];
        assert_eq!(effective_highlight(Some("b"), ids.into_iter()), Some("b"));
        assert_eq!(effective_highlight(Some("zzz"), ids.into_iter()), Some("a"));
        assert_eq!(effective_highlight(None, ids.into_iter()), Some("a"));
        assert_eq!(effective_highlight(Some("a"), [].into_iter()), None);
    }
}
