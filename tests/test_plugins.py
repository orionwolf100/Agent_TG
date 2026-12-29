"""Tests del sistema de plugins: base, gestor, payloads de búsqueda y GitHub."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

from bot.config import _parse_plugins
from bot.plugins.base import FunctionTool, Plugin, PluginContext, object_schema
from bot.plugins.github import (
    decode_file_content,
    format_issue,
    format_repo,
    format_search_results,
)
from bot.plugins.manager import PluginManager
from bot.plugins.search import (
    build_perplexica_payload,
    format_perplexica_result,
    format_searxng_results,
)


# ------------------------------------------------------------------- base


def test_function_tool_interface():
    async def echo(text: str) -> str:
        return text.upper()

    tool = FunctionTool(
        "echo",
        "Devuelve el texto en mayúsculas",
        object_schema({"text": {"type": "string"}}, required=["text"]),
        echo,
    )
    assert tool.name == "echo"
    assert tool.read_only is True
    assert tool.parameters["required"] == ["text"]
    assert asyncio.run(tool.execute(text="hola")) == "HOLA"


def test_function_tool_write_is_not_read_only():
    async def noop() -> str:
        return ""

    tool = FunctionTool("n", "d", object_schema({}), noop, read_only=False)
    assert tool.read_only is False
    assert tool.concurrency_safe is False


# ----------------------------------------------------------------- manager


@dataclass
class _Settings:
    enabled_plugins: object = None
    plugins_dir: str = ""


@pytest.mark.asyncio
async def test_manager_loads_builtins_and_filters(tmp_path, monkeypatch):
    # Plugin externo de prueba
    ext = tmp_path / "plugins"
    ext.mkdir()
    (ext / "mini.py").write_text(
        "from bot.plugins.base import Plugin\n"
        "class Mini(Plugin):\n"
        "    name = 'mini'\n"
        "    description = 'plugin de test'\n"
        "PLUGIN = Mini\n",
        encoding="utf-8",
    )

    settings = _Settings(enabled_plugins=None, plugins_dir=str(ext))
    manager = PluginManager(settings)  # type: ignore[arg-type]
    await manager.load()
    names = {p.name for p in manager.plugins}
    assert {"search", "github", "mini"} <= names

    # Filtrado por PLUGINS
    settings2 = _Settings(enabled_plugins={"github"}, plugins_dir=str(ext))
    manager2 = PluginManager(settings2)  # type: ignore[arg-type]
    await manager2.load()
    assert [p.name for p in manager2.plugins] == ["github"]


@pytest.mark.asyncio
async def test_manager_survives_broken_plugin(tmp_path):
    ext = tmp_path / "plugins"
    ext.mkdir()
    (ext / "roto.py").write_text("raise RuntimeError('boom')", encoding="utf-8")
    settings = _Settings(enabled_plugins={"search"}, plugins_dir=str(ext))
    manager = PluginManager(settings)  # type: ignore[arg-type]
    await manager.load()
    assert [p.name for p in manager.plugins] == ["search"]


def test_parse_plugins_env():
    assert _parse_plugins(None) is None
    assert _parse_plugins("") is None
    assert _parse_plugins("*") is None
    assert _parse_plugins("github, search") == {"github", "search"}


# ----------------------------------------------------------------- search


def test_perplexica_payload():
    payload = build_perplexica_payload(
        "¿Qué es nanobot?",
        focus="academic",
        mode="quality",
        chat_provider="openai",
        embedding_provider="openai",
        key="sk-test",
    )
    assert payload["query"] == "¿Qué es nanobot?"
    assert payload["sources"] == ["academic"]
    assert payload["optimizationMode"] == "quality"
    assert payload["chatModel"] == {"providerId": "openai", "key": "sk-test"}
    assert payload["embeddingModel"] == {"providerId": "openai", "key": "sk-test"}
    assert payload["stream"] is False
    assert payload["history"] == []


def test_perplexica_payload_without_key():
    payload = build_perplexica_payload(
        "q", focus="web", mode="speed",
        chat_provider="ollama", embedding_provider="ollama", key="",
    )
    assert payload["chatModel"] == {"providerId": "ollama"}
    assert payload["embeddingModel"] == {"providerId": "ollama"}


def test_format_perplexica_result():
    data = {
        "message": "nanobot es un agente IA.",
        "sources": [
            {"title": "Repo", "url": "https://github.com/HKUDS/nanobot"},
            {"title": "Docs", "url": "https://docs.ejemplo.com"},
        ],
    }
    out = format_perplexica_result(data)
    assert out.startswith("nanobot es un agente IA.")
    assert "https://github.com/HKUDS/nanobot" in out
    assert "- Repo —" in out


def test_format_searxng_results():
    data = {
        "results": [
            {"title": "Python", "url": "https://python.org", "content": "El lenguaje"},
            {"title": "GitHub", "url": "https://github.com"},
        ]
    }
    out = format_searxng_results(data, limit=1)
    assert "Python" in out and "https://python.org" in out
    assert "GitHub" not in out  # limit=1


def test_search_plugin_disabled_command_without_config(monkeypatch):
    from bot.plugins.search import SearchPlugin

    monkeypatch.delenv("PERPLEXICA_URL", raising=False)
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    ctx = PluginContext(settings=_Settings())
    plugin = SearchPlugin(ctx)
    assert not plugin.is_configured()
    assert plugin.agent_tools() == []  # sin herramientas si no hay backend
    specs = plugin.telegram_commands()
    assert specs and all(not s.enabled for s in specs)  # comando deshabilitado


# ----------------------------------------------------------------- github


def test_format_repo():
    repo = {
        "full_name": "HKUDS/nanobot",
        "description": "Agente IA",
        "stargazers_count": 51_000,
        "forks_count": 8_900,
        "open_issues_count": 120,
        "language": "Python",
        "html_url": "https://github.com/HKUDS/nanobot",
    }
    out = format_repo(repo)
    assert "HKUDS/nanobot" in out
    assert "51.0k" in out and "8.9k" in out
    assert "Python" in out


def test_format_issue_and_search():
    issue = {
        "number": 42,
        "state": "open",
        "title": "Bug al arrancar",
        "user": {"login": "alice"},
        "html_url": "https://github.com/o/r/issues/42",
    }
    assert "#42 [open] Bug al arrancar — alice" in format_issue(issue)

    items = [
        {"full_name": "o/r", "stargazers_count": 10, "description": "d", "html_url": "u"}
    ]
    assert format_search_results(items, "repositorios", 5).startswith("- o/r")


def test_decode_file_content():
    import base64

    item = {
        "type": "file",
        "encoding": "base64",
        "content": base64.b64encode("print('hola')".encode()).decode(),
    }
    assert decode_file_content(item) == "print('hola')"


def test_github_plugin_tools_available_without_token(monkeypatch):
    from bot.plugins.github import GitHubPlugin

    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    plugin = GitHubPlugin(PluginContext(settings=_Settings()))
    assert plugin.is_configured()
    tools = plugin.agent_tools()
    assert len(tools) == 13
    names = {t.name for t in tools}
    assert "github_search_repositories" in names
    assert "github_create_issue" in names
    assert {"github_me", "github_my_repos", "github_create_gist", "github_create_pull_request", "github_create_repo", "github_write_file"} <= names


def test_handler_param_order():
    """Regresión: MessageHandler(callback, filtro) — NO al revés.

    Con los argumentos invertidos, el dispatcher ejecuta el filtro como
    callback (sin await) y el callback como filtro: nadie se ejecuta y
    el bot no responde (visto en producción como RuntimeWarning
    'coroutine ... was never awaited').
    """
    from pyrogram import filters
    from pyrogram.handlers import MessageHandler

    async def my_callback(client, message): ...

    handler = MessageHandler(my_callback, filters.command(["start"]))
    assert handler.callback is my_callback
    import inspect as _inspect
    assert _inspect.iscoroutinefunction(handler.callback)
    assert handler.filters is not None and not _inspect.iscoroutinefunction(handler.filters)


def inspect_is_coroutine(fn):
    import inspect
    return inspect.iscoroutinefunction(fn)


def test_handler_param_order_on_message():
    from pyrogram import filters
    from pyrogram.handlers import MessageHandler

    async def on_message(client, message): ...

    handler = MessageHandler(on_message, filters.text & filters.incoming)
    assert handler.callback is on_message
