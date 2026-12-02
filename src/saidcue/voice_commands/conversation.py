"""Conversation mode ("Jarvis"): talk with the AI, it answers out loud.

"Computer, let's talk" (or "computer, hablemos") opens a
:class:`ConversationMode`. From then on every utterance goes to the
assistant without the wake word, until the user says goodbye ("gracias",
"eso es todo", "that's all"), a wake-word command replaces the mode, or
nobody says anything for a while.

Each user turn runs on a worker thread (:class:`ConversationSession`):

1. the conversation so far goes to the LLM (:class:`~saidcue.llm.chat.ChatClient`);
2. the reply streams back and is cut into sentences
   (:class:`~saidcue.tts.sentences.SentenceSplitter`), each spoken as soon
   as it is complete (:class:`~saidcue.tts.speaker.Speaker`);
3. tool calls, when the model makes them, run and their results go back to
   the model, which then answers.

Talking while the assistant thinks or speaks interrupts it: the request is
cancelled, the voice stops, and the new words become the next turn. What
it had said so far stays in the history, marked as interrupted.

Without headphones the microphone hears the assistant's own voice.
:meth:`ConversationSession.is_echo` drops an utterance that is mostly the
words it has just spoken, so it doesn't answer itself.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Protocol

from ..llm.chat import Done, TextDelta, ToolCall, tool_result_message
from ..tts.sentences import SentenceSplitter
from .modes import Mode
from .parser import normalize

_LOGGER = logging.getLogger(__name__)

# Said on its own, these end the conversation (after normalize()).
END_PHRASES = frozenset(
    {
        "gracias", "muchas gracias", "eso es todo", "es todo", "adios", "hasta luego",
        "ya termine", "terminamos", "nada mas", "eso seria todo", "listo gracias",
        "thanks", "thank you", "thats all", "that s all", "that is all", "goodbye",
        "bye", "stop talking", "end conversation", "terminar conversacion",
    }
)  # fmt: skip

LISTENING, THINKING, SPEAKING, ENDED = "listening", "thinking", "speaking", "ended"
ERROR = "error"  # a turn failed; the conversation goes on listening

DEFAULT_NAME = "Jarvis"


def system_prompt(name: str = DEFAULT_NAME, language: str = "auto") -> str:
    lang = {
        "es": "Always answer in Spanish.",
        "en": "Always answer in English.",
    }.get(
        language, "Answer in the language the user speaks (usually Spanish or English)."
    )
    return (
        f"You are {name}, a voice assistant for a live streamer, running on their "
        "Windows PC. Everything you write is spoken aloud by a text-to-speech voice.\n"
        "- Be brief: one or two short sentences, like a person talking. Only go "
        "longer when asked to explain something.\n"
        "- Plain spoken text only: no markdown, lists, emoji, code or URLs. Write "
        "numbers the way they are said when that is clearer.\n"
        "- The user's words come from speech recognition and may contain mistakes; "
        "guess the intended meaning instead of pointing them out.\n"
        "- If you are interrupted, the conversation continues; don't apologise for it.\n"
        f"- {lang}"
    )


class ChatLike(Protocol):
    def stream_chat(self, messages, tools=None, **kw): ...

    def cancel(self) -> None: ...


class SpeakerLike(Protocol):
    def say(self, text: str, lang: str = "es") -> None: ...

    def stop(self) -> None: ...

    @property
    def is_speaking(self) -> bool: ...


class Toolbox(Protocol):
    """What the model may call (see :mod:`.conversation_tools`)."""

    def schemas(self) -> List[Dict[str, Any]]: ...

    def run(self, call: ToolCall, session: "ConversationSession") -> str: ...


@dataclass
class ConversationOptions:
    name: str = DEFAULT_NAME
    # "auto": the voice follows the language of each reply.
    language: str = "auto"
    # Language used when "auto" can't tell (the STT language is a good guess).
    fallback_language: str = "es"
    max_turns: int = 12
    idle_seconds: float = 60.0
    max_tool_rounds: int = 4
    max_tokens: int = 600


class ConversationSession:
    """One conversation: its history, a worker thread, and the voice."""

    def __init__(
        self,
        client: ChatLike,
        speaker: SpeakerLike,
        *,
        options: Optional[ConversationOptions] = None,
        tools: Optional[Toolbox] = None,
        on_state: Optional[Callable[[str, str], None]] = None,
        on_end: Optional[Callable[[], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._speaker = speaker
        self.options = options or ConversationOptions()
        self._tools = tools
        self._on_state = on_state or (lambda _state, _text: None)
        self._on_end = on_end or (lambda: None)
        self._clock = clock
        self._system = system_prompt(self.options.name, self.options.language)
        self.history: List[Dict[str, Any]] = []
        self._turns: "queue.Queue[Optional[str]]" = queue.Queue()
        self._lock = threading.Lock()
        self._interrupted = threading.Event()
        self._ended = threading.Event()
        self._busy = False
        self._last_activity = clock()
        self._recently_spoken: List[str] = []
        self._state = LISTENING
        self._worker: Optional[threading.Thread] = None

    # -- public: any thread ----------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    @property
    def ended(self) -> bool:
        return self._ended.is_set()

    def start(self, first: Optional[str] = None, *, background: bool = True) -> None:
        """Begin listening; ``first`` is a question said with the command."""

        self._set_state(LISTENING, "Conversation: I'm listening")
        if first:
            self._turns.put(first)
        if background:
            self._worker = threading.Thread(
                target=self._run, name="conversation", daemon=True
            )
            self._worker.start()

    def user_said(self, text: str) -> None:
        """A new utterance: interrupt whatever is going on, then answer it."""

        text = text.strip()
        if not text or self.ended:
            return
        self._touch()
        with self._lock:
            busy = self._busy
        if not busy and self._speaker.is_speaking:
            # The reply was all written but not all heard: tell the model.
            self._mark_last_reply_interrupted()
        if busy or self._speaker.is_speaking:
            self.interrupt()
        self._turns.put(text)

    def _mark_last_reply_interrupted(self) -> None:
        for message in reversed(self.history):
            if message.get("role") == "user":
                return
            content = message.get("content")
            if message.get("role") == "assistant" and isinstance(content, str):
                if content.strip() and not content.endswith("[interrupted]"):
                    message["content"] = content + " [interrupted]"
                return

    def interrupt(self) -> None:
        """Stop thinking and talking now (the user is speaking)."""

        self._interrupted.set()
        self._client.cancel()
        self._speaker.stop()

    def end(self, reason: str = "") -> None:
        if self._ended.is_set():
            return
        self._ended.set()
        self.interrupt()
        self._turns.put(None)
        _LOGGER.info("Conversation ended (%s)", reason or "closed")
        self._set_state(ENDED, "Conversation ended")
        try:
            self._on_end()
        except Exception:  # pragma: no cover - defensive
            _LOGGER.exception("Conversation on_end callback failed")

    def is_echo(self, text: str) -> bool:
        """True when ``text`` is mostly what the assistant just said.

        A speaker playing near the microphone makes Whisper transcribe the
        assistant's own voice; answering that would loop forever.
        """

        words = normalize(text).split()
        if len(words) < 2:
            return False
        with self._lock:
            spoken = set(" ".join(self._recently_spoken).split())
        if not spoken:
            return False
        hits = sum(1 for w in words if w in spoken)
        return hits / len(words) >= 0.8

    def run_pending(self) -> None:
        """Process queued turns on the calling thread (tests, no worker)."""

        while True:
            try:
                text = self._turns.get_nowait()
            except queue.Empty:
                return
            if text is None or self.ended:
                return
            self._turn(text)

    # -- worker ------------------------------------------------------------------

    def _run(self) -> None:
        while not self.ended:
            try:
                text = self._turns.get(timeout=0.5)
            except queue.Empty:
                if self._state == SPEAKING and not self._speaker.is_speaking:
                    self._set_state(LISTENING, "")
                if self._idle_for() >= self.options.idle_seconds:
                    self.end("nobody spoke for a while")
                continue
            if text is None:
                break
            try:
                self._turn(text)
            except Exception as exc:  # noqa: BLE001 - keep the conversation alive
                _LOGGER.exception("Conversation turn failed")
                self._set_state(ERROR, f"AI error: {exc}")
        close = getattr(self._client, "close", None)
        if close is not None:
            close()

    def _idle_for(self) -> float:
        if self._speaker.is_speaking:
            self._touch()
        with self._lock:
            return self._clock() - self._last_activity

    def _touch(self) -> None:
        with self._lock:
            self._last_activity = self._clock()

    def _turn(self, text: str) -> None:
        if self.ended:
            return
        # Words that arrived while this one was waiting are part of it.
        extra = []
        while True:
            try:
                more = self._turns.get_nowait()
            except queue.Empty:
                break
            if more is None:
                self._turns.put(None)
                break
            extra.append(more)
        if extra:
            text = " ".join([text, *extra])
        self._interrupted.clear()
        with self._lock:
            self._busy = True
        try:
            self._answer(text)
        finally:
            with self._lock:
                self._busy = False
            self._touch()
            if (
                not self.ended
                and not self._interrupted.is_set()
                and self._state != SPEAKING
            ):
                self._set_state(LISTENING, "")

    def _answer(self, text: str) -> None:
        _LOGGER.info("Conversation: user said %r", text)
        self.history.append({"role": "user", "content": text})
        self._trim()
        tools = self._tools.schemas() if self._tools else None
        lang = self._voice_language(text)
        for round_no in range(self.options.max_tool_rounds + 1):
            self._set_state(THINKING, "Thinking…")
            splitter = SentenceSplitter(early_first_piece=True)
            spoken: List[str] = []
            calls: List[ToolCall] = []
            done: Optional[Done] = None
            offer_tools = tools if round_no < self.options.max_tool_rounds else None
            for event in self._client.stream_chat(
                self._messages(), offer_tools, max_tokens=self.options.max_tokens
            ):
                if self._interrupted.is_set():
                    self._client.cancel()
                    # Keep reading: the stream ends with a cancelled Done.
                if isinstance(event, TextDelta) and not self._interrupted.is_set():
                    for piece in splitter.feed(event.text):
                        self._speak(piece, lang, spoken)
                elif isinstance(event, ToolCall):
                    calls.append(event)
                elif isinstance(event, Done):
                    done = event
            if done is None or done.cancelled or self._interrupted.is_set():
                said = " ".join(spoken) or (done.content if done else "")
                if said.strip():
                    self.history.append(
                        {"role": "assistant", "content": said + " [interrupted]"}
                    )
                return
            for piece in splitter.flush():
                self._speak(piece, lang, spoken)
            self.history.append(done.assistant_message())
            if not calls:
                return
            for call in calls:
                if self._interrupted.is_set() or self.ended:
                    return
                result = self._run_tool(call)
                self.history.append(tool_result_message(call, result))

    def _run_tool(self, call: ToolCall) -> str:
        _LOGGER.info("Conversation tool %s(%s)", call.name, call.arguments[:200])
        if self._tools is None:
            return "Error: no tools are available."
        try:
            return self._tools.run(call, self)
        except Exception as exc:  # noqa: BLE001 - the model hears the error
            _LOGGER.exception("Tool %s failed", call.name)
            return f"Error: {exc}"

    def _speak(self, piece: str, lang: str, spoken: List[str]) -> None:
        if self._state != SPEAKING:
            self._set_state(SPEAKING, piece)
        else:
            self._on_state(SPEAKING, piece)
        spoken.append(piece)
        with self._lock:
            self._recently_spoken = (self._recently_spoken + [normalize(piece)])[-6:]
        self._speaker.say(piece, lang)

    def say(self, text: str) -> None:
        """Speak a short line outside of a reply (tools: "Un momento…")."""

        lang = self._voice_language(text)
        self._speak(text, lang, [])

    # -- helpers ---------------------------------------------------------------

    def _messages(self) -> List[Dict[str, Any]]:
        return [{"role": "system", "content": self._system}, *self.history]

    def _trim(self) -> None:
        """Keep the last ``max_turns`` user turns, cutting only at a user
        message so a tool call is never separated from its result."""

        starts = [i for i, m in enumerate(self.history) if m.get("role") == "user"]
        if len(starts) > self.options.max_turns:
            self.history = self.history[starts[-self.options.max_turns] :]

    def _voice_language(self, text: str) -> str:
        if self.options.language in ("es", "en"):
            return self.options.language
        return guess_language(text, self.options.fallback_language)

    def _set_state(self, state: str, text: str) -> None:
        if state != ERROR:
            self._state = state
        else:
            self._state = LISTENING
        try:
            self._on_state(state, text)
        except Exception:  # pragma: no cover - UI callbacks must not kill a turn
            _LOGGER.exception("Conversation state callback failed")


_SPANISH = frozenset(
    "el la los las que de es y en por para con no una un se lo como pero mas "
    "muy ya esta estoy hola gracias si porque cuando donde quiero puedes hay "
    "tu yo me te le nos del al".split()
)
_ENGLISH = frozenset(
    "the and is you to of it that this what how are can i my your with for "
    "on in do does please thanks hello yes no".split()
)


def guess_language(text: str, fallback: str = "es") -> str:
    """``"es"`` or ``"en"`` from a few common words and Spanish letters."""

    if re.search(r"[ñ¿¡áéíóú]", text.lower()):
        return "es"
    words = normalize(text).split()
    es = sum(w in _SPANISH for w in words)
    en = sum(w in _ENGLISH for w in words)
    if es > en:
        return "es"
    if en > es:
        return "en"
    return fallback if fallback in ("es", "en") else "es"


class ConversationMode(Mode):
    """While open, every utterance (no wake word) goes to the session."""

    kind = "conversation"

    def __init__(self, session: ConversationSession) -> None:
        super().__init__()
        self.session = session

    def parse(self, text: str):
        if self.session.ended:
            self.finished = True
            return None
        norm = normalize(text)
        if not norm:
            return None
        if norm in END_PHRASES:
            return ("end", text)
        if self.session.is_echo(text):
            _LOGGER.info("Conversation: ignored own voice %r", text)
            return ("echo", text)
        return ("say", text)

    def apply(self, parsed):
        kind, text = parsed
        if kind == "end":
            self.session.end("the user said goodbye")
            self.finished = True
        elif kind == "say":
            self.session.user_said(text)
        return None

    def close(self) -> None:
        self.session.end("replaced by another command")
        self.finished = True


__all__ = [
    "ConversationMode",
    "ConversationOptions",
    "ConversationSession",
    "END_PHRASES",
    "guess_language",
    "system_prompt",
]
