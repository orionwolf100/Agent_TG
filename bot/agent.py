"""Envoltorio fino sobre el SDK de nanobot (HKUDS).

Usa el runtime del agente oficial tal cual lo publica el proyecto:
    from nanobot import Nanobot
    async with Nanobot.from_config() as bot: ...
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from nanobot import Nanobot, RunResult, RunStream

from .config import Settings

log = logging.getLogger(__name__)

DATA_DIR = Path("data")
DEFAULT_MODEL = "qwen/qwen3.8-omni-flash:free"
DEFAULT_BASE_URL = "https://api.xkiro.com/v1"


def bootstrap_config(settings: Settings) -> Path | None:
    """Resuelve o genera el config.json de nanobot para el arranque.

    Orden:
      1. NANOBOT_CONFIG_PATH explícito (si el archivo existe)
      2. data/nanobot/config.json YA EXISTENTE (persistido en el repo por
         runs anteriores — el caso del despliegue 24/7)
      3. si hay clave de API en el entorno (XKIRO_API_KEY o NANOBOT_API_KEY),
         se genera un config.json mínimo en data/nanobot/config.json
      4. ~/.nanobot/config.json del SDK, si existe
      5. error con mensaje claro
    """
    explicit = settings.nanobot_config_path
    if explicit is not None and explicit.exists():
        return explicit

    persisted = DATA_DIR / "nanobot" / "config.json"
    if persisted.exists():
        log.info("Usando config de nanobot persistido: %s", persisted)
        return persisted

    api_key = os.environ.get("XKIRO_API_KEY", "").strip() or os.environ.get("NANOBOT_API_KEY", "").strip()
    if api_key:
        model = settings.model or os.environ.get("XKIRO_MODEL", "").strip() or DEFAULT_MODEL
        base_url = (
            os.environ.get("NANOBOT_API_BASE_URL", "").strip()
            or os.environ.get("XKIRO_BASE_URL", "").strip()
            or DEFAULT_BASE_URL
        ).rstrip("/")
        config_path = DATA_DIR / "nanobot" / "config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps(
                {
                    "agents": {"defaults": {"model": model, "provider": "bootstrap"}},
                    "providers": {
                        "bootstrap": {
                            "apiKey": api_key,
                            "apiBase": base_url,
                            "api": {
                                "supportedApis": ["chat_completions"],
                                "preferredApi": "chat_completions",
                            },
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        log.info("Config de nanobot generado en %s (proveedor bootstrap, %s)", config_path, model)
        return config_path

    if (Path.home() / ".nanobot" / "config.json").exists():
        return None  # el SDK usará su ruta por defecto

    raise SystemExit(
        "No hay configuración de nanobot.\n"
        "Opciones:\n"
        "  1. Crea ~/.nanobot/config.json con el asistente: `nanobot`\n"
        "  2. Define NANOBOT_CONFIG_PATH apuntando a un config.json\n"
        "  3. Define XKIRO_API_KEY (o NANOBOT_API_KEY + NANOBOT_API_BASE_URL) "
        "y el bot generará un config.json en data/nanobot/"
    )


class Agent:
    """Una instancia de Nanobot compartida por todos los chats del bot."""

    def __init__(self, client: Nanobot, settings: Settings) -> None:
        self._client = client
        self.settings = settings

    @classmethod
    async def create(cls, settings: Settings) -> "Agent":
        client = Nanobot.from_config(
            config_path=settings.nanobot_config_path,
            workspace=settings.workspace,
            model=settings.model,
            model_preset=settings.model_preset,
        )
        log.info(
            "nanobot listo — modelo=%s workspace=%s",
            client.runtime.model,
            client.runtime.workspace,
        )
        return cls(client, settings)

    # ------------------------------------------------------------------ runs

    async def start_run(
        self,
        message: str,
        *,
        chat_id: int,
        user_id: int,
        media: list[str] | None = None,
        model: str | None = None,
        model_preset: str | None = None,
    ) -> RunStream:
        """Arranca una ejecución con streaming del agente para un chat de Telegram.

        `model_preset` permite elegir una clave concreta del pool Multi-API.
        """
        return await self._client.run_streamed(
            message,
            session_key=self.session_key(chat_id),
            channel="telegram",
            chat_id=str(chat_id),
            sender_id=str(user_id),
            media=media,
            model=model,
            model_preset=model_preset,
        )

    async def wait(self, run: RunStream) -> RunResult:
        return await run.wait()

    # --------------------------------------------------------------- sesiones

    @staticmethod
    def session_key(chat_id: int) -> str:
        """Cada chat de Telegram mantiene su propio historial de conversación."""
        return f"telegram:{chat_id}"

    async def clear_session(self, chat_id: int) -> None:
        await self._client.sessions.delete(self.session_key(chat_id))

    async def list_sessions(self):
        """SessionInfo[] de todas las sesiones guardadas."""
        return await self._client.sessions.list()

    async def delete_telegram_sessions(self) -> int:
        """Borra todas las sesiones telegram:* del bot. Devuelve el número."""
        removed = 0
        for info in await self.list_sessions():
            key = getattr(info, "key", "")
            if key.startswith("telegram:"):
                await self._client.sessions.delete(key)
                removed += 1
        return removed

    async def reload(self, config_path: Path) -> None:
        """Recarga el agente con otro config.json (p. ej. claves nuevas).

        Crea primero la instancia nueva y solo cierra la vieja si no hubo
        error, para no dejar el bot sin agente.
        """
        workspace = self._client.runtime.workspace
        new_client = Nanobot.from_config(
            config_path=config_path, workspace=str(workspace)
        )
        old = self._client
        self._client = new_client
        try:
            await old.aclose()
        except Exception:
            log.exception("Error cerrando la instancia anterior de nanobot")
        log.info("Agente recargado con config %s", config_path)

    async def session_snapshot(self, chat_id: int):
        """SessionSnapshot de un chat, o None si no existe."""
        return await self._client.sessions.get(self.session_key(chat_id))

    async def compact_session(self, chat_id: int):
        """Compacta la sesión (resumen + archivo en memory/history.jsonl)."""
        return await self._client.runtime.compact_idle_session(self.session_key(chat_id))

    async def run(
        self, message: str, *, chat_id: int = 0, user_id: int = 0, ephemeral: bool = False
    ) -> RunResult:
        """Ejecución sin streaming (útil para pruebas y usos simples).

        `ephemeral=True` no persiste el turno en la sesión (ahorra tokens).
        """
        return await self._client.run(
            message,
            session_key=self.session_key(chat_id),
            channel="telegram",
            chat_id=str(chat_id),
            sender_id=str(user_id),
            ephemeral=ephemeral,
        )

    async def sessions(self):  # list[SessionInfo]
        return await self._client.sessions.list()

    @property
    def default_model(self) -> str | None:
        try:
            return self._client.runtime.model
        except Exception:  # pragma: no cover - runtime aún no inicializada
            return None

    @property
    def workspace(self) -> Path:
        return Path(self._client.runtime.workspace)

    @property
    def tool_registry(self):
        """Registry vivo de herramientas del agente (para registrar herramientas de plugins)."""
        return self._client.tool_registry

    async def close(self) -> None:
        try:
            await self._client.aclose()
        except Exception:  # pragma: no cover
            log.exception("Error cerrando nanobot")


def ensure_media_dir(settings: Settings) -> Path:
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    return settings.media_dir
