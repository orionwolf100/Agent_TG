"""Tests del agente personal: send_document (Telegram) y GitHub con token."""

from __future__ import annotations

import pytest

from bot.plugins.base import PluginContext
from bot.plugins.github import GitHubPlugin
from bot.plugins.telegram import TelegramPlugin, send_document
import bot.state as state


class _Settings:
    pass


# ------------------------------------------------------------ send_document


class _FakeApp:
    def __init__(self):
        self.sent = []

    async def send_document(self, chat_id, path, caption=None):
        self.sent.append((chat_id, path, caption))
        return "ok"


@pytest.fixture
def telegram_context(tmp_path, monkeypatch):
    """Contexto de request simulado (chat y workspace)."""
    (tmp_path / "hola.py").write_text("print('hola')", encoding="utf-8")
    from nanobot.agent.tools.context import (
        bind_request_context, RequestContext, reset_request_context,
    )

    ctx = RequestContext(
        channel="telegram", chat_id="6184802657", session_key="telegram:6184802657",
        workspace=tmp_path,
    )
    token = bind_request_context(ctx)
    yield tmp_path
    reset_request_context(token)


@pytest.mark.asyncio
async def test_send_document_delivers_file(tmp_path, telegram_context):
    app = _FakeApp()
    state.set_app(app)
    result = await send_document(str(tmp_path / "hola.py"), "tu código")
    assert "enviado" in result
    assert app.sent == [(6184802657, str(tmp_path / "hola.py"), "tu código")]


@pytest.mark.asyncio
async def test_send_document_rejects_missing_file(tmp_path, telegram_context):
    state.set_app(_FakeApp())
    result = await send_document(str(tmp_path / "no_existe.py"))
    assert "No existe" in result


@pytest.mark.asyncio
async def test_send_document_rejects_path_escape(tmp_path, telegram_context):
    state.set_app(_FakeApp())
    result = await send_document("/etc/passwd")
    assert "fuera del workspace" in result


@pytest.mark.asyncio
async def test_send_document_without_app(telegram_context):
    state.set_app(None)
    result = await send_document("hola.py")
    assert "no está disponible" in result or "Telegram" in result


def test_telegram_plugin_registers_tool():
    plugin = TelegramPlugin(PluginContext(settings=_Settings()))
    tools = plugin.agent_tools()
    assert [t.name for t in tools] == ["send_document"]


# ------------------------------------------------------------------- github


def test_github_personal_tools_with_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-test")
    plugin = GitHubPlugin(PluginContext(settings=_Settings()))
    names = {t.name for t in plugin.agent_tools()}
    assert "github_me" in names and "github_my_repos" in names
    assert "github_create_gist" in names and "github_create_pull_request" in names
    assert len(names) == 12


@pytest.mark.asyncio
async def test_github_my_repos_without_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    plugin = GitHubPlugin(PluginContext(settings=_Settings()))
    result = await plugin.my_repos()
    assert "públicos" in result
