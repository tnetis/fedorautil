//! Tema oscuro de Fedorautil para iced: paleta fija (siempre modo oscuro,
//! independiente del tema del sistema) y estilos de widgets.

use iced::font::Weight;
use iced::theme::Palette;
use iced::widget::{button, container, text_input};
use iced::{Border, Color, Font, Shadow, Theme, Vector};

// Tipografía de interfaz: Inter (SIL Open Font License 1.1), incrustada en el
// binario para que la GUI se vea igual en cualquier Fedora sin depender de las
// fuentes del sistema. Los logs y los identificadores siguen en monoespaciada.
pub const INTER_REGULAR: &[u8] = include_bytes!("../assets/fonts/Inter-Regular.ttf");
pub const INTER_MEDIUM: &[u8] = include_bytes!("../assets/fonts/Inter-Medium.ttf");
pub const INTER_SEMIBOLD: &[u8] = include_bytes!("../assets/fonts/Inter-SemiBold.ttf");
pub const INTER_BOLD: &[u8] = include_bytes!("../assets/fonts/Inter-Bold.ttf");

/// Texto normal de la interfaz (Inter Regular).
pub fn body_font() -> Font {
    Font::with_name("Inter")
}

/// Énfasis medio para etiquetas de botones (Inter Medium).
pub fn medium_font() -> Font {
    Font { weight: Weight::Medium, ..Font::with_name("Inter") }
}

/// Subtítulos y etiquetas destacadas (Inter SemiBold).
pub fn semibold_font() -> Font {
    Font { weight: Weight::Semibold, ..Font::with_name("Inter") }
}

/// Títulos y encabezados (Inter Bold).
pub fn bold_font() -> Font {
    Font { weight: Weight::Bold, ..Font::with_name("Inter") }
}

const fn rgb(hex: u32) -> Color {
    Color::from_rgb(
        ((hex >> 16) & 0xff) as f32 / 255.0,
        ((hex >> 8) & 0xff) as f32 / 255.0,
        (hex & 0xff) as f32 / 255.0,
    )
}

// Paleta (misma que la web en modo oscuro).
pub const BG: Color = rgb(0x0f141b);
pub const PANEL: Color = rgb(0x171e28);
pub const PANEL_ALT: Color = rgb(0x1c2431);
pub const PANEL_HOVER: Color = rgb(0x263142);
pub const BORDER: Color = rgb(0x2a3544);
pub const BORDER_STRONG: Color = rgb(0x3c4a5e);
pub const TEXT: Color = rgb(0xe7edf5);
pub const MUTED: Color = rgb(0x99a7ba);
pub const ACCENT: Color = rgb(0xa78bfa);
pub const ACCENT_STRONG: Color = rgb(0xc4b5fd);
pub const ACCENT_SOFT: Color = rgb(0x2a2145);
pub const OK: Color = rgb(0x5fd08f);
pub const OK_SOFT: Color = rgb(0x14301f);
pub const WARN: Color = rgb(0xf0c04f);
pub const WARN_SOFT: Color = rgb(0x33290f);
pub const DANGER: Color = rgb(0xff8178);
pub const DANGER_SOFT: Color = rgb(0x3a1a17);
pub const LOG_BG: Color = rgb(0x0c1118);
pub const LOG_TEXT: Color = rgb(0xd6e0ec);
pub const LOG_STEP: Color = rgb(0xc4b5fd);
pub const LOG_OK: Color = rgb(0x6fe0a0);
pub const LOG_ERROR: Color = rgb(0xff8f86);
pub const LOG_CMD: Color = rgb(0xaab7c8);

/// Tema oscuro propio de la aplicación (sin depender de `auto-detect-theme`).
pub fn dark_theme() -> Theme {
    Theme::custom(
        "Fedorautil Dark".to_string(),
        Palette {
            background: BG,
            text: TEXT,
            primary: ACCENT,
            success: OK,
            danger: DANGER,
        },
    )
}

fn rounded(color: Color, width: f32, radius: f32) -> Border {
    Border { color, width, radius: radius.into() }
}

fn alpha(color: Color, a: f32) -> Color {
    Color { a, ..color }
}

// ------------------------------------------------------------- contenedores

pub fn root(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(TEXT),
        background: Some(BG.into()),
        ..container::Style::default()
    }
}

/// Barra superior/inferior y cabeceras de panel.
pub fn bar(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(TEXT),
        background: Some(PANEL.into()),
        border: Border { color: BORDER, width: 0.0, radius: 0.0.into() },
        ..container::Style::default()
    }
}

pub fn panel(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(TEXT),
        background: Some(PANEL.into()),
        border: rounded(BORDER, 1.0, 10.0),
        ..container::Style::default()
    }
}

pub fn panel_alt(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(TEXT),
        background: Some(PANEL_ALT.into()),
        border: rounded(BORDER, 1.0, 8.0),
        ..container::Style::default()
    }
}

pub fn log_panel(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(LOG_TEXT),
        background: Some(LOG_BG.into()),
        border: rounded(BORDER, 1.0, 8.0),
        ..container::Style::default()
    }
}

pub fn dialog(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(TEXT),
        background: Some(PANEL.into()),
        border: rounded(BORDER_STRONG, 1.0, 14.0),
        shadow: Shadow { color: Color { a: 0.55, ..Color::BLACK }, offset: Vector::new(0.0, 10.0), blur_radius: 32.0 },
    }
}

/// Fondo de etiqueta/chip de colores (badges).
pub fn badge(bg: Color, fg: Color) -> impl Fn(&Theme) -> container::Style {
    move |_theme| container::Style {
        text_color: Some(fg),
        background: Some(bg.into()),
        border: Border { color: bg, width: 0.0, radius: 99.0.into() },
        ..container::Style::default()
    }
}

pub fn banner(bg: Color, border: Color, fg: Color) -> impl Fn(&Theme) -> container::Style {
    move |_theme| container::Style {
        text_color: Some(fg),
        background: Some(bg.into()),
        border: rounded(border, 1.0, 8.0),
        ..container::Style::default()
    }
}

// ------------------------------------------------------------------ botones

pub fn primary_button(_theme: &Theme, status: button::Status) -> button::Style {
    let (bg, fg) = match status {
        button::Status::Active => (ACCENT, BG),
        button::Status::Hovered => (ACCENT_STRONG, BG),
        button::Status::Pressed => (rgb(0x8b74e8), BG),
        button::Status::Disabled => (PANEL_ALT, MUTED),
    };
    button::Style {
        background: Some(bg.into()),
        text_color: fg,
        border: rounded(bg, 1.0, 8.0),
        shadow: Shadow::default(),
    }
}

pub fn secondary_button(_theme: &Theme, status: button::Status) -> button::Style {
    let (bg, fg, border) = match status {
        button::Status::Active => (PANEL_ALT, TEXT, BORDER_STRONG),
        button::Status::Hovered => (PANEL_HOVER, TEXT, ACCENT),
        button::Status::Pressed => (ACCENT_SOFT, TEXT, ACCENT),
        button::Status::Disabled => (PANEL, MUTED, BORDER),
    };
    button::Style {
        background: Some(bg.into()),
        text_color: fg,
        border: rounded(border, 1.0, 8.0),
        shadow: Shadow::default(),
    }
}

/// Botón de pestaña: `selected` pinta el fondo y el texto con el acento.
pub fn tab_button(selected: bool) -> impl Fn(&Theme, button::Status) -> button::Style {
    move |_theme, status| {
        if selected {
            button::Style {
                background: Some(ACCENT_SOFT.into()),
                text_color: ACCENT,
                border: rounded(ACCENT, 1.0, 8.0),
                shadow: Shadow::default(),
            }
        } else {
            let (bg, fg) = match status {
                button::Status::Hovered | button::Status::Pressed => (Some(PANEL_ALT.into()), TEXT),
                _ => (None, MUTED),
            };
            button::Style {
                background: bg,
                text_color: fg,
                border: rounded(Color::TRANSPARENT, 0.0, 8.0),
                shadow: Shadow::default(),
            }
        }
    }
}

/// Fila de la lista de apps/tweaks.
pub fn item_button(highlighted: bool, available: bool) -> impl Fn(&Theme, button::Status) -> button::Style {
    move |_theme, status| {
        let (bg, border, width) = match status {
            button::Status::Hovered | button::Status::Pressed => (
                Some((if highlighted { rgb(0x3a2f63) } else { PANEL_HOVER }).into()),
                if highlighted { ACCENT } else { BORDER_STRONG },
                1.0,
            ),
            _ if highlighted => (Some(ACCENT_SOFT.into()), ACCENT, 1.0),
            _ => (None, Color::TRANSPARENT, 0.0),
        };
        button::Style {
            background: bg,
            text_color: if available { TEXT } else { MUTED },
            border: Border { color: border, width, radius: 8.0.into() },
            shadow: Shadow::default(),
        }
    }
}

pub fn input(_theme: &Theme, status: text_input::Status) -> text_input::Style {
    let border = match status {
        text_input::Status::Focused => ACCENT,
        text_input::Status::Hovered => BORDER_STRONG,
        text_input::Status::Disabled => BORDER,
        text_input::Status::Active => BORDER,
    };
    text_input::Style {
        background: BG.into(),
        border: rounded(border, 1.0, 8.0),
        icon: MUTED,
        placeholder: alpha(MUTED, 0.85),
        value: TEXT,
        selection: alpha(ACCENT, 0.45),
    }
}

pub fn card(_theme: &Theme) -> container::Style {
    container::Style {
        text_color: Some(TEXT),
        background: Some(PANEL_ALT.into()),
        border: rounded(BORDER, 1.0, 8.0),
        ..container::Style::default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fuentes_inter_incrustadas() {
        for font in [INTER_REGULAR, INTER_MEDIUM, INTER_SEMIBOLD, INTER_BOLD] {
            assert!(font.len() > 100_000, "fuente Inter truncada");
            // Cabecera sfnt de TrueType (Inter se distribuye como TTF).
            assert_eq!(&font[..4], &[0x00, 0x01, 0x00, 0x00]);
        }
        assert_eq!(body_font(), Font::with_name("Inter"));
        assert_eq!(bold_font().weight, Weight::Bold);
        assert_eq!(medium_font().weight, Weight::Medium);
        assert_eq!(semibold_font().weight, Weight::Semibold);
    }

    #[test]
    fn la_paleta_es_oscura() {
        let theme = dark_theme();
        let palette = theme.palette();
        assert!(palette.background.r < 0.2 && palette.background.g < 0.2 && palette.background.b < 0.2);
        assert!(palette.text.r > 0.8 && palette.text.g > 0.8 && palette.text.b > 0.8);
        // El color de fondo del tema es exactamente el de la paleta propia.
        assert_eq!(palette.background, BG);
        assert_eq!(palette.primary, ACCENT);
    }

    #[test]
    fn boton_primario_cambia_con_el_estado() {
        let theme = dark_theme();
        let active = primary_button(&theme, button::Status::Active);
        let hovered = primary_button(&theme, button::Status::Hovered);
        let disabled = primary_button(&theme, button::Status::Disabled);
        assert_ne!(active.background, hovered.background);
        assert_eq!(disabled.text_color, MUTED);
    }

    #[test]
    fn pestaña_seleccionada_usa_acento() {
        let theme = dark_theme();
        let selected = tab_button(true)(&theme, button::Status::Active);
        let other = tab_button(false)(&theme, button::Status::Active);
        assert_eq!(selected.text_color, ACCENT);
        assert!(other.background.is_none());
    }
}
