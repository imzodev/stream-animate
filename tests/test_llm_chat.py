"""Tests for the multi-turn streaming chat client (voice assistant)."""

from __future__ import annotations

import json
import threading
from typing import Iterator, List

import httpx
import pytest

from saidcue.llm import LLMError
from saidcue.llm.chat import (
    ChatClient,
    Done,
    ReasoningDelta,
    TextDelta,
    ToolCall,
    tool_result_message,
)
from saidcue.models import LLMConfig

MINIMAX = "https://api.minimax.io/v1"


def _sse(chunks: List[dict], done: bool = True) -> bytes:
    body = b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks)
    return body + (b"data: [DONE]\n\n" if done else b"")


def _delta(finish: str = "", **delta) -> dict:
    choice = {"index": 0, "delta": delta}
    if finish:
        choice["finish_reason"] = finish
    return {"choices": [choice]}


_OPEN: List[httpx.Client] = []


@pytest.fixture(autouse=True)
def _close_clients():
    yield
    while _OPEN:
        _OPEN.pop().close()


def _client(handler, monkeypatch, **cfg) -> ChatClient:
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    config = LLMConfig(base_url=cfg.pop("base_url", MINIMAX), **cfg)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    _OPEN.append(http)
    return ChatClient(config, http_client=http)


def _ok(chunks: List[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse(chunks))

    return handler


def _text(events) -> str:
    return "".join(e.text for e in events if isinstance(e, TextDelta))


# ---------------------------------------------------------------------------


def test_streams_text_and_ends_with_done(monkeypatch) -> None:
    chunks = [_delta(content="Hola, "), _delta(content="¿qué tal?"), _delta("stop")]
    events = list(_client(_ok(chunks), monkeypatch).stream_chat([]))

    assert _text(events) == "Hola, ¿qué tal?"
    assert isinstance(events[-1], Done)
    assert events[-1].finish_reason == "stop"
    assert events[-1].content == "Hola, ¿qué tal?"
    assert events[-1].assistant_message() == {
        "role": "assistant",
        "content": "Hola, ¿qué tal?",
    }


def test_sends_history_tools_and_settings(monkeypatch) -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=_sse([_delta("stop", content="ok")]))

    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u"},
    ]
    tools = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    client = _client(
        handler, monkeypatch, model="MiniMax-M3.1-Flash", reasoning_effort="low"
    )
    list(client.stream_chat(messages, tools, max_tokens=300, temperature=0.5))

    body = seen["body"]
    assert seen["url"] == f"{MINIMAX}/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    assert body["messages"] == messages
    assert body["tools"] == tools and body["tool_choice"] == "auto"
    assert body["stream"] is True
    assert body["max_tokens"] == 300 and body["temperature"] == 0.5
    assert body["reasoning_effort"] == "low"
    assert body["model"] == "MiniMax-M3.1-Flash"


def test_no_tools_field_without_tools(monkeypatch) -> None:
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=_sse([_delta("stop")]))

    list(_client(handler, monkeypatch).stream_chat([{"role": "user", "content": "x"}]))
    assert "tools" not in seen["body"] and "tool_choice" not in seen["body"]


def test_inline_think_is_never_text(monkeypatch) -> None:
    # MiniMax M2 style: thinking inline, tag split across chunks.
    chunks = [
        _delta(content="<thi"),
        _delta(content="nk>the user wants "),
        _delta(content="a greeting</th"),
        _delta(content="ink>\n\n¡Hola!"),
        _delta("stop"),
    ]
    events = list(_client(_ok(chunks), monkeypatch).stream_chat([]))

    assert _text(events).strip() == "¡Hola!"
    thought = "".join(e.text for e in events if isinstance(e, ReasoningDelta))
    assert thought == "the user wants a greeting"
    done = events[-1]
    # History keeps the reply as written so the model sees its own thinking.
    assert done.raw_content == "<think>the user wants a greeting</think>\n\n¡Hola!"
    assert done.content.strip() == "¡Hola!"


def test_reasoning_fields_are_reasoning(monkeypatch) -> None:
    chunks = [
        _delta(reasoning_content="hmm "),
        _delta(reasoning_details=[{"type": "reasoning.text", "text": "ok"}]),
        _delta(content="Sí."),
        _delta("stop"),
    ]
    events = list(_client(_ok(chunks), monkeypatch).stream_chat([]))
    assert _text(events) == "Sí."
    assert events[-1].reasoning == "hmm ok"


def test_tool_call_fragments_are_joined(monkeypatch) -> None:
    chunks = [
        _delta(content="Un momento."),
        _delta(
            tool_calls=[
                {
                    "index": 0,
                    "id": "call_a",
                    "type": "function",
                    "function": {"name": "control_pc", "arguments": ""},
                }
            ]
        ),
        _delta(
            tool_calls=[{"index": 0, "function": {"arguments": '{"request": "abre'}}]
        ),
        _delta(tool_calls=[{"index": 0, "function": {"arguments": ' Spotify"}'}}]),
        _delta(
            tool_calls=[
                {
                    "index": 1,
                    "id": "call_b",
                    "function": {"name": "get_datetime", "arguments": "{}"},
                }
            ]
        ),
        _delta("tool_calls"),
    ]
    events = list(_client(_ok(chunks), monkeypatch).stream_chat([]))

    calls = [e for e in events if isinstance(e, ToolCall)]
    assert [c.name for c in calls] == ["control_pc", "get_datetime"]
    assert calls[0].id == "call_a"
    assert calls[0].args() == {"request": "abre Spotify"}
    assert calls[1].args() == {}

    done = events[-1]
    assert done.finish_reason == "tool_calls"
    assert done.tool_calls == tuple(calls)
    assert done.assistant_message() == {
        "role": "assistant",
        "content": "Un momento.",
        "tool_calls": [
            {
                "id": "call_a",
                "type": "function",
                "function": {
                    "name": "control_pc",
                    "arguments": '{"request": "abre Spotify"}',
                },
            },
            {
                "id": "call_b",
                "type": "function",
                "function": {"name": "get_datetime", "arguments": "{}"},
            },
        ],
    }
    assert tool_result_message(calls[0], "done") == {
        "role": "tool",
        "tool_call_id": "call_a",
        "content": "done",
    }


def test_whole_tool_call_in_one_chunk_without_index(monkeypatch) -> None:
    chunks = [
        _delta(
            "tool_calls",
            tool_calls=[
                {"id": "x", "function": {"name": "end_conversation", "arguments": {}}}
            ],
        )
    ]
    events = list(_client(_ok(chunks), monkeypatch).stream_chat([]))
    calls = [e for e in events if isinstance(e, ToolCall)]
    assert len(calls) == 1 and calls[0].name == "end_conversation"
    assert calls[0].args() == {}


def test_bad_tool_arguments_give_empty_args() -> None:
    assert ToolCall("i", "t", '{"broken').args() == {}
    assert ToolCall("i", "t", "[1, 2]").args() == {}


def test_malformed_lines_and_heartbeats_are_skipped(monkeypatch) -> None:
    body = b": keep-alive\n\n" b"data: {not json}\n\n" + _sse(
        [_delta(content="ok"), _delta("stop")]
    )

    def handler(request):
        return httpx.Response(200, content=body)

    events = list(_client(handler, monkeypatch).stream_chat([]))
    assert _text(events) == "ok"


def test_stream_without_done_sentinel_still_finishes(monkeypatch) -> None:
    def handler(request):
        return httpx.Response(200, content=_sse([_delta(content="hi")], done=False))

    events = list(_client(handler, monkeypatch).stream_chat([]))
    assert _text(events) == "hi" and isinstance(events[-1], Done)


def test_http_error_is_redacted(monkeypatch) -> None:
    def handler(request):
        return httpx.Response(401, content=b'{"error": "bad key sk-secret123 here"}')

    with pytest.raises(LLMError) as exc:
        list(_client(handler, monkeypatch).stream_chat([]))
    assert exc.value.status == 401
    assert "sk-secret123" not in exc.value.body


def test_missing_api_key(monkeypatch) -> None:
    client = _client(_ok([]), monkeypatch)
    monkeypatch.delenv("LLM_API_KEY")
    with pytest.raises(LLMError) as exc:
        list(client.stream_chat([]))
    assert exc.value.message == "auth"


def test_only_thinking_then_length_raises(monkeypatch) -> None:
    chunks = [_delta(content="<think>long thoughts"), _delta("length")]
    with pytest.raises(LLMError) as exc:
        list(_client(_ok(chunks), monkeypatch).stream_chat([]))
    assert "reasoning" in exc.value.message


def test_rejects_anthropic_endpoint(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    with pytest.raises(LLMError):
        ChatClient(LLMConfig(base_url="https://api.anthropic.com/v1"))


def test_opencode_session_is_stable_per_client(monkeypatch) -> None:
    sessions = []

    def handler(request):
        sessions.append(request.headers.get("x-opencode-session"))
        return httpx.Response(200, content=_sse([_delta("stop")]))

    client = _client(handler, monkeypatch, base_url="https://opencode.ai/zen/go/v1")
    list(client.stream_chat([]))
    list(client.stream_chat([]))
    assert sessions[0] and sessions[0] == sessions[1]


class _SlowStream(httpx.SyncByteStream):
    """Sends one chunk, then blocks until closed (like a slow model)."""

    def __init__(self) -> None:
        self.closed = threading.Event()
        self.started = threading.Event()

    def __iter__(self) -> Iterator[bytes]:
        yield _sse([_delta(content="Primera frase. ")], done=False)
        self.started.set()
        if not self.closed.wait(5):
            yield _sse([_delta(content="never")], done=False)
            return
        raise httpx.ReadError("connection closed")

    def close(self) -> None:
        self.closed.set()


def test_cancel_from_another_thread_ends_with_cancelled(monkeypatch) -> None:
    stream = _SlowStream()

    def handler(request):
        return httpx.Response(200, stream=stream)

    client = _client(handler, monkeypatch)
    events = []

    def consume():
        events.extend(client.stream_chat([]))

    worker = threading.Thread(target=consume)
    worker.start()
    assert stream.started.wait(5)
    client.cancel()
    worker.join(5)

    assert not worker.is_alive()
    # The last few characters stay held back (a tag could start there);
    # they are not spoken, but the history keeps them.
    assert "Prime" in _text(events)
    assert isinstance(events[-1], Done) and events[-1].cancelled
    assert events[-1].content == "Primera frase. "


def test_cancel_when_idle_does_nothing(monkeypatch) -> None:
    client = _client(_ok([_delta("stop", content="ok")]), monkeypatch)
    client.cancel()
    events = list(client.stream_chat([]))
    assert not events[-1].cancelled
