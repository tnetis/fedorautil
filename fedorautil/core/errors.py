"""Excepciones comunes de Fedorautil."""

from __future__ import annotations


class FedorautilError(Exception):
    """Error base de la aplicación."""


class CatalogError(FedorautilError):
    """Catálogo de apps/presets/tweaks inválido o incompleto."""


class PlanError(FedorautilError):
    """La petición no se puede planificar (ID desconocido, no aplica, etc.)."""


class TweakError(FedorautilError):
    """Un tweak no se pudo aplicar, revertir o detectar."""


class CommandError(TweakError):
    """Un comando externo terminó con código distinto de cero."""


class UnsupportedSystem(FedorautilError):
    """El sistema no es Fedora tradicional con KDE o Xfce."""


class PrivilegeError(FedorautilError):
    """No se pudieron obtener privilegios de root."""


class AuthCancelled(PrivilegeError):
    """El usuario canceló la autenticación o no hay agente disponible."""


class StepFailed(FedorautilError):
    """Un paso del plan falló durante la ejecución."""

    def __init__(self, message: str, *, op: str = "", id: str = ""):
        super().__init__(message)
        self.op = op
        self.id = id
