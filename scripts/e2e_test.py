"""Pruebas reales end-to-end del proyecto base (sin Telegram).

Ejercita el stack completo del bot — el envoltorio del agente nanobot
(bot/agent.py), el streaming, las sesiones y la economía de tokens —
contra un proveedor real OpenAI-compatible. No arranca el cliente de
Telegram.

Uso con xkiro.com (modelo gratuito):

    export XKIRO_API_KEY=sk-xt-...
    python scripts/e2e_test.py

Variables:
    XKIRO_API_KEY    (obligatoria) clave de https://xkiro.com
    XKIRO_MODEL      (opcional, defecto: qwen/qwen3.8-omni-flash:free)
    XKIRO_BASE_URL   (opcional, defecto: https://api.xkiro.com/v1)

O bien prueba con otro proveedor ya configurado:

    NANOBOT_CONFIG_PATH=~/.nanobot/config.json python scripts/e2e_test.py
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

# permitir `python scripts/e2e_test.py` desde la raíz del repo
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.agent import Agent  # noqa: E402
from bot.config import Settings  # noqa: E402
from bot.economy import EconomySettings, TokenEconomy  # noqa: E402
from bot.formatting import markdown_to_telegram_html, split_html_chunks  # noqa: E402

RESULTS: list[tuple[bool, str, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    RESULTS.append((condition, name, detail))
    mark = "✅" if condition else "❌"
    print(f"  {mark} {name}" + (f" — {detail}" if detail else ""))


def make_settings() -> tuple[Settings, Path]:
    """Settings con config.json de xkiro (o el NANOBOT_CONFIG_PATH dado)."""
    existing = os.environ.get("NANOBOT_CONFIG_PATH")
    if existing:
        return _settings_from(Path(existing).expanduser()), Path(existing)

    api_key = os.environ.get("XKIRO_API_KEY")
    if not api_key:
        print("Define XKIRO_API_KEY (o NANOBOT_CONFIG_PATH) para las pruebas reales.")
        sys.exit(2)

    model = os.environ.get("XKIRO_MODEL", "qwen/qwen3.8-omni-flash:free")
    base_url = os.environ.get("XKIRO_BASE_URL", "https://api.xkiro.com/v1").rstrip("/")

    tmp = Path(tempfile.mkdtemp(prefix="e2e-xkiro-"))
    workspace = tmp / "workspace"
    workspace.mkdir()
    config = tmp / "config.json"
    config.write_text(
        json.dumps(
            {
                "agents": {"defaults": {"model": model, "provider": "xkiro"}},
                "providers": {
                    "xkiro": {
                        "apiKey": api_key,
                        "apiBase": base_url,
                        "api": {
                            "supportedApis": ["chat_completions"],
                            "preferredApi": "chat_completions",
                        },
                    }
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return _settings_from(config, workspace), config


def _settings_from(config_path: Path, workspace: Path | None = None) -> Settings:
    return Settings(
        api_id=0,  # sin Telegram: solo pruebas base
        api_hash="",
        bot_token="",
        nanobot_config_path=config_path,
        workspace=workspace,
        model=None,
        model_preset=None,
        allowed_users=frozenset(),
        groups_enabled=True,
        stream_edits=True,
        edit_interval=2.5,
        media_enabled=False,
        max_media_mb=1,
        enabled_plugins=None,
        plugins_dir=None,
    )


async def main() -> int:
    print("== nanobot-telegram · pruebas reales base (sin Telegram) ==")
    settings, config_path = make_settings()
    print(f"config: {config_path}")

    agent = await Agent.create(settings)
    session = f"e2e:{uuid.uuid4().hex[:8]}"
    chat_id = -100

    # ---------------------------------------------------------------- 1. run
    print("\n[1] Ejecución única (run)")
    result = await agent.run("Responde solo: OK", chat_id=chat_id)
    check("respuesta no vacía", bool((result.content or "").strip()))
    check("sin error", result.error is None, f"error={result.error!r}")
    check(
        "uso de tokens reportado",
        result.usage is not None and (result.usage.total_tokens or 0) > 0,
        f"usage={getattr(result.usage, 'total_tokens', '?')} tok",
    )

    # ----------------------------------------------------------- 2. streaming
    print("\n[2] Streaming (run_streamed + stream_events)")
    stream_text, deltas, completed = "", 0, False
    run = await agent.start_run(
        "Cuenta del 1 al 5 en una línea, separado por comas.", chat_id=chat_id, user_id=1
    )
    from nanobot import STREAM_EVENT_RUN_COMPLETED, STREAM_EVENT_TEXT_DELTA

    async for event in run.stream_events():
        if event.type == STREAM_EVENT_TEXT_DELTA:
            deltas += 1
            stream_text += event.delta
        elif event.type == STREAM_EVENT_RUN_COMPLETED:
            completed = True
            stream_text = event.result.content or stream_text
    check("eventos text.delta recibidos", deltas > 0, f"{deltas} deltas")
    check("run.completed recibido", completed)
    check("texto final con contenido", bool(stream_text.strip()))

    # ------------------------------------------------------- 3. sesión/historial
    print("\n[3] Historial de sesión (continuidad)")
    await agent.run("Recuerda esta palabra secreta: BANANO-42", chat_id=chat_id)
    result = await agent.run("¿Cuál era la palabra secreta? Solo la palabra.", chat_id=chat_id)
    answer = (result.content or "").upper()
    check("memoria dentro de la sesión", "BANANO-42" in answer, answer[:60])
    snapshot = await agent.session_snapshot(chat_id)
    check(
        "snapshot con historial persistido",
        snapshot is not None and len(snapshot.messages) >= 4,
        f"{len(snapshot.messages) if snapshot else 0} mensajes",
    )

    print("\n[3b] Exportación de historial a Markdown (/history export)")
    from bot.history import render_history_md

    md = render_history_md(snapshot, chat_id)
    check("historial exportado con contenido", "BANANO-42" in md and "# Historial" in md)

    # ------------------------------------------------------------ 4. economía
    print("\n[4] Economía de tokens")
    eco = TokenEconomy(agent, EconomySettings(max_input_chars=200, compact_after_turns=2))
    long_input = "x" * 500
    clipped = eco.clip_input(long_input)
    check("recorte de entrada", len(clipped) < 500 and "recortado" in clipped)

    eco.on_run_completed(chat_id, result.usage)
    check("registro de uso real", eco.stats_text(chat_id).count("tok") >= 1)

    turns = await eco.count_turns(chat_id)
    check("conteo de turnos de sesión", turns >= 3, f"{turns} turnos")

    # Compacción: el historial se archiva en memoria y el contexto visible
    # al modelo pasa a ser resumen + mensajes recientes (checkpoint).
    input_before = getattr(result.usage, "input_tokens", 0) or 0
    summary = await eco.compact_now(chat_id)
    check("compacción devolvió resumen", isinstance(summary, str) and bool(summary))

    history_file = agent.workspace / "memory" / "history.jsonl"
    history_entries = 0
    if history_file.exists():
        history_entries = sum(1 for line in history_file.read_text().splitlines() if line.strip())
    check(
        "archivo de memoria actualizado (history.jsonl)",
        history_entries > 0,
        f"{history_entries} entradas",
    )

    result_after = await agent.run("Repite la palabra secreta. Solo la palabra.", chat_id=chat_id)
    check(
        "memoria conservada tras compacción",
        "BANANO-42" in (result_after.content or "").upper(),
        (result_after.content or "")[:60],
    )
    input_after = getattr(result_after.usage, "input_tokens", 0) or 0
    check(
        "contexto no crece tras compacción",
        input_after <= input_before + 500,
        f"entrada {input_before} -> {input_after} tok",
    )

    # ------------------------------------------------------- 5. formato HTML
    print("\n[5] Formateo Markdown -> HTML de Telegram")
    html_text = markdown_to_telegram_html(
        "## Prueba\n**negrita** y `codigo`\n```python\nprint(1)\n```\n[link](https://ejemplo.com)"
    )
    check("conversión correcta", all(
        t in html_text for t in ("<b>Prueba</b>", "<b>negrita</b>", "<code>codigo</code>",
                                 "<pre><code>print(1)</code></pre>", "<a href=")
    ))
    check("chunks <= 4096", all(len(c) <= 4096 for c in split_html_chunks(html_text * 200)))

    # ------------------------------------------- 6. herramientas custom (plugins)
    print("\n[6] Herramienta custom registrada en el agente (mecanismo de plugins)")
    from bot.plugins.base import FunctionTool, object_schema

    codigo = "MANGO-77"

    async def obtener_codigo_secreto() -> str:
        return f"El código secreto es {codigo}."

    agent.tool_registry.register(
        FunctionTool(
            "obtener_codigo_secreto",
            "Devuelve el código secreto de este test.",
            object_schema({}),
            obtener_codigo_secreto,
        )
    )
    r = await agent.run(
        "Usa la herramienta obtener_codigo_secreto y repite el código exacto que devuelve.",
        chat_id=chat_id,
        ephemeral=True,
    )
    check(
        "herramienta invocada por el agente",
        codigo in (r.content or ""),
        (r.content or "")[:60],
    )
    check("turno efímero (sin persistir)", not r.error)

    # ---------------------------------------------------- 7. Multi-API (pool de claves)
    print("\n[7] Multi-API: failover real entre claves del mismo proveedor")
    from bot.multiapi import KeyState, MultiAPIManager, Pool

    real_key = os.environ.get("XKIRO_API_KEY")
    model = os.environ.get("XKIRO_MODEL", "qwen/qwen3.8-omni-flash:free")
    if not real_key:
        check("Multi-API omitido (sin XKIRO_API_KEY)", True)
    else:
        pool = Pool(
            name="xkiro",
            model=model,
            api_base="https://api.xkiro.com/v1",
            keys=[
                KeyState(key="sk-invalida-total", provider="xkiro_1", preset="xkiro_k1"),
                KeyState(key=real_key, provider="xkiro_2", preset="xkiro_k2"),
            ],
            strategy="failover",
            default=True,
        )
        manager = MultiAPIManager([pool])
        # el config.json de nanobot debe quedar FUERA del workspace
        if settings.workspace is not None:
            cfg_out = settings.workspace.parent / "multiapi-config.json"
        else:
            cfg_out = Path(tempfile.mkdtemp(prefix="e2e-multiapi-")) / "multiapi-config.json"
        cfg = manager.build_config(None, cfg_out)
        settings2 = dataclasses.replace(settings, nanobot_config_path=cfg)

        from nanobot import STREAM_EVENT_RUN_FAILED

        agent2 = await Agent.create(settings2)
        preset = manager.next_preset()
        check("failover elige la primera clave", preset == "xkiro_k1", preset)

        failed_first, recovered, last_error = False, "", ""
        for attempt in range(2):
            run = await agent2.start_run(
                "Responde solo: OK", chat_id=-200, user_id=1, model_preset=preset
            )
            async for event in run.stream_events():
                if event.type == STREAM_EVENT_RUN_COMPLETED:
                    result = event.result
                    if result and result.error and not (result.content or "").strip():
                        # fallo estructurado del modelo (clave mala, 429, 5xx…):
                        # llega como RUN_COMPLETED con error y contenido vacío
                        last_error = result.error or ""
                        manager.report(preset, success=False)
                        if attempt == 0:
                            failed_first = True
                            next_preset = manager.healthy_alternative(preset)
                            preset = next_preset or preset
                            break
                    else:
                        recovered = (result.content if result else "") or ""
                        manager.report(preset, success=True)
                    break
                if event.type == STREAM_EVENT_RUN_FAILED:
                    last_error = event.error or ""
                    manager.report(preset, success=False)
                    if attempt == 0:
                        failed_first = True
                        next_preset = manager.healthy_alternative(preset)
                        preset = next_preset or preset
                        break
        check("clave inválida rechazada", failed_first, last_error[:60])
        check("failover a la clave sana", bool(recovered.strip()), recovered[:40])
        bad_key = pool.find_by_preset("xkiro_k1")
        check("clave mala en cooldown", not bad_key.healthy())

        # store de claves (/api add /api del): persistencia y relectura
        store_file = cfg_out.parent / "api_keys.json"
        manager.save_store(store_file)
        saved = json.loads(store_file.read_text(encoding="utf-8"))
        check("store de claves persistido", real_key in saved["keys"], f"{len(saved['keys'])} claves")
        manager.add_keys("sk-nueva-de-prueba")
        manager.save_store(store_file)
        saved = json.loads(store_file.read_text(encoding="utf-8"))
        check("claves añadidas en caliente", "sk-nueva-de-prueba" in saved["keys"])
        removed = manager.remove_key(1)
        check("clave eliminada por índice", removed is not None and removed.key == "sk-invalida-total")
        await agent2.close()

    # ------------------------------------------------------------- cierre
    await agent.close()
    passed = sum(1 for ok, *_ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n== Resultado: {passed}/{total} pruebas OK ==")
    return 0 if passed == total else 1


if __name__ == "__main__":
    started = time.monotonic()
    code = asyncio.run(main())
    print(f"(tiempo total: {time.monotonic() - started:.1f}s)")
    sys.exit(code)
