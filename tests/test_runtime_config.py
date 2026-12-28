"""Tests del store de claves Multi-API (/api add/del) y de /config en caliente."""

from __future__ import annotations

import json

import pytest

from bot.multiapi import DEFAULT_STORE, KeyState, MultiAPIManager, Pool


def make_manager(n=1, name="multiapi") -> MultiAPIManager:
    pool = Pool(
        name=name,
        model="m/x",
        api_base="https://api.test/v1",
        keys=[
            KeyState(key=f"key-{i}", provider=f"{name}_{i}", preset=f"{name}_k{i}")
            for i in range(1, n + 1)
        ],
        default=True,
    )
    return MultiAPIManager([pool])


# ------------------------------------------------------------------- store


def test_save_and_read_store(tmp_path):
    manager = make_manager(n=2)
    store = tmp_path / "api_keys.json"
    manager.save_store(store)
    data = json.loads(store.read_text())
    assert data["keys"] == ["key-1", "key-2"]
    assert data["model"] == "m/x"
    assert data["apiBase"] == "https://api.test/v1"
    assert MultiAPIManager._read_store(store)["keys"] == ["key-1", "key-2"]
    assert MultiAPIManager._read_store(tmp_path / "no-existe.json") == {}


def test_add_keys_bulk_and_dedup():
    manager = make_manager(n=1)
    added = manager.add_keys("nueva-1, nueva-2, key-1, nueva-1")
    assert [k.key for k in added] == ["nueva-1", "nueva-2"]
    assert len(manager.default_pool.keys) == 3
    assert added[-1].preset == "multiapi_k3"  # numeración continua


def test_remove_key():
    manager = make_manager(n=3)
    removed = manager.remove_key(2)
    assert removed is not None and removed.key == "key-2"
    assert manager.remove_key(99) is None
    assert manager.remove_key(0) is None


def test_create_default_pool():
    manager = MultiAPIManager.create_default_pool("https://api.x/v1", "m")
    added = manager.add_keys("sk-a")
    assert added and manager.default_pool.keys[0].key == "sk-a"


def test_from_env_merges_env_and_store(tmp_path, monkeypatch):
    store = tmp_path / "api_keys.json"
    store.write_text(
        json.dumps(
            {"apiBase": "https://api.test/v1", "model": "m/x", "strategy": "round_robin", "keys": ["guardada-1"]}
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("MULTI_API_KEYS", "env-1, guardada-1")
    monkeypatch.delenv("MULTI_API_CONFIG", raising=False)
    monkeypatch.delenv("XKIRO_API_KEYS", raising=False)
    monkeypatch.setattr("bot.multiapi.DEFAULT_STORE", store)

    manager = MultiAPIManager.from_env()
    assert manager is not None
    keys = [k.key for k in manager.default_pool.keys]
    assert keys == ["env-1", "guardada-1"]  # sin duplicados, env primero


def test_from_env_store_only(tmp_path, monkeypatch):
    store = tmp_path / "api_keys.json"
    store.write_text(
        json.dumps({"model": "m/x", "keys": ["solo-guardada"]}), encoding="utf-8"
    )
    monkeypatch.delenv("MULTI_API_KEYS", raising=False)
    monkeypatch.delenv("XKIRO_API_KEYS", raising=False)
    monkeypatch.delenv("MULTI_API_CONFIG", raising=False)
    monkeypatch.setattr("bot.multiapi.DEFAULT_STORE", store)
    manager = MultiAPIManager.from_env()
    assert manager is not None
    assert [k.key for k in manager.default_pool.keys] == ["solo-guardada"]
    assert manager.default_pool.model == "m/x"


# -------------------------------------------------------- /config en caliente


def _runtime():
    from bot.config import Settings
    from bot.economy import EconomySettings
    from bot.handlers import _RuntimeSettings

    settings = Settings(
        api_id=0, api_hash="", bot_token="",
        nanobot_config_path=None, workspace=None, model=None, model_preset=None,
        allowed_users=frozenset(), groups_enabled=True, stream_edits=True,
        edit_interval=2.5, media_enabled=True, max_media_mb=20,
        enabled_plugins=None, plugins_dir=None,
    )
    return _RuntimeSettings(settings, EconomySettings())


def test_runtime_defaults_and_render():
    rt = _runtime()
    assert rt.stream_edits is True and rt.edit_interval == 2.5
    text = rt.render()
    assert "streaming" in text and "compact_after" in text


def test_runtime_set_bool():
    rt = _runtime()
    ok, msg = rt.set("streaming", "off")
    assert ok and rt.stream_edits is False
    ok, _ = rt.set("groups", "sí")
    assert ok and rt.groups_enabled is True


def test_runtime_set_numbers():
    rt = _runtime()
    ok, _ = rt.set("edit_interval", "4")
    assert ok and rt.edit_interval == 4.0
    ok, _ = rt.set("compact_after", "0")
    assert ok and rt.econ_compact == 0
    ok, msg = rt.set("edit_interval", "0.1")
    assert not ok  # por debajo del mínimo


def test_runtime_set_invalid():
    rt = _runtime()
    ok, _ = rt.set("no_existe", "1")
    assert not ok
    ok, _ = rt.set("max_input", "abc")
    assert not ok


def test_apply_economy():
    from bot.economy import EconomySettings, TokenEconomy
    from bot.handlers import _apply_economy

    rt = _runtime()
    rt.econ_compact = 99
    rt.econ_max_input = 1000
    rt.econ_enabled = False

    class _FakeAgent:
        pass

    eco = TokenEconomy(_FakeAgent(), EconomySettings())
    _apply_economy(rt, eco)
    assert eco.settings.compact_after_turns == 99
    assert eco.settings.max_input_chars == 1000
    assert eco.settings.enabled is False
