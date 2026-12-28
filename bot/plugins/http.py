"""Helper HTTP asíncrono para plugins (basado en aiohttp)."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp


async def json_request(
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> Any:
    """GET/POST/... y devuelve la respuesta JSON.

    Lanza RuntimeError con un mensaje legible si la petición falla,
    para que las herramientas del agente devuelvan errores útiles.
    """
    try:
        timeout_cfg = aiohttp.ClientTimeout(total=timeout)
        async with aiohttp.ClientSession(timeout=timeout_cfg) as session:
            async with session.request(
                method, url, json=json_body, params=params, headers=headers
            ) as response:
                text = await response.text()
                if response.status >= 400:
                    snippet = text[:300].replace("\n", " ")
                    raise RuntimeError(f"HTTP {response.status} en {url}: {snippet}")
                return _parse_json(text)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(f"Timeout ({timeout}s) en {url}") from exc
    except aiohttp.ClientError as exc:
        raise RuntimeError(f"Error de red en {url}: {exc}") from exc


def _parse_json(text: str) -> Any:
    import json

    try:
        return json.loads(text)
    except ValueError:
        # respuesta no-JSON (p. ej. HTML de error): devolvemos el texto
        return text[:1000]
