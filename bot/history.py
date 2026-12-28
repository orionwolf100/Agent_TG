"""Historial de conversaciones: listado y exportación a Markdown."""

from __future__ import annotations

import time
from pathlib import Path

ROLE_LABELS = {
    "user": "👤 Usuario",
    "assistant": "🤖 nanobot",
    "tool": "🔧 Herramienta",
    "system": "⚙️ Sistema",
}


def _as_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or item))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    return str(content)


def render_history_md(snapshot, chat_id: int) -> str:
    """SessionSnapshot -> Markdown legible de la conversación completa."""
    exported = time.strftime("%Y-%m-%d %H:%M")
    key = getattr(snapshot, "key", None) or f"telegram:{chat_id}"
    lines = [
        f"# Historial de conversación — {key}",
        "",
        f"_Exportado: {exported}_",
        "",
    ]
    count = 0
    for msg in snapshot.messages:
        role = msg.get("role", "?")
        if role == "system":
            continue
        content = _as_text(msg.get("content")).strip()
        if not content:
            continue
        count += 1
        label = ROLE_LABELS.get(role, role)
        ts = msg.get("timestamp") or msg.get("source_date") or ""
        header = f"## {label}" + (f" — {ts}" if ts else "")
        lines += [header, "", content, ""]
    if count == 0:
        lines.append("_(sin mensajes)_")
    return "\n".join(lines)


def format_sessions_list(sessions, current_chat_id: int, limit: int = 20) -> str:
    """SessionInfo[] -> HTML de Telegram con las sesiones de este bot."""
    rows = [s for s in sessions if (s.key or "").startswith("telegram:")]
    if not rows:
        return "📜 No hay conversaciones guardadas todavía."
    rows.sort(key=lambda s: s.updated_at or "", reverse=True)
    lines = [f"📜 <b>Chats guardados</b> ({len(rows)} sesiones)"]
    current_key = f"telegram:{current_chat_id}"
    for s in rows[:limit]:
        title = (s.title or s.preview or "").strip()[:60] or "(sin mensajes)"
        updated = (s.updated_at or "")[:16]
        mark = " ◀ este chat" if s.key == current_key else ""
        lines.append(f"• <code>{s.key}</code> — {updated}\n  {title}{mark}")
    if len(rows) > limit:
        lines.append(f"… y {len(rows) - limit} más")
    lines.append("\nExporta esta conversación con <code>/history export</code>")
    return "\n".join(lines)


def export_path(chat_id: int, data_dir: Path) -> Path:
    exports = data_dir / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return exports / f"historial-{chat_id}-{stamp}.md"
