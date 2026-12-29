"""Plugin de GitHub: herramientas del agente + comando /gh.

Variables de entorno:
    GITHUB_TOKEN=ghp_...        (opcional para repos públicos;
                                  necesario para crear issues y más límite de tasa)
    GITHUB_API_URL=https://api.github.com   (o tu GitHub Enterprise)
"""

from __future__ import annotations

import base64
import binascii
import html
import logging

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.types import Message

from nanobot.agent.tools.base import Tool

from .base import CommandSpec, FunctionTool, Plugin, object_schema
from .http import json_request

log = logging.getLogger(__name__)


def _as_bool(value, default: bool) -> bool:
    """Convierte a bool tolerando strings del modelo ("true", "<value#...>true", "1"…)."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.lower()
        if "true" in lowered or "1" in lowered and "0" not in lowered:
            return True
        if "false" in lowered or "0" in lowered:
            return False
    return default


def _human(number: int | None) -> str:
    if number is None:
        return "?"
    if number >= 1_000_000:
        return f"{number / 1_000_000:.1f}M"
    if number >= 1_000:
        return f"{number / 1_000:.1f}k"
    return str(number)


def format_repo(repo: dict) -> str:
    """Repo de la API de GitHub -> ficha compacta."""
    return (
        f"{repo.get('full_name', '?')} — {repo.get('description') or '(sin descripción)'}\n"
        f"⭐ {_human(repo.get('stargazers_count'))} · 🍴 {_human(repo.get('forks_count'))} · "
        f"🐞 {repo.get('open_issues_count', '?')} issues · 🛠 {repo.get('language') or 'n/d'}\n"
        f"{repo.get('html_url', '')}"
    )


def format_issue(issue: dict) -> str:
    return (
        f"#{issue.get('number', '?')} [{issue.get('state', '?')}] "
        f"{issue.get('title', '(sin título)')} — {issue.get('user', {}).get('login', '?')}\n"
        f"{issue.get('html_url', '')}"
    )


def format_search_results(items: list[dict], kind: str, limit: int) -> str:
    if not items:
        return f"Sin resultados de {kind}."
    lines = []
    for item in items[:limit]:
        if kind == "repositorios":
            repo = item
            lines.append(
                f"- {repo.get('full_name', '?')} (⭐ {_human(repo.get('stargazers_count'))}): "
                f"{(repo.get('description') or '(sin descripción)')[:150]}\n  {repo.get('html_url', '')}"
            )
        else:  # código
            repo = item.get("repository", {})
            lines.append(
                f"- {repo.get('full_name', '?')} — {item.get('path', '?')}\n  {item.get('html_url', '')}"
            )
    return "\n".join(lines)


def decode_file_content(item: dict) -> str:
    """Contenido de la API contents: base64 -> texto (truncado)."""
    if item.get("encoding") != "base64":
        return str(item.get("content", ""))[:4000]
    try:
        raw = base64.b64decode(item.get("content", "") or "")
        return raw.decode("utf-8", errors="replace")[:4000]
    except (binascii.Error, ValueError):
        return "(contenido binario)"


class GitHubPlugin(Plugin):
    name = "github"
    description = "Buscar y operar en GitHub (repos, código, issues)"

    # --------------------------------------------------------------- setup

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.token = self.env("GITHUB_TOKEN", "")
        self.api = (self.env("GITHUB_API_URL", "https://api.github.com") or "").rstrip("/")

    def is_configured(self) -> bool:
        return True  # funciona sin token para repos públicos

    def _headers(self, raw: bool = False) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _get(self, path: str, *, raw: bool = False, params: dict | None = None) -> dict | str:
        return await json_request(
            "GET", f"{self.api}{path}", params=params, headers=self._headers(raw), timeout=30.0
        )

    # ------------------------------------------------- cuenta personal (GHG)

    async def me(self) -> str:
        """Quién es el usuario autenticado (GET /user)."""
        data = await self._get("/user")
        if not isinstance(data, dict):
            return str(data)[:500]
        return (
            f"Usuario autenticado: {data.get('login')} ({data.get('name') or 'sin nombre'})\n"
            f"Repos públicos: {data.get('public_repos')} · Seguidores: {data.get('followers')}\n"
            f"Perfil: {data.get('html_url')}"
        )

    async def my_repos(self, limit: int = 10, include_private=True) -> str:
        """Repositorios del usuario autenticado (incluye privados con token)."""
        if not self.token:
            return "No hay GITHUB_TOKEN configurado: solo puedo ver repos públicos."
        visibility = "all" if _as_bool(include_private, True) else "public"
        data = await self._get(
            "/user/repos",
            params={
                "visibility": visibility,
                "affiliation": "owner,collaborator,organization_member",
                "sort": "pushed",
                "per_page": str(min(limit, 50)),
            },
        )
        if not isinstance(data, list):
            return str(data)[:500]
        if not data:
            return "Sin repositorios."
        lines = []
        for repo in data:
            mark = "🔒" if repo.get("private") else "🌐"
            lines.append(
                f"{mark} {repo.get('full_name')} — {repo.get('language') or 'n/d'} · "
                f"⭐ {repo.get('stargazers_count', 0)} · {(repo.get('description') or '')[:70]}\n"
                f"   {repo.get('html_url')}"
            )
        return "\n".join(lines)

    async def create_gist(
        self, filename: str, content: str, description: str = "", public: bool = False
    ) -> str:
        """Crea un gist (público o secreto) y devuelve su URL."""
        if not self.token:
            return "No hay GITHUB_TOKEN configurado: no puedo crear gists."
        data = await json_request(
            "POST",
            f"{self.api}/gists",
            json_body={
                "description": description or filename,
                "public": _as_bool(public, False),
                "files": {filename: {"content": content}},
            },
            headers=self._headers(),
            timeout=30.0,
        )
        if isinstance(data, dict):
            return f"Gist creado: {data.get('html_url')}"
        return str(data)[:500]

    async def create_repo(self, name: str, description: str = "", private: bool = True) -> str:
        """Crea un repositorio en la cuenta del usuario autenticado."""
        if not self.token:
            return "No hay GITHUB_TOKEN configurado: no puedo crear repositorios."
        created = await json_request(
            "POST",
            f"{self.api}/user/repos",
            json_body={
                "name": name,
                "description": description,
                "private": _as_bool(private, True),
                "auto_init": True,
            },
            headers=self._headers(),
            timeout=30.0,
        )
        if isinstance(created, dict):
            return (
                f"Repositorio creado: {created.get('html_url')}"
                + (" (privado)" if created.get("private") else " (público)")
            )
        return str(created)[:500]

    async def write_file(
        self, owner: str, repo: str, path: str, content: str, message: str, branch: str = ""
    ) -> str:
        """Crea o actualiza un archivo => genera un COMMIT en el repositorio."""
        import base64 as _b64

        if not self.token:
            return "No hay GITHUB_TOKEN configurado: no puedo hacer commits."
        params = {"ref": branch} if branch else None
        sha = None
        try:
            existing = await self._get(f"/repos/{owner}/{repo}/contents/{path}", params=params)
            if isinstance(existing, dict):
                sha = existing.get("sha")
        except Exception:
            sha = None  # el archivo no existe: alta nueva
        body = {
            "message": message or f"actualiza {path}",
            "content": _b64.b64encode(content.encode()).decode(),
        }
        if sha:
            body["sha"] = sha
        if branch:
            body["branch"] = branch
        result = await json_request(
            "PUT",
            f"{self.api}/repos/{owner}/{repo}/contents/{path}",
            json_body=body,
            headers=self._headers(),
            timeout=30.0,
        )
        if isinstance(result, dict):
            commit = (result.get("commit") or {}).get("sha", "")
            url = (result.get("content") or {}).get("html_url", "")
            return f"Commit creado ({commit[:7]}) — archivo: {url}"
        return str(result)[:500]

    async def create_pull_request(
        self, owner: str, repo: str, title: str, head: str, base: str, body: str = ""
    ) -> str:
        """Abre un pull request (requiere GITHUB_TOKEN con permisos de repo)."""
        if not self.token:
            return "No hay GITHUB_TOKEN configurado: no puedo crear pull requests."
        created = await json_request(
            "POST",
            f"{self.api}/repos/{owner}/{repo}/pulls",
            json_body={"title": title, "head": head, "base": base, "body": body},
            headers=self._headers(),
            timeout=30.0,
        )
        if isinstance(created, dict):
            return f"Pull request creado: {created.get('html_url')}"
        return str(created)[:500]

    # ----------------------------------------------------- API GitHub

    async def search_repositories(self, query: str, limit: int = 5) -> str:
        data = await self._get("/search/repositories", params={"q": query, "per_page": str(min(limit, 20))})
        return format_search_results(data.get("items", []), "repositorios", limit)

    async def search_code(self, query: str, limit: int = 5) -> str:
        data = await self._get("/search/code", params={"q": query, "per_page": str(min(limit, 20))})
        return format_search_results(data.get("items", []), "código", limit)

    async def get_readme(self, owner: str, repo: str) -> str:
        text = await self._get(f"/repos/{owner}/{repo}/readme", raw=True)
        return str(text)[:6000]

    async def get_file_contents(self, owner: str, repo: str, path: str, ref: str = "") -> str:
        params = {"ref": ref} if ref else None
        data = await self._get(f"/repos/{owner}/{repo}/contents/{path}", params=params)
        if not isinstance(data, dict):
            return str(data)[:3000]
        if data.get("type") == "file":
            return f"# {data.get('path')}\n{decode_file_content(data)}"
        if data.get("type") == "dir":
            entries = ", ".join(e.get("name", "?") for e in data.get("entries", []))
            return f"Directorio {data.get('path', path)}: {entries}"
        return f"{data.get('path')}: {data.get('type', '?')}"

    async def list_issues(self, owner: str, repo: str, state: str = "open", limit: int = 10) -> str:
        data = await self._get(
            f"/repos/{owner}/{repo}/issues",
            params={"state": state, "per_page": str(min(limit, 30))},
        )
        if isinstance(data, list):
            issues = [i for i in data if "pull_request" not in i]
            if not issues:
                return "Sin issues."
            return "\n".join(format_issue(i) for i in issues[:limit])
        return str(data)[:1000]

    async def get_issue(self, owner: str, repo: str, number: int, include_comments: bool = True) -> str:
        issue = await self._get(f"/repos/{owner}/{repo}/issues/{number}")
        if not isinstance(issue, dict):
            return str(issue)[:1000]
        out = format_issue(issue) + "\n"
        if issue.get("body"):
            out += f"\n{issue['body'][:1500]}"
        if include_comments:
            comments = await self._get(f"/repos/{owner}/{repo}/issues/{number}/comments")
            if isinstance(comments, list) and comments:
                for comment in comments[:5]:
                    out += (
                        f"\n\n💬 {comment.get('user', {}).get('login', '?')}: "
                        f"{(comment.get('body') or '')[:500]}"
                    )
        return out

    async def create_issue(self, owner: str, repo: str, title: str, body: str = "") -> str:
        if not self.token:
            return (
                "No se puede crear el issue: falta GITHUB_TOKEN en .env. "
                "Pide al usuario que lo configure."
            )
        created = await json_request(
            "POST",
            f"{self.api}/repos/{owner}/{repo}/issues",
            json_body={"title": title, "body": body},
            headers=self._headers(),
            timeout=30.0,
        )
        if isinstance(created, dict):
            return f"Issue creado: {created.get('html_url', '?')}"
        return str(created)[:500]

    # -------------------------------------------------- herramientas agente

    def agent_tools(self) -> list[Tool]:
        personal = (
            "Si hay GITHUB_TOKEN configurado, estas herramientas operan sobre la CUENTA "
            "del usuario (repos privados incluidos): pregúntale qué quiere hacer en SU cuenta."
            if self.token
            else ""
        )
        return [
            FunctionTool(
                "github_me",
                "Devuelve el usuario de GitHub autenticado (login y perfil). Úsala primero "
                "cuando el usuario hable de «mi cuenta», «mis repos» o «mi GitHub»: "
                "así sabrás su username para el resto de herramientas." + personal,
                object_schema({}),
                self.me,
            ),
            FunctionTool(
                "github_my_repos",
                "Lista los repositorios del usuario autenticado (los privados incluidos "
                "cuando hay token), ordenados por última actividad.",
                object_schema(
                    {
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                        "include_private": {"type": ["boolean", "string"]},
                    },
                ),
                self.my_repos,
            ),
            FunctionTool(
                "github_search_repositories",
                "Busca repositorios en GitHub por palabras clave y devuelve los más relevantes "
                "con estrellas, descripción y enlace.",
                object_schema(
                    {
                        "query": {"type": "string", "description": "Consulta (calificadores de GitHub permitidos)"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                    },
                    required=["query"],
                ),
                self.search_repositories,
            ),
            FunctionTool(
                "github_search_code",
                "Busca código en GitHub. La consulta admite calificadores como repo:owner/name "
                "o language:python.",
                object_schema(
                    {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                    },
                    required=["query"],
                ),
                self.search_code,
            ),
            FunctionTool(
                "github_get_readme",
                "Devuelve el README de un repositorio de GitHub.",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                    },
                    required=["owner", "repo"],
                ),
                self.get_readme,
            ),
            FunctionTool(
                "github_get_file_contents",
                "Lee un archivo o lista un directorio de un repositorio de GitHub.",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                        "path": {"type": "string", "description": "Ruta dentro del repo (ej. src/main.py)"},
                        "ref": {"type": "string", "description": "Branch o tag (opcional)"},
                    },
                    required=["owner", "repo", "path"],
                ),
                self.get_file_contents,
            ),
            FunctionTool(
                "github_list_issues",
                "Lista issues de un repositorio (estado open/closed/all).",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                        "state": {"type": "string", "enum": ["open", "closed", "all"]},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                    },
                    required=["owner", "repo"],
                ),
                self.list_issues,
            ),
            FunctionTool(
                "github_get_issue",
                "Obtiene un issue concreto de un repositorio, con sus comentarios.",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                        "number": {"type": "integer"},
                    },
                    required=["owner", "repo", "number"],
                ),
                self.get_issue,
            ),
            FunctionTool(
                "github_create_issue",
                "Crea un issue en un repositorio (requiere GITHUB_TOKEN con permisos). "
                "Confirma con el usuario antes de usarla.",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                        "title": {"type": "string"},
                        "body": {"type": "string", "description": "Descripción en Markdown (opcional)"},
                    },
                    required=["owner", "repo", "title"],
                ),
                self.create_issue,
                read_only=False,
            ),
            FunctionTool(
                "github_create_repo",
                "Crea un repositorio en la cuenta de GitHub del usuario autenticado "
                "(GITHUB_TOKEN). Confírmale el nombre antes de crearlo.",
                object_schema(
                    {
                        "name": {"type": "string", "description": "Nombre del nuevo repo"},
                        "description": {"type": "string"},
                        "private": {"type": ["boolean", "string"], "description": "privado (defecto: true)"},
                    },
                    required=["name"],
                ),
                self.create_repo,
                read_only=False,
            ),
            FunctionTool(
                "github_write_file",
                "Crea o actualiza un archivo en un repositorio de GitHub, generando un COMMIT "
                "con el mensaje dado. Úsala para subir código, corregir archivos o versionar "
                "trabajo del usuario en sus repos (requiere GITHUB_TOKEN).",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                        "path": {"type": "string", "description": "Ruta del archivo, ej. src/main.py"},
                        "content": {"type": "string", "description": "Contenido completo del archivo"},
                        "message": {"type": "string", "description": "Mensaje del commit"},
                        "branch": {"type": "string", "description": "Rama (opcional; defecto: la principal)"},
                    },
                    required=["owner", "repo", "path", "content", "message"],
                ),
                self.write_file,
                read_only=False,
            ),
            FunctionTool(
                "github_create_gist",
                "Crea un gist con el contenido dado y devuelve la URL. Ideal para compartir "
                "código o archivos generados con el usuario sin exponer nada en un repo.",
                object_schema(
                    {
                        "filename": {"type": "string", "description": "Nombre del archivo del gist, ej. main.py"},
                        "content": {"type": "string"},
                        "description": {"type": "string"},
                        "public": {"type": ["boolean", "string"], "description": "false = gist secreto (defecto)"},
                    },
                    required=["filename", "content"],
                ),
                self.create_gist,
                read_only=False,
            ),
            FunctionTool(
                "github_create_pull_request",
                "Abre un pull request en un repositorio (head = rama con los cambios, "
                "base = rama destino). Requiere GITHUB_TOKEN. Confirma con el usuario.",
                object_schema(
                    {
                        "owner": {"type": "string"},
                        "repo": {"type": "string"},
                        "title": {"type": "string"},
                        "head": {"type": "string", "description": "Rama de origen"},
                        "base": {"type": "string", "description": "Rama destino (ej. main)"},
                        "body": {"type": "string"},
                    },
                    required=["owner", "repo", "title", "head", "base"],
                ),
                self.create_pull_request,
                read_only=False,
            ),
        ]

    # -------------------------------------------------- comandos Telegram

    def telegram_commands(self) -> list[CommandSpec]:
        return [
            CommandSpec(
                names=["gh", "github"],
                help="ficha de un repo (/gh <i>owner/repo</i>) o búsqueda (/gh search <i>consulta</i>)",
                callback=self.cmd_gh,
            ),
        ]

    async def cmd_gh(self, client: Client, message: Message) -> None:
        args = (message.text or "").split(maxsplit=1)
        if len(args) < 2:
            await message.reply(
                "Uso:\n<code>/gh owner/repo</code> — ficha del repositorio\n"
                "<code>/gh search &lt;consulta&gt;</code> — buscar repos",
                parse_mode=ParseMode.HTML,
            )
            return
        value = args[1].strip()
        placeholder = await message.reply("🐙 Consultando GitHub…")
        try:
            if value.lower().startswith("search "):
                query = value[7:].strip()
                results = await self.search_repositories(query, limit=5)
                await placeholder.edit_text(
                    f"🔎 <b>Repositorios: {html.escape(query)}</b>\n\n{html.escape(results)}",
                    parse_mode=ParseMode.HTML,
                )
                return
            owner, _, repo = value.partition("/")
            if not repo:
                await placeholder.edit_text("Formato: <code>/gh owner/repo</code>")
                return
            data = await self._get(f"/repos/{owner}/{repo}")
            if isinstance(data, dict):
                topics = data.get("topics") or []
                extra = f"\n🏷 {', '.join(topics)}" if topics else ""
                await placeholder.edit_text(
                    html.escape(format_repo(data)) + extra, parse_mode=ParseMode.HTML
                )
            else:
                await placeholder.edit_text("Repositorio no encontrado.")
        except Exception as exc:
            log.exception("Error en /gh")
            await placeholder.edit_text(f"💥 {html.escape(str(exc)[:400])}")


# El gestor de plugins busca este atributo
PLUGIN = GitHubPlugin
