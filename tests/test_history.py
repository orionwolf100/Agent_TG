"""Tests del historial (listado y exportación MD)."""

from __future__ import annotations

from bot.history import export_path, format_sessions_list, render_history_md


class _Snapshot:
    def __init__(self, messages):
        self.messages = messages


class _Info:
    def __init__(self, key, updated_at, title="", preview=""):
        self.key, self.updated_at, self.title, self.preview = key, updated_at, title, preview


def test_render_history_md():
    snapshot = _Snapshot(
        [
            {"role": "user", "content": "Hola", "timestamp": "2026-12-28 22:00"},
            {"role": "assistant", "content": "¡Hola! ¿En qué te ayudo?"},
            {"role": "system", "content": "instrucciones internas"},  # se omite
            {"role": "user", "content": "¿2+2?"},
            {"role": "tool", "content": "4"},
        ]
    )
    md = render_history_md(snapshot, chat_id=1)
    assert "# Historial de conversación — telegram:1" in md
    assert "👤 Usuario" in md and "🤖 nanobot" in md and "🔧 Herramienta" in md
    assert "Sistema" not in md          # system excluido
    assert "¿2+2?" in md and "¡Hola!" in md
    assert "2026-12-28 22:00" in md


def test_render_history_empty():
    md = render_history_md(_Snapshot([]), chat_id=7)
    assert "sin mensajes" in md


def test_render_history_list_content():
    snapshot = _Snapshot(
        [
            {"role": "user", "content": [{"type": "text", "text": "partes"}]},
            {"role": "assistant", "content": None},
        ]
    )
    md = render_history_md(snapshot, chat_id=1)
    assert "partes" in md  # contenido en lista se aplana
    assert len(md.splitlines()) > 4


def test_format_sessions_list():
    infos = [
        _Info("telegram:-100", "2026-12-28T22:30:00", "", "última pregunta"),
        _Info("telegram:555", "2026-12-27T10:00:00", "sobre python"),
        _Info("cli:other", "2026-12-28T23:00:00", "no es del bot"),  # filtrada
    ]
    html = format_sessions_list(infos, current_chat_id=-100)
    assert "telegram:-100" in html and "◀ este chat" in html
    assert "telegram:555" in html
    assert "cli:other" not in html  # solo sesiones del bot


def test_format_sessions_empty():
    assert "No hay conversaciones" in format_sessions_list([], 1)


def test_export_path(tmp_path):
    path = export_path(12345, tmp_path)
    assert path.parent == tmp_path / "exports"
    assert path.name.startswith("historial-12345-")
    assert path.suffix == ".md"
