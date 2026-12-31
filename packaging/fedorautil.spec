# Spec de referencia para Fedora / COPR.
#
# Aún no se ha construido en un Fedora real (el desarrollo inicial se hizo en
# un entorno sin rpmbuild). Antes de publicar en COPR:
#   1. Ajusta URL y Source0 al repositorio real (o usa %{pypi_source}).
#   2. Genera el tarball con:  git archive --prefix=fedorautil-0.1.0/ -o fedorautil-0.1.0.tar.gz HEAD
#   3. fedpkg --release f44 mockbuild   (o sube el spec + tarball a COPR)

%global pypi_name fedorautil

Name:           fedorautil
Version:        0.1.0
Release:        1%{?dist}
Summary:        Utilidad tipo WinUtil para Fedora con KDE Plasma y Xfce (TUI, web local y CLI)
License:        MIT
URL:            https://example.org/fedorautil
Source0:        %{name}-%{version}.tar.gz

BuildArch:      noarch

BuildRequires:  python3-devel
BuildRequires:  pyproject-rpm-macros
BuildRequires:  python3-textual

Requires:       python3
Requires:       python3-textual
Requires:       polkit
Recommends:     dnf5-plugins
Recommends:     flatpak

%description
Fedorautil es una utilidad para Fedora tradicional (KDE Plasma y Xfce) al
estilo de WinUtil: instala aplicaciones, aplica y revierte tweaks de sistema
y de escritorio, actualiza el sistema y limpia cachés.

Incluye tres interfaces sobre el mismo motor: una TUI (por defecto al
ejecutar «fedorautil»), una interfaz web local («fedorautil web») y una CLI
automatizable (--dry-run, --yes, --json).

El backend nunca corre como root: solo los pasos que lo necesitan se agrupan
y se ejecutan con un helper limitado a IDs del catálogo instalado en /usr.

%prep
%autosetup -n %{name}-%{version}

%build
%pyproject_wheel

%install
%pyproject_install
%pyproject_save_files %{pypi_name}
install -Dpm 0755 packaging/fedorautil-helper %{buildroot}%{_libexecdir}/fedorautil-helper
install -Dpm 0644 packaging/fedorautil.desktop %{buildroot}%{_datadir}/applications/fedorautil.desktop

%check
# Las pruebas de TUI usan textual (BuildRequires: python3-textual); el resto es stdlib.
%{__python3} -m unittest discover -s tests -t .

%files -f %{pyproject_files}
%license LICENSE
%doc README.md docs
%{_bindir}/fedorautil
%{_libexecdir}/fedorautil-helper
%{_datadir}/applications/fedorautil.desktop

%changelog
* Thu Dec 31 2026 Fedorautil contributors <noreply@example.org> - 0.1.0-1
- Primera versión: motor, TUI, web local, CLI, catálogo inicial y helper root.
