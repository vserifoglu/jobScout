"""HTML -> Markdown for job descriptions. Standard library only.

Text is kept word for word: only HTML whitespace is collapsed, entities are decoded, invisible
characters stay.

Open lists and tables sit on one stack (`ul`/`ol`, `li`, `table`, `tr`, `cell`). "Inside an item
or cell" is read off that stack, and a closing tag pops everything still open above its match, so
omitted, stray or mis-nested tags leave nothing behind once the enclosing list or table closes.
`where` keeps the stack positions of each kind, so no tag walks the stack: hostile nesting stays
linear.
"""

import re
from html.parser import HTMLParser

BLOCKS = {"p", "div", "section", "article", "header", "footer", "blockquote", "table", "dt", "dd"}
HEADINGS = {"h1": "### ", "h2": "### ", "h3": "#### ", "h4": "##### ", "h5": "###### ", "h6": "###### "}
DROPPED = {"script", "style", "template", "noscript"}
MARKS = {"strong": "**", "b": "**", "em": "*", "i": "*", "a": "["}
MAX_INDENT = 20  # list levels indented at most; deeper (hostile) nesting would make output quadratic
HTML_SPACE = re.compile(r"[ \t\n\r\f]+")
WORD_CHAR = re.compile(r"\w")
LETTER_OR_DIGIT = re.compile(r"[^\W_]")

# Pieces of `out`: strings are text; BLOCK, HARD (br), SOFT (line end), SEP (cell separator);
# ("prefix", text) starts a bulleted or heading line; ("L", n) / ("R", n) open and close
# emphasis or link n, whose markers `resolve` keeps or drops.
BLOCK, HARD, SOFT, SEP = ("block",), ("hard",), ("soft",), ("sep",)


def _quote_href(href: str) -> str:
    """Percent-encode every whitespace character (so no line break gets out), `(`, `)` and `\\`."""
    return re.sub(r"[\s()\\]", lambda m: "".join(f"%{b:02X}" for b in m.group().encode()), href)


class _Converter(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list = []
        self.skip = 0
        self.heading: int | None = None  # stack depth when the open heading started
        self.stack: list[list] = []  # [kind, n]: n counts items (ul/ol) or cells (tr)
        self.where: dict[str, list[int]] = {k: [] for k in ("ul", "ol", "li", "table", "tr", "cell")}
        self.marks: list[tuple[str, int]] = []  # open (tag, pair number)
        self.pairs: list[list] = []  # pair number -> [marker, href, index of L, index of R]

    def inline(self) -> bool:
        """Inside a list item or table cell, where blocks become a space."""
        return bool(self.where["li"] or self.where["cell"])

    def push(self, kind: str) -> None:
        self.where[kind].append(len(self.stack))
        self.stack.append([kind, 0])

    def find(self, kinds: tuple, stop: tuple = ()) -> int | None:
        """Position of the innermost open `kinds`, unless a `stop` is open inside it."""
        i = max((self.where[k][-1] for k in kinds if self.where[k]), default=None)
        s = max((self.where[k][-1] for k in stop if self.where[k]), default=-1)
        return i if i is not None and i > s else None

    def pop_to(self, i: int) -> None:
        """Close stack[i] and everything opened after it."""
        closed = {kind for kind, _ in self.stack[i:]}  # each entry is popped once: linear overall
        del self.stack[i:]
        for kind in closed:
            positions = self.where[kind]
            while positions and positions[-1] >= i:
                positions.pop()
        if self.heading is not None and self.heading > i:
            self.heading = None  # a heading left open in a closed item or cell ends with it
        self.out.append(SOFT if closed & {"li", "tr", "ul", "ol"} else " ")

    def close_to(self, kinds: tuple, stop: tuple = ()) -> bool:
        i = self.find(kinds, stop)
        if i is not None:
            self.pop_to(i)
        else:
            self.out.append(" ")  # stray closing tag: still a word boundary
        return i is not None

    def block(self) -> None:
        self.out.append(" " if self.inline() else BLOCK)

    def start_item(self) -> None:
        if self.stack and self.stack[-1][0] == "li":
            self.pop_to(len(self.stack) - 1)
        depth = min(max(len(self.where["ul"]) + len(self.where["ol"]) - 1, 0), MAX_INDENT)
        bullet = "- "
        if self.stack and self.stack[-1][0] in ("ul", "ol"):  # else a stray li: bullet, no state
            self.stack[-1][1] += 1
            if self.stack[-1][0] == "ol":
                bullet = f"{self.stack[-1][1]}. "
            self.push("li")
        self.out += [SOFT, ("prefix", "  " * depth + bullet)]

    def start_row(self, cell: bool) -> None:
        i = self.find(("tr", "table") if cell else ("table",))
        if i is None:  # row or cell outside any table: only a word boundary
            self.out.append(" ")
            return
        if i + 1 < len(self.stack):
            self.pop_to(i + 1)  # closes the open row or cell and whatever is in it
        if self.stack[-1][0] == "table":  # a cell with no open row implies one
            self.push("tr")
            self.out.append(SOFT)
        if cell:
            row = self.stack[-1]
            self.out.append(SEP if row[1] else " ")
            row[1] += 1
            self.push("cell")

    def handle_starttag(self, tag, attrs):
        self.skip += tag in DROPPED
        if self.skip:
            return
        if tag in HEADINGS:
            self.block()
            if not self.inline():
                self.out.append(("prefix", HEADINGS[tag]))
            self.heading = len(self.stack)
        elif tag in BLOCKS:
            self.block()
            if tag == "table":
                self.push("table")
        elif tag == "br":
            self.out.append(HARD)
        elif tag == "hr":
            self.out += [" "] if self.inline() else [BLOCK, "---", BLOCK]
        elif tag in ("ul", "ol"):
            self.out.append(SOFT if self.inline() else BLOCK)
            self.push(tag)
        elif tag == "li":
            self.start_item()
        elif tag in ("tr", "td", "th"):
            self.start_row(cell=tag != "tr")
        elif tag in MARKS and not (self.heading is not None and tag != "a"):
            if any(MARKS[t] == MARKS[tag] for t, _ in self.marks):
                return  # the same marker is already open: no nested markers
            href = (dict(attrs).get("href") or "").strip() if tag == "a" else ""
            self.marks.append((tag, len(self.pairs)))
            self.pairs.append([MARKS[tag], href, len(self.out), None])
            self.out.append(("L", len(self.pairs) - 1))

    def handle_startendtag(self, tag, attrs):
        # `<br/>` is one br and `<p/>` opens a p, as in a browser; dropped tags open and close.
        self.handle_starttag(tag, attrs)
        if tag in DROPPED:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in DROPPED:
            self.skip = max(self.skip - 1, 0)
        if self.skip or tag in DROPPED:
            return
        if tag in HEADINGS:
            self.heading = None
            self.block()
        elif tag in BLOCKS:
            if tag == "table":
                self.close_to(("table",))
            self.block()
        elif tag in ("ul", "ol"):
            if self.close_to((tag,)):
                self.out.append(SOFT if self.inline() else BLOCK)
        elif tag == "li":
            self.close_to(("li",), stop=("ul", "ol", "table"))
        elif tag in ("tr", "td", "th"):
            self.close_to(("tr",) if tag == "tr" else ("cell",), stop=("table",))
        elif tag in ("br", "hr"):
            self.out.append(HARD if tag == "br" else " ")
        elif tag in MARKS:
            for i in range(len(self.marks) - 1, -1, -1):
                if self.marks[i][0] == tag:
                    n = self.marks.pop(i)[1]
                    self.pairs[n][3] = len(self.out)
                    self.out.append(("R", n))
                    break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(HTML_SPACE.sub(" ", data))

    def glued(self, i: int, step: int) -> bool:
        """Is the text next to out[i] (in direction `step`, same line) a word character?"""
        i += step
        while 0 <= i < len(self.out):  # walks indices: no copy of `out` per pair
            piece = self.out[i]
            if isinstance(piece, str):
                if piece:
                    return bool(WORD_CHAR.match(piece[0] if step > 0 else piece[-1]))
            elif piece[0] not in ("L", "R"):
                return False
            i += step
        return False

    def resolve(self) -> dict[int, tuple[str, str]]:
        """Markers for each emphasis or link kept; the others leave only their text."""
        keep = {}
        for n, (marker, href, a, b) in enumerate(self.pairs):
            if b is None:
                continue  # never closed
            inner = self.out[a + 1 : b]  # at most 3 pairs are open at once: linear overall
            if any(type(p) is tuple and p[0] not in ("L", "R") for p in inner):
                continue  # spans a line break
            text = "".join(p for p in inner if type(p) is str)
            if marker == "[" and not text.strip():
                continue  # empty
            if marker != "[" and not LETTER_OR_DIGIT.search(text):
                continue  # bold or italic with no letter or digit: nothing to mark
            # Bold and italic put any whitespace at their ends outside the markers; links only " ".
            space = str.isspace if marker != "[" else " ".__eq__
            if (not space(text[0]) and self.glued(a, -1)) or (not space(text[-1]) and self.glued(b, 1)):
                continue  # mid-word: markers would split the word
            if marker != "[":
                keep[n] = (marker, marker)
            elif href and text.strip() != href:
                keep[n] = ("[", f"]({_quote_href(href)})")
        return keep

    def render(self) -> str:
        keep = self.resolve()
        lines: list[str] = []
        cur: list[str] = []  # the current line in fragments, so splicing a marker in copies little
        prefix, pending, solid = "", "", False  # solid: cur has more than whitespace
        pending_emphasis = False  # pending holds a bold or italic marker: skip any whitespace

        def add(text: str) -> None:
            nonlocal solid
            if text:
                cur.append(text)
                solid = solid or not text.isspace()

        def cut_spaces(chars: str | None = " ") -> str:
            """Remove the current line's trailing spaces (`None`: any whitespace) and return them."""
            spaces = ""
            while cur:
                body = cur[-1].rstrip(chars)
                spaces = cur[-1][len(body) :] + spaces
                if body:
                    cur[-1] = body
                    break
                cur.pop()
            return spaces

        def end_line(force: bool = False) -> None:
            nonlocal prefix, solid
            text = "".join(cur).rstrip()  # rstrip() also takes U+00A0, so &nbsp;-only lines go
            if text or force:
                lines.append(prefix + text if text else "")
            cur.clear()
            prefix, solid = "", False

        for piece in self.out:
            if type(piece) is str:
                if piece[:1] == " " and (not cur or cur[-1][-1] == " "):
                    piece = piece.lstrip(" ")
                body = piece.lstrip(None if pending_emphasis else " ")
                if pending and body:  # opening markers go before the first non-space
                    k = len(piece) - len(body)
                    piece, pending, pending_emphasis = piece[:k] + pending + piece[k:], "", False
                if piece:
                    cur.append(piece)
                    solid = solid or not piece.isspace()
            elif piece[0] in ("L", "R") and piece[1] in keep:
                emphasis = keep[piece[1]][0] != "["
                if piece[0] == "L":
                    pending += keep[piece[1]][0]
                    pending_emphasis = pending_emphasis or emphasis
                else:  # closing markers go before trailing spaces (bold, italic: any whitespace)
                    spaces = cut_spaces(None if emphasis else " ")
                    add(keep[piece[1]][1])
                    add(spaces)
            elif piece is BLOCK:
                end_line()
                if lines and lines[-1]:
                    lines.append("")
            elif piece is HARD:
                if solid or not prefix:  # a br right after a bullet doesn't lose it
                    end_line(force=True)
            elif piece is SOFT:
                end_line()
            elif piece is SEP:
                cut_spaces()
                add(" | " if cur else "| ")
            elif piece[0] == "prefix":
                end_line()
                prefix = piece[1]
        end_line()
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")


def html_to_markdown(html: str) -> str:
    """Convert a job description's HTML to Markdown without changing a word."""
    converter = _Converter()
    converter.feed(html)
    converter.close()
    return converter.render()
