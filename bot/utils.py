"""Utilidades de Telegram: descarga de medios y datos de usuario."""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from pyrogram import Client
from pyrogram.types import Message, User

from .config import Settings

log = logging.getLogger(__name__)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def user_display(user: User | None) -> str:
    if user is None:
        return "desconocido"
    name = user.first_name or user.username or str(user.id)
    return f"{name} ({user.id})"


def _safe_filename(name: str) -> str:
    return _SAFE_NAME_RE.sub("_", name)[:80] or "archivo"


async def download_media(client: Client, message: Message, settings: Settings) -> list[str] | None:
    """Descarga el medio adjunto y devuelve [ruta] (o None si falla/es muy grande)."""
    media_obj = message.photo or message.document or message.voice or message.video or message.audio
    if media_obj is None:
        return None

    file_size = getattr(media_obj, "file_size", 0) or 0
    if file_size > settings.max_media_mb * 1024 * 1024:
        log.info("Medio ignorado: %.1f MB > límite %s MB", file_size / 1024 / 1024, settings.max_media_mb)
        return None

    dest_dir = settings.media_dir
    dest_dir.mkdir(parents=True, exist_ok=True)

    file_name = getattr(media_obj, "file_name", None)
    ext = Path(file_name).suffix if file_name else ""
    base = _safe_filename(Path(file_name).stem if file_name else "media")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"{stamp}-{base}{ext or ''}"

    try:
        path = await client.download_media(message, file_name=str(dest))
    except Exception:
        log.exception("Error descargando medio de Telegram")
        return None
    if not path:
        return None
    log.info("Medio descargado: %s", path)
    return [str(path)]
