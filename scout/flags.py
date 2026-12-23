"""Find the flags (warnings) in a description. Pure: no files, no clock.

The text checked is the description exactly as it will be written (`render.description_markdown`).
Patterns and word lists come from the `parse` section of `config.json` (`ParseConfig`).
Flags only mark text; nothing here changes or removes it.
"""

import re
from typing import Literal, NamedTuple

from scout.config import ParseConfig

MAX_GUARD_HITS = 5
CONTEXT = 40  # characters of context on each side of a match
MAX_EXCERPT = 120
MIN_GERMAN_WORDS = 50
# Markdown symbols left out of a quote (the description keeps them).
HEADING = re.compile(r"^[ \t]*(#+)(?=[ \t]|$)", re.MULTILINE)
LIST_MARKER = re.compile(r"^[ \t]*(-|\d+\.)(?=[ \t])", re.MULTILINE)
LINK = re.compile(r"\[[^\[\]\n]*\]\([^()\s]*\)")
EMPHASIS = re.compile(r"[*_]+")
LETTER_OR_DIGIT = re.compile(r"[^\W_]")
GERMAN_WORD = re.compile(r"[a-zäöüß]+")

HitKind = Literal["guard", "hidden-characters", "asks-for-german", "german-description"]


class FlagHit(NamedTuple):
    kind: HitKind
    excerpt: str | None = None  # guard, asks-for-german: the text around the match
    count: int | None = None  # hidden-characters: how many


def _window(text: str, start: int, end: int) -> tuple[int, int]:
    """`[start - 40, end + 40)`, moved so it starts and ends on whole words (runs of non-space).

    A word the window cuts is dropped; if that word reaches into the match, it is taken whole.
    """
    ws, we = max(start - CONTEXT, 0), min(end + CONTEXT, len(text))
    if 0 < ws < len(text) and not text[ws - 1].isspace() and not text[ws].isspace():
        i = ws
        while i < start and not text[i].isspace():
            i += 1
        if i < start or i == len(text) or text[i].isspace():
            ws = i  # the cut word ends before the match: drop it
        else:
            while ws > 0 and not text[ws - 1].isspace():
                ws -= 1
    if ws < we < len(text) and not text[we - 1].isspace() and not text[we].isspace():
        i = we
        while i > end and not text[i - 1].isspace():
            i -= 1
        if i > end or i == 0 or text[i - 1].isspace():
            we = i
        else:
            while we < len(text) and not text[we].isspace():
                we += 1
    return ws, we


def _markdown_symbols(text: str, ws: int, we: int) -> set[int]:
    """Positions in `[ws, we)` of Markdown symbols: emphasis, `#` runs and list markers at a line
    start, and links' `[` and `](…)`. Read on whole lines, so a line start is a real one."""
    ls = text.rfind("\n", 0, ws) + 1
    le = text.find("\n", we)
    le = len(text) if le < 0 else le
    spans: list[tuple[int, int]] = []
    for pattern in (HEADING, LIST_MARKER):
        spans += [m.span(1) for m in pattern.finditer(text, ls, le)]
    for m in LINK.finditer(text, ls, le):
        spans += [(m.start(), m.start() + 1), (text.index("](", m.start()), m.end())]
    for m in EMPHASIS.finditer(text, ls, le):
        before = text[m.start() - 1] if m.start() else " "
        after = text[m.end()] if m.end() < len(text) else " "
        opens = not after.isspace() and not LETTER_OR_DIGIT.match(before)
        closes = not before.isspace() and not LETTER_OR_DIGIT.match(after)
        if opens or closes:  # `Entwickler*innen`, `snake_case` and ` * ` aren't emphasis
            spans.append(m.span())
    return {i for s, e in spans for i in range(max(s, ws), min(e, we))}


def _has_text(text: str, a: int, b: int, backwards: bool) -> bool:
    """Is there a letter or digit in `text[a:b]` that isn't part of a Markdown symbol?

    Read line by line from the end nearest the quote, so it usually stops at the first line.
    """
    while a < b:
        if backwards:
            ls = max(text.rfind("\n", a, b) + 1, a)
            segment, b = (ls, b), ls - 1
        else:
            le = text.find("\n", a, b)
            le = b if le < 0 else le
            segment, a = (a, le), le + 1
        drop = _markdown_symbols(text, *segment)
        if any(m.start() not in drop for m in LETTER_OR_DIGIT.finditer(text, *segment)):
            return True
    return False


def excerpt(text: str, start: int, end: int) -> str:
    """The quote for a flag line: the match plus up to 40 characters either side.

    Starts and ends on whole words; Markdown symbols removed; whitespace collapsed; at most 120
    characters, cut at a word end; `…` where text was left out. The match is always in it whole
    (unless the match alone is longer than 120 characters).
    """
    ws, we = _window(text, start, end)
    drop = _markdown_symbols(text, ws, we)
    chars: list[list[str]] = []  # the words, as lists of characters
    spans: list[list[int]] = []  # [first, last] position of each word in `text`
    inside = False
    for i in range(ws, we):
        if i in drop:
            continue
        if text[i].isspace():
            inside = False
        elif inside:
            chars[-1].append(text[i])
            spans[-1][1] = i
        else:
            chars.append([text[i]])
            spans.append([i, i])
            inside = True
    if not chars:
        return ""
    words = ["".join(c) for c in chars]
    hit_end = max(end, start + 1)
    core = [n for n, (a, b) in enumerate(spans) if b >= start and a < hit_end]
    first, last = (core[0], core[-1]) if core else (0, len(words) - 1)
    lo, hi = 0, len(words)
    cut_lo = _has_text(text, 0, ws, backwards=True)
    cut_hi = _has_text(text, we, len(text), backwards=False)

    def size() -> int:
        return sum(len(w) + 1 for w in words[lo:hi]) - 1 + 2 * cut_lo + 2 * cut_hi

    while size() > MAX_EXCERPT and hi - 1 > last:  # right context first, then left
        hi, cut_hi = hi - 1, True
    while size() > MAX_EXCERPT and lo < first:
        lo, cut_lo = lo + 1, True
    while size() > MAX_EXCERPT and hi - lo > 1:  # the match alone is too long
        hi, cut_hi = hi - 1, True
    quote = " ".join(words[lo:hi])
    if size() > MAX_EXCERPT:  # one word longer than the quote can hold
        cut_hi = True
        quote = quote[: MAX_EXCERPT - 2 - 2 * cut_lo]
    return ("… " if cut_lo else "") + quote + (" …" if cut_hi else "")


def _guard(text: str, cfg: ParseConfig) -> list[FlagHit]:
    spans = sorted(m.span() for pattern in cfg.guard for m in pattern.finditer(text) if m.end() > m.start())
    merged: list[list[int]] = []  # overlapping matches count once
    for start, end in spans:
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [FlagHit("guard", excerpt(text, s, e)) for s, e in merged[:MAX_GUARD_HITS]]


def _asks_for_german(text: str, cfg: ParseConfig) -> list[FlagHit]:
    first = None
    for pattern in cfg.asks_for_german:
        m = pattern.search(text)
        if m and (first is None or m.start() < first.start()):
            first = m
    return [FlagHit("asks-for-german", excerpt(text, *first.span()))] if first else []


def _german_description(text: str, cfg: ParseConfig) -> list[FlagHit]:
    words = GERMAN_WORD.findall(text.lower())
    if len(words) < MIN_GERMAN_WORDS:
        return []
    stopwords = set(cfg.german_stopwords)
    hits = sum(word in stopwords for word in words)
    return [FlagHit("german-description")] if hits / len(words) >= cfg.german_ratio else []


def find_flags(description_md: str, config: ParseConfig) -> list[FlagHit]:
    """Every flag the description raises, in the order of `FLAG_ORDER` in `scout/render.py`."""
    hits = _guard(description_md, config)
    hidden = len(config.hidden.findall(description_md))
    if hidden:
        hits.append(FlagHit("hidden-characters", count=hidden))
    hits += _asks_for_german(description_md, config)
    hits += _german_description(description_md, config)
    return hits
