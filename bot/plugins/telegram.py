"""Plugin de Telegram: acciones del agente sobre TU chat.

Convierte al bot en un agente personal: además de responder texto, el
agente puede ENVIARTE ARCHIVOS (los que él mismo genere en el workspace).

Herramientas:
    send_document — envía un archivo del workspace al chat actual

Variables de entorno:
    (ninguna: siempre activo)
"""

from __future__ import annotations

import logging
from pathlib import Path

from nanobot.agent.tools.base import Tool
from nanobot.agent.tools.context import current_request_context

from .base import CommandSpec, FunctionTool, Plugin, object_schema
from .http import json_request

log = logging.getLogger(__name__)

MAX_DOCUMENT_MB = 50


def _current_chat_id() -> str | None:
    """chat_id de la conversación que disparó la ejecución actual."""
    ctx = current_request_context()
    if ctx is None:
        return None
    return getattr(ctx, "chat_id", None)


def _safe_workspace_path(raw: str) -> Path | None:
    """Ruta dentro del workspace (absoluta o relativa), sin escaparse de él."""
    path = Path(raw).expanduser().resolve()
    ctx = current_request_context()
    roots = [Path(ctx.workspace).resolve()] if ctx and getattr(ctx, "workspace", None) else []
    roots.append(Path.cwd().resolve())
    for root in roots:
        try:
            path.relative_to(root)
            return path
        except ValueError:
            continue
    return None


async def send_document(path: str, caption: str = "") -> str:
    """Envía un archivo del workspace al chat de Telegram que lo pidió."""
    from ..state import get_app

    app = get_app()
    if app is None:
        return (
            "El cliente de Telegram aún no está disponible; reinténtalo en unos segundos."
        )
    chat_id = _current_chat_id()
    if not chat_id:
        return "No sé a qué chat enviar el archivo (no hay contexto de conversación)."

    file_path = _safe_workspace_path(path)
    if file_path is None:
        return f"La ruta {path!r} está fuera del workspace y no puedo enviarla."
    if not file_path.exists():
        return f"No existe el archivo {path!r}. Créalo primero (write_file, exec...)."
    if file_path.stat().st_size > MAX_DOCUMENT_MB * 1024 * 1024:
        return f"El archivo supera los {MAX_DOCUMENT_MB} MB que Telegram permite."

    await app.send_document(int(chat_id), str(file_path), caption=caption[:1000] or None)
    return f"Archivo {file_path.name} enviado por Telegram al chat {chat_id}."


class TelegramPlugin(Plugin):
    name = "telegram"
    description = "Enviar archivos de Telegram (documentos) desde el agente"

    def agent_tools(self) -> list[Tool]:
        return [
            FunctionTool(
                "send_document",
                "Envía un archivo del workspace directamente al chat de Telegram del usuario "
                "por Telegram. Úsala cuando el usuario pida un archivo, zip, código, PDF o "
                "cualquier entregable: créalo primero (write_file/exec) y luego envíalo con "
                "esta herramienta indicando su ruta.",
                object_schema(
                    {
                        "path": {"type": "string", "description": "Ruta del archivo en el workspace"},
                        "caption": {"type": "string", "description": "Descripción que acompaña al archivo"},
                    },
                    required=["path"],
                ),
                send_document,
            )
        ]


# El gestor de plugins busca este atributo
PLUGIN = TelegramPlugin
