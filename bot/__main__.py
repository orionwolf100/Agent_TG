"""Punto de entrada: `python -m bot`."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import os
import sys
import time

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.handlers import RawUpdateHandler

from .agent import DATA_DIR, Agent, bootstrap_config
from .config import load_settings
from .handlers import register
from .multiapi import MultiAPIManager
from .plugins import PluginManager
from .state import set_app

log = logging.getLogger("nanobot-telegram")


def build_client(settings) -> Client:
    return Client(
        name="nanobot-telegram",
        api_id=settings.api_id,
        api_hash=settings.api_hash,
        bot_token=settings.bot_token,
        workdir="data",  # archivo de sesión de Telegram en ./data
        parse_mode=ParseMode.HTML,
    )


async def start_with_defense(app: Client) -> None:
    """Arranca el cliente defendiéndose de sesiones corruptas/conflictivas.

    Si la sesión commiteada quedó en mal estado (apagones del runner, dos
    instancias con la misma sesión…), se borra y se vuelve a autenticar
    (el login de un bot con su token es gratis e instantáneo).
    """
    try:
        await app.start()
        return
    except Exception as exc:
        log.error("Fallo al iniciar la sesión de Telegram: %r — regenerando sesión", exc)
    for session_file in DATA_DIR.glob("*.session*"):
        log.warning("Eliminando sesión posiblemente corrupta: %s", session_file)
        session_file.unlink(missing_ok=True)
    with contextlib.suppress(Exception):
        await app.stop()
    await app.start()  # reintento único: re-login con el bot_token
    log.info("Sesión regenerada y login correcto")


async def announce_online(app: Client, me, agent: Agent, settings, multiapi) -> None:
    """Avisa por Telegram a los usuarios autorizados de que el bot funciona."""
    keys = sum(len(p.keys) for p in multiapi.pools) if multiapi else 0
    text = (
        f"🟢 <b>Bot en línea</b> — @{me.username}\n"
        f"• Modelo: <code>{agent.default_model}</code>\n"
        + (f"• Pool de claves: {keys} (rotación activa)\n" if keys else "")
        + "• Escribe /start o cualquier mensaje para probarlo.\n"
        "Si te escribo pero no respondo a tus mensajes, revisa que tu "
        "user_id esté en ALLOWED_USERS."
    )
    targets = list(settings.allowed_users)
    chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    with contextlib.suppress(ValueError):
        targets.append(int(chat_id))
    for user_id in dict.fromkeys(targets):  # sin duplicados
        with contextlib.suppress(Exception):  # usuarios que nunca iniciaron el chat dan error
            await app.send_message(user_id, text, parse_mode=ParseMode.HTML)
            log.info("Aviso de arranque enviado a %s", user_id)


async def async_main() -> None:
    settings = load_settings()

    # Resuelve o genera el config.json de nanobot (auto-bootstrap con XKIRO_API_KEY)
    config_path = bootstrap_config(settings)
    if config_path is not None:
        settings = dataclasses.replace(settings, nanobot_config_path=config_path)
        log.info("Config de nanobot: %s", config_path)

    # Multi-API: pool de claves del mismo proveedor con rotación
    # (entorno + claves guardadas con /api add en data/api_keys.json)
    multiapi = MultiAPIManager.from_env()
    if multiapi and multiapi.pools:
        # config en data/nanobot/config.json (la misma ruta que el bootstrap,
        # para que las sesiones del agente vivan siempre en data/nanobot/sessions)
        config_path = multiapi.build_config(
            settings.nanobot_config_path, DATA_DIR / "nanobot" / "config.json"
        )
        settings = dataclasses.replace(settings, nanobot_config_path=config_path)
        log.info(
            "MultiAPI activo: %d claves en %d pool(s)",
            sum(len(p.keys) for p in multiapi.pools), len(multiapi.pools),
        )

    app = build_client(settings)
    set_app(app)  # disponible para las herramientas del agente (send_document)
    agent = await Agent.create(settings)

    # Plugins: herramientas del agente + comandos de Telegram
    manager = PluginManager(settings)
    await manager.load()
    tools = manager.register_agent_tools(agent)
    log.info("Plugins: %d cargados, %d herramientas de agente",
             len(manager.plugins), tools)

    register(app, agent, settings, manager, multiapi)

    if settings.allowed_users:
        log.info("ALLOWED_USERS activo: %s", sorted(settings.allowed_users))

    try:
        await start_with_defense(app)
        me = await app.get_me()
        log.info("Bot @%s en línea — modelo: %s", me.username, agent.default_model)
        # Avisar a los usuarios autorizados SOLO la primera vez que el bot
        # arranca (los relevos de CI no deben alertar cada pocas horas)
        marker = DATA_DIR / ".announced"
        if not marker.exists():
            with contextlib.suppress(Exception):
                await announce_online(app, me, agent, settings, multiapi)
            with contextlib.suppress(OSError):
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                marker.write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
        # Diagnóstico: registrar cada update crudo que llega de Telegram
        # (si no aparecen, hay problema de sesión/autenticación)
        async def _log_update(_client, update, users, chats):
            name = type(update).__name__
            msg = getattr(update, "message", None) or getattr(update, "edited_message", None)
            if msg is not None and getattr(msg, "chat", None) is not None:
                log.info(
                    "⬅️ %s chat=%s from=%s outgoing=%s texto=%r",
                    name,
                    getattr(getattr(msg, "chat", None), "id", "?"),
                    getattr(getattr(msg, "from_user", None), "id", "?"),
                    getattr(msg, "outgoing", False),
                    (getattr(msg, "text", None) or "")[:40],
                )
                return
            # update sin mensaje parseable: log crudo para diagnóstico
            raw = repr(update)
            log.info(
                "⬅️ %s SIN PARSEAR users=%s chats=%s raw=%s",
                name,
                list(users or {})[:5], list(chats or {})[:5], raw[:300],
            )

        app.add_handler(RawUpdateHandler(_log_update), -1)
        await asyncio.Event().wait()  # correr indefinidamente
    finally:
        with contextlib.suppress(Exception):
            await manager.teardown()
        with contextlib.suppress(Exception):
            await agent.close()
        with contextlib.suppress(Exception):
            await app.stop()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        print("\nAdiós 👋")
        sys.exit(0)
    # SystemExit se propaga TAL CUAL (con su código y mensaje): si el bot
    # no puede arrancar por configuración, el run de CI debe FALLAR y
    # subir el bot.log en vez de "success" silencioso.


if __name__ == "__main__":
    main()
