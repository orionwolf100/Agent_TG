"""Plugin de super-buscador: Perplexica (buscador IA de GitHub) y SearXNG.

Perplexica (https://github.com/ItzCrazyKns/Perplexica) es un motor de
búsqueda con IA open source (estilo Perplexity): sintetiza una respuesta
con citas a partir de resultados reales. Este plugin expone su API al
agente nanobot y añade el comando /search.

SearXNG (https://github.com/searxng/searxng) se ofrece como backend
alternativo de resultados "en crudo".

Variables de entorno:
    SEARCH_BACKEND=auto|perplexica|searxng     (defecto: auto)
    PERPLEXICA_URL=http://localhost:3000
    PERPLEXICA_KEY=sk-...                      (clave del proveedor LLM de Perplexica)
    PERPLEXICA_CHAT_PROVIDER=openai            (openai, anthropic, ollama, …)
    PERPLEXICA_EMBEDDING_PROVIDER=openai
    PERPLEXICA_MODE=speed|balanced|quality     (defecto: speed)
    SEARXNG_URL=http://localhost:8080          (debe tener format=json activado)
    SEARXNG_MAX_RESULTS=5
"""

from __future__ import annotations

import html
import logging

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.types import Message

from nanobot.agent.tools.base import Tool

from .base import CommandSpec, FunctionTool, Plugin, object_schema
from .http import json_request

log = logging.getLogger(__name__)

PERPLEXICA_FOCUS = ("web", "discussions", "academic")


def build_perplexica_payload(query: str, *, focus: str, mode: str,
                             chat_provider: str, embedding_provider: str,
                             key: str) -> dict:
    """Cuerpo de POST /api/search de Perplexica (versión actual del repo)."""
    model = {"providerId": chat_provider}
    if key:
        model["key"] = key
    embedding = {"providerId": embedding_provider}
    if key:
        embedding["key"] = key
    return {
        "query": query,
        "optimizationMode": mode,
        "sources": [focus],
        "chatModel": model,
        "embeddingModel": embedding,
        "history": [],
        "stream": False,
    }


def format_perplexica_result(data: dict) -> str:
    """Respuesta de Perplexica -> texto para el agente (mensaje + fuentes)."""
    message = (data.get("message") or "").strip()
    parts = [message or "(sin respuesta)"]
    sources = data.get("sources") or []
    lines = []
    for source in sources[:10]:
        if not isinstance(source, dict):
            continue
        title = source.get("title") or source.get("name") or source.get("url") or "sin título"
        url = source.get("url") or source.get("pageUrl") or ""
        if url:
            lines.append(f"- {title} — {url}")
    if lines:
        parts.append("\nFuentes:\n" + "\n".join(lines))
    return "\n".join(parts)


def format_searxng_results(data: dict, limit: int) -> str:
    """Resultados de SearXNG -> texto para el agente."""
    results = data.get("results") or []
    if not results:
        return "Sin resultados."
    lines = []
    for item in results[:limit]:
        title = (item.get("title") or "").strip() or "(sin título)"
        url = item.get("url") or ""
        snippet = (item.get("content") or "").strip()[:300]
        line = f"- {title}\n  {url}"
        if snippet:
            line += f"\n  {snippet}"
        lines.append(line)
    return "\n".join(lines)


class SearchPlugin(Plugin):
    name = "search"
    description = "Super-buscador IA (Perplexica) y búsqueda web (SearXNG)"

    # --------------------------------------------------------------- setup

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.perplexica_url = (self.env("PERPLEXICA_URL") or "").rstrip("/")
        self.perplexica_key = self.env("PERPLEXICA_KEY", "")
        self.chat_provider = self.env("PERPLEXICA_CHAT_PROVIDER", "openai")
        self.embedding_provider = self.env("PERPLEXICA_EMBEDDING_PROVIDER", "") or self.chat_provider
        self.mode = self.env("PERPLEXICA_MODE", "speed")
        self.perplexica_timeout = float(self.env("PERPLEXICA_TIMEOUT", "120"))
        self.searxng_url = (self.env("SEARXNG_URL") or "").rstrip("/")
        self.searxng_max = int(self.env("SEARXNG_MAX_RESULTS", "5") or 5)
        self.backend = self.env("SEARCH_BACKEND", "auto") or "auto"

    def perplexica_ready(self) -> bool:
        return bool(self.perplexica_url)

    def searxng_ready(self) -> bool:
        return bool(self.searxng_url)

    def is_configured(self) -> bool:
        return self.perplexica_ready() or self.searxng_ready()

    # ------------------------------------------------------- búsquedas

    async def perplexica_search(self, query: str, focus: str = "web") -> str:
        if focus not in PERPLEXICA_FOCUS:
            focus = "web"
        payload = build_perplexica_payload(
            query,
            focus=focus,
            mode=self.mode if self.mode in {"speed", "balanced", "quality"} else "speed",
            chat_provider=self.chat_provider,
            embedding_provider=self.embedding_provider,
            key=self.perplexica_key,
        )
        data = await json_request(
            "POST",
            f"{self.perplexica_url}/api/search",
            json_body=payload,
            headers={"Content-Type": "application/json"},
            timeout=self.perplexica_timeout,
        )
        if not isinstance(data, dict):
            raise RuntimeError(f"Respuesta inesperada de Perplexica: {str(data)[:200]}")
        if data.get("error"):
            raise RuntimeError(f"Perplexica: {data['error']}")
        return format_perplexica_result(data)

    async def searxng_search(self, query: str, limit: int | None = None) -> str:
        data = await json_request(
            "GET",
            f"{self.searxng_url}/search",
            params={"q": query, "format": "json"},
            timeout=30.0,
        )
        if not isinstance(data, dict):
            raise RuntimeError("SearXNG no devolvió JSON (¿está format=json activado?)")
        return format_searxng_results(data, limit or self.searxng_max)

    async def unified_search(self, query: str) -> tuple[str, str]:
        """(respuesta, backend_usado). Elige backend según configuración."""
        backend = self.backend
        if backend == "auto":
            backend = "perplexica" if self.perplexica_ready() else "searxng"
        if backend == "perplexica" and self.perplexica_ready():
            return await self.perplexica_search(query), "Perplexica"
        if backend == "searxng" and self.searxng_ready():
            return await self.searxng_search(query), "SearXNG"
        raise RuntimeError(
            "Buscador no configurado: define PERPLEXICA_URL (buscador IA) o "
            "SEARXNG_URL (búsqueda web) en .env"
        )

    # -------------------------------------------------- herramientas agente

    def agent_tools(self) -> list[Tool]:
        tools: list[Tool] = []
        if self.perplexica_ready():
            tools.append(FunctionTool(
                "ai_search",
                "Busca en la web con Perplexica (motor de búsqueda con IA) y devuelve una "
                "respuesta sintetizada con fuentes citadas. Úsalo para preguntas que "
                "necesiten información actual de internet.",
                object_schema(
                    {
                        "query": {"type": "string", "description": "Consulta de búsqueda"},
                        "focus": {
                            "type": "string",
                            "enum": list(PERPLEXICA_FOCUS),
                            "description": "web=general, discussions=foros/redes, academic=artículos",
                        },
                    },
                    required=["query"],
                ),
                self.perplexica_search,
            ))
        if self.searxng_ready():
            tools.append(FunctionTool(
                "web_search_quick",
                "Búsqueda web rápida con SearXNG: devuelve títulos, enlaces y fragmentos "
                "de resultados (sin síntesis del LLM).",
                object_schema(
                    {
                        "query": {"type": "string"},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 20},
                    },
                    required=["query"],
                ),
                self.searxng_search,
            ))
        return tools

    # -------------------------------------------------- comandos Telegram

    def telegram_commands(self) -> list[CommandSpec]:
        return [
            CommandSpec(
                names=["search", "buscar"],
                help="búsqueda con IA (/search <i>consulta</i>)",
                callback=self.cmd_search,
                enabled=self.is_configured(),
            ),
        ]

    async def cmd_search(self, client: Client, message: Message) -> None:
        query = (message.text or "").split(maxsplit=1)
        if len(query) < 2:
            await message.reply(
                "Uso: <code>/search &lt;consulta&gt;</code>\nEjemplo: <code>/search últimas "
                "noticias de IA</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        query_text = query[1].strip()
        placeholder = await message.reply("🔍 Buscando…")
        try:
            answer, backend = await self.unified_search(query_text)
            header = f"🔎 <b>Resultado ({backend})</b>\n\n"
            await placeholder.edit_text(
                _as_html(header, answer), parse_mode=ParseMode.HTML
            )
        except Exception as exc:
            log.exception("Error en /search")
            await placeholder.edit_text(f"💥 {html.escape(str(exc)[:400])}")


def _as_html(header: str, text: str) -> str:
    """Renderiza texto del buscador como HTML seguro (URLs -> enlaces)."""
    import re

    escaped = html.escape(text, quote=False)
    escaped = re.sub(
        r"(https?://[^\s<>]+)",
        lambda m: f'<a href="{m.group(1)}">{m.group(1)}</a>',
        escaped,
    )
    return header + escaped


# El gestor de plugins busca este atributo
PLUGIN = SearchPlugin
