"""Multi-turn, streaming chat with tool calls (for the voice assistant).

:class:`~saidcue.llm.client.FactCheckerClient` answers one question at a
time. A spoken conversation needs more:

* the whole conversation (``messages``) goes with every request;
* the model can call **tools** (OpenAI ``tools`` / ``tool_calls`` shape),
  whose arguments arrive in fragments spread over many chunks;
* text must come out **as it streams**, so the assistant can start
  speaking the first sentence while the rest is still being written;
* another thread must be able to **cancel** a reply mid-stream (the user
  started talking again).

Only OpenAI-compatible ``/chat/completions`` endpoints are supported
(OpenAI, MiniMax, DeepSeek, Groq, Together, Ollama, LM Studio, vLLM…).

Reasoning ("thinking") is never part of :class:`TextDelta`, so it is never
spoken. It arrives either as ``delta.reasoning_content`` /
``delta.reasoning_details`` or inline as ``<think>…</think>`` (MiniMax M2
style) and is reported as :class:`ReasoningDelta`. :class:`Done` keeps the
reply exactly as the model wrote it (``raw_content``, tags included),
because some models (MiniMax) want their earlier thinking sent back in
the history when they call tools.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Sequence, Union

import httpx

from . import _transport
from ._transport import LLMError
from .config import LLMConfig
from .thinking import DEFAULT_TAG_PATTERNS, ThinkingExtractor, ThinkingStrategy

_LOGGER = logging.getLogger(__name__)

# ``<think>`` is what MiniMax M2 and DeepSeek-R1 style models write inline.
CHAT_TAG_PATTERNS = DEFAULT_TAG_PATTERNS + (("<think>", "</think>"),)


@dataclass(frozen=True)
class TextDelta:
    """Visible answer text: safe to show or speak."""

    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """The model's thinking. Never spoken."""

    text: str


@dataclass(frozen=True)
class ToolCall:
    """One complete tool call, emitted once the stream has finished it."""

    id: str
    name: str
    arguments: str = ""

    def args(self) -> Dict[str, Any]:
        """The arguments as a dict; ``{}`` when they are missing or not JSON."""

        if not self.arguments.strip():
            return {}
        try:
            value = json.loads(self.arguments)
        except json.JSONDecodeError:
            _LOGGER.warning(
                "Tool %s: arguments are not JSON: %r", self.name, self.arguments[:200]
            )
            return {}
        return value if isinstance(value, dict) else {}

    def to_message(self) -> Dict[str, Any]:
        """The ``tool_calls`` entry for the assistant message in history."""

        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments or "{}"},
        }


@dataclass(frozen=True)
class Done:
    """End of one reply.

    Attributes:
        finish_reason: The provider's reason (``stop``, ``tool_calls``,
            ``length``…), or ``"cancelled"`` / ``""``.
        content: The visible answer (thinking removed).
        raw_content: The answer exactly as the model wrote it.
        reasoning: All thinking that came as separate fields.
        tool_calls: The tool calls of this reply, in order.
    """

    finish_reason: str = ""
    content: str = ""
    raw_content: str = ""
    reasoning: str = ""
    tool_calls: Sequence[ToolCall] = ()

    @property
    def cancelled(self) -> bool:
        return self.finish_reason == "cancelled"

    def assistant_message(self) -> Dict[str, Any]:
        """The message to append to the history for this reply."""

        message: Dict[str, Any] = {"role": "assistant", "content": self.raw_content}
        if self.tool_calls:
            message["tool_calls"] = [c.to_message() for c in self.tool_calls]
        return message


ChatEvent = Union[TextDelta, ReasoningDelta, ToolCall, Done]


def tool_result_message(call: ToolCall, result: str) -> Dict[str, Any]:
    """The history message that answers ``call`` with ``result``."""

    return {"role": "tool", "tool_call_id": call.id, "content": result}


@dataclass
class _PendingCall:
    id: str = ""
    name: str = ""
    arguments: List[str] = field(default_factory=list)


class ChatClient:
    """Streaming chat client that keeps no history of its own.

    The caller owns the conversation (a list of OpenAI-style messages) and
    passes it to :meth:`stream_chat` each turn. One ``ChatClient`` is one
    conversation as far as providers that track sessions are concerned
    (OpenCode's ``x-opencode-session``).
    """

    def __init__(
        self,
        config: LLMConfig,
        *,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        _transport.validate_base_url(config.base_url)
        url = (config.base_url or "").lower()
        if "anthropic" in url or "/v1/messages" in url:
            raise LLMError(
                "config",
                body=(
                    "The voice assistant needs an OpenAI-compatible "
                    "/chat/completions endpoint; Anthropic's Messages API "
                    "is not supported here."
                ),
            )
        self._config = config
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=httpx.Timeout(
                connect=10.0,
                read=float(config.timeout_seconds),
                write=float(config.timeout_seconds),
                pool=10.0,
            )
        )
        self._session_id = uuid.uuid4().hex
        self._lock = threading.Lock()
        self._response: Optional[httpx.Response] = None
        self._cancelled = threading.Event()

    @property
    def config(self) -> LLMConfig:
        return self._config

    def close(self) -> None:
        self.cancel()
        if self._owns_client:
            self._client.close()

    def cancel(self) -> None:
        """Stop the reply being streamed right now (from any thread).

        The stream ends with ``Done(finish_reason="cancelled")``. Does
        nothing when no reply is streaming.
        """

        with self._lock:
            response = self._response
            if response is None:
                return
            self._cancelled.set()
        try:
            response.close()
        except Exception:  # pragma: no cover - defensive
            _LOGGER.debug("Closing the LLM stream raised", exc_info=True)

    # ------------------------------------------------------------------

    def stream_chat(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: Optional[Sequence[Dict[str, Any]]] = None,
        *,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> Iterator[ChatEvent]:
        """Send the conversation and yield the reply as it streams.

        Yields :class:`TextDelta` and :class:`ReasoningDelta` while the
        model writes, then each finished :class:`ToolCall`, then exactly
        one :class:`Done`. Raises :class:`LLMError` for HTTP and network
        failures (but not after :meth:`cancel`).
        """

        api_key = _transport.require_api_key(self._config)
        payload: Dict[str, Any] = {
            "model": self._config.model,
            "stream": True,
            "temperature": (
                self._config.temperature if temperature is None else temperature
            ),
            "max_tokens": max_tokens or self._config.max_tokens,
            "messages": list(messages),
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        _transport.apply_reasoning_effort(self._config, payload)
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **_transport.provider_headers(self._config),
        }
        if "x-opencode-session" in headers:
            headers["x-opencode-session"] = self._session_id
        _LOGGER.info(
            "Chat LLM request: model=%s messages=%d tools=%d",
            self._config.model,
            len(payload["messages"]),
            len(payload.get("tools", ())),
        )

        self._cancelled.clear()
        try:
            request = self._client.build_request(
                "POST",
                _transport.chat_completions_url(self._config),
                json=payload,
                headers=headers,
            )
            response = self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise LLMError("network", body=str(exc)) from exc
        with self._lock:
            self._response = response
        try:
            _transport.raise_for_status(response)
            yield from self._read(response)
        finally:
            with self._lock:
                self._response = None
            response.close()

    def _read(self, response: httpx.Response) -> Iterator[ChatEvent]:
        extractor = ThinkingExtractor(
            strategy=ThinkingStrategy.SEPARATE, tag_patterns=CHAT_TAG_PATTERNS
        )
        content: List[str] = []
        raw: List[str] = []
        reasoning: List[str] = []
        calls: Dict[int, _PendingCall] = {}
        finish_reason = ""

        try:
            for data in _transport.iter_sse_data(response):
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    _LOGGER.warning(
                        "Chat stream: skipping malformed JSON line (%d chars)",
                        len(data),
                    )
                    continue
                choices = chunk.get("choices") if isinstance(chunk, dict) else None
                if not choices or not isinstance(choices[0], dict):
                    continue
                choice = choices[0]
                delta = choice.get("delta") or choice.get("message") or {}
                if not isinstance(delta, dict):
                    delta = {}

                thought = _reasoning_text(delta)
                if thought:
                    reasoning.append(thought)
                    yield ReasoningDelta(thought)

                text = delta.get("content")
                if isinstance(text, str) and text:
                    raw.append(text)
                    split = extractor.process(text)
                    if split.reasoning:
                        yield ReasoningDelta(split.reasoning)
                    if split.answer:
                        content.append(split.answer)
                        yield TextDelta(split.answer)

                for fragment in delta.get("tool_calls") or ():
                    _add_fragment(calls, fragment)

                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
        except (httpx.HTTPError, RuntimeError) as exc:
            # Closing the response from another thread (cancel) makes the
            # read fail; that is the expected way out, not an error.
            if not self._cancelled.is_set():
                raise LLMError("network", body=str(exc)) from exc

        if self._cancelled.is_set():
            # Keep what the model had written for the history, but don't
            # yield it: the caller is no longer listening for speech.
            content.append(extractor.flush().answer)
            yield Done(
                finish_reason="cancelled",
                content="".join(content),
                raw_content="".join(raw),
                reasoning="".join(reasoning),
            )
            return

        tail = extractor.flush()
        if tail.reasoning:
            yield ReasoningDelta(tail.reasoning)
        if tail.answer:
            content.append(tail.answer)
            yield TextDelta(tail.answer)

        finished = [
            ToolCall(
                id=p.id or f"call_{i}", name=p.name, arguments="".join(p.arguments)
            )
            for i, p in sorted(calls.items())
            if p.name
        ]
        for call in finished:
            yield call

        answer = "".join(content)
        if not answer.strip() and not finished and finish_reason == "length":
            raise LLMError(
                "ran out of tokens while reasoning",
                body=(
                    "The model used its whole token budget thinking and never "
                    "answered. Set 'Model reasoning' to Off or Low, or use a "
                    "non-reasoning model."
                ),
            )
        yield Done(
            finish_reason=finish_reason,
            content=answer,
            raw_content="".join(raw),
            reasoning="".join(reasoning),
            tool_calls=tuple(finished),
        )


def _reasoning_text(delta: Dict[str, Any]) -> str:
    """Thinking sent outside ``content``.

    ``reasoning_content`` (DeepSeek, many OpenAI-compatible servers) or
    ``reasoning_details`` (MiniMax with ``reasoning_split``: a list of
    ``{"text": …}`` parts).
    """

    text = delta.get("reasoning_content")
    if isinstance(text, str) and text:
        return text
    parts = delta.get("reasoning_details")
    if isinstance(parts, list):
        return "".join(
            p["text"]
            for p in parts
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        )
    return ""


def _add_fragment(calls: Dict[int, _PendingCall], fragment: Any) -> None:
    """Merge one streamed ``tool_calls`` fragment into ``calls``.

    The first fragment of a call carries its ``id`` and ``function.name``;
    later ones (same ``index``) add pieces of ``function.arguments``.
    Providers that send a whole call at once fit the same code.
    """

    if not isinstance(fragment, dict):
        return
    index = fragment.get("index")
    if not isinstance(index, int):
        index = len(calls)
    pending = calls.setdefault(index, _PendingCall())
    if isinstance(fragment.get("id"), str) and fragment["id"]:
        pending.id = fragment["id"]
    function = fragment.get("function")
    if isinstance(function, dict):
        name = function.get("name")
        if isinstance(name, str) and name:
            pending.name = name
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            pending.arguments.append(arguments)
        elif isinstance(arguments, dict):
            pending.arguments.append(json.dumps(arguments))


__all__ = [
    "CHAT_TAG_PATTERNS",
    "ChatClient",
    "ChatEvent",
    "Done",
    "ReasoningDelta",
    "TextDelta",
    "ToolCall",
    "tool_result_message",
]
