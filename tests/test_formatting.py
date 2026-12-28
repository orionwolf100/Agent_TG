"""Tests del conversor Markdown -> HTML de Telegram y del divisor de trozos."""

from bot.formatting import (
    SAFE_LIMIT,
    TG_MESSAGE_LIMIT,
    markdown_to_telegram_html,
    split_html_chunks,
    truncate_plain,
)


def test_empty():
    assert markdown_to_telegram_html("") == ""


def test_bold_italic_strike():
    out = markdown_to_telegram_html("**hola** *mundo* ~~tachado~~")
    assert out == "<b>hola</b> <i>mundo</i> <s>tachado</s>"


def test_inline_code():
    out = markdown_to_telegram_html("ejecuta `ls -la` y luego `**no negrita**`")
    assert out == "ejecuta <code>ls -la</code> y luego <code>**no negrita**</code>"


def test_code_fence_escapes_html():
    md = "```python\nif x < 3:\n    print('hola')\n```"
    out = markdown_to_telegram_html(md)
    assert out == "<pre><code>if x &lt; 3:\n    print('hola')</code></pre>"


def test_unterminated_fence_is_closed():
    out = markdown_to_telegram_html("```js\nconsole.log(1)")
    assert out.startswith("<pre><code>")
    assert out.endswith("</code></pre>")


def test_links():
    out = markdown_to_telegram_html("mira [la doc](https://ejemplo.com/a?b=1&c=2)")
    assert '<a href="https://ejemplo.com/a?b=1&amp;c=2">la doc</a>' in out


def test_bare_url_autolink():
    out = markdown_to_telegram_html("visita https://ejemplo.com, gracias")
    assert out == 'visita <a href="https://ejemplo.com">https://ejemplo.com</a>, gracias'


def test_headings_and_quotes():
    out = markdown_to_telegram_html("## Título\n> una cita\n> otra\nnormal")
    assert "<b>Título</b>" in out
    assert "<blockquote>una cita\notra</blockquote>" in out


def test_split_respects_limit():
    text = "\n".join(f"línea {i} con contenido moderado" for i in range(500))
    chunks = split_html_chunks(text)
    assert len(chunks) > 1
    assert all(len(c) <= SAFE_LIMIT for c in chunks)
    assert all(c.strip() for c in chunks)


def test_split_reopens_pre():
    code = "\n".join(f"// línea {i}" for i in range(600))
    html_text = f"intro\n<pre><code>{code}</code></pre>\noutro"
    chunks = split_html_chunks(html_text)
    assert len(chunks) > 1
    assert all(len(c) <= TG_MESSAGE_LIMIT for c in chunks)
    for chunk in chunks:
        assert chunk.count("<pre>") == chunk.count("</pre>"), chunk[:50]
    assert chunks[0].startswith("intro")


def test_truncate_plain():
    assert truncate_plain("corto") == "corto"
    long = "x" * (SAFE_LIMIT + 100)
    cut = truncate_plain(long)
    assert cut.startswith("…")
    assert len(cut) == SAFE_LIMIT
