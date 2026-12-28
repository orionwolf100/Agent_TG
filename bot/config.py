"""Configuración del bot por variables de entorno (con soporte de .env)."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

try:  # python-dotenv es opcional pero recomendado
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _parse_ids(raw: str | None) -> frozenset[int]:
    ids: set[int] = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.add(int(part.lstrip("+")))
        except ValueError:
            print(f"[config] AVISO: ALLOWED_USERS contiene un id no numérico: {part!r}", file=sys.stderr)
    return frozenset(ids)


@dataclass(frozen=True)
class Settings:
    """Ajustes del bot leídos del entorno."""

    api_id: int
    api_hash: str
    bot_token: str

    # Agente nanobot
    nanobot_config_path: Path | None  # None -> ~/.nanobot/config.json (por defecto del SDK)
    workspace: Path | None            # None -> el workspace de config.json
    model: str | None                 # modelo por defecto (sobrescribe al de config.json)
    model_preset: str | None

    # Telegram
    allowed_users: frozenset[int]    # vacío = cualquier usuario puede hablarle
    groups_enabled: bool              # responder en grupos (solo al ser mencionado/respondido)
    stream_edits: bool                # editar el mensaje mientras llega el texto (efecto streaming)
    edit_interval: float              # segundos mínimos entre ediciones (rate limits de Telegram)
    media_enabled: bool               # descargar fotos/documentos y pasarlos al agente
    max_media_mb: int                 # tamaño máximo de archivo a descargar

    # Plugins
    enabled_plugins: frozenset[str] | None  # None = cargar todos
    plugins_dir: str | None                  # defecto: ./plugins

    @property
    def media_dir(self) -> Path:
        base = self.workspace or Path.home() / ".nanobot" / "workspace"
        return base / "media" / "telegram"

    @property
    def session_prefix(self) -> str:
        return "telegram"


def _required(name: str) -> str:
    value = _env(name)
    if not value:
        sys.exit(
            f"Falta la variable de entorno {name}.\n"
            "Copia .env.example a .env, complétala y vuelve a arrancar el bot.\n"
            "  - TG_API_ID / TG_API_HASH: https://my.telegram.org/apps\n"
            "  - TG_BOT_TOKEN: créalo con @BotFather en Telegram."
        )
    return value


def load_settings() -> Settings:
    try:
        api_id = int(_required("TG_API_ID"))
    except ValueError:
        sys.exit("TG_API_ID debe ser numérico (míralo en https://my.telegram.org/apps).")

    config_path = _env("NANOBOT_CONFIG_PATH")
    workspace = _env("NANOBOT_WORKSPACE")
    model = _env("NANOBOT_MODEL")
    model_preset = _env("NANOBOT_MODEL_PRESET")
    if model and model_preset:
        sys.exit("Usa NANOBOT_MODEL o NANOBOT_MODEL_PRESET, no ambos (son mutuamente excluyentes).")

    return Settings(
        api_id=api_id,
        api_hash=_required("TG_API_HASH"),
        bot_token=_required("TG_BOT_TOKEN"),
        nanobot_config_path=Path(config_path).expanduser() if config_path else None,
        workspace=Path(workspace).expanduser() if workspace else None,
        model=model,
        model_preset=model_preset,
        allowed_users=_parse_ids(_env("ALLOWED_USERS")),
        groups_enabled=(_env("ENABLE_GROUPS", "true").lower() in {"1", "true", "yes", "on"}),
        stream_edits=(_env("STREAM_EDITS", "true").lower() in {"1", "true", "yes", "on"}),
        edit_interval=max(0.8, float(_env("EDIT_INTERVAL", "2.5"))),
        media_enabled=(_env("ENABLE_MEDIA", "true").lower() in {"1", "true", "yes", "on"}),
        max_media_mb=max(1, int(_env("MAX_MEDIA_MB", "20"))),
        enabled_plugins=_parse_plugins(_env("PLUGINS")),
        plugins_dir=_env("PLUGINS_DIR"),
    )


def _parse_plugins(raw: str | None) -> frozenset[str] | None:
    """'github,search' -> {'github','search'}; '', '*' o None -> None (todos)."""
    if raw is None or not raw.strip() or raw.strip() == "*":
        return None
    return frozenset(p.strip().lower() for p in raw.split(",") if p.strip())
