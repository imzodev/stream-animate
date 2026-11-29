"""Spoken symbols in dictation: "cien símbolo por ciento" → "cien%".

A symbol's name is only replaced after a prefix word ("símbolo", "signo",
"symbol"), so the plain words "más", "punto" or "guion" in a sentence stay
words. A few English names that already say "sign" ("dollar sign") work
without the prefix.

Each symbol has a spacing rule: "/" glues to both neighbours
("ruta/usuarios"), "%" to the word before it ("50%"), "$" to the word after
it ("$50"), and "+" keeps spaces around it ("2 + 2").
"""

from __future__ import annotations

import re
import unicodedata
from typing import Dict, List, NamedTuple, Optional, Tuple

BOTH, LEFT, RIGHT, SPACED = "both", "left", "right", "spaced"

# Words that announce a symbol. "de" may follow: "símbolo de pesos".
PREFIXES = frozenset({"simbolo", "signo", "symbol"})
_OF = frozenset({"de", "del"})

# (symbol, spacing, names). Names are written folded: lowercase, no accents.
SYMBOLS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("/", BOTH, ("slash", "forward slash", "diagonal", "barra", "barra diagonal")),
    ("\\", BOTH, ("backslash", "back slash", "barra invertida", "diagonal invertida")),
    ("-", BOTH, ("hyphen", "dash", "minus", "guion", "menos")),
    ("_", BOTH, ("underscore", "guion bajo")),
    ("@", BOTH, ("at", "at sign", "arroba")),
    (".", BOTH, ("dot", "period", "punto")),
    ("~", BOTH, ("tilde", "virgulilla")),
    ("^", BOTH, ("caret", "circunflejo")),
    ("|", BOTH, ("pipe", "vertical bar", "barra vertical")),
    ("%", LEFT, ("percent", "percent sign", "por ciento", "porciento", "porcentaje")),
    (",", LEFT, ("comma", "coma")),
    (";", LEFT, ("semicolon", "punto y coma")),
    (":", LEFT, ("colon", "dos puntos")),
    ("!", LEFT, ("exclamation", "exclamation mark", "exclamation point",
                 "exclamacion", "cierra exclamacion")),
    ("?", LEFT, ("question mark", "interrogacion", "cierra interrogacion")),
    (")", LEFT, ("close paren", "close parenthesis", "right paren",
                 "cierra parentesis", "cerrar parentesis")),
    ("]", LEFT, ("close bracket", "cierra corchete", "cerrar corchete")),
    ("}", LEFT, ("close brace", "cierra llave", "cerrar llave")),
    ('"', LEFT, ("close quote", "cierra comillas", "cerrar comillas")),
    ("$", RIGHT, ("dollar", "dollars", "dollar sign", "peso", "pesos", "dolar",
                  "dolares")),
    ("#", RIGHT, ("hash", "hashtag", "hash sign", "number sign", "pound sign",
                  "numeral", "gato", "almohadilla")),
    ("(", RIGHT, ("open paren", "open parenthesis", "left paren",
                  "abre parentesis", "abrir parentesis")),
    ("[", RIGHT, ("open bracket", "abre corchete", "abrir corchete")),
    ("{", RIGHT, ("open brace", "abre llave", "abrir llave")),
    ('"', RIGHT, ("open quote", "abre comillas", "abrir comillas")),
    ("¿", RIGHT, ("abre interrogacion", "abrir interrogacion")),
    ("¡", RIGHT, ("abre exclamacion", "abrir exclamacion")),
    ("€", RIGHT, ("euro", "euros", "euro sign")),
    ("+", SPACED, ("plus", "plus sign", "mas")),
    ("=", SPACED, ("equals", "equal", "equals sign", "equal sign", "igual")),
    ("&", SPACED, ("ampersand", "and sign", "y comercial")),
    ("*", SPACED, ("asterisk", "star", "asterisco")),
    ("<", SPACED, ("less than", "menor que")),
    (">", SPACED, ("greater than", "mayor que")),
    ('"', SPACED, ("quote", "quotes", "comillas")),
)  # fmt: skip

# Names that need no prefix: they already say what they are.
STANDALONE = frozenset(
    {
        "dollar sign",
        "percent sign",
        "at sign",
        "hash sign",
        "number sign",
        "pound sign",
        "equals sign",
        "equal sign",
        "plus sign",
        "euro sign",
    }
)

_GLUES_LEFT = (BOTH, LEFT)
_GLUES_RIGHT = (BOTH, RIGHT)

# name words -> (symbol, spacing)
_NAMES: Dict[Tuple[str, ...], Tuple[str, str]] = {
    tuple(name.split()): (symbol, spacing)
    for symbol, spacing, names in SYMBOLS
    for name in names
}
_MAX_NAME_WORDS = max(len(words) for words in _NAMES)
# A symbol Whisper already wrote after the prefix: "símbolo %". Not the
# punctuation Whisper adds on its own ("es un símbolo. Luego…").
_LITERAL: Dict[str, str] = {}
for _symbol, _spacing, _names in SYMBOLS:
    if _symbol not in ".,;:!?":
        _LITERAL.setdefault(_symbol, _spacing)
_LITERAL_AFTER = re.compile(r"[\s,]*(?:de\s+)?(\S)", re.IGNORECASE)

_WORD = re.compile(r"\w+")
# Punctuation Whisper puts around a spoken symbol name ("Juan, símbolo
# arroba."); dropped where the symbol glues.
_PAUSE_BEFORE = re.compile(r"[\s,.;:]+$")
_PAUSE_AFTER = re.compile(r"^[\s,.;:]+")


class SpokenText(NamedTuple):
    text: str
    # The text starts with a symbol that glues to what was typed before.
    glue_left: bool = False
    # The text ends with a symbol that glues to what is typed next.
    glue_right: bool = False
    changed: bool = False


def fold(word: str) -> str:
    """Lowercase without accents ("Símbolo" → "simbolo")."""

    decomposed = unicodedata.normalize("NFKD", word.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


class _Hit(NamedTuple):
    start: int  # character span in the text
    end: int
    symbol: str
    spacing: str
    next_token: int  # index of the first token after the hit


def _name_at(folded: List[str], i: int) -> Optional[Tuple[int, Tuple[str, str]]]:
    """Longest symbol name starting at token ``i``: (word count, symbol)."""

    for n in range(min(_MAX_NAME_WORDS, len(folded) - i), 0, -1):
        found = _NAMES.get(tuple(folded[i : i + n]))
        if found is not None:
            return n, found
    return None


def _find(text: str, tokens: list, folded: List[str], i: int) -> Optional[_Hit]:
    """A spoken symbol starting at token ``i``, if there is one."""

    word = folded[i]
    if word in PREFIXES:
        j = i + 1
        candidates = [j]
        if j < len(folded) and folded[j] in _OF:
            candidates.insert(0, j + 1)  # "símbolo de pesos"
        for k in candidates:
            if k >= len(folded):
                continue
            # The name must follow the prefix directly (only spaces or a
            # comma between), not a few sentences later.
            gap = text[tokens[k - 1].end() : tokens[k].start()]
            if gap.strip(" ,"):
                continue
            named = _name_at(folded, k)
            if named is not None:
                n, (symbol, spacing) = named
                return _Hit(
                    tokens[i].start(), tokens[k + n - 1].end(), symbol, spacing, k + n
                )
        # Whisper may have written the symbol itself: "símbolo %".
        m = _LITERAL_AFTER.match(text, tokens[i].end())
        if m and m.group(1) in _LITERAL:
            end = m.end()
            nxt = next(
                (t for t, tok in enumerate(tokens) if tok.start() >= end), len(tokens)
            )
            return _Hit(tokens[i].start(), end, m.group(1), _LITERAL[m.group(1)], nxt)
        return None
    named = _name_at(folded, i)
    if named is not None:
        n, (symbol, spacing) = named
        if " ".join(folded[i : i + n]) in STANDALONE:
            return _Hit(
                tokens[i].start(), tokens[i + n - 1].end(), symbol, spacing, i + n
            )
    return None


def apply_symbols(text: str) -> SpokenText:
    """Replace spoken symbol names in ``text`` with the symbols."""

    if not text:
        return SpokenText(text)
    tokens = list(_WORD.finditer(text))
    folded = [fold(t.group()) for t in tokens]
    hits: List[_Hit] = []
    i = 0
    while i < len(tokens):
        hit = _find(text, tokens, folded, i)
        if hit is None:
            i += 1
            continue
        hits.append(hit)
        i = max(hit.next_token, i + 1)
    if not hits:
        return SpokenText(text)

    out = ""
    cursor = 0
    glue_next = False  # the previous symbol glues to what follows
    glue_left = False
    for n, hit in enumerate(hits):
        before = text[cursor : hit.start]
        if glue_next:
            before = _PAUSE_AFTER.sub("", before)
        if hit.spacing in _GLUES_LEFT:
            before = _PAUSE_BEFORE.sub("", before)
            if not out and not before:
                glue_left = True
        else:
            before = _PAUSE_BEFORE.sub("", before)
            if (out or before) and not glue_next:
                before += " "
        out += before + hit.symbol
        cursor = hit.end
        glue_next = hit.spacing in _GLUES_RIGHT
    rest = text[cursor:]
    glue_right = False
    if glue_next:
        rest = _PAUSE_AFTER.sub("", rest)
        if not rest.strip():
            rest = ""
            glue_right = True
    elif hits[-1].spacing == SPACED and rest and not rest[0].isspace():
        if rest.strip(" ,.;:"):
            rest = " " + _PAUSE_AFTER.sub("", rest)
    out += rest
    return SpokenText(out, glue_left=glue_left, glue_right=glue_right, changed=True)


def symbol_table() -> List[Tuple[str, Tuple[str, ...]]]:
    """(symbol, names) for the guide, one row per symbol."""

    rows: Dict[str, List[str]] = {}
    for symbol, _spacing, names in SYMBOLS:
        rows.setdefault(symbol, []).extend(names)
    return [(symbol, tuple(names)) for symbol, names in rows.items()]
