"""Tests del sistema Multi-API (pool de claves con rotación)."""

from __future__ import annotations

import json
import time

import pytest

from bot.multiapi import (
    FAIL_COOLDOWN_SECONDS,
    KeyState,
    MultiAPIManager,
    Pool,
    mask_key,
    split_keys,
)


# --------------------------------------------------------------- utilidades


def test_split_keys_bulk():
    assert split_keys("sk-1, sk-2;sk-3\nsk-4\t sk-1") == ["sk-1", "sk-2", "sk-3", "sk-4"]


def test_mask_key():
    key = "sk-xt-488294964f93c13427511d12a5a44c11e2755fe6b811b5fa"
    masked = mask_key(key)
    assert masked.startswith("sk-xt-…".replace("…", "")[:6])
    assert key[7:] not in masked  # el interior de la clave no se muestra
    assert mask_key("corta") == "cor***"


# ------------------------------------------------------------------- pools


def make_manager(strategy: str = "round_robin", n: int = 3) -> MultiAPIManager:
    pool = Pool(
        name="test",
        model="m/gratis",
        api_base="https://api.test/v1",
        keys=[
            KeyState(key=f"key-{i}", provider=f"test_{i}", preset=f"test_k{i}")
            for i in range(1, n + 1)
        ],
        strategy=strategy,
        default=True,
    )
    return MultiAPIManager([pool])


def test_round_robin_rotates_all_keys():
    manager = make_manager("round_robin", n=3)
    presets = [manager.next_preset() for _ in range(6)]
    assert set(presets) == {"test_k1", "test_k2", "test_k3"}
    assert presets[:3] == ["test_k2", "test_k3", "test_k1"] or len(set(presets[:3])) == 3


def test_failover_sticks_to_first_healthy_key():
    manager = make_manager("failover", n=3)
    assert manager.next_preset() == "test_k1"
    assert manager.next_preset() == "test_k1"
    # la primera clave falla -> pasa a la segunda y se queda ahí
    manager.report("test_k1", success=False)
    assert manager.next_preset() == "test_k2"
    assert manager.next_preset() == "test_k2"


def test_report_failure_sets_cooldown():
    manager = make_manager("failover", n=2)
    manager.report("test_k1", success=False)
    key = manager.default_pool.find_by_preset("test_k1")
    assert not key.healthy()
    assert key.errors == 1


def test_report_success_resets_cooldown():
    manager = make_manager("failover", n=2)
    manager.report("test_k1", success=False)
    manager.report("test_k1", success=True)
    key = manager.default_pool.find_by_preset("test_k1")
    assert key.healthy()
    assert key.calls == 1


def test_healthy_alternative_returns_other_key():
    manager = make_manager("round_robin", n=3)
    alt = manager.healthy_alternative("test_k1")
    assert alt is not None and alt != "test_k1"


def test_healthy_alternative_none_single_key():
    manager = make_manager("round_robin", n=1)
    assert manager.healthy_alternative("test_k1") is None


def test_round_robin_skips_cooldown_keys():
    manager = make_manager("round_robin", n=3)
    manager.report("test_k1", success=False)
    presets = [manager.next_preset() for _ in range(4)]
    assert "test_k1" not in presets  # en cooldown -> no se elige


def test_pool_all_cooldown_still_returns_key():
    manager = make_manager("failover", n=2)
    manager.report("test_k1", success=False)
    manager.report("test_k2", success=False)
    assert manager.next_preset() in {"test_k1", "test_k2"}  # no revienta


# ------------------------------------------------------------ config JSON


def test_from_json_multiple_pools(tmp_path):
    cfg = tmp_path / "apis.json"
    cfg.write_text(
        json.dumps(
            {
                "pools": [
                    {
                        "name": "xkiro",
                        "apiBase": "https://api.xkiro.com/v1",
                        "model": "qwen/qwen3.8-omni-flash:free",
                        "keys": ["sk-a", "sk-b"],
                        "strategy": "round-robin",
                        "default": True,
                    },
                    {
                        "name": "otro",
                        "apiBase": "https://otro/v1",
                        "model": "m",
                        "keys": ["k1"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    manager = MultiAPIManager.from_json(cfg)
    assert len(manager.pools) == 2
    assert manager.default_pool.name == "xkiro"
    assert [k.preset for k in manager.pools[0].keys] == ["xkiro_k1", "xkiro_k2"]
    assert manager.pools[1].default is False


def test_build_config_generates_providers_and_presets(tmp_path):
    manager = make_manager("round_robin", n=2)
    out = tmp_path / "gen" / "config.json"
    manager.build_config(None, out)
    config = json.loads(out.read_text())
    assert config["providers"]["test_1"]["apiKey"] == "key-1"
    assert config["providers"]["test_2"]["apiKey"] == "key-2"
    assert config["modelPresets"]["test_k1"] == {"provider": "test_1", "model": "m/gratis"}
    assert config["agents"]["defaults"]["provider"] == "test_1"
    assert config["providers"]["test_1"]["apiBase"] == "https://api.test/v1"
    assert config["providers"]["test_1"]["api"]["preferredApi"] == "chat_completions"


def test_build_config_merges_existing(tmp_path):
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps({"providers": {"openai": {"apiKey": "sk-x"}}}),
        encoding="utf-8",
    )
    manager = make_manager("round_robin", n=1)
    out = tmp_path / "out.json"
    manager.build_config(base, out)
    config = json.loads(out.read_text())
    assert config["providers"]["openai"]["apiKey"] == "sk-x"  # se conserva
    assert "test_1" in config["providers"]  # y se añade el pool
    # el archivo original no se toca
    assert "test_1" not in json.loads(base.read_text())["providers"]


# ------------------------------------------------------------------ entorno


def test_from_env_bulk(monkeypatch):
    monkeypatch.setenv("MULTI_API_KEYS", "sk-uno,sk-dos,sk-tres")
    monkeypatch.delenv("MULTI_API_CONFIG", raising=False)
    monkeypatch.delenv("XKIRO_API_KEYS", raising=False)
    manager = MultiAPIManager.from_env()
    assert manager is not None and len(manager.default_pool.keys) == 3
    assert manager.default_pool.keys[0].preset == "multiapi_k1"


def test_from_env_xkiro_alias_defaults(monkeypatch):
    monkeypatch.setenv("XKIRO_API_KEYS", "sk-1,sk-2")
    monkeypatch.delenv("MULTI_API_KEYS", raising=False)
    monkeypatch.delenv("MULTI_API_CONFIG", raising=False)
    manager = MultiAPIManager.from_env()
    assert manager is not None
    pool = manager.default_pool
    assert pool.api_base == "https://api.xkiro.com/v1"
    assert pool.model == "qwen/qwen3.8-omni-flash:free"


def test_from_env_disabled(monkeypatch):
    monkeypatch.delenv("MULTI_API_KEYS", raising=False)
    monkeypatch.delenv("XKIRO_API_KEYS", raising=False)
    monkeypatch.delenv("MULTI_API_CONFIG", raising=False)
    assert MultiAPIManager.from_env() is None


def test_status_text_masks_keys():
    manager = make_manager("failover", n=2)
    manager.report("test_k1", success=False)
    text = manager.status_text()
    assert "key-1" not in text  # claves enmascaradas
    assert "cooldown" in text and "📦 test" in text
