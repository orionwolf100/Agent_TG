"""Tests del sistema de economía/ahorro de tokens."""

from __future__ import annotations

import pytest

from bot.agent import Agent
from bot.economy import ChatUsage, EconomySettings, TokenEconomy, economy_from_env


class _FakeSessions:
    def __init__(self, messages):
        self._messages = messages

    async def get(self, key):
        if self._messages is None:
            return None
        return type("Snapshot", (), {"messages": self._messages})()


class _FakeRuntime:
    def __init__(self):
        self.compacted = []

    async def compact_idle_session(self, key):
        self.compacted.append(key)
        return "resumen"


class _FakeAgent(Agent):
    def __init__(self, messages=None):
        self._sessions = _FakeSessions(messages)
        self._runtime = _FakeRuntime()

    @property
    def _fake(self):
        return True

    def _get_sessions(self):
        return self._sessions

    def _get_runtime(self):
        return self._runtime

    async def session_snapshot(self, chat_id):
        return await self._sessions.get(Agent.session_key(chat_id))

    async def compact_session(self, chat_id):
        return await self._runtime.compact_idle_session(Agent.session_key(chat_id))


class _Usage:
    def __init__(self, i, o, t):
        self.input_tokens, self.output_tokens, self.total_tokens = i, o, t


# -------------------------------------------------------------------- clip


def test_clip_input_short_untouched():
    eco = TokenEconomy(_FakeAgent(), EconomySettings(max_input_chars=100))
    assert eco.clip_input("hola") == "hola"


def test_clip_input_truncates_with_note():
    eco = TokenEconomy(_FakeAgent(), EconomySettings(max_input_chars=100))
    clipped = eco.clip_input("x" * 250)
    assert len(clipped) < 250
    assert "recortado" in clipped
    assert clipped.startswith("x" * 100)


def test_clip_input_disabled():
    eco = TokenEconomy(_FakeAgent(), EconomySettings(enabled=False, max_input_chars=100))
    assert eco.clip_input("x" * 250) == "x" * 250

def test_clip_input_zero_limit():
    eco = TokenEconomy(_FakeAgent(), EconomySettings(max_input_chars=0))
    assert eco.clip_input("x" * 9999) == "x" * 9999


# ------------------------------------------------------------------- usage


def test_usage_recording_and_stats():
    eco = TokenEconomy(_FakeAgent(), EconomySettings())
    eco.on_run_completed(1, _Usage(100, 50, 150))
    eco.on_run_completed(1, _Usage(200, 80, 280))
    eco.on_run_completed(2, _Usage(10, 10, 20))
    text = eco.stats_text(1)
    assert "Turnos: 2" in text
    assert "Entrada: 300" in text and "Salida: 130" in text
    assert "(2 chats): 450 tok" in text


def test_stats_without_data():
    eco = TokenEconomy(_FakeAgent(), EconomySettings())
    assert "Todavía no hay datos" in eco.stats_text(42)


def test_usage_add_ignores_none():
    u = ChatUsage()
    u.add(None)
    assert u.total_tokens == 0


# -------------------------------------------------------------- compaction


@pytest.mark.asyncio
async def test_maybe_compact_under_threshold():
    messages = [{"role": "user", "content": "h"} for _ in range(3)]
    eco = TokenEconomy(_FakeAgent(messages), EconomySettings(compact_after_turns=10))
    assert await eco.maybe_compact(1) is None
    assert eco.agent._get_runtime().compacted == []


@pytest.mark.asyncio
async def test_maybe_compact_over_threshold():
    messages = [{"role": "user", "content": "h"} for _ in range(12)]
    eco = TokenEconomy(_FakeAgent(messages), EconomySettings(compact_after_turns=10))
    result = await eco.maybe_compact(1)
    assert result == "resumen"
    assert eco.agent._get_runtime().compacted == ["telegram:1"]
    assert eco.stats_text(1).count("Compacciones: 1")


@pytest.mark.asyncio
async def test_maybe_compact_disabled():
    messages = [{"role": "user", "content": "h"} for _ in range(50)]
    eco = TokenEconomy(_FakeAgent(messages), EconomySettings(enabled=False, compact_after_turns=10))
    assert await eco.maybe_compact(1) is None


@pytest.mark.asyncio
async def test_maybe_compact_missing_session():
    eco = TokenEconomy(_FakeAgent(None), EconomySettings(compact_after_turns=1))
    assert await eco.maybe_compact(9) is None


# -------------------------------------------------------------------- env


def test_economy_from_env(monkeypatch):
    monkeypatch.setenv("ECONOMY_ENABLED", "false")
    monkeypatch.setenv("ECONOMY_MAX_INPUT_CHARS", "500")
    monkeypatch.setenv("ECONOMY_COMPACT_AFTER_TURNS", "7")
    s = economy_from_env()
    assert s.enabled is False
    assert s.max_input_chars == 500
    assert s.compact_after_turns == 7


def test_economy_from_env_invalid_values(monkeypatch):
    monkeypatch.setenv("ECONOMY_MAX_INPUT_CHARS", "no-numero")
    monkeypatch.delenv("ECONOMY_COMPACT_AFTER_TURNS", raising=False)
    s = economy_from_env()
    assert s.max_input_chars == 8000
    assert s.compact_after_turns == 40
