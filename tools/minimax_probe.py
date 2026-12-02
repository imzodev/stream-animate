"""Check how the configured LLM behaves for the voice assistant.

    python tools/minimax_probe.py
    python tools/minimax_probe.py --effort none --effort low

Uses your Saidcue LLM settings (base URL, model, key env var) and the
voice assistant's own chat client. For each reasoning setting it measures:

* time to the first chunk, the first visible word and the first full
  sentence (the moment the assistant could start speaking);
* whether the model thinks out loud (``<think>`` or reasoning fields);
* a tool round trip: does a tool call stream in the OpenAI shape, and does
  the model answer correctly when the result is sent back with its own
  earlier reply (thinking included) in the history?

The API key is read from the environment and never printed.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from saidcue.config_loader import load_full_config  # noqa: E402
from saidcue.llm.chat import (  # noqa: E402
    ChatClient,
    Done,
    ReasoningDelta,
    TextDelta,
    ToolCall,
    tool_result_message,
)

SYSTEM = (
    "Eres un asistente de voz para un streamer. Responde en una o dos frases "
    "cortas, sin markdown, en el idioma del usuario."
)
QUESTIONS = [
    "oye cuánto es veinte por ciento de ochenta",
    "qué juego de terror me recomiendas para stremear esta noche",
]
TOOL_QUESTION = "qué hora es"
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_datetime",
            "description": "Current local date and time.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]
FAKE_TIME = "2026-12-02 21:47, martes"
SENTENCE_END = re.compile(r"[.!?…](\s|$)")


def _ms(seconds) -> str:
    return f"{seconds * 1000:5.0f} ms" if seconds is not None else "    -   "


def run_turn(client: ChatClient, messages, tools=None):
    t0 = time.perf_counter()
    first_chunk = first_word = first_sentence = None
    text = ""
    thought = False
    calls = []
    done = None
    for event in client.stream_chat(messages, tools, max_tokens=600):
        now = time.perf_counter() - t0
        if first_chunk is None:
            first_chunk = now
        if isinstance(event, ReasoningDelta):
            thought = True
        elif isinstance(event, TextDelta):
            text += event.text
            if first_word is None and text.strip():
                first_word = now
            if first_sentence is None and SENTENCE_END.search(text):
                first_sentence = now
        elif isinstance(event, ToolCall):
            calls.append(event)
        elif isinstance(event, Done):
            done = event
    total = time.perf_counter() - t0
    if first_sentence is None and text.strip():
        first_sentence = total  # one sentence with no final punctuation
    return {
        "first_chunk": first_chunk,
        "first_word": first_word,
        "first_sentence": first_sentence,
        "total": total,
        "thought": thought,
        "text": text.strip(),
        "calls": calls,
        "done": done,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--effort",
        action="append",
        help="reasoning_effort values to try (default: default, low, none)",
    )
    args = parser.parse_args()
    efforts = args.effort or ["default", "low", "none"]

    _, _, _, llm = load_full_config()
    if llm is None or not llm.api_key():
        name = llm.api_key_env if llm else "LLM_API_KEY"
        print(f"Set the {name} environment variable first.")
        return 1
    print(f"Model {llm.model} at {llm.base_url}\n")

    for effort in efforts:
        client = ChatClient(replace(llm, reasoning_effort=effort, temperature=0.3))
        print(f"== reasoning_effort={effort}")
        for question in QUESTIONS:
            try:
                r = run_turn(
                    client,
                    [
                        {"role": "system", "content": SYSTEM},
                        {"role": "user", "content": question},
                    ],
                )
            except Exception as exc:  # noqa: BLE001 - report and go on
                print(f"  {question!r}: ERROR {exc}")
                continue
            print(
                f"  first chunk {_ms(r['first_chunk'])} | first word "
                f"{_ms(r['first_word'])} | first sentence {_ms(r['first_sentence'])}"
                f" | total {_ms(r['total'])} | thinks: {r['thought']}"
            )
            print(f"    → {r['text'][:140]}")

        # Tool round trip.
        messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": TOOL_QUESTION},
        ]
        try:
            first = run_turn(client, messages, TOOLS)
            calls = first["calls"]
            print(
                f"  tool: called {[c.name for c in calls] or 'nothing'} after "
                f"{_ms(first['total'])} (finish_reason="
                f"{first['done'].finish_reason if first['done'] else '?'}, "
                f"thinking kept in history: {'<think>' in first['done'].raw_content})"
            )
            if calls:
                messages.append(first["done"].assistant_message())
                for call in calls:
                    messages.append(tool_result_message(call, FAKE_TIME))
                second = run_turn(client, messages, TOOLS)
                ok = (
                    "21" in second["text"]
                    or "47" in second["text"]
                    or "diez" in second["text"].lower()
                )
                print(
                    f"  tool answer: first sentence {_ms(second['first_sentence'])}, "
                    f"uses the result: {ok}"
                )
                print(f"    → {second['text'][:140]}")
        except Exception as exc:  # noqa: BLE001
            print(f"  tool: ERROR {exc}")
        client.close()
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
