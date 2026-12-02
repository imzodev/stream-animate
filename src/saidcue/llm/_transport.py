"""HTTP plumbing shared by the LLM clients.

:class:`~saidcue.llm.client.FactCheckerClient` (single questions) and
:class:`~saidcue.llm.chat.ChatClient` (conversations with tools) talk to
the same OpenAI-compatible endpoints. Validation, headers, error redaction
and SSE line parsing live here so both clients behave the same.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Iterator, Optional
from urllib.parse import urlparse

import httpx

from .config import LLMConfig

# Maximum bytes of an HTTP response body we'll log on error. Anything
# larger is truncated to keep logs readable.
MAX_ERROR_BODY = 512

APP_VERSION = "1.0"


@dataclass
class LLMError(Exception):
    """Raised when the LLM request fails.

    Attributes:
        status: HTTP status code, or ``None`` for transport-level errors.
        body: A short, redacted error body. Never includes the API key.
    """

    message: str
    status: Optional[int] = None
    body: str = ""

    def __str__(self) -> str:
        if self.status is not None:
            return f"{self.message} (status={self.status}): {self.body}"
        return f"{self.message}: {self.body}"


def validate_base_url(base_url: str) -> None:
    """Ensure the base URL points at a ``/v1`` chat-completions endpoint."""

    if not base_url or not base_url.startswith(("http://", "https://")):
        raise LLMError(
            "config",
            body=f"base_url must be http(s); got {base_url!r}",
        )
    # Accept both "https://api.x.com/v1" and "https://api.x.com/v1/" and
    # ".../v1/chat/completions" forms.
    if "/v1" not in base_url:
        raise LLMError(
            "config",
            body=(
                f"base_url must include '/v1' (got {base_url!r}). "
                "Most OpenAI-compatible endpoints expose the chat "
                "completions API at /v1/chat/completions."
            ),
        )


def redact_body(body: str) -> str:
    """Strip any ``api_key=...`` or ``sk-...`` patterns from a log body."""

    if not body:
        return ""
    redacted = body
    for token in (
        "sk-",
        "sk_",
        "Bearer ",
    ):
        if token in redacted:
            # Drop everything from the token to the next whitespace or
            # end-of-string. Best-effort redaction.
            head, sep, tail = redacted.partition(token)
            cut = tail.find(" ")
            if cut == -1:
                redacted = head + sep + "[REDACTED]"
            else:
                redacted = head + sep + "[REDACTED]" + tail[cut:]
    if len(redacted) > MAX_ERROR_BODY:
        redacted = redacted[:MAX_ERROR_BODY] + "...[truncated]"
    return redacted


def require_api_key(config: LLMConfig) -> str:
    """Return the API key, or raise :class:`LLMError` when it is unset."""

    api_key = config.api_key()
    if not api_key:
        raise LLMError(
            "auth",
            body=f"Environment variable {config.api_key_env!r} is not set.",
        )
    return api_key


def provider_headers(config: LLMConfig) -> dict:
    """Extra headers some providers require.

    OpenCode Go rejects requests without a per-conversation
    ``x-opencode-session`` ID ("MissingSessionID") and asks clients to
    identify themselves with their own user agent. ``FactCheckerClient``
    sends one question per conversation, so a fresh ID per request is
    right there; :class:`~saidcue.llm.chat.ChatClient` passes its own.
    """

    headers = {"User-Agent": f"saidcue/{APP_VERSION}"}
    host = urlparse(config.base_url).hostname or ""
    if host == "opencode.ai" or host.endswith(".opencode.ai"):
        headers["x-opencode-session"] = uuid.uuid4().hex
    return headers


def chat_completions_url(config: LLMConfig) -> str:
    """Return the full chat-completions URL.

    If ``base_url`` already ends in ``/chat/completions`` (some
    providers hard-code the full path in their docs), use it as
    is. Otherwise append ``/chat/completions`` to the base.
    """

    base = config.base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def apply_reasoning_effort(config: LLMConfig, payload: dict) -> None:
    """Add ``reasoning_effort`` to a request when the user chose one.

    ``"default"`` leaves the payload untouched so models that do not
    know the field are never sent it unless the user opts in.
    """

    effort = (config.reasoning_effort or "default").strip().lower()
    if effort and effort != "default":
        payload["reasoning_effort"] = effort


def raise_for_status(response: httpx.Response) -> None:
    """Read and redact an error body, then raise :class:`LLMError`.

    Does nothing for a successful response. The body is drained so the
    connection can go back to the pool.
    """

    if response.status_code < 400:
        return
    try:
        raw = response.read()
    except Exception:  # pragma: no cover - defensive
        raw = b""
    body = redact_body(raw.decode("utf-8", errors="replace"))
    response.close()
    raise LLMError(
        f"http {response.status_code}",
        status=response.status_code,
        body=body,
    )


def iter_sse_data(response: httpx.Response) -> Iterator[str]:
    """Yield the payload of each ``data:`` line until ``[DONE]``.

    Blank lines, SSE comments (heartbeats) and non-SSE trailers are
    skipped.
    """

    for line in response.iter_lines():
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            return
        yield data


__all__ = [
    "APP_VERSION",
    "LLMError",
    "MAX_ERROR_BODY",
    "apply_reasoning_effort",
    "chat_completions_url",
    "iter_sse_data",
    "provider_headers",
    "raise_for_status",
    "redact_body",
    "require_api_key",
    "validate_base_url",
]
