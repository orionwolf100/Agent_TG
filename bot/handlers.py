"""Handlers de Telegram: comandos, mensajes, streaming y edición throttled."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from pyrogram import Client, filters
from pyrogram.enums import ChatAction, ChatType, ParseMode
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.handlers import MessageHandler
from pyrogram.types import Message

from nanobot import (
    STREAM_EVENT_RUN_COMPLETED,
    STREAM_EVENT_TEXT_COMPLETED,
    STREAM_EVENT_RUN_FAILED,
    STREAM_EVENT_TEXT_DELTA,
    STREAM_EVENT_TOOL_COMPLETED,
    STREAM_EVENT_TOOL_STARTED,
    RunStream,
)

from .agent import DATA_DIR, Agent
from .config import Settings
from .economy import EconomySettings, TokenEconomy, economy_from_env
from .formatting import markdown_to_telegram_html, split_html_chunks, truncate_plain
from .history import export_path, format_sessions_list, render_history_md
from .utils import download_media

log = logging.getLogger(__name__)

THINKING = "💭 Pensando…"

_CHAT_OR_GROUP = filters.private | filters.group


class _RuntimeSettings:
    """Ajustes mutables en caliente (comando /config)."""

    _TABLE = {
        "streaming": ("stream_edits", "bool", "edición en vivo del mensaje (streaming)"),
        "edit_interval": ("edit_interval", "float", "segundos mínimos entre ediciones"),
        "groups": ("groups_enabled", "bool", "responder en grupos (mención/respuesta)"),
        "media": ("media_enabled", "bool", "aceptar fotos/documentos/notas de voz"),
        "economy": ("econ_enabled", "bool", "ahorro de tokens (recorte + auto-compacción)"),
        "max_input": ("econ_max_input", "int", "recorte de mensajes largos (caracteres, 0=nunca)"),
        "compact_after": ("econ_compact", "int", "turnos antes de auto-compactar (0=nunca)"),
    }

    def __init__(self, settings: Settings, economy: EconomySettings) -> None:
        self.stream_edits = settings.stream_edits
        self.edit_interval = settings.edit_interval
        self.groups_enabled = settings.groups_enabled
        self.media_enabled = settings.media_enabled
        self.econ_enabled = economy.enabled
        self.econ_max_input = economy.max_input_chars
        self.econ_compact = economy.compact_after_turns

    def render(self) -> str:
        lines = ["⚙️ <b>Ajustes del bot</b> (cámbialos con /config &lt;clave&gt; &lt;valor&gt;)", ""]
        for key, (attr, kind, help_text) in self._TABLE.items():
            value = getattr(self, attr)
            lines.append(f"• <code>{key}</code> = <b>{value}</b> — {help_text}")
        lines.append(
            "\nOtros ajustes (fijos, en .env): modelo por defecto "
            "(<code>/model</code> por chat), allowlist, límites de medios…"
        )
        return "\n".join(lines)

    def set(self, key: str, raw_value: str) -> tuple[bool, str]:
        """Aplica un ajuste. Devuelve (ok, mensaje)."""
        entry = self._TABLE.get(key.lower())
        if entry is None:
            return False, f"Clave desconocida: {key}. Válidas: {', '.join(self._TABLE)}"
        attr, kind, _help = entry
        try:
            if kind == "bool":
                value = raw_value.lower() in {"1", "true", "si", "sí", "on", "yes"}
            elif kind == "float":
                value = float(raw_value)
                if value < 0.5:
                    return False, "El valor mínimo es 0.5"
            else:
                value = max(0, int(raw_value))
        except ValueError:
            return False, f"Valor inválido para {key} (se espera {kind})"

        setattr(self, attr, value)
        return True, f"✅ {key} = {value}"


def _apply_economy(runtime: _RuntimeSettings, economy: TokenEconomy) -> None:
    """Sincroniza los ajustes de economía mutables con el módulo."""
    economy.settings.enabled = runtime.econ_enabled
    economy.settings.max_input_chars = runtime.econ_max_input
    economy.settings.compact_after_turns = runtime.econ_compact

HELP_BASE = (
    "<b>🤖 nanobot en Telegram</b>\n"
    "Un agente de IA completo (HKUDS nanobot) en tu chat: archivos, shell, web y memoria.\n\n"
    "<b>Comandos</b>\n"
    "/new — empieza una conversación nueva (borra el historial de este chat)\n"
    "/history — 📜 chats guardados · /history export — descarga el historial en MD\n"
    "/clear — limpia la sesión de este chat · /clear all confirm — todas\n"
    "/config — ⚙️ ajustes y cambio en caliente de parámetros\n"
    "/api — 🔑 panel de proveedores y claves (add/del/keys)\n"
    "/model — muestra el modelo · /model &lt;modelo&gt; — cambia el modelo en este chat\n"
    "/skills — 🧠 skills del agente · /tools — 🔧 herramientas disponibles\n"
    "/cancel — cancela la respuesta en curso\n"
    "/stats — uso de tokens (ahorro y consumo)\n"
    "/compact — compacta el historial para ahorrar tokens\n"
    "/keys — 🔑 estado del pool de claves Multi-API\n"
    "/plugins — estado de los plugins cargados\n"
    "/id — ids de este chat y de tu usuario\n"
    "/help — esta ayuda\n\n"
    "<b>Consejos</b>\n"
    "• Mándame texto, fotos, documentos o notas de voz.\n"
    "• En grupos: mencióname (@bot) o responde a uno de mis mensajes.\n"
    "• Cada chat mantiene su propio historial de conversación."
)


def help_text(plugin_manager=None) -> str:
    """Ayuda base + comandos aportados por plugins."""
    if plugin_manager is None or not plugin_manager.commands:
        return HELP_BASE
    return HELP_BASE + "\n\n" + plugin_manager.help_lines()


class NanoTelegramBot:
    """Estado compartido del bot: runs activos, overrides de modelo y plugins."""

    def __init__(
        self,
        app: Client,
        agent: Agent,
        settings: Settings,
        plugin_manager=None,
        multiapi=None,
    ) -> None:
        self.app = app
        self.agent = agent
        self.settings = settings
        self.plugins = plugin_manager
        self.multiapi = multiapi
        self.economy = TokenEconomy(agent, economy_from_env())
        self.runtime = _RuntimeSettings(settings, self.economy.settings)
        self.active_runs: dict[int, RunStream] = {}
        self.model_overrides: dict[int, str] = {}
        self._chat_locks: dict[int, asyncio.Lock] = {}
        self._denied_at: dict[int, float] = {}
        self._pending_compactions: set[asyncio.Task] = set()

    # ------------------------------------------------------------ utilidades

    def _lock_for(self, chat_id: int) -> asyncio.Lock:
        return self._chat_locks.setdefault(chat_id, asyncio.Lock())

    def _user_allowed(self, user_id: int) -> bool:
        allowed = self.settings.allowed_users
        return not allowed or user_id in allowed

    async def _typing_loop(self, chat_id: int, stop: asyncio.Event) -> None:
        """Mantiene el indicador “escribiendo…” mientras corre el agente."""
        while not stop.is_set():
            with contextlib.suppress(Exception):
                await self.app.send_chat_action(chat_id, ChatAction.TYPING)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=4.0)

    # -------------------------------------------------------------- comandos

    async def cmd_start(self, _client: Client, message: Message) -> None:
        name = message.from_user.first_name if message.from_user else ""
        greeting = f"¡Hola{', ' + name if name else ''}! 👋\n\n"
        await message.reply(greeting + help_text(self.plugins), parse_mode=ParseMode.HTML)

    async def cmd_help(self, _client: Client, message: Message) -> None:
        await message.reply(help_text(self.plugins), parse_mode=ParseMode.HTML)

    async def cmd_plugins(self, _client: Client, message: Message) -> None:
        if self.plugins is None:
            await message.reply("Sistema de plugins no inicializado.")
            return
        text = "<b>🔌 Plugins cargados</b>\n" + self.plugins.status_lines()
        await message.reply(text, parse_mode=ParseMode.HTML)

    async def cmd_new(self, _client: Client, message: Message) -> None:
        await self.agent.clear_session(message.chat.id)
        await message.reply("🆕 Conversación nueva: historial de este chat borrado.")

    async def cmd_id(self, _client: Client, message: Message) -> None:
        user = message.from_user
        parts = [f"<b>chat_id</b>: <code>{message.chat.id}</code>"]
        if user:
            parts.append(f"<b>user_id</b>: <code>{user.id}</code> (para ALLOWED_USERS)")
        await message.reply("\n".join(parts), parse_mode=ParseMode.HTML)

    async def cmd_cancel(self, _client: Client, message: Message) -> None:
        run = self.active_runs.get(message.chat.id)
        if run is None or run.done:
            await message.reply("No tengo nada en curso en este chat.")
            return
        await run.cancel()
        await message.reply("⏹ Cancelado.")

    async def cmd_history(self, _client: Client, message: Message) -> None:
        """/history — lista de chats guardados · /history export — MD de este chat."""
        args = (message.text or "").split(maxsplit=1)
        sub = args[1].strip().lower() if len(args) > 1 else ""

        if sub in {"export", "exp", "md", "exportar"}:
            snapshot = await self.agent.session_snapshot(message.chat.id)
            if snapshot is None or not snapshot.messages:
                await message.reply("Este chat aún no tiene historial que exportar.")
                return
            path = export_path(message.chat.id, DATA_DIR)
            path.write_text(render_history_md(snapshot, message.chat.id), encoding="utf-8")
            await message.reply_document(
                str(path),
                caption="📜 Historial de esta conversación en Markdown",
            )
            return

        sessions = await self.agent.list_sessions()
        await message.reply(format_sessions_list(sessions, message.chat.id), parse_mode=ParseMode.HTML)

    async def cmd_clear(self, _client: Client, message: Message) -> None:
        """/clear — limpia la sesión de este chat · /clear all confirm — todas."""
        args = (message.text or "").split(maxsplit=2)
        if len(args) >= 2 and args[1].lower() == "all":
            if len(args) < 3 or args[2].lower() not in {"confirm", "si", "sí", "yes"}:
                await message.reply(
                    "⚠️ Esto borrará TODAS las conversaciones de todos los chats.\n"
                    "Si estás seguro, escribe: <code>/clear all confirm</code>",
                    parse_mode=ParseMode.HTML,
                )
                return
            removed = await self.agent.delete_telegram_sessions()
            await message.reply(f"🧹 Borradas {removed} conversaciones de todos los chats.")
            return
        await self.agent.clear_session(message.chat.id)
        await message.reply("🧹 Sesión de este chat limpiada (equivale a /new).")

    async def cmd_config(self, _client: Client, message: Message) -> None:
        """/config — ajustes del bot · /config <clave> <valor> — cambiarlos."""
        args = (message.text or "").split(maxsplit=2)
        if len(args) < 3:
            await message.reply(self.runtime.render(), parse_mode=ParseMode.HTML)
            return
        ok, result = self.runtime.set(args[1], args[2])
        if ok:
            _apply_economy(self.runtime, self.economy)
        await message.reply(result, parse_mode=ParseMode.HTML if not ok else None)

    async def cmd_api(self, _client: Client, message: Message) -> None:
        """/api — panel de proveedores y claves (Multi-API)."""
        import html as _html

        args = (message.text or "").split(maxsplit=1)
        sub = args[1].strip() if len(args) > 1 else ""

        if not sub or sub.lower() in {"status", "estado"}:
            model = self.agent.default_model or "?"
            override = self.model_overrides.get(message.chat.id)
            pool = self.multiapi.default_pool if self.multiapi else None
            lines = [
                "🔑 <b>Panel de APIs</b>",
                f"• Modelo activo: <code>{_html.escape(str(override or model))}</code>"
                + (" (override de este chat)" if override else ""),
                f"• Proveedor del config: <code>{_html.escape(str(model))}</code>",
                "• Pool Multi-API: "
                + (f"{len(pool.keys)} claves · {pool.strategy} · {pool.model}" if pool else "inactivo"),
                "",
                "Gestión:",
                "• <code>/api add &lt;claves&gt;</code> — añadir (admite varias, separadas por comas)",
                "• <code>/api del &lt;n&gt;</code> — eliminar la clave n-ésima",
                "• <code>/api keys</code> — estado de las claves",
                "• <code>/model &lt;proveedor/modelo&gt;</code> — cambiar de modelo",
            ]
            await message.reply("\n".join(lines), parse_mode=ParseMode.HTML)
            return

        parts = sub.split(maxsplit=1)
        action = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""

        if action in {"keys", "list", "claves"}:
            if self.multiapi and self.multiapi.pools:
                await message.reply(self.multiapi.status_text(), parse_mode=ParseMode.HTML)
            else:
                await message.reply("No hay pool de claves activo (/keys).")
            return

        if action in {"add", "nueva", "añadir"}:
            if not rest:
                await message.reply("Uso: <code>/api add &lt;clave&gt;</code> (o varias separadas por comas)")
                return
            await self._api_add(message, rest)
            return

        if action in {"del", "rm", "borrar"}:
            if not rest.isdigit():
                await message.reply("Uso: <code>/api del &lt;n&gt;</code> (n desde 1, ver /api keys)")
                return
            if self.multiapi is None or not self.multiapi.pools:
                await message.reply("No hay pool de claves activo.")
                return
            removed = self.multiapi.remove_key(int(rest))
            if removed is None:
                await message.reply("No hay clave con ese número.")
                return
            self.multiapi.save_store()
            if self.active_runs:
                await message.reply("⏳ Hay runs activos: el cambio se aplicará al reiniciar.")
            else:
                await self._api_rebuild(message)
            await message.reply(f"🗑 Clave {removed.masked} eliminada.")

        if action in {"model", "modelo"} and rest:
            # delegar en /model
            message.text = f"/model {rest}"
            await self.cmd_model(_client, message)

    async def _api_add(self, message: Message, raw_keys: str) -> None:
        import os

        if self.multiapi is None or not self.multiapi.pools:
            base_url = (
                os.environ.get("MULTI_API_BASE_URL", "").strip()
                or "https://api.xkiro.com/v1"
            )
            model = (
                os.environ.get("MULTI_API_MODEL", "").strip()
                or self.agent.default_model
                or "qwen/qwen3.8-omni-flash:free"
            )
            from .multiapi import MultiAPIManager as _M

            self.multiapi = _M.create_default_pool(base_url, model)
        try:
            added = self.multiapi.add_keys(raw_keys)
        except Exception as exc:
            await message.reply(f"💥 No pude añadir las claves: {str(exc)[:200]}")
            return
        if not added:
            await message.reply("ℹ️ Todas esas claves ya estaban en el pool.")
            return
        self.multiapi.save_store()
        if self.active_runs:
            await message.reply(
                f"➕ {len(added)} clave(s) añadidas y guardadas "
                f"(se activarán al reiniciar; ahora hay runs activos)."
            )
            return
        await self._api_rebuild(message)

    async def _api_rebuild(self, message: Message) -> None:
        """Regenera el config Multi-API y recarga el agente en caliente."""
        from .multiapi import DEFAULT_STORE

        config_out = DATA_DIR / "nanobot" / "config.json"
        config_path = self.multiapi.build_config(self.settings.nanobot_config_path, config_out)
        try:
            await self.agent.reload(config_path)
            await message.reply(
                f"✅ Pool actualizado y agente recargado en caliente "
                f"({len(self.multiapi.default_pool.keys)} claves). Guardado en "
                f"<code>{DEFAULT_STORE}</code>",
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            log.exception("Error recargando el agente tras /api")
            await message.reply(
                f"✅ Claves guardadas (se activarán al reiniciar). "
                f"La recarga en caliente falló: {str(exc)[:150]}"
            )

    async def cmd_skills(self, _client: Client, message: Message) -> None:
        """/skills — skills del agente disponibles en el workspace."""
        skills_dir = self.agent.workspace / "skills"
        found = []
        if skills_dir.is_dir():
            for child in sorted(skills_dir.iterdir()):
                skill_file = child / "SKILL.md"
                if child.is_dir() and skill_file.exists():
                    description = ""
                    try:
                        for line in skill_file.read_text(encoding="utf-8").splitlines():
                            if line.lower().startswith("description:"):
                                description = line.split(":", 1)[1].strip()[:80]
                                break
                    except Exception:
                        pass
                    found.append((child.name, description))
        if not found:
            await message.reply(
                "🧠 No hay skills personalizadas en el workspace.\n"
                "Añádelas como <code>workspace/skills/&lt;nombre&gt;/SKILL.md</code> "
                "(formato Agent Skills). El agente también trae herramientas nativas: /tools",
                parse_mode=ParseMode.HTML,
            )
            return
        lines = [f"🧠 <b>Skills del agente</b> ({len(found)})"]
        for name, description in found:
            lines.append(f"• <code>{name}</code>" + (f" — {description}" if description else ""))
        await message.reply("\n".join(lines), parse_mode=ParseMode.HTML)

    async def cmd_tools(self, _client: Client, message: Message) -> None:
        """/tools — herramientas que el agente puede invocar."""
        try:
            names = sorted(self.agent.tool_registry.tool_names)
        except Exception:
            names = []
        if not names:
            await message.reply("🔧 No hay herramientas registradas.")
            return
        per_line = 3
        rows = []
        for i in range(0, len(names), per_line):
            rows.append(" · ".join(f"<code>{n}</code>" for n in names[i:i + per_line]))
        await message.reply(
            f"🔧 <b>Herramientas del agente</b> ({len(names)}):\n" + "\n".join(rows),
            parse_mode=ParseMode.HTML,
        )

    async def cmd_keys(self, _client: Client, message: Message) -> None:
        if self.multiapi is None or not self.multiapi.pools:
            await message.reply(
                "No hay pool de claves activo.\n"
                "Configúralo con MULTI_API_KEYS (varias claves separadas por comas) "
                "o MULTI_API_CONFIG (pools en JSON)."
            )
            return
        await message.reply(self.multiapi.status_text(), parse_mode=ParseMode.HTML)

    async def cmd_stats(self, _client: Client, message: Message) -> None:
        await message.reply(self.economy.stats_text(message.chat.id), parse_mode=ParseMode.HTML)

    async def cmd_compact(self, _client: Client, message: Message) -> None:
        placeholder = await message.reply("🗜 Compactando historial…")
        try:
            await self.economy.compact_now(message.chat.id)
            await placeholder.edit_text(
                "✅ Historial compactado: la conversación quedó archivada y resumida "
                "en la memoria del agente. Los próximos mensajes usarán mucho menos "
                "contexto (ahorro de tokens)."
            )
        except Exception as exc:
            log.exception("Error compactando sesión")
            await placeholder.edit_text(f"💥 No se pudo compactar: {str(exc)[:300]}")

    async def cmd_model(self, _client: Client, message: Message) -> None:
        chat_id = message.chat.id
        args = (message.text or "").split(maxsplit=1)
        if len(args) < 2:
            current = self.model_overrides.get(chat_id) or self.agent.default_model or "(desconocido)"
            await message.reply(
                f"Modelo actual: <code>{current}</code>\n\n"
                "Usa <code>/model &lt;proveedor/modelo&gt;</code> para cambiarlo en este chat,\n"
                "o <code>/model reset</code> para volver al de la configuración.\n\n"
                "Ejemplos: <code>openai/gpt-4o-mini</code>, <code>anthropic/claude-sonnet-4</code>, "
                "<code>deepseek/deepseek-chat</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        value = args[1].strip()
        if value.lower() in {"reset", "default"}:
            self.model_overrides.pop(chat_id, None)
            await message.reply(
                f"✅ Modelo por defecto: <code>{self.agent.default_model}</code>",
                parse_mode=ParseMode.HTML,
            )
            return
        self.model_overrides[chat_id] = value
        await message.reply(f"✅ Modelo para este chat: <code>{value}</code>", parse_mode=ParseMode.HTML)

    # ------------------------------------------------------------ mensajes

    async def on_message(self, client: Client, message: Message) -> None:
        if message.outgoing or message.service:
            return
        user = message.from_user
        if user is None:  # canales / remitentes anonimizados
            return
        log.info(
            "📩 mensaje de %s en chat %s: %r",
            user.id, message.chat.id, (message.text or message.caption or "")[:40],
        )
        if not self._user_allowed(user.id):
            # Defensa: avisar SIEMPRE (máx. 1 cada 10 min por usuario) con el
            # id correcto, para que quien esté fuera del allowlist sepa
            # exactamente qué añadir a ALLOWED_USERS
            now = time.monotonic()
            if now - self._denied_at.get(user.id, 0.0) > 600:
                self._denied_at[user.id] = now
                with contextlib.suppress(Exception):
                    await message.reply(
                        "⛔ No estás en la lista de usuarios autorizados "
                        "(ALLOWED_USERS).\n\n"
                        f"Tu <code>user_id</code> es: <code>{user.id}</code>\n"
                        "Añádelo al secret <code>ALLOWED_USERS</code> del repo del "
                        "runner y espera al siguiente relevo del bot.",
                        parse_mode=ParseMode.HTML,
                    )
            return

        chat = message.chat
        if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
            if not self.runtime.groups_enabled:
                return
            if not await self._bot_is_targeted(client, message):
                return

        text = (message.text or message.caption or "")
        if text.startswith("/"):
            return  # comando desconocido: lo ignoramos

        lock = self._lock_for(chat.id)
        if lock.locked():
            await message.reply(
                "⏳ Todavía estoy trabajando en tu mensaje anterior. "
                "Puedes esperar o usar /cancel."
            )
            return
        async with lock:
            await self._process_message(client, message)

    async def _bot_is_targeted(self, client: Client, message: Message) -> bool:
        """En grupos: responder solo si me mencionan o responden a un mensaje mío."""
        me = await client.get_me()
        username = me.username or ""
        reply = message.reply_to_message
        if reply and reply.from_user and reply.from_user.is_self:
            return True
        text = (message.text or message.caption or "")
        return bool(username) and f"@{username.lower()}" in text.lower()

    # -------------------------------------------------------------- agente

    async def _process_message(self, client: Client, message: Message) -> None:
        chat_id = message.chat.id
        user = message.from_user
        user_id = user.id if user else 0

        text = (message.text or message.caption or "").strip()
        me = await client.get_me()
        if me and me.username:
            lower_token = f"@{me.username}".lower()
            lowered = text.lower()
            idx = lowered.find(lower_token)
            if idx != -1:
                end = idx + len(lower_token)
                text = (text[:idx] + text[end:]).strip()
        has_media = bool(
            message.photo or message.document or message.voice or message.video or message.audio
        )
        if not text and not has_media:
            return

        # Economía de tokens: recortar entradas gigantes
        text = self.economy.clip_input(text)

        media: list[str] | None = None
        if self.runtime.media_enabled and has_media:
            media = await download_media(client, message, self.settings)
            if media is None and not text:
                await message.reply(
                    f"⚠️ No pude descargar el archivo (¿supera {self.settings.max_media_mb} MB?)."
                )
                return

        placeholder = await client.send_message(chat_id, THINKING)
        stop_typing = asyncio.Event()
        typing_task = asyncio.create_task(self._typing_loop(chat_id, stop_typing))

        buffer = ""              # segmento de texto en curso
        placeholder = None       # mensaje que se está editando en streaming
        status_msg = None        # mensaje independiente de "ejecutando herramienta"
        last_edit = 0.0

        async def ensure_placeholder() -> Message:
            if placeholder is None:
                return await client.send_message(chat_id, THINKING)
            return placeholder

        async def finalize_segment() -> None:
            """Envía el segmento de texto acumulado como mensaje propio."""
            nonlocal placeholder, buffer
            if buffer.strip():
                if placeholder is None:
                    placeholder = await client.send_message(chat_id, "…")
                await self._send_final(placeholder, buffer.strip())
            elif placeholder is not None:
                with contextlib.suppress(Exception):
                    await placeholder.delete()
            placeholder = None
            buffer = ""

        async def show_error(text: str, *, plain: bool = True) -> None:
            """Muestra un error en el placeholder o en un mensaje nuevo."""
            if placeholder is not None:
                await _safe_edit(placeholder, text, html=not plain)
            else:
                with contextlib.suppress(Exception):
                    await client.send_message(chat_id, text)
        
        # Multi-API: elegir clave del pool para este turno (el /model manual
        # del usuario tiene prioridad), con reintento de failover si falla
        user_model = self.model_overrides.get(chat_id)
        use_multiapi = self.multiapi is not None and not user_model
        preset = self.multiapi.next_preset() if use_multiapi else None
        max_attempts = 2 if use_multiapi else 1

        try:
            for attempt in range(max_attempts):
                run = await self.agent.start_run(
                    text or "(archivo adjunto)",
                    chat_id=chat_id,
                    user_id=user_id,
                    media=media,
                    model=user_model,
                    model_preset=preset,
                )
                self.active_runs[chat_id] = run
                retry = False
                try:
                    async for event in run.stream_events():
                        if event.type == STREAM_EVENT_TEXT_DELTA:
                            placeholder = await ensure_placeholder()
                            buffer += event.delta
                            now = time.monotonic()
                            if self.runtime.stream_edits and now - last_edit >= self.runtime.edit_interval:
                                last_edit = now
                                await _safe_edit(placeholder, truncate_plain(buffer), html=False)
                        elif event.type == STREAM_EVENT_TEXT_COMPLETED:
                            # fin de un segmento: se entrega como mensaje propio
                            # (la respuesta final llegará en otro mensaje)
                            await finalize_segment()
                        elif event.type == STREAM_EVENT_TOOL_STARTED:
                            # mensaje independiente por herramienta
                            hint = (event.name or "").replace("_", " ")
                            if status_msg is None:
                                status_msg = await client.send_message(chat_id, f"⚙️ {hint}…")
                            else:
                                await _safe_edit(status_msg, f"⚙️ {hint}…", html=False)
                        elif event.type == STREAM_EVENT_TOOL_COMPLETED:
                            if status_msg is not None:
                                await _safe_edit(status_msg, "✓", html=False)
                        elif event.type == STREAM_EVENT_RUN_COMPLETED:
                            result = event.result
                            failed = bool(result and result.error and not (result.content or "").strip())
                            if failed:
                                # fallo estructurado del modelo (401/429/5xx…):
                                # igual tratamiento que RUN_FAILED
                                log.error("Run fallido (preset=%s): %s", preset, result.error)
                                if preset:
                                    self.multiapi.report(preset, success=False)
                                if attempt + 1 < max_attempts and not buffer:
                                    retry = True
                                    break
                                kind = (result.failure_error_kind or "error") if result else "error"
                                await show_error(
                                    f"💥 Lo siento, hubo un error ({kind}):\n"
                                    f"{_short(result.error or 'desconocido')}"
                                )
                                break
                            self.economy.on_run_completed(chat_id, event.usage)
                            if preset:
                                self.multiapi.report(preset, success=True)
                            await finalize_segment()  # texto final pendiente, si queda
                            # Ahorro de tokens: compactar si el historial creció mucho
                            compaction = asyncio.create_task(
                                self._compact_if_needed(chat_id)
                            )
                            self._pending_compactions.add(compaction)
                            compaction.add_done_callback(self._pending_compactions.discard)
                        elif event.type == STREAM_EVENT_RUN_FAILED:
                            log.error("Run fallido (preset=%s): %s", preset, event.error)
                            if preset:
                                self.multiapi.report(preset, success=False)
                            # Failover: reintento con otra clave si aún no hay nada que mostrar
                            if attempt + 1 < max_attempts and not buffer:
                                retry = True
                                break
                            await _safe_edit(
                                placeholder,
                                f"💥 Lo siento, hubo un error:\n{_short(event.error or 'desconocido')}",
                                html=False,
                            )
                finally:
                    self.active_runs.pop(chat_id, None)

                if retry:
                    next_preset = self.multiapi.healthy_alternative(preset)
                    if next_preset is None:
                        await show_error(
                            "💥 Lo siento, hubo un error: todas las claves del pool fallaron"
                        )
                        break
                    log.info("MultiAPI failover: %s -> %s", preset, next_preset)
                    preset = next_preset
                    continue
                break
        except asyncio.CancelledError:
            await show_error("⏹ Cancelado.")
            raise
        except Exception as exc:
            log.exception("Error procesando mensaje")
            await show_error(f"💥 Error inesperado:\n{_short(str(exc))}")
        finally:
            stop_typing.set()
            typing_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await typing_task

    async def _compact_if_needed(self, chat_id: int) -> None:
        """Auto-compactación en background (no bloquea la respuesta)."""
        with contextlib.suppress(Exception):
            await self.economy.maybe_compact(chat_id)

    async def _send_final(self, placeholder: Message, content: str) -> None:
        html_text = markdown_to_telegram_html(content)
        chunks = split_html_chunks(html_text) if html_text else ["…"]
        try:
            await placeholder.edit_text(chunks[0], parse_mode=ParseMode.HTML)
        except MessageNotModified:
            pass
        except Exception:
            with contextlib.suppress(Exception):
                await placeholder.edit_text(chunks[0])
        for chunk in chunks[1:]:
            with contextlib.suppress(Exception):
                await self.app.send_message(
                    placeholder.chat.id, chunk, parse_mode=ParseMode.HTML
                )


# -------------------------------------------------------------------- helpers


def _short(text: str, limit: int = 350) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def _safe_edit(message: Message, text: str, *, html: bool = True) -> None:
    """Edita un mensaje tolerando rate limits, 'sin cambios' y HTML inválido."""
    parse_mode = ParseMode.HTML if html else ParseMode.DISABLED
    try:
        await message.edit_text(text, parse_mode=parse_mode)
    except MessageNotModified:
        pass
    except FloodWait as flood:
        await asyncio.sleep(min(flood.value, 15))
    except Exception:
        if html:  # reintento en texto plano
            with contextlib.suppress(Exception):
                await message.edit_text(text, parse_mode=ParseMode.DISABLED)


def register(
    app: Client,
    agent: Agent,
    settings: Settings,
    plugin_manager=None,
    multiapi=None,
) -> NanoTelegramBot:
    """Crea el estado del bot y registra todos los handlers en el cliente."""
    bot = NanoTelegramBot(app, agent, settings, plugin_manager, multiapi)

    commands = [
        (["start", "ayuda"], bot.cmd_start),
        (["help"], bot.cmd_help),
        (["new"], bot.cmd_new),
        (["history", "historial"], bot.cmd_history),
        (["clear", "limpiar"], bot.cmd_clear),
        (["config", "ajustes"], bot.cmd_config),
        (["api"], bot.cmd_api),
        (["skills"], bot.cmd_skills),
        (["tools", "herramientas"], bot.cmd_tools),
        (["id"], bot.cmd_id),
        (["cancel", "stop"], bot.cmd_cancel),
        (["model"], bot.cmd_model),
        (["plugins"], bot.cmd_plugins),
        (["stats"], bot.cmd_stats),
        (["compact", "compactar"], bot.cmd_compact),
        (["keys"], bot.cmd_keys),
    ]
    for names, callback in commands:
        app.add_handler(
            MessageHandler(callback, filters.command(names) & _CHAT_OR_GROUP),
        )

    # Comandos aportados por plugins
    if plugin_manager is not None:
        plugin_manager.register_commands(app)

    # Mensajes normales: texto o medios, entrantes, en chats privados o grupos.
    on_message_filter = (filters.text | filters.media) & ~filters.via_bot & filters.incoming
    app.add_handler(MessageHandler(bot.on_message, on_message_filter))

    return bot
