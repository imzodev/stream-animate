"""Tests for conversation mode: the session loop and the service routing."""

from __future__ import annotations

import time
from typing import List

import pytest

from saidcue.llm.chat import Done, TextDelta, ToolCall
from saidcue.voice_commands import VoiceCommandsConfig, VoiceCommandService
from saidcue.voice_commands.conversation import (
    ConversationMode,
    ConversationOptions,
    ConversationSession,
    guess_language,
    system_prompt,
)
from test_voice_commands import FakeEngine, make_runner

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


def _reply(*texts: str) -> list:
    events = [TextDelta(t) for t in texts]
    content = "".join(texts)
    return events + [Done("stop", content=content, raw_content=content)]


class FakeChat:
    """Plays back one scripted list of events per request."""

    def __init__(self, *scripts) -> None:
        self.scripts = list(scripts)
        self.requests: List[list] = []
        self.tools_offered: List[object] = []
        self.cancelled = 0  # cancel() calls, for assertions
        self._cancel_now = False  # like ChatClient: only the live stream
        self.closed = False
        self.during = None  # called after the first event of each stream

    def stream_chat(self, messages, tools=None, **kw):
        self.requests.append([dict(m) for m in messages])
        self.tools_offered.append(tools)
        self._cancel_now = False
        script = self.scripts.pop(0) if self.scripts else _reply("Vale.")
        if isinstance(script, Exception):
            raise script
        for i, event in enumerate(script):
            yield event
            if i == 0 and self.during:
                self.during()
            if self._cancel_now and not isinstance(event, Done):
                content = "".join(
                    e.text for e in script[: i + 1] if isinstance(e, TextDelta)
                )
                yield Done("cancelled", content=content, raw_content=content)
                return

    def cancel(self) -> None:
        self.cancelled += 1
        self._cancel_now = True

    def close(self) -> None:
        self.closed = True


class FakeSpeaker:
    def __init__(self) -> None:
        self.said: List[tuple] = []
        self.stops = 0
        self.speaking = False

    def say(self, text, lang="es"):
        self.said.append((text, lang))

    def stop(self):
        self.stops += 1
        self.speaking = False

    @property
    def is_speaking(self):
        return self.speaking


class FakeTools:
    def __init__(self, result="21:47") -> None:
        self.result = result
        self.calls = []

    def schemas(self):
        return [{"type": "function", "function": {"name": "get_datetime"}}]

    def run(self, call, session):
        self.calls.append(call.name)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _session(*scripts, tools=None, **opts):
    chat = FakeChat(*scripts)
    speaker = FakeSpeaker()
    states: List[tuple] = []
    ended = []
    session = ConversationSession(
        chat,
        speaker,
        options=ConversationOptions(**opts),
        tools=tools,
        on_state=lambda s, t: states.append((s, t)),
        on_end=lambda: ended.append(True),
    )
    session.start(background=False)
    return session, chat, speaker, states, ended


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


def test_answers_out_loud_sentence_by_sentence() -> None:
    session, chat, speaker, states, _ = _session(
        _reply("Claro, ahora mismo lo ", "reviso. ", "¿Algo ", "más?")
    )
    session.user_said("oye puedes revisar algo")
    session.run_pending()

    assert speaker.said == [
        ("Claro, ahora mismo lo reviso.", "es"),
        ("¿Algo más?", "es"),
    ]
    assert session.history == [
        {"role": "user", "content": "oye puedes revisar algo"},
        {"role": "assistant", "content": "Claro, ahora mismo lo reviso. ¿Algo más?"},
    ]
    sent = chat.requests[0]
    assert sent[0]["role"] == "system" and "voice assistant" in sent[0]["content"]
    assert [s for s, _ in states][:3] == ["listening", "thinking", "speaking"]


def test_first_question_said_with_the_command() -> None:
    chat = FakeChat(_reply("Son las diez."))
    session = ConversationSession(chat, FakeSpeaker())
    session.start("qué hora es", background=False)
    session.run_pending()
    assert session.history[0] == {"role": "user", "content": "qué hora es"}


def test_history_carries_over_between_turns() -> None:
    session, chat, *_ = _session(_reply("Hola."), _reply("Bien."))
    session.user_said("hola")
    session.run_pending()
    session.user_said("cómo estás")
    session.run_pending()
    assert [m["content"] for m in chat.requests[1][1:]] == [
        "hola",
        "Hola.",
        "cómo estás",
    ]


def test_tool_call_then_answer() -> None:
    call = ToolCall("call_1", "get_datetime", "{}")
    tools = FakeTools("2026-12-02 21:47")
    session, chat, speaker, *_ = _session(
        [call, Done("tool_calls", raw_content="", tool_calls=(call,))],
        _reply("Son las nueve y cuarenta y siete."),
        tools=tools,
    )
    session.user_said("qué hora es")
    session.run_pending()

    assert tools.calls == ["get_datetime"]
    assert chat.tools_offered[0] == tools.schemas()
    second = chat.requests[1]
    assert second[-2]["tool_calls"][0]["id"] == "call_1"
    assert second[-1] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": "2026-12-02 21:47",
    }
    assert speaker.said == [("Son las nueve y cuarenta y siete.", "es")]


def test_tool_errors_go_back_to_the_model() -> None:
    call = ToolCall("c", "get_datetime", "{}")
    session, chat, *_ = _session(
        [call, Done("tool_calls", tool_calls=(call,))],
        _reply("No pude."),
        tools=FakeTools(RuntimeError("no clock")),
    )
    session.user_said("hora")
    session.run_pending()
    assert chat.requests[1][-1]["content"] == "Error: no clock"


def test_tool_rounds_are_capped() -> None:
    call = ToolCall("c", "get_datetime", "{}")
    loop = [call, Done("tool_calls", tool_calls=(call,))]
    session, chat, *_ = _session(
        loop, loop, _reply("Ya."), tools=FakeTools(), max_tool_rounds=2
    )
    session.user_said("hora")
    session.run_pending()
    # Two rounds with tools, then a last one without, so it must answer.
    assert chat.tools_offered[:2] == [FakeTools().schemas()] * 2
    assert chat.tools_offered[2] is None


def test_interrupt_mid_reply_stops_and_keeps_what_was_said() -> None:
    session, chat, speaker, *_ = _session(
        _reply("Primera frase. ", "Segunda frase que no llega. ", "Tercera.")
    )
    chat.during = session.interrupt  # the user talks over the first sentence
    session.user_said("cuéntame algo")
    session.run_pending()

    assert chat.cancelled >= 1 and speaker.stops >= 1
    assert speaker.said == [("Primera frase.", "es")]
    assert session.history[-1] == {
        "role": "assistant",
        "content": "Primera frase. [interrupted]",
    }


def test_new_words_while_speaking_interrupt_and_queue() -> None:
    session, chat, speaker, *_ = _session(_reply("Uno."), _reply("Dos."))
    speaker.speaking = True
    session.user_said("espera")
    assert chat.cancelled == 1 and speaker.stops == 1
    session.run_pending()
    assert session.history[0]["content"] == "espera"


def test_words_that_queued_up_are_one_turn() -> None:
    session, chat, *_ = _session(_reply("Ok."))
    session.user_said("abre")
    session.user_said("el navegador")
    session.run_pending()
    assert session.history[0]["content"] == "abre el navegador"
    assert len(chat.requests) == 1


def test_inline_errors_propagate_but_do_not_end() -> None:
    session, chat, speaker, states, _ = _session(RuntimeError("HTTP 500"))
    session.user_said("hola")
    with pytest.raises(RuntimeError):
        session.run_pending()  # inline: the worker would catch and report it
    assert not session.ended


def test_worker_reports_errors_and_goes_on(monkeypatch) -> None:
    chat = FakeChat(RuntimeError("HTTP 500"), _reply("Ya funciono."))
    speaker = FakeSpeaker()
    states = []
    session = ConversationSession(
        chat, speaker, on_state=lambda s, t: states.append((s, t))
    )
    session.start()
    session.user_said("hola")
    deadline = time.time() + 3
    while time.time() < deadline and not any(s == "error" for s, _ in states):
        time.sleep(0.01)
    session.user_said("otra vez")
    while time.time() < deadline and not speaker.said:
        time.sleep(0.01)
    assert ("error", "AI error: HTTP 500") in states
    assert speaker.said == [("Ya funciono.", "es")]
    session.end()
    session._worker.join(2)
    assert not session._worker.is_alive()
    assert chat.closed  # the HTTP client is closed with the conversation


def test_history_is_trimmed_at_user_turns() -> None:
    call = ToolCall("c", "get_datetime", "{}")
    scripts = []
    for i in range(4):
        scripts += [[call, Done("tool_calls", tool_calls=(call,))], _reply(f"R{i}.")]
    session, chat, *_ = _session(*scripts, tools=FakeTools(), max_turns=2)
    for i in range(4):
        session.user_said(f"pregunta {i}")
        session.run_pending()
    roles = [m["role"] for m in session.history]
    assert roles[0] == "user"
    assert sum(r == "user" for r in roles) == 2
    # No tool result is left without its call.
    assert roles == ["user", "assistant", "tool", "assistant"] * 2


def test_end_stops_everything_and_calls_back() -> None:
    session, chat, speaker, states, ended = _session()
    session.end("test")
    session.end("twice")
    assert session.ended and ended == [True]
    assert speaker.stops == 1
    assert states[-1] == ("ended", "Conversation ended")
    session.user_said("hola")
    session.run_pending()
    assert chat.requests == []


def test_idle_conversation_ends_itself() -> None:
    session = ConversationSession(
        FakeChat(), FakeSpeaker(), options=ConversationOptions(idle_seconds=0.1)
    )
    session.start()
    deadline = time.time() + 3
    while time.time() < deadline and not session.ended:
        time.sleep(0.02)
    assert session.ended


def test_echo_of_its_own_voice_is_detected() -> None:
    session, *_ = _session(_reply("Puse una lista tranquila en Spotify."))
    session.user_said("pon música")
    session.run_pending()
    assert session.is_echo("puse una lista tranquila en spotify")
    assert session.is_echo("lista tranquila en Spotify")
    assert not session.is_echo("no quiero esa lista, pon rock")
    assert not session.is_echo("lista")  # too short to tell


@pytest.mark.parametrize(
    "text, expected",
    [
        ("¿Qué hora es?", "es"),
        ("pon la música por favor", "es"),
        ("what time is it", "en"),
        ("Can you open the browser", "en"),
        ("OK", "es"),  # unknown: fallback
    ],
)
def test_guess_language(text, expected) -> None:
    assert guess_language(text, "es") == expected


def test_fixed_language_and_auto_voice() -> None:
    session, _c, speaker, *_ = _session(_reply("Sure, it is ten."), language="auto")
    session.user_said("what time is it")
    session.run_pending()
    assert speaker.said[0][1] == "en"

    session, _c, speaker, *_ = _session(_reply("It is ten."), language="es")
    session.user_said("what time is it")
    session.run_pending()
    assert speaker.said[0][1] == "es"
    assert "Always answer in Spanish" in system_prompt("Jarvis", "es")


# ---------------------------------------------------------------------------
# Mode
# ---------------------------------------------------------------------------


def test_mode_routes_speech_and_ends_on_goodbye() -> None:
    session, *_ = _session()
    mode = ConversationMode(session)
    assert mode.parse("¿Y mañana?") == ("say", "¿Y mañana?")
    assert mode.parse("Gracias.") == ("end", "Gracias.")
    mode.apply(("end", "Gracias."))
    assert session.ended and mode.finished


def test_mode_close_ends_the_session() -> None:
    session, *_ = _session()
    ConversationMode(session).close()
    assert session.ended


# ---------------------------------------------------------------------------
# Service routing
# ---------------------------------------------------------------------------


def _service(factory="default"):
    config = VoiceCommandsConfig.from_dict({"enabled": True})
    engine = FakeEngine()
    runner, kb, opened = make_runner(engine=engine)
    feedback: List[tuple] = []
    made: List[ConversationSession] = []
    chats: List[FakeChat] = []

    def default_factory(*, on_state, on_end):
        chat = FakeChat(_reply("Son las diez."), _reply("De nada."))
        chats.append(chat)
        session = ConversationSession(
            chat, FakeSpeaker(), on_state=on_state, on_end=on_end
        )
        made.append(session)
        return session

    svc = VoiceCommandService(
        config,
        runner=runner,
        engine_getter=lambda: engine,
        on_feedback=lambda t, k: feedback.append((t, k)),
        conversation_factory=default_factory if factory == "default" else factory,
    )
    return svc, made, feedback, opened, chats


def test_lets_talk_opens_a_conversation_with_the_first_question() -> None:
    svc, made, feedback, _o, chats = _service()
    assert svc.handle("Computer, hablemos. ¿Qué hora es?", typing_active=False)
    assert isinstance(svc.mode, ConversationMode)
    assert made[0].history[0] == {"role": "user", "content": "¿Qué hora es?"}
    assert ("Son las diez.", "info") in feedback


def test_speech_without_wake_word_goes_to_the_conversation() -> None:
    svc, made, _f, _o, _c = _service()
    svc.handle("Computer, let's talk", typing_active=False)
    assert made[0].history == []
    # Consumed (never typed), even with dictation on.
    assert svc.handle("y el clima de mañana", typing_active=True) is True
    made[0].run_pending()
    assert made[0].history[0]["content"] == "y el clima de mañana"
    assert svc.whisper_hint(commands_only=True) is None


def test_goodbye_closes_the_conversation() -> None:
    svc, made, _f, _o, _c = _service()
    svc.handle("Computer, let's talk", typing_active=False)
    assert svc.handle("Gracias", typing_active=False) is True
    assert made[0].ended and svc.mode is None
    # Normal speech is typed again.
    assert svc.handle("hola a todos", typing_active=True) is False


def test_wake_word_command_ends_the_conversation_and_runs() -> None:
    svc, made, _f, opened, _c = _service()
    svc.handle("Computer, let's talk", typing_active=False)
    assert svc.handle("Computer, open YouTube", typing_active=False)
    assert made[0].ended and svc.mode is None
    assert opened == ["https://www.youtube.com"]


def test_stop_conversation_command() -> None:
    svc, made, *_ = _service()
    svc.handle("Computer, let's talk", typing_active=False)
    svc.handle("Computer, stop conversation", typing_active=False)
    assert made[0].ended and svc.mode is None


def test_no_llm_means_no_conversation() -> None:
    svc, _m, feedback, _o, _c = _service(factory=None)
    svc.handle("Computer, let's talk", typing_active=False)
    assert svc.mode is None
    assert feedback[-1][1] == "error" and "AI model" in feedback[-1][0]


def test_factory_failure_is_reported() -> None:
    def broken(**_kw):
        raise RuntimeError("bad base_url")

    svc, _m, feedback, _o, _c = _service(factory=broken)
    svc.handle("Computer, let's talk", typing_active=False)
    assert svc.mode is None and "bad base_url" in feedback[-1][0]


def test_conversation_action_is_not_for_the_ai_agent() -> None:
    from saidcue.voice_commands.ai_agent import _INTERACTIVE

    assert "conversation" in _INTERACTIVE


def test_reply_still_playing_is_marked_interrupted() -> None:
    session, chat, speaker, *_ = _session(_reply("Una respuesta larga."), _reply("Ok."))
    session.user_said("cuéntame")
    session.run_pending()
    speaker.speaking = True  # still being read out
    session.user_said("ya, ya")
    assert session.history[-1] == {
        "role": "assistant",
        "content": "Una respuesta larga. [interrupted]",
    }
    session.run_pending()
    assert chat.requests[1][-2]["content"].endswith("[interrupted]")
