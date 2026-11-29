"""Words to prime Whisper with, so it expects commands.

Whisper has no idea it is listening for commands: "next tab" comes out as
"next tap", "skip ad" as "skip add", and with the language set to Spanish
"scroll down" may come out as "escrol daun". Passing the command words as
a hint (faster-whisper's ``hotwords``, a text prompt the model treats as
what was said just before) makes it spell them the way the matcher
expects.

The hint is kept short: Whisper only reads ~220 prompt tokens, and a long
prompt makes it more likely to "hear" the prompt in noise.
"""

from __future__ import annotations

from typing import Iterable, Optional

# Commands people say most, plus the words Whisper gets wrong most often.
# Order matters a little: the earliest words weigh most.
CORE_PHRASES = (
    "scroll down",
    "scroll up",
    "page down",
    "next tab",
    "close tab",
    "new tab",
    "switch window",
    "minimize",
    "maximize",
    "snap left",
    "snap right",
    "show numbers",
    "mouse grid",
    "click",
    "right click",
    "double click",
    "press enter",
    "escape",
    "backspace",
    "select all",
    "undo",
    "copy",
    "paste",
    "volume up",
    "mute",
    "skip ad",
    "open",
    "close",
    "go to",
)

MAX_NAMES = 12


def command_hint(wake_word: str, names: Iterable[str] = ()) -> str:
    """Hint for audio that is probably a command.

    ``names`` are things the user is likely to say after "open" / "go to"
    (the apps whose windows are open), so "go to OBS" isn't heard as
    "go to all bees".
    """

    wake = _cap(wake_word)
    parts = [f"{wake}, " + ", ".join(CORE_PHRASES) + "."]
    clean = _names(names)
    if clean:
        parts.append(", ".join(clean) + ".")
    return " ".join(parts)


def wake_hint(wake_word: str) -> Optional[str]:
    """Hint while dictating: just the wake word, so dictation is unchanged."""

    wake = _cap(wake_word)
    return f"{wake}," if wake else None


def _cap(text: str) -> str:
    text = " ".join(text.split())
    return text[:1].upper() + text[1:]


def _names(names: Iterable[str]) -> list:
    out: list = []
    seen = set()
    for name in names:
        name = " ".join(str(name).split())
        key = name.lower()
        if not name or len(name) > 30 or key in seen:
            continue
        seen.add(key)
        out.append(name)
        if len(out) >= MAX_NAMES:
            break
    return out
