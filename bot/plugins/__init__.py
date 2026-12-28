"""Sistema de plugins de nanobot-telegram.

Plugins incluidos:
    search  — super-buscador IA (Perplexica) + SearXNG
    github  — GitHub: repos, código, issues
"""

from .base import CommandSpec, FunctionTool, Plugin, PluginContext, object_schema
from .manager import PluginManager

__all__ = [
    "CommandSpec",
    "FunctionTool",
    "Plugin",
    "PluginContext",
    "PluginManager",
    "object_schema",
]
