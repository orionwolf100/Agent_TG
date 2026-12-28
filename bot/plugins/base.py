"""Base del sistema de plugins.

Un plugin puede añadir:
  * herramientas para el agente nanobot (que el LLM puede invocar),
  * comandos de Telegram,
  * o ambos.

Los plugins built-in viven en este paquete (`bot/plugins/*.py`) y los
externos se dejan en el directorio `plugins/` del repo, como archivo
`plugins/mi_plugin.py` que defina `PLUGIN = MiPlugin`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from nanobot.agent.tools.base import Tool

log = logging.getLogger(__name__)


# --------------------------------------------------------------------- tools


class FunctionTool(Tool):
    """Herramienta de agente definida por una función (patrón fácil)."""

    def __init__(
        self,
        tool_name: str,
        tool_description: str,
        params_schema: dict[str, Any],
        handler: Callable[..., Awaitable[Any]],
        *,
        read_only: bool = True,
    ) -> None:
        self._tool_name = tool_name
        self._tool_description = tool_description
        self._params_schema = params_schema
        self._handler = handler
        self._read_only = read_only

    @property
    def name(self) -> str:
        return self._tool_name

    @property
    def description(self) -> str:
        return self._tool_description

    @property
    def parameters(self) -> dict[str, Any]:
        return self._params_schema

    @property
    def read_only(self) -> bool:
        return self._read_only

    async def execute(self, **kwargs: Any) -> Any:
        return await self._handler(**kwargs)


def object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    """Esquema JSON estándar de parámetros para FunctionTool."""
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


# ------------------------------------------------------------------ plugins


@dataclass
class CommandSpec:
    """Comando de Telegram aportado por un plugin."""

    names: list[str]
    help: str
    callback: Callable[..., Awaitable[Any]]
    enabled: bool = True


@dataclass
class PluginContext:
    """Contexto que el gestor de plugins inyecta en cada plugin."""

    settings: Any  # bot.config.Settings


class Plugin:
    """Contrato de un plugin.

    Subclasea y define `name`; sobrescribe lo que necesites:
    `setup`, `agent_tools`, `telegram_commands`, `teardown`.
    """

    #: nombre corto y único (letras minúsculas y guiones bajos)
    name: str = ""
    #: descripción de una línea (aparece en /help)
    description: str = ""
    #: False para que el gestor lo salte aunque esté cargado
    enabled: bool = True

    def __init__(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.settings = ctx.settings

    async def setup(self) -> None:
        """Se llama una vez al arrancar. Ideal para validar credenciales."""

    def agent_tools(self) -> list[Tool]:
        """Herramientas que el agente nanobot podrá invocar."""
        return []

    def telegram_commands(self) -> list[CommandSpec]:
        """Comandos de Telegram aportados por el plugin."""
        return []

    async def teardown(self) -> None:
        """Liberación de recursos al parar el bot."""

    # ------------------------------------------------------------ helpers

    def env(self, key: str, default: str | None = None) -> str | None:
        import os

        value = os.environ.get(key)
        if value is None:
            return default
        value = value.strip()
        return value or default

    def env_flag(self, key: str, default: bool = False) -> bool:
        raw = self.env(key)
        if raw is None:
            return default
        return raw.lower() in {"1", "true", "yes", "on"}

    def is_configured(self) -> bool:
        """True si el plugin tiene lo que necesita para funcionar."""
        return True

    # Para representar el estado en /plugins
    def status_line(self) -> str:
        mark = "✅" if self.is_configured() else "⚙️ (sin configurar)"
        return f"{mark} <b>{self.name}</b> — {self.description}"
