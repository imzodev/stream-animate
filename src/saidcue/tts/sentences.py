"""Cut a streaming LLM reply into pieces the voice can start speaking.

The model writes a few characters at a time. Waiting for the whole reply
would add seconds of silence, so text is spoken one sentence at a time as
soon as each sentence is complete. The **first** piece is cut even earlier
(at a comma once it has a few words), because the time until the first
sound is what makes a conversation feel quick; later sentences are ready
before the previous one finishes playing.

A sentence ends at ``. ! ? …`` followed by a space (or a line break), but
not in decimals ("3.5"), and not after common abbreviations ("Sr.",
"etc.", "e.g."). Spanish opening marks (``¿ ¡``) need no special case:
they start a sentence, they don't end one.

:func:`clean_for_speech` removes what should be seen, not heard: markdown
markers, code fences, links and emoji.
"""

from __future__ import annotations

import re
from typing import List

# Lowercase, without the final period. Compared against the word before a
# period, so "Sr." / "sr." both match.
ABBREVIATIONS = frozenset(
    {
        # Spanish
        "sr", "sra", "srta", "dr", "dra", "lic", "ing", "prof", "ud", "uds",
        "etc", "pág", "pag", "núm", "num", "aprox", "tel", "av", "ej", "p",
        # English
        "mr", "mrs", "ms", "st", "vs", "e.g", "i.e", "approx", "no", "jr",
    }
)  # fmt: skip

# Closing quotes, brackets and markdown emphasis may follow the mark.
_END = re.compile(r"[.!?…]+[\"'”’)\]*_]*(?=\s)|\n+")
# Where a long first piece may be cut early.
_SOFT = re.compile(r"[,;:—–](?=\s)")

FIRST_PIECE_MIN_WORDS = 4
MAX_PIECE_CHARS = 220


class SentenceSplitter:
    """Collect streamed text and hand out speakable pieces.

    Call :meth:`feed` with each text delta; it returns the pieces that are
    complete so far (often none). Call :meth:`flush` at the end of the reply
    for whatever is left. One splitter per reply.
    """

    def __init__(self, *, early_first_piece: bool = True) -> None:
        self._buffer = ""
        self._early = early_first_piece
        self._emitted = 0

    def feed(self, text: str) -> List[str]:
        self._buffer += text
        pieces: List[str] = []
        while True:
            cut = self._next_cut()
            if cut is None:
                break
            piece, self._buffer = self._buffer[:cut], self._buffer[cut:]
            self._add(pieces, piece)
        return pieces

    def flush(self) -> List[str]:
        pieces: List[str] = []
        self._add(pieces, self._buffer)
        self._buffer = ""
        return pieces

    # ------------------------------------------------------------------

    def _add(self, pieces: List[str], piece: str) -> None:
        spoken = clean_for_speech(piece)
        if spoken:
            pieces.append(spoken)
            self._emitted += 1

    def _next_cut(self):
        text = self._buffer
        for match in _END.finditer(text):
            if match.group().startswith("\n"):
                return match.end()
            # "3.5" never matches: a sentence end needs a space after it.
            if text[match.start()] == "." and _is_abbreviation(text, match.start()):
                continue
            return match.end()
        if self._emitted == 0 and self._early:
            soft = self._early_cut(text)
            if soft is not None:
                return soft
        if len(text) > MAX_PIECE_CHARS:
            # A very long sentence: cut at the last pause mark, else a space.
            window = text[:MAX_PIECE_CHARS]
            marks = list(_SOFT.finditer(window))
            if marks:
                return marks[-1].end()
            space = window.rfind(" ")
            if space > 0:
                return space + 1
        return None

    def _early_cut(self, text: str):
        for match in _SOFT.finditer(text):
            if len(text[: match.start()].split()) >= FIRST_PIECE_MIN_WORDS:
                return match.end()
        return None


def _is_abbreviation(text: str, dot: int) -> bool:
    word = re.search(r"([\w.]+)$", text[:dot])
    return bool(word) and word.group(1).lower() in ABBREVIATIONS


_CODE_BLOCK = re.compile(r"```.*?(```|$)", re.S)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+|www\.\S+")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
_EMPHASIS = re.compile(r"(\*\*|\*|~~)(?=\S)(.+?)(?<=\S)\1")
# Underscores only at word edges, so snake_case_names survive.
_UNDERSCORE_EMPHASIS = re.compile(r"(?<!\w)(__|_)(?=\S)(.+?)(?<=\S)\1(?!\w)")
_EMOJI = re.compile("[\U0001f000-\U0001faff\U00002600-\U000027bf\U0001f900-\U0001f9ff️‍]")
_SPACES = re.compile(r"\s+")


def clean_for_speech(text: str) -> str:
    """Text as it should be said: no markdown, links, code or emoji."""

    text = _CODE_BLOCK.sub(" ", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub(" ", text)
    text = _HEADING.sub("", text)
    text = _BULLET.sub("", text)
    text = _EMPHASIS.sub(r"\2", text)
    text = _UNDERSCORE_EMPHASIS.sub(r"\2", text)
    text = _EMOJI.sub("", text)
    text = text.replace("*", "").replace("#", "")
    text = _SPACES.sub(" ", text).strip()
    # Nothing worth saying (only punctuation left).
    if not re.search(r"\w", text):
        return ""
    return text


__all__ = ["SentenceSplitter", "clean_for_speech"]
