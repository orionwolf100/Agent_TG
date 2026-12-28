# nanobot-telegram 🤖

**El agente de IA de [HKUDS/nanobot](https://github.com/HKUDS/nanobot) en tu Telegram**, con [Kurigram](https://github.com/KurimuzonAkuma/Pyrogram) (fork mantenido de Pyrogram).

Un solo bot con todo el potencial del agente nanobot: modelos de OpenAI, Anthropic, Gemini, DeepSeek, OpenRouter u Ollama; lectura y escritura de archivos, ejecución de comandos, búsqueda web, memoria persistente entre sesiones y streaming de respuestas en el chat.

```
Telegram (tú) ⇄ Pyrogram/Kurigram ⇄ este bot ⇄ SDK nanobot-ai ⇄ agente ⇄ LLM + herramientas
```

## ✨ Características

- 💬 **Streaming real**: la respuesta se va editando en el propio mensaje mientras se genera.
- 🧠 **Memoria e historial por chat**: cada chat de Telegram tiene su propia sesión de agente (`/new` para reiniciarla).
- 🔧 **Pistas de herramientas**: el bot muestra qué está haciendo el agente (`read_file…`, `web_search…`).
- 📎 **Multimedia**: fotos, documentos, vídeos y notas de voz se descargan y se pasan al agente.
- 🔀 **Modelo por chat**: cambia de modelo al vuelo con `/model openai/gpt-4o-mini`.
- 👥 **Grupos**: en grupos responde solo cuando lo mencionas o respondes a sus mensajes.
- 🔐 **Allowlist opcional**: restringe el bot a ids concretos con `ALLOWED_USERS`.
- ⏹ **Cancelación**: `/cancel` detiene la ejecución en curso.
- 🐳 **Docker** listo para desplegar en cualquier VPS.
- 🔌 **Sistema de plugins**: añade herramientas al agente y comandos al bot sin tocar el core (incluye **Perplexica** como super-buscador IA y **GitHub**).

## 🚀 Puesta en marcha

### 1. Consigue las credenciales

| Qué | Dónde |
|---|---|
| `TG_API_ID` y `TG_API_HASH` | [my.telegram.org/apps](https://my.telegram.org/apps) |
| `TG_BOT_TOKEN` | habla con [@BotFather](https://t.me/BotFather) → `/newbot` |

### 2. Configura el agente nanobot

El bot usa el runtime oficial del agente (`pip install nanobot-ai`). Necesita su `config.json` con al menos un proveedor de modelos:

```bash
# Opción A: asistente interactivo
pip install nanobot-ai
nanobot            # configura proveedor, modelo y workspace (~/.nanobot/config.json)

# Opción B: configura con la WebUI
nanobot webui      # Settings -> Models -> añade tu proveedor y API key
```

Ejemplo mínimo de `~/.nanobot/config.json`:

```json
{
  "modelPresets": {
    "primary": {
      "provider": "openai",
      "model": "openai/gpt-4o-mini",
      "fallbackModels": []
    }
  },
  "providers": {
    "openai": { "apiKey": "${OPENAI_API_KEY}" }
  }
}
```

> También sirven Anthropic, Gemini, DeepSeek, OpenRouter, Ollama, vLLM o cualquier endpoint compatible con OpenAI (`apiBase` + `apiKey`).

### 3. Arranca el bot

```bash
git clone <tu-fork> nanobot-telegram && cd nanobot-telegram
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env    # rellena TG_API_ID, TG_API_HASH y TG_BOT_TOKEN
python -m bot
```

> **Pyrogram vs Kurigram**: el código importa el namespace `pyrogram`, así que funciona con cualquiera de los dos. Instalamos **kurigram** (fork mantenido); si prefieres el original, `pip install pyrogram`.

### Docker

```bash
cp .env.example .env   # rellena credenciales
docker compose up -d --build
```

## ⚙️ Variables de entorno

| Variable | Obligatoria | Descripción |
|---|---|---|
| `TG_API_ID` | ✅ | api_id de my.telegram.org |
| `TG_API_HASH` | ✅ | api_hash de my.telegram.org |
| `TG_BOT_TOKEN` | ✅ | token de @BotFather |
| `NANOBOT_CONFIG_PATH` | | ruta al `config.json` de nanobot (defecto: `~/.nanobot/config.json`) |
| `NANOBOT_WORKSPACE` | | workspace del agente (defecto: el de config.json) |
| `NANOBOT_MODEL` | | modelo por defecto, ej. `deepseek/deepseek-chat` |
| `NANOBOT_MODEL_PRESET` | | preset de config.json (excluye `NANOBOT_MODEL`) |
| `ALLOWED_USERS` | | ids separados por comas; vacío = todos (conoce tu id con `/id`) |
| `ENABLE_GROUPS` | | responder en grupos (defecto: `true`) |
| `STREAM_EDITS` | | edición en vivo del mensaje (defecto: `true`) |
| `EDIT_INTERVAL` | | segundos entre ediciones (defecto: `2.5`) |
| `ENABLE_MEDIA` | | aceptar multimedia (defecto: `true`) |
| `MAX_MEDIA_MB` | | tamaño máximo de archivo (defecto: `20`) |
| `ECONOMY_ENABLED` | | ahorro de tokens: recorte + auto-compacción (defecto: `true`) |
| `ECONOMY_MAX_INPUT_CHARS` | | caracteres máximos por mensaje (defecto: `8000`; `0` = sin recorte) |
| `ECONOMY_COMPACT_AFTER_TURNS` | | turnos antes de auto-compactar (defecto: `40`; `0` = nunca) |
| `MULTI_API_KEYS` | | 🔑 claves del pool, separadas por comas (en masa) |
| `MULTI_API_MODEL` / `MULTI_API_BASE_URL` | | modelo y URL del pool (defecto: xkiro) |
| `MULTI_API_STRATEGY` | | `round_robin`, `failover` o `random` |
| `MULTI_API_CONFIG` | | pools múltiples en JSON (`apis.json`) |
| `XKIRO_API_KEYS` | | atajo de `MULTI_API_KEYS` con valores xkiro por defecto |
| `PLUGINS` | | lista de plugins a cargar (vacío/`*` = todos) |
| `PLUGINS_DIR` | | directorio de plugins externos (defecto: `plugins`) |
| `PERPLEXICA_URL` | | URL de Perplexica (plugin *search*, `ai_search` y `/search`) |
| `PERPLEXICA_KEY` | | clave del proveedor LLM usado por Perplexica |
| `PERPLEXICA_MODE` | | `speed`, `balanced` o `quality` (defecto: `speed`) |
| `SEARCH_BACKEND` | | `auto`, `perplexica` o `searxng` (defecto: `auto`) |
| `SEARXNG_URL` | | URL de SearXNG con `format=json` activado |
| `GITHUB_TOKEN` | | token de GitHub (opcional; necesario para crear issues) |
| `GITHUB_API_URL` | | para GitHub Enterprise (defecto: api.github.com) |

## 🧩 Comandos del bot

| Comando | Descripción |
|---|---|
| `/start`, `/help` | saludo y ayuda |
| `/new` | borra el historial de este chat y empieza de cero |
| `/history` | 📜 chats guardados · `/history export` descarga esta conversación en MD |
| `/clear` | 🧹 limpia la sesión de este chat · `/clear all confirm` todas |
| `/config` | ⚙️ ajustes · `/config <clave> <valor>` en caliente |
| `/api` | 🔑 panel de proveedores · `/api add <claves>` · `/api del <n>` |
| `/model` | muestra el modelo en uso |
| `/model <proveedor/modelo>` | cambia el modelo solo en este chat |
| `/model reset` | vuelve al modelo por defecto |
| `/skills` · `/tools` | 🧠 skills del workspace · 🔧 herramientas del agente |
| `/cancel` | cancela la respuesta en curso |
| `/stats` | 📊 uso de tokens por chat (entrada/salida/total) |
| `/compact` | 🗜 compacta el historial del chat (ahorro de tokens) |
| `/keys` | 🔑 estado del pool de claves Multi-API |
| `/plugins` | estado de los plugins cargados |
| `/id` | muestra `chat_id` y `user_id` (útil para `ALLOWED_USERS`) |
| `/search <consulta>` | 🔌 super-buscador IA (plugin *search*) |
| `/gh <owner/repo>` · `/gh search <q>` | 🔌 GitHub (plugin *github*) |

## 🔑 Multi-API: pool de claves

Varias claves de la **misma API y el mismo modelo** (p. ej. varias cuentas de xkiro.com) se agrupan en un pool: cada clave se registra en nanobot como un proveedor independiente (misma `apiBase`, distinta clave) y el bot rota entre ellas en cada turno. Si una clave falla (401, 429, 5xx), entra en **cooldown** y el run se reintenta automáticamente con la siguiente clave sana.

```bash
# En masa, en el .env (separadas por comas):
MULTI_API_KEYS=sk-primera,sk-segunda,sk-tercera
MULTI_API_MODEL=qwen/qwen3.8-omni-flash:free
MULTI_API_BASE_URL=https://api.xkiro.com/v1
MULTI_API_STRATEGY=round_robin    # o failover / random
# Atajo para xkiro: XKIRO_API_KEYS=sk-1,sk-2 (modelo y URL por defecto)
```

O varios pools con distintos modelos (`MULTI_API_CONFIG=apis.json`):

```json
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
```

- **Estrategias**: `round_robin` (alterna claves: reparte carga y cuota), `failover` (usa la primera sana; si falla pasa a la siguiente con cooldown de 5 min), `random`.
- El bot genera un `config.json` derivado en `data/` con un proveedor y preset por clave — **sin tocar tu config.json de nanobot**.
- `/keys` muestra el estado del pool (claves enmascaradas, llamadas, errores, cooldowns).
- El override manual `/model <modelo>` del usuario tiene prioridad sobre el pool.

> Probado en vivo contra xkiro.com con un pool `[clave inválida, clave real]`: el run falló con el 401 real, el sistema marcó la clave mala en cooldown y reintentó con la sana — respuesta correcta sin que el usuario notara nada.

## 💰 Economía de tokens

Tres palancas sobre el coste real del bot (los tokens de contexto que se envían en cada turno):

1. **Recorte de entrada** — los mensajes gigantes (textos pegados) se truncan a `ECONOMY_MAX_INPUT_CHARS` antes de llegar al agente.
2. **Auto-compacción** — cuando un chat acumula `ECONOMY_COMPACT_AFTER_TURNS` turnos, el historial se compacta en background: una única llamada de resumen archiva la conversación en `memory/history.jsonl` y los turnos siguientes envían solo el resumen en vez de toda la historia. (El gateway de nanobot hace esto solo; el SDK que usa este bot no arranca ese scheduler, de ahí la implementación propia.) También manual con `/compact`.
3. **Visibilidad** — `/stats` muestra los tokens reales de entrada/salida por chat (del `usage` del proveedor) para comprobar el ahorro.

> Otros ahorros ya integrados: `/new` reinicia el historial (gratis), y el agente de nanobot ya limita el tamaño de los resultados de herramientas (`max_tool_result_chars` en su config).

## 🔌 Sistema de plugins

Los plugins añaden **herramientas que el agente puede invocar por su cuenta** (el LLM decide cuándo usarlas) y/o **comandos de Telegram**. Hay dos built-ins y puedes escribir los tuyos.

### Plugin `search` — super-buscador IA

[**Perplexica**](https://github.com/ItzCrazyKns/Perplexica) es un motor de búsqueda con IA open source (estilo Perplexity) que existe en GitHub: sintetiza respuestas **con fuentes citadas** a partir de resultados reales. Este plugin lo conecta al agente con la herramienta `ai_search` y el comando `/search`.

```bash
# 1. Levanta Perplexica (necesita su config.yml con un proveedor LLM)
docker run -d --name perplexica -p 3000:3000 itzcrazykns/perplexica

# 2. En el .env del bot:
PERPLEXICA_URL=http://localhost:3000
PERPLEXICA_CHAT_PROVIDER=openai
PERPLEXICA_KEY=sk-...      # la misma clave del proveedor de Perplexica
```

Con eso, además de `/search noticias de IA`, el **agente** puede decidir buscar cuando le preguntes algo que requiera información actual: *“¿qué novedades hay en el repo X?”* → `ai_search(...)`.

Como alternativa (o complemento) está [**SearXNG**](https://github.com/searxng/searxng) con resultados en crudo (herramienta `web_search_quick`): define `SEARXNG_URL` en `.env` (recuerda activar `format: json` en su `settings.yml`). El backend del comando `/search` se elige con `SEARCH_BACKEND=auto|perplexica|searxng`.

> ℹ️ nanobot también trae su propia herramienta `web_search` nativa (Brave, Tavily, SearXNG…) configurable en su `config.json`; este plugin añade la **síntesis con IA** de Perplexica encima.

### Plugin `github` — GitHub para el agente

Sin configuración funciona con repos públicos; con `GITHUB_TOKEN` en `.env` también crea issues y sube el límite de tasa.

Herramientas del agente: `github_search_repositories`, `github_search_code`, `github_get_readme`, `github_get_file_contents`, `github_list_issues`, `github_get_issue`, `github_create_issue`.

> 🤖 Ejemplos: *“busca repos de web scraping en Python con más estrellas”*, *“lee el README de HKUDS/nanobot”*, *“abre un issue en mi repo sobre el bug X”*.
> Comando directo: `/gh HKUDS/nanobot` o `/gh search agentes IA`.

### Escribe tu propio plugin

Deja un archivo en `plugins/` que defina `PLUGIN`:

```python
# plugins/despertador.py
from bot.plugins.base import CommandSpec, FunctionTool, Plugin, object_schema

class DespertadorPlugin(Plugin):
    name = "despertador"
    description = "Avisa en el chat tras unos minutos"

    def agent_tools(self):
        return [FunctionTool(
            "esperar_minutos",
            "Espera los minutos indicados y avisa.",
            object_schema({"minutos": {"type": "integer", "minimum": 1, "maximum": 60}},
                          required=["minutos"]),
            self.esperar,
        )]

    async def esperar(self, minutos: int) -> str:
        import asyncio
        await asyncio.sleep(minutos * 60)
        return "¡Tiempo terminado!"

PLUGIN = DespertadorPlugin
```

Los plugins externos se descubren solos; controla qué se carga con `PLUGINS=github,search` (vacío o `*` = todos) y `PLUGINS_DIR` para cambiar el directorio. El archivo [plugins/ejemplo.py](plugins/ejemplo.py) es una plantilla comentada.

## 📁 Estructura

```
nanobot-telegram/
├── bot/
│   ├── __main__.py     # arranque: cliente Telegram + agente + plugins
│   ├── config.py       # ajustes por variables de entorno (.env)
│   ├── agent.py        # envoltorio del SDK de nanobot (sesiones, runs)
│   ├── handlers.py     # comandos, mensajes, streaming y edición throttled
│   ├── economy.py      # ahorro de tokens: recorte + auto-compacción + /stats
│   ├── history.py       # historial de chats + exportación a Markdown
│   ├── multiapi.py       # pool de claves con rotación/failover + store (/api)
│   ├── multiapi.py     # pool de claves con rotación/failover (/keys)
│   ├── formatting.py   # Markdown -> HTML de Telegram + división en 4096
│   ├── utils.py        # descarga de medios, datos de usuario
│   └── plugins/        # sistema de plugins
│       ├── base.py     # Plugin, FunctionTool, CommandSpec
│       ├── manager.py  # descubrimiento y carga (built-ins + externos)
│       ├── search.py   # super-buscador: Perplexica + SearXNG
│       ├── github.py   # GitHub: repos, código, issues
│       └── http.py     # helper aiohttp
├── plugins/            # tus plugins externos (ejemplo incluido)
├── tests/              # tests (pytest)
├── Dockerfile
├── docker-compose.yml
└── .env.example
```

## 🏃 Despliegue 24/7 con GitHub Actions

`deploy/github-actions-24-7.yml` ejecuta el bot **en ciclos de 6 h con relevo automático**: antes de que el runner muera, lanza el siguiente run (y si falla, el cron de cada 30 min lo recupera). Todo el estado se **persiste en el repo privado**, así que el relevo continúa exactamente donde lo dejó: chats, memoria, skills y claves.

```
Layout persistido (commiteado por el workflow):
data/
├── nanobot-telegram.session  # sesión de Telegram
├── nanobot/
│   ├── config.json           # config de nanobot (auto-generado)
│   └── sessions/             # conversaciones del agente (sqlite)
├── api_keys.json             # claves del pool añadidas con /api add
└── exports/                  # historiales exportados (/history export)
workspace/                    # memoria del agente, USER.md, skills
```

Puesta en marcha:

1. Copia el workflow a tu repo del runner (`.github/workflows/bot-24-7.yml`) y edita `repository: TU_USUARIO/nanobot-telegram`.
2. Crea los secrets: `TG_API_ID`, `TG_API_HASH`, `TG_BOT_TOKEN`, `TG_CHAT_ID` (avisos), `GHG` (PAT con **Contents: Read and write** del repo del bot) y `XKIRO_API_KEY` — con eso solo, el bot **se autoconfigura** (genera `data/nanobot/config.json` en el primer arranque).
3. Los logs del bot van a un artifact privado (solo si falla), y las claves se enmascaran en los logs.

Comandos de gestión del bot en Telegram: `/history` (chats guardados), `/history export` (descarga el historial en Markdown), `/clear` (limpia sesión; `/clear all confirm` todas), `/config` (ajustes en caliente), `/api` (gestión de proveedores y claves), `/stats`, `/plugins`, `/skills`, `/tools`, `/keys`.

> ⚠️ `data/api_keys.json` y `data/nanobot/config.json` contienen claves API en claro: solo es aceptable porque el repo es **privado**. No lo hagas público.

## 🛠️ Desarrollo

```bash
pip install -e ".[dev,speed]"
pytest                    # 38 tests unitarios (sin red)
```

### Pruebas reales e2e (sin Telegram)

`scripts/e2e_test.py` ejercita el proyecto base contra un proveedor real —el envoltorio del agente, streaming, historial de sesión, economía de tokens (incluida una compacción real) y la invocación de herramientas custom de plugins— sin arrancar el cliente de Telegram:

```bash
# con cualquier proveedor OpenAI-compatible (ej. xkiro.com):
export XKIRO_API_KEY=sk-...   # o XKIRO_MODEL / XKIRO_BASE_URL
python scripts/e2e_test.py

# o con tu config.json habitual de nanobot:
NANOBOT_CONFIG_PATH=~/.nanobot/config.json python scripts/e2e_test.py
```

Ejemplo de proveedor OpenAI-compatible (xkiro) para `~/.nanobot/config.json`:

```json
{
  "agents": { "defaults": { "model": "qwen/qwen3.8-omni-flash:free", "provider": "xkiro" } },
  "providers": {
    "xkiro": {
      "apiKey": "${XKIRO_API_KEY}",
      "apiBase": "https://api.xkiro.com/v1",
      "api": { "supportedApis": ["chat_completions"], "preferredApi": "chat_completions" }
    }
  }
}
```

Última ejecución real (xkiro · qwen/qwen3.8-omni-flash:free): **27/27 pruebas OK** — compacción medida en tokens reales de entrada (**8066 → 4997 tok, −38 %**) con la memoria intacta, y failover real Multi-API (clave inválida → cooldown → reintento con clave sana).

## ⚠️ Seguridad

El agente puede ejecutar comandos y tocar archivos del workspace del bot. Si lo expones a otras personas:

1. Usa `ALLOWED_USERS` con ids concretos.
2. Ejecuta en un usuario/contenedor sin privilegios.
3. Revisa qué herramientas habilitas en el `config.json` de nanobot (shell, web, etc.).

## 📄 Licencia

MIT. Este proyecto consume la librería [`nanobot-ai`](https://github.com/HKUDS/nanobot) (MIT) de HKUDS — el runtime del agente pertenece a sus autores.
