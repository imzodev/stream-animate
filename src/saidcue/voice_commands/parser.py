"""Wake-word detection and command-phrase matching.

Everything is compared after :func:`normalize`: lowercase, accents and
punctuation removed, whitespace collapsed. Whisper writes the same speech
many ways ("Computer, open YouTube." / "computer open youtube").
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_SLOT = re.compile(r"\{(\w+)\}")


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(
        ch if (ch.isalnum() or ch.isspace() or ch in "{}_") else " "
        for ch in no_accents
    )
    return " ".join(cleaned.split())


def split_wake_word(text: str, wake_words: Iterable[str]) -> Optional[str]:
    """Return the command after a leading wake word, else ``None``.

    The wake word must be the first word(s) of the phrase. Returns ``""``
    when the phrase is *only* the wake word.
    """

    norm = normalize(text)
    words = norm.split()
    # Longest wake word first so "hey computer" beats "hey".
    for wake in sorted((normalize(w) for w in wake_words), key=len, reverse=True):
        if not wake:
            continue
        wake_tokens = wake.split()
        if words[: len(wake_tokens)] == wake_tokens:
            rest = words[len(wake_tokens) :]
            return " ".join(_collapse_repeat(rest, wake_tokens))
    return None


def near_wake_word(text: str, wake_word: str) -> Optional[str]:
    """The rest of ``text`` if it *starts like* the wake word, else ``None``.

    Catches the wake word misspelled by Whisper: "Compiuter, scroll down",
    "Comput her scroll down". The exact wake word is :func:`split_wake_word`'s
    job; this one is only asked when that failed.
    """

    wake = normalize(wake_word).replace(" ", "")
    words = normalize(text).split()
    if len(wake) < 4 or not words:
        return None
    wake_tokens = normalize(wake_word).split()
    n = len(wake_tokens)
    # The first word must itself look like the start of the wake word, so
    # "we compute it" isn't read as "wecompute" ~ "computer".
    if similarity(words[0], wake_tokens[0]) < 0.5:
        return None
    best, best_take = 0.0, 0
    for take in (n, n + 1):
        if take > len(words):
            break
        head = "".join(words[:take])
        score = similarity(head, wake)
        if score > best:
            best, best_take = score, take
    if best < WAKE_SIMILARITY:
        return None
    return " ".join(words[best_take:])


# How close a misspelled wake word must be ("compiuter" ~ "computer" is
# 0.94; the Spanish "computadora" is 0.74 and doesn't count).
WAKE_SIMILARITY = 0.8


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def _collapse_repeat(words: List[str], wake_tokens: List[str]) -> List[str]:
    """Turn ``X <wake> X`` into ``X``.

    People (and Whisper) often say a command twice in one breath, e.g.
    "computer skip ad computer skip ad". The repeat would otherwise make
    the whole phrase unmatchable. Only an exact repeat is collapsed, so a
    command that legitimately contains the wake word is left alone.
    """

    n = len(wake_tokens)
    for i in range(1, len(words) - n):
        if words[i : i + n] == wake_tokens and words[:i] == words[i + n :]:
            return words[:i]
    return words


class CommandMatcher:
    """Match a command string against phrase templates.

    A template is plain words, optionally with one ``{slot}`` that
    captures the words in between: ``"terminal {name}"`` matches
    "terminal web server" with ``{"name": "web server"}``, and
    ``"{name} tab"`` matches "youtube tab" with ``{"name": "youtube"}``.
    The slot may sit anywhere, so a template can have literal words both
    before and after it.

    The most specific template (most literal words) wins. Commands are
    any objects with ``phrases`` and ``actions``. A command may also have
    ``accepts(slots) -> bool``: a template only matches when it returns
    true, which lets "{key}" match "escape" without swallowing every
    other phrase. Only such commands may use a slot with no words around
    it.
    """

    def __init__(self, commands: Sequence[Any]) -> None:
        entries: List[
            Tuple[int, Tuple[str, ...], Tuple[str, ...], Optional[str], Any]
        ] = []
        for command in commands:
            for phrase in command.phrases:
                norm = normalize(phrase)
                slot = None
                prefix: Tuple[str, ...] = ()
                suffix: Tuple[str, ...] = ()
                m = _SLOT.search(norm)
                if m:
                    slot = m.group(1)
                    prefix = tuple(norm[: m.start()].split())
                    suffix = tuple(norm[m.end() :].split())
                    if not prefix and not suffix and _accepts(command) is None:
                        raise ValueError(f"slot needs words around it: {phrase!r}")
                else:
                    prefix = tuple(norm.split())
                literal = len(prefix) + len(suffix)
                entries.append((literal, prefix, suffix, slot, command))
        # Most literal words first, then exact templates, then templates
        # anchored at the front. The last key matters for phrases like
        # "ask what is a browser tab": "ask {question}" has to win over
        # "{name} tab", or the question would switch tabs instead.
        entries.sort(
            key=lambda e: (e[0], e[3] is None, bool(e[1])),
            reverse=True,
        )
        self._entries = entries
        self._vocab = frozenset(
            w for _n, prefix, suffix, _s, _c in entries for w in prefix + suffix
        )

    def match(self, command_text: str) -> Optional[Tuple[Any, Dict[str, str]]]:
        words = normalize(command_text).split()
        for _n, prefix, suffix, slot, command in self._entries:
            if prefix and tuple(words[: len(prefix)]) != prefix:
                continue
            if suffix and tuple(words[len(words) - len(suffix) :]) != suffix:
                continue
            if slot is None:
                if len(words) == len(prefix):
                    return command, {}
                continue
            start = len(prefix)
            end = len(words) - len(suffix)
            if end <= start:
                continue
            slots = {slot: " ".join(words[start:end])}
            accepts = _accepts(command)
            if accepts is not None and not accepts(slots):
                continue
            return command, slots
        return None

    # -- near misses -----------------------------------------------------------

    def match_close(self, command_text: str) -> Optional[Tuple[Any, Dict[str, str]]]:
        """Match a phrase Whisper got *almost* right.

        Only asked after :meth:`match` failed. Three steps, safest first:

        1. Fix known mishearings word by word ("next tap" → "next tab",
           "escrol" → "scroll") and match exactly.
        2. Compare the whole phrase with every template that has no slot
           and as many words; take the best only if it is close
           (``PHRASE_SIMILARITY``) and clearly ahead of the runner-up, so
           "minimise window" can't turn into "maximize window".
        3. Templates with a slot: their fixed words may be slightly off
           ("lunch spotify" → "launch {name}"); the slot keeps the words
           as heard.
        """

        words = normalize(command_text).split()
        if not words:
            return None
        fixed = [self._fix_word(w) for w in words]
        if fixed != words:
            exact = self.match(" ".join(fixed))
            if exact is not None:
                return exact
        # A mishearing can also be a real command word used wrongly:
        # "computer, tap" is "tab" ("tap" alone is no command).
        forced = [MISHEARD.get(w, w) for w in fixed]
        if forced != fixed:
            exact = self.match(" ".join(forced))
            if exact is not None:
                return exact

        joined = " ".join(fixed)
        scores: Dict[Any, float] = {}
        for _n, prefix, suffix, slot, command in self._entries:
            # Same number of words only: a near miss is a misspelling,
            # not an extra or missing word ("send the message" is not
            # "send message", which would press Enter).
            if slot is not None or len(prefix) != len(fixed):
                continue
            score = similarity(joined, " ".join(prefix))
            if score > scores.get(command, 0.0):
                scores[command] = score
        if scores:
            ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
            best, top = ranked[0]
            runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
            if top >= PHRASE_SIMILARITY and top - runner_up >= PHRASE_MARGIN:
                return best, {}

        for _n, prefix, suffix, slot, command in self._entries:
            if slot is None or not (prefix or suffix):
                continue
            end = len(words) - len(suffix)
            if end <= len(prefix):
                continue
            if not _words_close(fixed[: len(prefix)], prefix):
                continue
            if suffix and not _words_close(fixed[end:], suffix):
                continue
            slots = {slot: " ".join(words[len(prefix) : end])}
            accepts = _accepts(command)
            if accepts is not None and not accepts(slots):
                continue
            return command, slots
        return None

    def _fix_word(self, word: str) -> str:
        if word in self._vocab:
            return word
        alias = MISHEARD.get(word)
        if alias is not None:
            return alias
        # Spanish speakers (and Whisper set to Spanish) add an "e" before
        # s + consonant: "escroll", "eskip", "esnap".
        if word.startswith("es") and len(word) > 3 and word[1:] in self._vocab:
            return word[1:]
        if word.startswith("es") and len(word) > 4:
            stripped = word[1:]
            close = self._closest(stripped)
            if close is not None:
                return close
        return word

    def _closest(self, word: str) -> Optional[str]:
        best, best_score = None, 0.0
        for v in self._vocab:
            if len(v) < 4:
                continue
            score = similarity(word, v)
            if score > best_score:
                best, best_score = v, score
        return best if best_score >= WORD_SIMILARITY else None


# Whole phrase vs. a template with as many words and no slot ("scroll
# dawn" vs "scroll down" is 0.91, "snap lift" vs "snap left" 0.89).
PHRASE_SIMILARITY = 0.84
# The best template must beat the next-best command by this much.
PHRASE_MARGIN = 0.06
# One word vs. one template word ("lunch" ~ "launch" 0.91, "paste" ~
# "taste" 0.8 does not count).
WORD_SIMILARITY = 0.85

# Words Whisper writes instead of a command word. Applied only after an
# exact match failed, so a real "tap escape" still means "tap {key}".
MISHEARD = {
    "tap": "tab",
    "tabs": "tab",
    "tub": "tab",
    "add": "ad",
    "adds": "ads",
    "dawn": "down",
    "daun": "down",
    "town": "down",
    "don": "down",
    "dow": "down",
    "op": "up",
    "escrol": "scroll",
    "escroll": "scroll",
    "scrol": "scroll",
    "scrolled": "scroll",
    "scrolling": "scroll",
    "skrol": "scroll",
    "maximise": "maximize",
    "minimise": "minimize",
    "maximized": "maximize",
    "minimized": "minimize",
    "grit": "grid",
    "greed": "grid",
    "great": "grid",
    "greet": "grid",
    "clic": "click",
    "klick": "click",
    "clique": "click",
    "cleek": "click",
    "clicks": "click",
    "lable": "label",
    "lift": "left",
    "rite": "right",
    "mutes": "mute",
    "muted": "mute",
    "posit": "paste",
    "peist": "paste",
    "copi": "copy",
    "undue": "undo",
    "inter": "enter",
    "entre": "enter",
    "escap": "escape",
    "eskape": "escape",
}


def _words_close(heard: Sequence[str], template: Sequence[str]) -> bool:
    """Each word close; one short linking word may differ outright.

    "dictate a notepad" is "dictate in {name}": Whisper often swaps
    "in", "on", "to" and "a". That is allowed once, and only next to a
    long word that matched exactly, so "go a" never passes for "go to".
    """

    if len(heard) != len(template):
        return False
    swapped = 0
    anchored = False
    for h, w in zip(heard, template):
        if h == w:
            anchored = anchored or len(w) >= 4
            continue
        if len(w) <= 2 and len(h) <= 2:
            swapped += 1
            continue
        if len(w) < 4 or similarity(h, w) < WORD_SIMILARITY:
            return False
    return swapped == 0 or (swapped == 1 and anchored)


def _accepts(command: Any):
    return getattr(command, "accepts", None)


def fill_slots(value, slots: Dict[str, str]):
    """Substitute ``{slot}`` placeholders in an action value (recursively)."""

    if isinstance(value, str):
        return _SLOT.sub(lambda m: slots.get(m.group(1), m.group(0)), value)
    if isinstance(value, dict):
        return {k: fill_slots(v, slots) for k, v in value.items()}
    if isinstance(value, list):
        return [fill_slots(v, slots) for v in value]
    return value


def command_actions(command: Any, slots: Dict[str, str]) -> List[Any]:
    """``command``'s actions with the slots filled in.

    An action that only types a slot that wasn't said is left out: "start
    dictation" on its own turns dictation on and types nothing, while
    "start dictation hello" also types "hello".
    """

    out = []
    for action in command.actions:
        filled = fill_slots(action, slots)
        if isinstance(filled, dict) and _SLOT.fullmatch(str(filled.get("text", ""))):
            if filled.get("type") == "type_text":
                continue
            # Other actions just go without the text ("let's talk").
            filled = {k: v for k, v in filled.items() if k != "text"}
        out.append(filled)
    return out


_TOKEN = re.compile(r"\S+")


def raw_tail(raw: str, words: str) -> Optional[str]:
    """The end of ``raw`` that reads as ``words``, as Whisper wrote it.

    Slots are normalized (lowercase, no accents or punctuation), which is
    right for matching but wrong for typing: "Computer, type Hola, ¿cómo
    estás?" should type "Hola, ¿cómo estás?", not "hola como estas".
    ``None`` when the words don't line up with whole tokens of ``raw``.
    """

    want = normalize(words).split()
    if not want:
        return None
    count = 0
    for token in reversed(list(_TOKEN.finditer(raw))):
        count += len(normalize(token.group()).split())
        if count == len(want):
            tail = raw[token.start() :]
            if normalize(tail).split() != want:
                return None
            return tail.lstrip(" ,:;") or None
        if count > len(want):
            return None
    return None
