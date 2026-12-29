"""Estado global del bot compartido con las herramientas del agente."""

from __future__ import annotations

from typing import Any

_app: Any = None


def set_app(app: Any) -> None:
    """Registra el cliente de Telegram para que lo usen las herramientas."""
    global _app
    _app = app


def get_app() -> Any | None:
    """Cliente de Telegram activo, o None si aún no arrancó."""
    return _app
