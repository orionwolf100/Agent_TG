"""Ahorro de tokens para el bot de Telegram.

Tres palancas sobre el coste real (los tokens de contexto del agente):

1. **Recorte de entrada**: los mensajes gigantes (textos pegados) se
   truncan antes de entrar al agente (ECONOMY_MAX_INPUT_CHARS).
2. **Auto-compacción**: cuando un chat acumula demasiados turnos, se
   compacta su historial: una única llamada de resumen archiva la
   conversación en `memory/history.jsonl` y deja en la sesión solo el
   resumen, de modo que los turnos siguientes envían mucho menos contexto.
   (El gateway de nanobot hace esto solo; el SDK que usamos no arranca
   ese scheduler, por eso lo hacemos aquí tras cada turno.)
3. **Estadísticas**: /stats muestra los tokens de entrada/salida por
   chat para poder ver el efecto (los valores vienen del `usage` real
   del proveedor cuando está disponible).

Variables de entorno:
    ECONOMY_ENABLED=true                  (clip + auto-compacción)
    ECONOMY_MAX_INPUT_CHARS=8000          (0 = sin recorte)
    ECONOMY_COMPACT_AFTER_TURNS=40        (0 = nunca auto-compactar)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .agent import Agent

log = logging.getLogger(__name__)


@dataclass
class ChatUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    runs: int = 0
    compactions: int = 0

    def add(self, usage) -> None:
        if usage is None:
            return
        self.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        self.total_tokens += int(getattr(usage, "total_tokens", 0) or 0)


@dataclass
class EconomySettings:
    enabled: bool = True
    max_input_chars: int = 8000
    compact_after_turns: int = 40


@dataclass
class _ChatState:
    usage: ChatUsage = field(default_factory=ChatUsage)


class TokenEconomy:
    def __init__(self, agent: Agent, settings: EconomySettings) -> None:
        self.agent = agent
        self.settings = settings
        self._chats: dict[int, _ChatState] = {}

    # --------------------------------------------------------- entrada

    def clip_input(self, text: str) -> str:
        """Trunca mensajes entrantes enormes (ahorra tokens de entrada)."""
        limit = self.settings.max_input_chars if self.settings.enabled else 0
        if not limit or len(text) <= limit:
            return text
        note = f"\n\n[... mensaje recortado: {len(text) - limit} caracteres omitidos]"
        return text[:limit] + note

    # ------------------------------------------------------------ uso

    def record(self, chat_id: int, usage) -> None:
        self._chats.setdefault(chat_id, _ChatState()).usage.add(usage)

    def note_compaction(self, chat_id: int) -> None:
        self._chats.setdefault(chat_id, _ChatState()).usage.compactions += 1

    def stats_text(self, chat_id: int) -> str:
        chat = self._chats.get(chat_id)
        u = chat.usage if chat else None
        if u is None or (u.runs == 0 and u.total_tokens == 0 and u.compactions == 0):
            return "📊 Todavía no hay datos de uso en este chat."
        u = chat.usage
        total_chats = len(self._chats)
        global_total = sum(c.usage.total_tokens for c in self._chats.values())
        return (
            "📊 <b>Uso de tokens</b>\n"
            f"<b>Este chat</b>\n"
            f"• Turnos: {u.runs} · Compacciones: {u.compactions}\n"
            f"• Entrada: {u.input_tokens:,} tok · Salida: {u.output_tokens:,} tok · "
            f"Total: {u.total_tokens:,} tok\n"
            f"<b>Global</b> ({total_chats} chats): {global_total:,} tok"
        )

    def _count_run(self, chat_id: int) -> None:
        self._chats.setdefault(chat_id, _ChatState()).usage.runs += 1

    # ------------------------------------------------------ compacción

    async def count_turns(self, chat_id: int) -> int:
        """Turnos de usuario acumulados en la sesión del chat."""
        snapshot = await self.agent.session_snapshot(chat_id)
        if snapshot is None:
            return 0
        return sum(1 for m in snapshot.messages if m.get("role") == "user")

    async def maybe_compact(self, chat_id: int) -> str | None:
        """Compacta el historial si el chat superó el umbral de turnos.

        Devuelve un resumen de la operación o None si no se compactó.
        """
        if not self.settings.enabled or not self.settings.compact_after_turns:
            return None
        try:
            turns = await self.count_turns(chat_id)
        except Exception:
            log.exception("No se pudo contar los turnos del chat %s", chat_id)
            return None
        if turns < self.settings.compact_after_turns:
            return None
        summary = await self.compact_now(chat_id)
        return summary

    async def compact_now(self, chat_id: int) -> str | None:
        """Compacta ya la sesión (llamada de resumen única) y actualiza stats."""
        summary = await self.agent.compact_session(chat_id)
        self.note_compaction(chat_id)
        log.info("Sesión %s compactada tras agotar umbral", Agent.session_key(chat_id))
        return summary

    # -------------------------------------------------------- para handlers

    def on_run_completed(self, chat_id: int, usage) -> None:
        self._count_run(chat_id)
        self.record(chat_id, usage)


def economy_from_env() -> EconomySettings:
    import os

    def flag(name: str, default: bool) -> bool:
        raw = os.environ.get(name)
        if raw is None or not raw.strip():
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    def to_int(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, "") or default)
        except ValueError:
            return default

    return EconomySettings(
        enabled=flag("ECONOMY_ENABLED", True),
        max_input_chars=max(0, to_int("ECONOMY_MAX_INPUT_CHARS", 8000)),
        compact_after_turns=max(0, to_int("ECONOMY_COMPACT_AFTER_TURNS", 40)),
    )
