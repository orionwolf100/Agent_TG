"""Multi-API: pool de claves del mismo proveedor/modelo con rotación.

Caso de uso típico: varias claves de la misma API (p. ej. xkiro.com)
para el mismo modelo. Cada clave se registra en nanobot como un
proveedor independiente (`xkiro_1`, `xkiro_2`, …, misma apiBase) con su
propio preset (`xkiro_k1`, …), y el bot rota entre ellas en cada turno.

Estrategias por pool:
    round_robin (defecto) — alterna claves: reparte carga y cuota
    failover             — usa siempre la primera clave sana; si falla,
                           pasa a la siguiente y la mala entra en cooldown
    random               — clave aleatoria

Configuración:

1) En masa por entorno (un solo pool):
       MULTI_API_KEYS=sk-uno,sk-dos,sk-tres
       MULTI_API_MODEL=qwen/qwen3.8-omni-flash:free
       MULTI_API_BASE_URL=https://api.xkiro.com/v1
       MULTI_API_STRATEGY=round_robin
   Atajos para xkiro.com: XKIRO_API_KEYS=… (modelo y URL por defecto).

2) Pools múltiples (JSON, MULTI_API_CONFIG=apis.json):
       {
         "pools": [
           {
             "name": "xkiro",
             "apiBase": "https://api.xkiro.com/v1",
             "model": "qwen/qwen3.8-omni-flash:free",
             "keys": ["sk-uno", "sk-dos"],
             "strategy": "round_robin",
             "default": true
           }
         ]
       }
   `api` (supportedApis/preferredApi) es opcional (chat_completions por defecto).

El bot genera un config.json derivado en data/ con un proveedor y un
preset por clave, sin tocar tu config.json de nanobot.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import random
import time
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_STRATEGY = "round_robin"
DEFAULT_MODEL = "qwen/qwen3.8-omni-flash:free"
DEFAULT_BASE_URL = "https://api.xkiro.com/v1"
DEFAULT_STORE = Path("data/api_keys.json")

FAIL_COOLDOWN_SECONDS = 300  # clave en cuarentena tras fallo (failover)
RR_FAIL_COOLDOWN_SECONDS = 60  # más corto en round-robin: solo rota carga
KEY_SPLITTERS = (",", ";", "\n", "\t", " ")


def split_keys(raw: str) -> list[str]:
    """'sk-1, sk-2;sk-3' -> ['sk-1','sk-2','sk-3'] (duplicados fuera)."""
    for sep in KEY_SPLITTERS:
        raw = raw.replace(sep, ",")
    keys, seen = [], set()
    for part in raw.split(","):
        part = part.strip()
        if part and part not in seen:
            seen.add(part)
            keys.append(part)
    return keys


APIS_TXT = Path("apis.txt")


def parse_apis_txt(path: Path | None = None) -> dict[str, list[str]]:
    """Lee apis.txt con pools de claves en masa.

    Formato por línea (el nombre es el del pool, las claves entre comillas
    o separadas por comas):

        xkiro = "sk-una", "sk-dos", "sk-tres"
        otro_proveedor = sk-a,sk-b

    Devuelve {nombre_pool: [claves]}. Líneas vacías y # comentarios fuera.
    """
    path = path or APIS_TXT
    try:
        content = Path(path).read_text(encoding="utf-8")
    except OSError:
        return {}
    import re as _re

    pools: dict[str, list[str]] = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, raw = line.partition("=")
        name = name.strip().lower().replace(" ", "_") or "pool"
        quoted = _re.findall(r'"([^"]+)"', raw)
        keys = quoted or split_keys(raw)
        keys = [k.strip() for k in keys if k.strip()]
        if not keys:
            continue
        existing = pools.setdefault(name, [])
        for key in keys:
            if key not in existing:
                existing.append(key)
    return {n: k for n, k in pools.items() if k}


def mask_key(key: str) -> str:
    if len(key) <= 10:
        return key[:3] + "***"
    return f"{key[:7]}…{key[-4:]}"


@dataclasses.dataclass
class KeyState:
    key: str
    provider: str   # nombre del proveedor en config.json (xkiro_1)
    preset: str     # nombre del preset (xkiro_k1)
    calls: int = 0
    errors: int = 0
    cooldown_until: float = 0.0

    @property
    def masked(self) -> str:
        return mask_key(self.key)

    def healthy(self, now: float | None = None) -> bool:
        return (now or time.monotonic()) >= self.cooldown_until


@dataclasses.dataclass
class Pool:
    name: str
    model: str
    api_base: str
    keys: list[KeyState]
    strategy: str = DEFAULT_STRATEGY
    default: bool = False
    api: dict | None = None
    _idx: int = 0

    # ------------------------------------------------------------ selección

    def next_key(self) -> KeyState:
        now = time.monotonic()
        healthy = [k for k in self.keys if k.healthy(now)]
        candidates = healthy or self.keys  # si todas están en cooldown, usar todas
        if not candidates:
            raise RuntimeError(f"El pool {self.name} no tiene claves")
        if self.strategy == "random":
            return random.choice(candidates)
        if self.strategy == "failover":
            return candidates[0]
        # round_robin
        self._idx = (self._idx + 1) % len(candidates)
        return candidates[self._idx]

    # -------------------------------------------------------------- reporte

    def report(self, key: KeyState, success: bool) -> None:
        if success:
            key.calls += 1
            key.cooldown_until = 0.0
            return
        key.errors += 1
        cooldown = FAIL_COOLDOWN_SECONDS if self.strategy == "failover" else RR_FAIL_COOLDOWN_SECONDS
        key.cooldown_until = time.monotonic() + cooldown
        log.warning(
            "Clave %s del pool %s marcada en cooldown %ss (errores=%d)",
            key.masked, self.name, cooldown, key.errors,
        )

    def find_by_preset(self, preset: str) -> KeyState | None:
        return next((k for k in self.keys if k.preset == preset), None)

    # -------------------------------------------------------------- estado

    def status_lines(self) -> list[str]:
        now = time.monotonic()
        lines = [f"<b>📦 {self.name}</b> · {self.model} · {self.strategy}"]
        for i, k in enumerate(self.keys, 1):
            state = "✅" if k.healthy(now) else "⏸ cooldown"
            lines.append(
                f"  {i}. <code>{k.masked}</code> {state} · "
                f"llamadas: {k.calls} · errores: {k.errors}"
            )
        return lines


class MultiAPIManager:
    """Coordina los pools de claves y genera el config.json de nanobot."""

    def __init__(self, pools: list[Pool]) -> None:
        self.pools = pools
        self._preset_to_pool: dict[str, Pool] = {}
        for pool in pools:
            for key in pool.keys:
                self._preset_to_pool[key.preset] = pool

    # ------------------------------------------------------------ carga

    @classmethod
    def from_env(cls) -> "MultiAPIManager | None":
        import os

        config_path = os.environ.get("MULTI_API_CONFIG", "").strip()
        if config_path:
            manager = cls.from_json(Path(config_path).expanduser())
            if manager.pools:
                return manager

        # pool "multiapi": claves de entorno (en masa o la individual
        # XKIRO_API_KEY del secret) + claves guardadas por /api
        raw = (
            os.environ.get("MULTI_API_KEYS", "").strip()
            or os.environ.get("XKIRO_API_KEYS", "").strip()
            or os.environ.get("XKIRO_API_KEY", "").strip()
        )
        env_keys = split_keys(raw) if raw else []
        store = cls._read_store(DEFAULT_STORE)

        # pools extra definidos en apis.txt (en masa: xkiro = "k1", "k2", …)
        txt_pools = parse_apis_txt()

        if not env_keys and not store.get("keys") and not txt_pools:
            return None

        is_xkiro_alias = bool(os.environ.get("XKIRO_API_KEYS", "").strip())
        model = (
            os.environ.get("MULTI_API_MODEL", "").strip()
            or os.environ.get("XKIRO_MODEL", "").strip()
            or store.get("model")
            or DEFAULT_MODEL
        )
        base_url = (
            os.environ.get("MULTI_API_BASE_URL", "").strip()
            or ("https://api.xkiro.com/v1" if is_xkiro_alias else "")
            or store.get("apiBase")
            or DEFAULT_BASE_URL
        ).rstrip("/")
        strategy = (
            os.environ.get("MULTI_API_STRATEGY", "").strip().replace("-", "_")
            or str(store.get("strategy") or "").replace("-", "_")
            or DEFAULT_STRATEGY
        )

        pools: list[Pool] = []
        all_envish = [k for k in env_keys + list(store.get("keys") or []) if k]
        txt_flat = [k for keys in txt_pools.values() for k in keys]

        main_keys, seen = [], set()
        for key in all_envish + (txt_flat if not all_envish else []):
            if key and key not in seen:
                seen.add(key)
                main_keys.append(key)

        if main_keys:
            # si las claves vienen solo de apis.txt, el pool lleva su nombre
            pool_name = "multiapi"
            if not all_envish and txt_pools:
                pool_name = next(iter(txt_pools))
            pool = Pool(name=pool_name, model=model, api_base=base_url, keys=[], strategy=strategy, default=True)
            pool.keys = [
                KeyState(key=k, provider=f"{pool_name}_{i}", preset=f"{pool_name}_k{i}")
                for i, k in enumerate(main_keys, 1)
            ]
            pools.append(pool)
            log.info(
                "MultiAPI: pool '%s' con %d claves (entorno+store+apis.txt; estrategia %s)",
                pool_name, len(main_keys), strategy,
            )

        # pools con nombre propio desde apis.txt (cuando ya hay pool principal,
        # se añaden aparte; el principal sigue siendo el default)
        for name, keys in txt_pools.items():
            if pools and all(k in seen for k in keys):
                continue  # ya están todas en el pool principal
            pool = Pool(name=name, model=model, api_base=base_url, keys=[], strategy=strategy)
            pool.keys = [
                KeyState(key=k, provider=f"{name}_{i}", preset=f"{name}_k{i}")
                for i, k in enumerate(keys, 1)
            ]
            if not pools:
                pool.default = True
            pools.append(pool)
            log.info("MultiAPI: pool '%s' desde apis.txt con %d claves", name, len(keys))

        if not pools:
            return None
        return cls(pools)

    # -------------------------------------------------- claves en caliente

    @staticmethod
    def _read_store(path: Path) -> dict:
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_store(self, path: Path = None) -> Path:
        """Persiste el pool por defecto (claves + modelo + URL) para el arranque."""
        path = path or DEFAULT_STORE
        pool = self.default_pool
        if pool is None:
            raise RuntimeError("No hay pool que guardar")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "apiBase": pool.api_base,
                    "model": pool.model,
                    "strategy": pool.strategy,
                    "keys": [k.key for k in pool.keys],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return path

    def add_keys(self, raw: str) -> list[KeyState]:
        """Añade claves al pool por defecto (en masa, sin duplicar)."""
        pool = self.default_pool
        if pool is None:
            raise RuntimeError("No hay pool activo")
        existing = {k.key for k in pool.keys}
        added = []
        for key in split_keys(raw):
            if key in existing:
                continue
            index = len(pool.keys) + 1
            state = KeyState(key=key, provider=f"{pool.name}_{index}", preset=f"{pool.name}_k{index}")
            pool.keys.append(state)
            existing.add(key)
            added.append(state)
        return added

    def remove_key(self, index: int) -> KeyState | None:
        """Elimina la clave n-ésima (1-based) del pool por defecto."""
        pool = self.default_pool
        if pool is None or not (1 <= index <= len(pool.keys)):
            return None
        return pool.keys.pop(index - 1)

    @classmethod
    def create_default_pool(
        cls, api_base: str, model: str, strategy: str = DEFAULT_STRATEGY
    ) -> "MultiAPIManager":
        """Pool vacío nuevo (para /api add cuando no hay pool en el arranque)."""
        pool = Pool(
            name="multiapi", model=model, api_base=api_base, keys=[], strategy=strategy, default=True
        )
        return cls([pool])

    @classmethod
    def from_json(cls, path: Path) -> "MultiAPIManager":
        data = json.loads(path.read_text(encoding="utf-8"))
        pools: list[Pool] = []
        any_default = False
        for raw in data.get("pools", []):
            keys_raw = raw.get("keys") or []
            if isinstance(keys_raw, str):
                keys_raw = split_keys(keys_raw)
            name = raw.get("name") or f"pool{len(pools) + 1}"
            pool = Pool(
                name=name,
                model=raw.get("model") or DEFAULT_MODEL,
                api_base=(raw.get("apiBase") or DEFAULT_BASE_URL).rstrip("/"),
                keys=[
                    KeyState(key=k, provider=f"{name}_{i}", preset=f"{name}_k{i}")
                    for i, k in enumerate(keys_raw, 1)
                ],
                strategy=(raw.get("strategy") or DEFAULT_STRATEGY).replace("-", "_"),
                default=bool(raw.get("default")),
                api=raw.get("api"),
            )
            any_default = any_default or pool.default
            if pool.keys:
                pools.append(pool)
        if pools and not any_default:
            pools[0].default = True
        return cls(pools)

    # ------------------------------------------------------------- selección

    @property
    def default_pool(self) -> Pool | None:
        for pool in self.pools:
            if pool.default:
                return pool
        return self.pools[0] if self.pools else None

    def next_preset(self) -> str | None:
        """Preset (clave) que usará el próximo turno."""
        pool = self.default_pool
        if pool is None:
            return None
        return pool.next_key().preset

    def report(self, preset: str, success: bool) -> None:
        pool = self._preset_to_pool.get(preset)
        if pool is None:
            return
        key = pool.find_by_preset(preset)
        if key is not None:
            pool.report(key, success)

    def healthy_alternative(self, preset: str) -> str | None:
        """Otra clave sana del mismo pool (para failover en la misma petición)."""
        pool = self._preset_to_pool.get(preset)
        if pool is None or len(pool.keys) < 2:
            return None
        key = pool.find_by_preset(preset)
        if key is not None and key.healthy():
            key.cooldown_until = time.monotonic() + 1.0  # baja prioridad
        alternative = pool.next_key()
        if alternative.preset == preset:
            return None
        return alternative.preset

    # ----------------------------------------------------------- config.json

    def build_config(self, base_config_path: Path | None, out_path: Path) -> Path:
        """Genera un config.json de nanobot con proveedor+preset por clave.

        Si existe `base_config_path`, se parte de él (merge) para conservar
        tus otros proveedores; nunca se modifica el archivo original.
        """
        config: dict = {}
        if base_config_path is not None and Path(base_config_path).exists():
            try:
                config = json.loads(Path(base_config_path).read_text(encoding="utf-8"))
            except Exception:
                log.exception("No se pudo leer %s; se genera config desde cero", base_config_path)

        providers = config.setdefault("providers", {})
        presets = config.setdefault("modelPresets", {})
        default_pool = self.default_pool
        for pool in self.pools:
            provider_spec = {"apiKey": "", "apiBase": pool.api_base}
            if pool.api is not None:
                provider_spec["api"] = pool.api
            else:
                provider_spec["api"] = {
                    "supportedApis": ["chat_completions"],
                    "preferredApi": "chat_completions",
                }
            for key in pool.keys:
                providers[key.provider] = {**provider_spec, "apiKey": key.key}
                presets[key.preset] = {"provider": key.provider, "model": pool.model}

        if default_pool is not None and default_pool.keys:
            agents = config.setdefault("agents", {})
            defaults = agents.setdefault("defaults", {})
            defaults["provider"] = default_pool.keys[0].provider
            defaults["model"] = default_pool.model

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
        log.info(
            "MultiAPI: config generado en %s (%d claves en %d pools)",
            out_path, sum(len(p.keys) for p in self.pools), len(self.pools),
        )
        return out_path

    # -------------------------------------------------------------- estado

    def status_text(self) -> str:
        if not self.pools:
            return "No hay pools de claves configurados (MULTI_API_KEYS / MULTI_API_CONFIG)."
        lines = ["<b>🔑 Multi-API: pools de claves</b>"]
        for pool in self.pools:
            lines.extend(pool.status_lines())
        return "\n".join(lines)
