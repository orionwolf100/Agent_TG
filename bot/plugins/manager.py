"""Gestor de plugins: carga built-ins y externos, y agrega sus aportes."""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from pathlib import Path
from types import ModuleType

from pyrogram import Client
from pyrogram.handlers import MessageHandler

from ..agent import Agent
from ..config import Settings
from .base import CommandSpec, Plugin, PluginContext

log = logging.getLogger(__name__)

BUILTIN_PLUGINS: dict[str, str] = {
    "search": "bot.plugins.search",
    "github": "bot.plugins.github",
    "telegram": "bot.plugins.telegram",
}

EXTERNAL_DIR_ENV = "PLUGINS_DIR"
DEFAULT_EXTERNAL_DIR = "plugins"


class PluginManager:
    """Descubre, instancia y conecta todos los plugins."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.plugins: list[Plugin] = []
        self.commands: list[CommandSpec] = []

    # ------------------------------------------------------------- carga

    async def load(self) -> None:
        ctx = PluginContext(settings=self.settings)

        classes = self._discover_builtin_classes()
        classes += self._discover_external_classes()

        wanted = self.settings.enabled_plugins  # None = todos
        seen: set[str] = set()

        for cls in classes:
            plugin = cls(ctx)
            name = plugin.name or cls.__name__.lower()
            if name in seen:
                log.warning("Plugin duplicado ignorado: %s", name)
                continue
            seen.add(name)
            if wanted is not None and name not in wanted:
                log.info("Plugin desactivado por PLUGINS: %s", name)
                continue
            if not plugin.enabled:
                log.info("Plugin desactivado internamente: %s", name)
                continue
            try:
                await plugin.setup()
            except Exception:
                log.exception("Error cargando el plugin %s; se omite", name)
                continue
            self.plugins.append(plugin)
            log.info("Plugin cargado: %s (%s)", name, plugin.description)

        self.commands = [c for p in self.plugins for c in p.telegram_commands() if c.enabled]

    def _discover_builtin_classes(self) -> list[type[Plugin]]:
        out: list[type[Plugin]] = []
        for module_name in BUILTIN_PLUGINS.values():
            try:
                module = importlib.import_module(module_name)
            except ImportError:
                log.exception("No se pudo importar %s", module_name)
                continue
            cls = getattr(module, "PLUGIN", None)
            if isinstance(cls, type) and issubclass(cls, Plugin):
                out.append(cls)
        return out

    def _discover_external_classes(self) -> list[type[Plugin]]:
        """Plugins externos: archivos .py en `plugins/` con `PLUGIN = MiPlugin`."""
        base = Path(self.settings.plugins_dir or DEFAULT_EXTERNAL_DIR)
        if not base.is_dir():
            return []
        out: list[type[Plugin]] = []
        for path in sorted(base.glob("*.py")):
            if path.name.startswith("_"):
                continue
            module_name = f"ext_plugin_{path.stem}"
            try:
                spec = importlib.util.spec_from_file_location(module_name, path)
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
            except Exception:
                log.exception("Error importando el plugin externo %s", path)
                continue
            cls = getattr(module, "PLUGIN", None)
            if isinstance(cls, type) and issubclass(cls, Plugin):
                out.append(cls)
                log.info("Plugin externo descubierto: %s", path.name)
            else:
                log.warning(
                    "%s no define PLUGIN = <clase Plugin>; se ignora", path.name
                )
        return out

    # ------------------------------------------------------- herramientas

    def register_agent_tools(self, agent: Agent) -> int:
        """Registra las herramientas de los plugins en el agente nanobot."""
        registry = agent.tool_registry
        count = 0
        for plugin in self.plugins:
            for tool in plugin.agent_tools():
                registry.register(tool)
                count += 1
                log.info("Herramienta de agente: %s (plugin %s)", tool.name, plugin.name)
        return count

    def register_commands(self, app: Client) -> int:
        """Registra los comandos de Telegram de los plugins."""
        from pyrogram import filters

        for spec in self.commands:
            app.add_handler(
                MessageHandler(spec.callback, filters.command(spec.names) & (filters.private | filters.group))
            )
        return len(self.commands)

    # ------------------------------------------------------------- info

    def help_lines(self) -> str:
        """Líneas de ayuda con los comandos de los plugins (HTML de Telegram)."""
        if not self.commands:
            return ""
        lines = ["<b>🔌 Plugins</b>"]
        for spec in self.commands:
            lines.append(f"/{spec.names[0]} — {spec.help}")
        return "\n".join(lines)

    def status_lines(self) -> str:
        if not self.plugins:
            return "No hay plugins cargados."
        return "\n".join(p.status_line() for p in self.plugins)

    async def teardown(self) -> None:
        for plugin in self.plugins:
            try:
                await plugin.teardown()
            except Exception:
                log.exception("Error cerrando el plugin %s", plugin.name)
