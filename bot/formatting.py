"""Conversión de Markdown (respuesta del agente) a HTML de Telegram.

Telegram limita los mensajes a 4096 caracteres, así que también se
divide en fragmentos sin romper bloques de código.
"""

from __future__ import annotations

import html
import re

TG_MESSAGE_LIMIT = 4096
SAFE_LIMIT = 4000  # margen para entidades y decoración

_CODE_FENCE_RE = re.compile(r"```[ \t]*([A-Za-z0-9_+\-]*)[ \t]*\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.DOTALL)
_BOLD2_RE = re.compile(r"(?<![\w\\])__(?=\S)(.+?)(?<=\S)__(?![\w])", re.DOTALL)
_ITALIC_RE = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
_ITALIC2_RE = re.compile(r"(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])")
_STRIKE_RE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~", re.DOTALL)
_LINK_RE = re.compile(r"(?<!\!)\[([^\]\n]+)\]\((https?://[^\s)]+|tg://[^\s)]+)\)")
_IMAGE_RE = re.compile(r"!\[([^\]\n]*)\]\((https?://[^\s)]+)\)")
_BARE_URL_RE = re.compile(r"(?<![\"'>=\]])(https?://[^\s<>\"']+)")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_RRULE_RE = re.compile(r"^ {0,3}>\s?")


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _escape_href(url: str) -> str:
    return url.replace("&", "&amp;").replace('"', "%22").replace("<", "%3C").replace(">", "%3E")


def _inline(text: str) -> str:
    """Aplica formato en línea a una línea ya extraída de fences."""
    # Código en línea primero (con stash para que no se reformatee su interior)
    spans: list[str] = []

    def _stash_span(rendered: str) -> str:
        spans.append(rendered)
        return f"\x02{len(spans) - 1}\x02"

    text = _INLINE_CODE_RE.sub(lambda m: _stash_span(f"<code>{_escape(m.group(1))}</code>"), text)
    text = _LINK_RE.sub(
        lambda m: _stash_span(f'<a href="{_escape_href(m.group(2))}">{_escape(m.group(1))}</a>'), text
    )
    text = _IMAGE_RE.sub(
        lambda m: _stash_span(
            f'<a href="{_escape_href(m.group(2))}">🖼 {_escape(m.group(1) or m.group(2))}</a>'
        ),
        text,
    )

    escaped = _escape(text)

    # URLs sueltas -> enlaces (la puntuación final queda fuera del enlace)
    def _autolink(match: re.Match[str]) -> str:
        url = match.group(1)
        trailing = ""
        while url and url[-1] in ".,;:!?" and url.count("(") <= url.count(")"):
            trailing = url[-1] + trailing
            url = url[:-1]
        if not url:
            return match.group(1)
        return f'<a href="{_escape_href(url)}">{url}</a>{trailing}'

    escaped = _BARE_URL_RE.sub(_autolink, escaped)

    # Énfasis
    escaped = _BOLD_RE.sub(r"<b>\1</b>", escaped)
    escaped = _BOLD2_RE.sub(r"<u>\1</u>", escaped)
    escaped = _ITALIC_RE.sub(r"<i>\1</i>", escaped)
    escaped = _ITALIC2_RE.sub(r"<i>\1</i>", escaped)
    escaped = _STRIKE_RE.sub(r"<s>\1</s>", escaped)

    return re.sub(r"\x02(\d+)\x02", lambda m: spans[int(m.group(1))], escaped)


def markdown_to_telegram_html(markdown: str) -> str:
    """Convierte Markdown habitual (respuestas de LLM) a HTML de Telegram."""
    if not markdown:
        return ""

    text = markdown.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    # Fence sin cerrar (respuestas truncadas): lo cerramos para no perderlo
    if text.count("```") % 2 == 1:
        text += "\n```"

    fenced: list[str] = []

    def _stash_fence(match: re.Match[str]) -> str:
        code = match.group(2).rstrip("\n")
        fenced.append(f"<pre><code>{_escape(code)}</code></pre>")
        return f"\x01{len(fenced) - 1}\x01"

    text = _CODE_FENCE_RE.sub(_stash_fence, text)

    out: list[str] = []
    quote_lines: list[str] = []
    for line in text.split("\n"):
        quote_match = _RRULE_RE.match(line)
        if quote_match:
            quote_lines.append(_inline(line[quote_match.end():]))
            continue
        if quote_lines:
            out.append("<blockquote>" + "\n".join(quote_lines) + "</blockquote>")
            quote_lines = []

        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            content = _inline(heading.group(2).strip())
            out.append(f"<b>{content}</b>" if level <= 2 else f"<b>• {content}</b>")
            continue

        if re.fullmatch(r"[-*_]{3,}", line.lstrip()):  # hr
            out.append("—" * 18)
            continue

        out.append(_inline(line))

    if quote_lines:
        out.append("<blockquote>" + "\n".join(quote_lines) + "</blockquote>")

    html_text = "\n".join(out)
    return re.sub(r"\x01(\d+)\x01", lambda m: fenced[int(m.group(1))], html_text)


def _pre_open(text: str) -> bool:
    """True si en `text` queda un <pre> sin cerrar."""
    return text.count("<pre>") > text.count("</pre>")


def split_html_chunks(html_text: str, limit: int = SAFE_LIMIT) -> list[str]:
    """Divide HTML en trozos <= limit cortando por líneas y sin romper <pre>.

    Si un <pre> queda partido a la fuerza, se cierra y se vuelve a abrir
    en el siguiente fragmento.
    """
    if len(html_text) <= limit:
        return [html_text]

    chunks: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        if not current:
            return
        reopen = _pre_open(current)
        if reopen:
            current += "</code></pre>"
        chunks.append(current)
        current = "<pre><code>" if reopen else ""

    for line in html_text.split("\n"):
        candidate = f"{current}\n{line}" if current else line

        if len(candidate) <= limit:
            current = candidate
            continue

        if len(line) <= limit:
            flush()
            current = f"{current}\n{line}" if current else line
            continue

        # Línea gigante (p. ej. un <pre> enorme): cortes duros por longitud
        remaining = line
        while remaining:
            closer = len("</code></pre>") if _pre_open(current) else 0
            budget = limit - len(current) - closer - (1 if current else 0)
            if budget < 100:
                flush()
                continue
            cut = budget
            space = remaining.rfind(" ", 0, cut)
            if space > budget // 2:
                cut = space
            piece, remaining = remaining[:cut], remaining[cut:].lstrip()
            current += ("\n" if current else "") + piece
            if remaining:
                flush()

    flush()
    return [c for c in chunks if c.strip()]


def truncate_plain(text: str, limit: int = SAFE_LIMIT) -> str:
    """Texto plano recortado para previsualizaciones durante el streaming."""
    text = text.strip()
    if len(text) <= limit:
        return text
    return "…" + text[-(limit - 1):]
