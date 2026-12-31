from __future__ import annotations

import json
import re
import socket
import time
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from app.config import (
    OLLAMA_BASE_URL,
    OLLAMA_NUM_CTX,
    OLLAMA_TIMEOUT_SECONDS,
    fallback_models,
)
from app.logutil import get_logger

logger = get_logger("campaignengine.ollama")


class OllamaError(RuntimeError):
    """Raised when the host Ollama instance cannot complete a request."""


def _client(timeout: float | None = None) -> httpx.Client:
    return httpx.Client(timeout=timeout or OLLAMA_TIMEOUT_SECONDS)


def resolve_base_url(base_url: str | None = None) -> str:
    """Prefer an IPv4 address for host.docker.internal when both families exist."""
    url = (base_url or OLLAMA_BASE_URL).rstrip("/")
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        return url
    try:
        infos = socket.getaddrinfo(host, parsed.port or 80, socket.AF_INET, socket.SOCK_STREAM)
        ipv4 = infos[0][4][0]
    except OSError:
        return url
    netloc = f"{ipv4}:{parsed.port}" if parsed.port else ipv4
    return urlunparse(parsed._replace(netloc=netloc)).rstrip("/")


def ping(base_url: str | None = None) -> tuple[bool, str]:
    url = resolve_base_url(base_url)
    display = (base_url or OLLAMA_BASE_URL).rstrip("/")
    try:
        with _client(timeout=5) as client:
            response = client.get(f"{url}/api/tags")
            response.raise_for_status()
        logger.debug("Ollama ping ok url=%s", display)
        return True, f"Connected to Ollama at {display}"
    except Exception as exc:  # noqa: BLE001 - UI needs a readable status
        logger.warning("Ollama ping failed url=%s error=%s", display, exc)
        return False, f"Cannot reach Ollama at {display}: {exc}"


def list_models(base_url: str | None = None) -> tuple[list[str], str, bool]:
    """Return installed models from Ollama `/api/tags` (same inventory as `ollama list`).

    Falls back to models.json when the host instance is unreachable.
    """
    url = resolve_base_url(base_url)
    try:
        with _client(timeout=8) as client:
            response = client.get(f"{url}/api/tags")
            response.raise_for_status()
            payload = response.json()
        names: list[str] = []
        for item in payload.get("models") or []:
            name = str(item.get("name") or item.get("model") or "").strip()
            if name and name not in names:
                names.append(name)
        names.sort(key=str.lower)
        if names:
            logger.debug("Loaded %s Ollama model(s): %s", len(names), ", ".join(names))
            return names, f"Loaded {len(names)} model(s) from Ollama.", True
        logger.warning("Ollama is reachable but reported no models; using models.json")
        return fallback_models(), "Ollama is reachable but reported no models; using models.json.", False
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ollama list unavailable (%s); using models.json", exc)
        return fallback_models(), f"Ollama list unavailable ({exc}); using models.json.", False


def chat(
    prompt: str,
    model: str,
    *,
    system: str | None = None,
    base_url: str | None = None,
    temperature: float = 0.2,
    format_json: bool = False,
    purpose: str = "chat",
) -> str:
    url = resolve_base_url(base_url)
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    chars_in = len(system or "") + len(prompt)
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_ctx": OLLAMA_NUM_CTX,
        },
    }
    if format_json:
        payload["format"] = "json"
    logger.info(
        "Ollama call start purpose=%s model=%s chars_in=%s format_json=%s timeout=%ss",
        purpose,
        model,
        chars_in,
        format_json,
        OLLAMA_TIMEOUT_SECONDS,
    )
    started = time.perf_counter()
    try:
        with _client() as client:
            response = client.post(f"{url}/api/chat", json=payload)
            if response.status_code >= 400:
                logger.error(
                    "Ollama returned HTTP %s: %s",
                    response.status_code,
                    response.text
                )
            response.raise_for_status()
            data = response.json()

    except httpx.HTTPStatusError as exc:
        body = exc.response.text if exc.response else "No response body"

        logger.error(
            "Ollama HTTP failure purpose=%s model=%s status=%s body=%s",
            purpose,
            model,
            exc.response.status_code if exc.response else "unknown",
            body,
        )

        raise OllamaError(
            f"Ollama failed for model '{model}': "
            f"HTTP {exc.response.status_code}: {body}"
        ) from exc

    except httpx.HTTPError as exc:
        logger.error(
            "Ollama connection failure purpose=%s model=%s error=%s",
            purpose,
            model,
            exc,
        )
        raise OllamaError(
            f"Ollama connection failed for model '{model}': {exc}"
        ) from exc

    message = data.get("message") or {}
    content = strip_think(str(message.get("content") or data.get("response") or ""))
    logger.info(
        "Ollama call ok purpose=%s model=%s chars_in=%s chars_out=%s duration=%.1fs",
        purpose,
        model,
        chars_in,
        len(content),
        time.perf_counter() - started,
    )
    return content


def strip_think(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = strip_think(raw).strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise ValueError("Model response was not valid JSON.")
