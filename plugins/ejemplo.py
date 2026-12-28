"""Ejemplo de plugin externo para nanobot-telegram.

Copia este archivo, renómbralo y define `PLUGIN` con una subclase de
`bot.plugins.base.Plugin`. El gestor lo descubre automáticamente en el
directorio `plugins/` al arrancar el bot.

Controla qué plugins se cargan con la variable PLUGINS del .env
(coma-separada; vacía o `*` = todos).

Este ejemplo añade la herramienta de agente `get_quote` (una cita
aleatoria) y el comando de Telegram /quote.
"""

from __future__ import annotations

from pyrogram import Client
from pyrogram.types import Message

from bot.plugins.base import CommandSpec, FunctionTool, Plugin, object_schema

QUOTES = [
    "La simplicidad es la máxima sofisticación. — Leonardo da Vinci",
    "Primero resuelve el problema. Después escribe el código. — John Johnson",
    "Los programas deben escribirse para que los lean las personas, "
    "e incidentalmente para que los ejecuten las máquinas. — Abelson y Sussman",
]


class QuotePlugin(Plugin):
    name = "quotes"
    description = "Citas aleatorias (plugin de ejemplo)"

    async def get_quote(self) -> str:
        import random

        return random.choice(QUOTES)

    def agent_tools(self):
        # Herramienta que el agente nanobot podrá invocar por su cuenta
        return [
            FunctionTool(
                "get_quote",
                "Devuelve una cita motivacional aleatoria sobre programación.",
                object_schema({}),
                self.get_quote,
            )
        ]

    def telegram_commands(self):
        return [
            CommandSpec(
                names=["quote", "cita"],
                help="una cita aleatoria (plugin de ejemplo)",
                callback=self.cmd_quote,
            )
        ]

    async def cmd_quote(self, client: Client, message: Message) -> None:
        await message.reply(await self.get_quote())


# El gestor busca este atributo: la clase Plugin a cargar
PLUGIN = QuotePlugin
