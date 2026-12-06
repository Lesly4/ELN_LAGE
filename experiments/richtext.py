"""Formatted (rich) text for notebook entries.

The browser editor (Quill) produces HTML. HTML typed by users is dangerous if
shown as-is: someone could insert <script> and run code in colleagues'
browsers (an "XSS" attack). So every HTML string is cleaned on the server with
nh3, keeping ONLY the tags, classes and styles the toolbar can produce.
"""

import html
import re
from html.parser import HTMLParser

import nh3

ALLOWED_TAGS = {
    "p", "br", "strong", "b", "em", "i", "u", "s", "span", "ol", "ul", "li", "blockquote",
    "table", "thead", "tbody", "tr", "td", "th",  # tables (Quill writes data-row on rows and cells)
}
# "class" is not listed here: nh3 checks classes separately (ALLOWED_CLASSES).
ALLOWED_ATTRIBUTES = {"*": {"style"}, "li": {"data-list"}, "tr": {"data-row"}, "td": {"data-row"}, "th": {"data-row"}}
# Quill expresses fonts, sizes, alignment and indentation with CSS classes.
QUILL_CLASSES = {
    "ql-font-serif", "ql-font-monospace",
    "ql-size-small", "ql-size-large", "ql-size-huge",
    "ql-align-center", "ql-align-right", "ql-align-justify",
    *{f"ql-indent-{n}" for n in range(1, 9)},
    "ql-ui",  # empty <span> where Quill's CSS draws list numbers and bullets
}
ALLOWED_CLASSES = {tag: QUILL_CLASSES for tag in ALLOWED_TAGS}
ALLOWED_STYLES = {"color", "background-color"}


def looks_like_html(text):
    return bool(re.match(r"\s*<(p|ol|ul|blockquote|br|table)[\s>/]", text or ""))


def sanitize(value):
    """Return safe HTML. Plain text (older entries) is converted to paragraphs."""
    value = value or ""
    if not looks_like_html(value):
        paragraphs = [html.escape(line) or "<br>" for line in value.split("\n")]
        value = "".join(f"<p>{p}</p>" for p in paragraphs)
    return nh3.clean(
        value,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        allowed_classes=ALLOWED_CLASSES,
        filter_style_properties=ALLOWED_STYLES,
        link_rel=None,
    )


class _TextExtractor(HTMLParser):
    """Turns the HTML back into readable plain text (for PDF, JSON, search)."""

    BLOCKS = {"p", "li", "blockquote", "br"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.counters = {}  # numbering per indentation level of the current list
        self.first_cell = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        # Tables become one line per row, cells separated by " | ".
        if tag == "table":
            self.parts.append("\n")
        elif tag == "tr":
            self.parts.append("\n")
            self.first_cell = True
        elif tag in ("td", "th"):
            if not self.first_cell:
                self.parts.append(" | ")
            self.first_cell = False
        elif tag in ("ol", "ul"):
            self.counters = {}
        elif tag == "li":
            # Quill 2 writes both kinds of list as <ol><li data-list="bullet|ordered">
            kind = attrs.get("data-list") or ("ordered" if tag == "ol" else "bullet")
            indent = 0
            m = re.search(r"ql-indent-(\d)", attrs.get("class") or "")
            if m:
                indent = int(m.group(1))
            self.counters[indent] = self.counters.get(indent, 0) + 1
            for deeper in [k for k in self.counters if k > indent]:
                del self.counters[deeper]  # a sub-list starts again at 1
            marker = f"{self.counters[indent]}." if kind == "ordered" else "•"
            self.parts.append("\n" + "  " * indent + marker + " ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in ("p", "blockquote"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "table":
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def to_text(value):
    if not looks_like_html(value or ""):
        return value or ""
    parser = _TextExtractor()
    parser.feed(value)
    text = "".join(parser.parts)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def is_empty(value):
    return not to_text(value).strip()
