import glob
import random
import re
import time
from html.parser import HTMLParser
from pathlib import Path

import pytest

from conftest import FIXTURES, load_fixture
from scout.check import check_output, markdown_words, source_words
from scout.htmlmd import html_to_markdown as md

WORD = re.compile(r"\w*[^\W\d_]\w*")  # the words the output check compares
DROPPED = {"script", "style", "template", "noscript"}
# Tags that separate words, as in a browser; all other tags (b, a, span, ...) don't.
BREAKS = {"p", "div", "section", "article", "header", "footer", "blockquote", "table", "br", "hr"}
BREAKS |= {"h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "tr", "td", "th", "dt", "dd"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in DROPPED
        self.handle_data(" " if tag in BREAKS else "")

    def handle_endtag(self, tag):
        if tag in DROPPED:
            self.skip = max(self.skip - 1, 0)
        self.handle_data(" " if tag in BREAKS else "")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_words(html: str, word=WORD) -> list[str]:
    parser = _Text()
    parser.feed(html)
    parser.close()
    return word.findall("".join(parser.parts))


def md_words(text: str, word=WORD) -> list[str]:
    return word.findall(re.sub(r"\]\([^)]*\)", "", text))


def assert_clean(out: str) -> None:
    assert "\r" not in out and "\n\n\n" not in out and out == out.strip("\n")
    assert all(line == line.rstrip() for line in out.split("\n"))


# --- one case per rule ---


def test_whitespace_and_entities():
    assert md("<p>  a \n\t b &amp; c&nbsp;d </p>") == "a b & c\xa0d"


def test_zero_width_kept():
    assert md("<p>a​b</p>") == "a​b"


def test_blocks_separated_by_blank_line_and_empty_blocks_vanish():
    assert md("<div>a</div><p></p><section> </section><article>b</article>") == "a\n\nb"
    assert md("<header>a</header><footer>b</footer><blockquote>c</blockquote>") == "a\n\nb\n\nc"


@pytest.mark.parametrize(
    "tag,mark",
    [("h1", "###"), ("h2", "###"), ("h3", "####"), ("h4", "#####"), ("h5", "######"), ("h6", "######")],
)
def test_headings(tag, mark):
    assert md(f"<p>x</p><{tag}><strong>Hi</strong> <em>you</em></{tag}><p>y</p>") == f"x\n\n{mark} Hi you\n\ny"


def test_br_and_hr():
    assert md("a<br>b") == "a\nb"
    assert md("a<br/>b") == "a\nb"
    assert md("a<hr>b") == "a\n\n---\n\nb"


def test_lists():
    assert md("<p>x</p><ul><li>a</li><li>b</li></ul><p>y</p>") == "x\n\n- a\n- b\n\ny"
    assert md("<ol><li>a</li><li>b</li></ol>") == "1. a\n2. b"
    assert md("<ul><li>a<ul><li>b<ol><li>c</li></ol></li></ul></li><li>d</li></ul>") == "- a\n  - b\n    1. c\n- d"
    assert md("<ul><li><p>one</p><div>two</div></li></ul>") == "- one two"
    assert md("text<ul><li>a</li></ul>more") == "text\n\n- a\n\nmore"


def test_inline_emphasis():
    assert md("<p>x<b> Hi </b>y</p>") == "x **Hi** y"
    assert md("<p><strong>a</strong> <i>b</i> <em>c</em></p>") == "**a** *b* *c*"
    assert md("<p>a<b> </b>b<i></i>c</p>") == "a bc"


def test_emphasis_inside_a_word_adds_no_markers():
    # Markers there would split the word in two (rule 5 counts words).
    assert md("<p>Java<b>Script</b> and <i>x</i>y</p>") == "JavaScript and xy"


# --- whitespace at the ends of bold and italic, marks without letters, dt and dd ---


@pytest.mark.parametrize("html,want", [
    ("<strong>A </strong>b", "**A** b"),
    ("<p><strong>ABOUT OUR COMPANY&nbsp;</strong></p><p>We</p>", "**ABOUT OUR COMPANY**\n\nWe"),
    ("<strong>ABOUT&nbsp;</strong>us", "**ABOUT**\xa0us"),
    ("x<em>&nbsp;y</em>", "x\xa0*y*"),
    ("a <b> bold </b> c", "a  **bold**  c"),
    ("<i>\xa0 two words \xa0</i>", "\xa0 *two words*"),  # the line end drops the trailing ones
])
def test_whitespace_at_the_ends_of_a_mark_goes_outside(html, want):
    assert md(html) == want
    assert md_words(md(html)) == html_words(html)


@pytest.mark.parametrize("html,want", [
    ("<b> </b>x", "x"),
    ("<b>&nbsp;</b>x", "\xa0x"),
    ("<b>:</b> x", ": x"),
    ("<strong>–</strong> <em>*</em> y", "– * y"),
    ("<b>_</b> z", "_ z"),
    ("<b>1</b> <i>é</i>", "**1** *é*"),
])
def test_mark_without_letter_or_digit_gets_no_markers(html, want):
    assert md(html) == want


def test_link_whitespace_handling_is_unchanged():
    assert md('<a href="u">&nbsp;go&nbsp;</a>x') == "\xa0go\xa0x"
    assert md('<a href="u"> go </a>x') == "[go](u) x"


def test_dt_and_dd_are_blocks():
    html = "<dl><dt>Salary</dt><dd>50k</dd></dl>"
    assert md(html) == "Salary\n\n50k"
    assert source_words(("html", html)) == markdown_words(md(html)) == ["Salary", "50k"]
    html = "<dl><dt>Salary</dt><dd>50k</dd><dt>Location</dt><dd>Berlin</dd></dl><p>" + "Words here. " * 20 + "</p>"
    assert md(html).startswith("Salary\n\n50k\n\nLocation\n\nBerlin\n\nWords here.")
    page = (FIXTURES / "ashby-applied.expected.md").read_text(encoding="utf-8")
    head, _, _ = page.partition("\n\n## Description\n\n")
    assert check_output(head + "\n\n## Description\n\n" + md(html) + "\n", ("html", html)) == []
    # In a list item, blocks are a space: still two words.
    assert md("<ul><li><dl><dt>Salary</dt><dd>50k</dd></dl></li></ul>") == "- Salary 50k"


def test_links():
    assert md('<a href="https://x.io/a">site</a>') == "[site](https://x.io/a)"
    assert md('<a href="https://x.io">https://x.io</a>') == "https://x.io"
    assert md("<a>plain</a>") == "plain"
    assert md('<a href="mailto:a@b.de">mail us</a>') == "[mail us](mailto:a@b.de)"
    assert md('<a href="https://x.io/a b(1)">t</a>') == "[t](https://x.io/a%20b%281%29)"
    assert md('<a href="/apply"><strong>Apply</strong> now</a>') == "[**Apply** now](/apply)"


def test_href_whitespace_is_encoded():
    assert md('<a href="a\nb\tc\rd\fe f">t</a>') == "[t](a%0Ab%09c%0Dd%0Ce%20f)"
    assert md('<a href="u\\">t</a>') == "[t](u%5C)"


def test_tables():
    html = "<table><tr><th>Role</th><th>City</th></tr><tr><td> Dev </td><td><p>Bonn</p></td></tr></table>"
    assert md(html) == "Role | City\nDev | Bonn"
    assert md("<p>x</p><table><tr><td>a</td></tr></table><p>y</p>") == "x\n\na\n\ny"


def test_dropped_and_unknown():
    assert md("<script>ignore()</script><p>x</p>") == "x"
    assert md("<style>p{}</style><template><p>t</p></template><noscript>n</noscript>y") == "y"
    assert md("<custom-tag>kept <span>text</span></custom-tag>") == "kept text"


def test_output_clean_and_deterministic():
    html = "<p>a</p><br><br><br><p>b  </p>"
    out = md(html)
    assert out == "a\n\nb" and out == md(html)
    assert_clean(out)


def test_lines_right_stripped_including_nbsp():
    assert md("<p>a</p><p>&nbsp;</p><p>b&nbsp;</p>") == "a\n\nb"
    assert md("a<br>&nbsp;<br>&nbsp;<br>b") == "a\n\nb"
    assert md("<p>a</p><h2>&nbsp;</h2><ul><li>&nbsp;</li><li>b</li></ul>") == "a\n\n- b"


# --- omitted, stray and mis-nested tags (reviews 1 and 2) ---


@pytest.mark.parametrize(
    "html,expected",
    [
        ("<ul><li>a<li>b</ul><p>c</p><p>d</p>", "- a\n- b\n\nc\n\nd"),
        ("<table><tr><td>a<td>b</table><p>c</p><p>d</p>", "a | b\n\nc\n\nd"),
        ("<table><tr><td>a<tr><td>b</table><p>c</p>", "a\nb\n\nc"),
        ("<ul><li>a<ul><li>b</ul><li>c</ul><p>d</p><p>e</p>", "- a\n  - b\n- c\n\nd\n\ne"),
        ("<table><td>a</td><td>b</td></table><h2>Next</h2><p>x</p><p>y</p>", "a | b\n\n### Next\n\nx\n\ny"),
        ("<table><tbody><td>a</td><td>b</td></tbody></table><p>x</p><p>y</p>", "a | b\n\nx\n\ny"),
        ("<table><tr><td><ul><li>a<li>b</table><p>f</p><p>g</p>", "- a\n- b\n\nf\n\ng"),
        ("<ul><li>a<ol><li>b<li>c</ul><p>e</p><p>f</p>", "- a\n  1. b\n  2. c\n\ne\n\nf"),
        ("<td><li>a</td><p>x</p><p>y</p>", "- a\n\nx\n\ny"),
        ("<li><td>a</li><p>x</p><p>y</p>", "- a\n\nx\n\ny"),
        ("<td>a</td><td>b</td><p>x</p>", "a b\n\nx"),
        ("<tr><td>a</td></tr>b</ul></table></li><p>x</p><p>y</p>", "a b\n\nx\n\ny"),
        ("<ul><li><h3>T</li></ul><p><b>bold</b></p>", "- T\n\n**bold**"),
        ("<table><tr><td><h2>T</table><p><i>it</i></p>", "T\n\n*it*"),
    ],
)
def test_broken_nesting_never_sticks(html, expected):
    assert md(html) == expected


def test_fuzz_tag_soup():
    """Random tag soups: no exception, every word kept in order, clean lines, and once the
    enclosing table or list closes, later paragraphs are plain blocks again."""
    rng = random.Random(5)
    tags = sorted(BREAKS | DROPPED | {"b", "strong", "i", "em", "a", "span", "tbody", "thead"})
    texts = ["alpha", "Über", "naïve", "x1", "42", "a_b", " ", "  \n", "&nbsp;", "&amp;", "​", "*", "|"]
    hrefs = ["u", "a b", "x(y)", "p\nq", "t\tr\rs\ft", "w\x0bv z", "mailto:a@b.de", ""]
    for _ in range(1500):
        soup = []
        for _ in range(rng.randint(1, 30)):
            roll, tag = rng.random(), rng.choice(tags)
            if roll < 0.35:
                soup.append(rng.choice(texts))
            elif roll < 0.4:
                soup.append(f'<a href="{rng.choice(hrefs)}">')
            elif roll < 0.7:
                soup.append(f"<{tag}{'/' if rng.random() < 0.05 else ''}>")
            else:
                soup.append(f"</{tag}>")
        soup = "".join(soup)
        wrap = rng.choice(["table", "ul", "ol"])
        closers = "</script></style></template></noscript></table></ul></ol>" * (soup.count("<") + 1)
        html = f"<{wrap}>{soup}{closers}</{wrap}><p>x</p><p>y</p>"
        out = md(html)
        assert md_words(out) == html_words(html), html
        assert out == "x\n\ny" or out.endswith("\n\nx\n\ny"), html
        assert_clean(out)


@pytest.mark.parametrize(
    "unit,count",
    [
        ("<b>x</b> ", 200_000),
        ('<a href="https://x.io/a">x</a> ', 200_000),
        ("<ul><li>x", 20_000),  # never closed: 20,000 levels deep
        ("<table><tr><td>x", 20_000),
        ("<ul><tr>x", 20_000),  # a row with no table, under 20,000 open lists
    ],
)
def test_large_input_converts_in_linear_time(unit, count):
    """The server converts inside the /clip request; clips can be up to 8 MB. The bound is relative to
    the bare stdlib parser on the same input (here ~1.1-1.4 s for the 200,000-tag inputs, so a
    fixed 2 s can't hold): a quadratic step would be dozens of times slower than parsing."""
    html = unit * count
    start = time.perf_counter()
    bare = HTMLParser(convert_charrefs=True)
    bare.feed(html)
    bare.close()
    parse = time.perf_counter() - start
    start = time.perf_counter()
    out = md(html)
    assert time.perf_counter() - start < 4 * parse + 0.5
    assert md_words(out) == ["x"] * count


def test_deep_list_indent_is_capped():
    lines = md("<ul><li>x" * 30).split("\n")
    assert lines[0] == "- x" and lines[20] == " " * 40 + "- x" and lines[29] == " " * 40 + "- x"


# --- fixture descriptions ---


def descriptions(name: str) -> list[str]:
    clip = load_fixture(name).clip
    return [p["description"] for p in clip.job_postings if isinstance(p.get("description"), str)]


def test_ashby_applied():
    html = descriptions("ashby-applied")[0]
    out = md(html)
    assert out.startswith("### About Nimbulon\n\nNimbulon builds forecasting software")
    assert not re.search(r"</?[a-zA-Z]", out)
    assert md_words(out, re.compile(r"\w+")) == html_words(html, re.compile(r"\w+"))
    assert_clean(out)


REAL = sorted(Path(p).name[: -len("-v0.json")] for p in glob.glob(str(FIXTURES / "pages" / "*-v0.json")))


@pytest.mark.parametrize("name", REAL)
def test_real_fixtures_keep_words_in_order(name):
    for html in descriptions(f"pages/{name}"):
        out = md(html)
        assert md_words(out) == html_words(html)
        assert_clean(out)
