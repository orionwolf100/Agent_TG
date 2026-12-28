"""Punto de entrada: `python -m bot`."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import sys
from pathlib import Path

from pyrogram import Client
from pyrogram.enums import ParseMode

from .agent import DATA_DIR, Agent, bootstrap_config
from .config import load_settings
from .handlers import register
from .multiapi import MultiAPIManager
from .plugins import PluginManager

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
    agent = await Agent.create(settings)

    # Plugins: herramientas del agente + comandos de Telegram
    manager = PluginManager(settings)
    await manager.load()
    tools = manager.register_agent_tools(agent)
    log.info("Plugins: %d cargados, %d herramientas de agente",
             len(manager.plugins), tools)

    register(app, agent, settings, manager, multiapi)

    try:
        await app.start()
        me = await app.get_me()
        log.info("Bot @%s en línea — modelo: %s", me.username, agent.default_model)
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
