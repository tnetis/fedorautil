//! Iconos de interfaz de Fedorautil (SVG vectoriales, un solo color).
//!
//! Siguiendo las Human Interface Guidelines de Apple (Icons):
//! - un mismo lenguaje visual para todos los iconos: rejilla de 24×24, trazo de
//!   1.8 px con extremos y uniones redondeados, mismas proporciones y detalle;
//! - metáforas sencillas y reconocibles, sin texto dentro del icono;
//! - los iconos van siempre acompañados de una etiqueta de texto (o de un
//!   `aria`/título en el caso de los pocos iconos decorativos);
//! - se tiñen con el color del texto adyacente (o el color semántico: OK,
//!   aviso, error, acento) para mantener el contraste y el peso visual;
//! - tamaño óptico ligeramente distinto según el soporte (15 px en botones,
//!   17–18 px en pestañas y listas, 20–24 px en cabeceras de diálogo).
//!
//! Los SVG se incrustan en el binario con `include_str!`, así que el ejecutable
//! sigue siendo un único archivo. Todos usan `#FFFFFF` como color base y iced
//! los colorea con el filtro `svg::Style::color`.

use crate::app::Message;
use iced::widget::svg;
use iced::{Color, Element, Length};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Icon {
    Download,
    Cube,
    Sliders,
    Gear,
    Refresh,
    Undo,
    Close,
    Check,
    CheckCircle,
    Circle,
    XCircle,
    Lock,
    Warning,
    Info,
    Tag,
    Wrench,
    Link,
    Display,
    Play,
    Trash,
    Layers,
    Logout,
    Power,
    Search,
    Sidebar,
    List,
    Minus,
}

impl Icon {
    /// Contenido SVG del icono (24×24, trazo blanco para poder teñirlo).
    pub fn svg(self) -> &'static str {
        match self {
            Icon::Download => include_str!("../assets/icons/download.svg"),
            Icon::Cube => include_str!("../assets/icons/cube.svg"),
            Icon::Sliders => include_str!("../assets/icons/sliders.svg"),
            Icon::Gear => include_str!("../assets/icons/gear.svg"),
            Icon::Refresh => include_str!("../assets/icons/refresh.svg"),
            Icon::Undo => include_str!("../assets/icons/undo.svg"),
            Icon::Close => include_str!("../assets/icons/xmark.svg"),
            Icon::Check => include_str!("../assets/icons/check.svg"),
            Icon::CheckCircle => include_str!("../assets/icons/check-circle.svg"),
            Icon::Circle => include_str!("../assets/icons/circle.svg"),
            Icon::XCircle => include_str!("../assets/icons/x-circle.svg"),
            Icon::Lock => include_str!("../assets/icons/lock.svg"),
            Icon::Warning => include_str!("../assets/icons/warning.svg"),
            Icon::Info => include_str!("../assets/icons/info.svg"),
            Icon::Tag => include_str!("../assets/icons/tag.svg"),
            Icon::Wrench => include_str!("../assets/icons/wrench.svg"),
            Icon::Link => include_str!("../assets/icons/link.svg"),
            Icon::Display => include_str!("../assets/icons/display.svg"),
            Icon::Play => include_str!("../assets/icons/play.svg"),
            Icon::Trash => include_str!("../assets/icons/trash.svg"),
            Icon::Layers => include_str!("../assets/icons/layers.svg"),
            Icon::Logout => include_str!("../assets/icons/logout.svg"),
            Icon::Power => include_str!("../assets/icons/power.svg"),
            Icon::Search => include_str!("../assets/icons/search.svg"),
            Icon::Sidebar => include_str!("../assets/icons/sidebar.svg"),
            Icon::List => include_str!("../assets/icons/list.svg"),
            Icon::Minus => include_str!("../assets/icons/minus.svg"),
        }
    }
}

/// Icono de interfaz teñido con `color` y renderizado al tamaño indicado.
pub fn icon<'a>(glyph: Icon, size: f32, color: Color) -> Element<'a, Message> {
    svg(svg::Handle::from_memory(glyph.svg().as_bytes()))
        .width(Length::Fixed(size))
        .height(Length::Fixed(size))
        .style(move |_theme, _status| svg::Style { color: Some(color) })
        .into()
}

/// Icono + etiqueta con separación y alineación consistentes.
pub fn icon_label<'a>(
    glyph: Icon,
    label: impl Into<String>,
    icon_size: f32,
    color: Color,
    text_size: f32,
) -> Element<'a, Message> {
    iced::widget::row![icon(glyph, icon_size, color), iced::widget::text(label.into()).size(text_size).color(color)]
        .spacing(6)
        .align_y(iced::alignment::Vertical::Center)
        .into()
}

/// Marca de la aplicación (cuadrado redondeado con degradado y la «F»).
/// Es el único icono a color: el resto son símbolos monocromos teñidos.
pub fn app_mark<'a>(size: f32) -> Element<'a, Message> {
    svg(svg::Handle::from_memory(include_str!("../assets/icons/app-mark.svg").as_bytes()))
        .width(Length::Fixed(size))
        .height(Length::Fixed(size))
        .into()
}

#[cfg(test)]
mod tests {
    use super::*;

    const ALL: [Icon; 27] = [
        Icon::Download,
        Icon::Cube,
        Icon::Sliders,
        Icon::Gear,
        Icon::Refresh,
        Icon::Undo,
        Icon::Close,
        Icon::Check,
        Icon::CheckCircle,
        Icon::Circle,
        Icon::XCircle,
        Icon::Lock,
        Icon::Warning,
        Icon::Info,
        Icon::Tag,
        Icon::Wrench,
        Icon::Link,
        Icon::Display,
        Icon::Play,
        Icon::Trash,
        Icon::Layers,
        Icon::Logout,
        Icon::Power,
        Icon::Search,
        Icon::Sidebar,
        Icon::List,
        Icon::Minus,
    ];

    #[test]
    fn todos_los_iconos_son_svg_vectoriales_coherentes() {
        for glyph in ALL {
            let svg = glyph.svg();
            assert!(svg.trim_start().starts_with("<svg"), "{glyph:?} no es SVG");
            assert!(svg.contains("viewBox=\"0 0 24 24\""), "{glyph:?} no usa la rejilla de 24×24");
            assert!(svg.contains("stroke=\"#FFFFFF\""), "{glyph:?} no usa el trazo blanco tintable");
            assert!(svg.contains("stroke-linecap=\"round\""), "{glyph:?} sin extremos redondeados");
            assert!(svg.contains("stroke-linejoin=\"round\""), "{glyph:?} sin uniones redondeadas");
            assert!(svg.contains("stroke-width=\"1.8\""), "{glyph:?} con grosor de trazo distinto");
            assert!(!svg.contains("<text"), "{glyph:?} no debe llevar texto dentro");
        }
    }

    #[test]
    fn la_marca_de_la_app_es_un_svg_con_degradado() {
        let mark = include_str!("../assets/icons/app-mark.svg");
        assert!(mark.contains("<svg"));
        assert!(mark.contains("linearGradient"));
        assert!(mark.contains("rx=\"11\""));
    }
}
