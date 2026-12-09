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

from . import figureboard

# Fonts and sizes offered by the toolbar. They are stored as CSS classes
# (ql-font-arial, ql-size-14pt). KEEP IN SYNC with static/js/richtext.js and
# static/css/eln.css. "small/large/huge" are kept so older entries still work.
FONTS = ["serif", "monospace", "arial", "times-new-roman", "georgia", "verdana", "trebuchet-ms", "courier-new"]
SIZES = ["8pt", "9pt", "10pt", "11pt", "14pt", "16pt", "18pt", "20pt", "24pt", "28pt", "36pt",
         "small", "large", "huge"]

ALLOWED_TAGS = {
    "p", "br", "strong", "b", "em", "i", "u", "s", "span", "ol", "ul", "li", "blockquote",
    "h1", "h2", "h3", "sub", "sup", "a", "img",
    # Tables (quill-table-better plugin): header rows, merged cells, column widths.
    "table", "colgroup", "col", "thead", "tbody", "tr", "td", "th",
}
CELL_ATTRIBUTES = {"data-row", "colspan", "rowspan", "width", "height"}
# "class" and "style" are not listed here: nh3 checks them separately
# (ALLOWED_CLASSES, ALLOWED_STYLES).
ALLOWED_ATTRIBUTES = {
    "*": {"style"},
    "li": {"data-list"},  # ordered, bullet, checked, unchecked
    "p": {"data-cell"},  # which cell a paragraph belongs to (several lines per cell)
    "a": {"href", "target"},
    "img": {"src", "alt", "width", "height"},  # src is checked in _filter_attribute
    "table": {"border", "cellspacing"},
    "col": {"width"},
    "tr": {"data-row"},
    "td": CELL_ATTRIBUTES,
    "th": CELL_ATTRIBUTES,
}
# Quill expresses fonts, sizes, alignment, indentation and direction with CSS classes.
QUILL_CLASSES = {
    *{f"ql-font-{f}" for f in FONTS},
    *{f"ql-size-{s}" for s in SIZES},
    "ql-align-center", "ql-align-right", "ql-align-justify",
    *{f"ql-indent-{n}" for n in range(1, 9)},
    "ql-direction-rtl",
    "ql-ui",  # empty <span> where Quill's CSS draws list numbers and bullets
    "ql-table-better", "ql-table-block",  # table and paragraphs inside cells
}
# Image positions chosen in the editor (static/js/image-resize.js).
IMAGE_POSITION_CLASSES = {"img-align-center", "img-align-right", "img-wrap-left", "img-wrap-right"}
ALLOWED_CLASSES = {tag: QUILL_CLASSES for tag in ALLOWED_TAGS}
ALLOWED_CLASSES["img"] = QUILL_CLASSES | IMAGE_POSITION_CLASSES
# Text and highlight colours, line spacing, plus the table and cell properties.
# No "background" shorthand: it could load an external image with url().
ALLOWED_STYLES = {
    "color", "background-color", "line-height",
    "width", "height", "padding", "text-align", "vertical-align",
    "border", "border-color", "border-style", "border-width",
    "margin", "margin-left", "margin-right", "float",
}
# Images may only come from this ELN's own protected file view, e.g.
# /12/files/34/?inline=1 . An image from another website could track readers.
IMAGE_SRC_RE = re.compile(r"^/\d+/files/\d+/\?inline=1$")
LINK_SCHEMES = {"http", "https", "mailto"}
BOARD_TOKEN = "\ue000FB"  # private-use character: cannot come from normal typing
BOARD_TOKEN_RE = re.compile(r"(?:<p>)?\ue000FB(\d+)\ue000FB(?:</p>)?")
# Image size chosen in the editor: a percentage of the text width ("50%"),
# or pixels ("320") for images sized by older versions or pasted content.
IMAGE_WIDTH_RE = re.compile(r"^(?:(?:100|[1-9]\d?)%|[1-9]\d{0,3})$")

# The plugin keeps table settings in a <temporary> element inside <table>.
# It is not valid HTML (the cleaner would move it out of the table) and the
# same settings are also on <table>, so it is removed before cleaning.
TEMPORARY_RE = re.compile(r"<temporary\b[^>]*>.*?</temporary>", re.S | re.I)


def _filter_attribute(tag, attribute, value):
    """Extra checks on some attribute values (nh3 calls this for every attribute)."""
    if tag == "img" and attribute == "src":
        return value if IMAGE_SRC_RE.match(value) else None
    if tag == "img" and attribute in ("width", "height"):
        return value if IMAGE_WIDTH_RE.match(value) and not (attribute == "height" and "%" in value) else None
    if tag == "a" and attribute == "target":
        return "_blank" if value == "_blank" else None
    return value


def looks_like_html(text):
    return bool(re.match(r"\s*<(p|ol|ul|blockquote|br|table|h1|h2|h3)[\s>/]", text or "")
                or re.match(r'\s*<div class="figure-board"', text or ""))


def sanitize(value):
    """Return safe HTML. Plain text (older entries) is converted to paragraphs."""
    value = value or ""
    if not looks_like_html(value):
        paragraphs = [html.escape(line) or "<br>" for line in value.split("\n")]
        value = "".join(f"<p>{p}</p>" for p in paragraphs)
    value = TEMPORARY_RE.sub("", value)
    # Figure boards are not cleaned as HTML: their JSON is checked and the board
    # is drawn again by figureboard.render() (see figureboard.py). They are set
    # aside here and put back after nh3 has cleaned the rest.
    boards = []

    def set_aside(piece):
        kind, content = piece
        if kind == "html":
            return content
        boards.append(content)
        return f"<p>{BOARD_TOKEN}{len(boards) - 1}{BOARD_TOKEN}</p>"

    value = "".join(set_aside(piece) for piece in figureboard.split(value))
    cleaned = nh3.clean(
        value,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        allowed_classes=ALLOWED_CLASSES,
        filter_style_properties=ALLOWED_STYLES,
        attribute_filter=_filter_attribute,
        url_schemes=LINK_SCHEMES,
        link_rel="noopener noreferrer",  # a linked page cannot control the ELN tab
    )
    # An image whose src was refused is useless: drop it.
    cleaned = re.sub(r"<img(?![^>]*\bsrc=)[^>]*>", "", cleaned)
    return BOARD_TOKEN_RE.sub(lambda m: figureboard.render(boards[int(m.group(1))]), cleaned)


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
            marker = {"ordered": f"{self.counters[indent]}.", "checked": "[x]", "unchecked": "[ ]"}.get(kind, "•")
            self.parts.append("\n" + "  " * indent + marker + " ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "p" and attrs.get("data-cell"):
            # A paragraph inside a table cell: lines of one cell are joined with " / ".
            if self.parts and not self.parts[-1].endswith((" | ", "\n")):
                self.parts.append(" / ")
        elif tag in ("p", "blockquote", "h1", "h2", "h3"):
            self.parts.append("\n")
        elif tag == "img":
            self.parts.append(f"[image: {attrs.get('alt') or 'image'}]")

    def handle_endtag(self, tag):
        if tag == "table":
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def to_text(value):
    if not looks_like_html(value or ""):
        return value or ""
    # A figure board becomes one line: "[figure: 2 images; labels: ...]".
    value = "".join(content if kind == "html" else f"<p>{html.escape(figureboard.to_text(content))}</p>"
                    for kind, content in figureboard.split(value))
    parser = _TextExtractor()
    parser.feed(value)
    text = "".join(parser.parts)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def is_empty(value):
    """True when there is no text, no image and no table."""
    return not to_text(value).strip() and not re.search(r"<(img|table)\b|figure-board", value or "")
