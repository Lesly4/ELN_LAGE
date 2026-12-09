"""Figure boards: a free-placement area inside an entry, like a small slide.

Inside a board, images, text labels and arrows can be placed anywhere. This
is impossible in the normal text flow (see GUIDE Step 27), but works in a box
with a FIXED shape (16:9, 4:3...): every position is stored as a fraction of
the board's width and height, so the layout is identical on any screen and
in the PDF.

Storage: the entry HTML contains

    <div class="figure-board" data-board="{...JSON...}" style="aspect-ratio: 16 / 9">
      ...items drawn with absolute positions...
    </div>

The JSON in data-board is the single source of truth. When an entry is saved,
sanitize() (richtext.py) does NOT trust the HTML of the board: it reads the
JSON, checks every value (numbers in range, only images of this ELN, only
known colours, text escaped) and draws the board again with render().
static/js/figure-board.js draws exactly the same HTML in the browser.
"""

import html
import json
import re

RATIOS = {"16:9": (16, 9), "4:3": (4, 3), "1:1": (1, 1), "3:4": (3, 4)}
COLORS = ["#000000", "#ffffff", "#d62828", "#1f6feb", "#2a9d55", "#f4a100"]
MAX_ITEMS = 60
MAX_TEXT = 500
# Images may only come from this ELN's own protected file view (same rule as in entries).
IMAGE_SRC_RE = re.compile(r"^/\d+/files/\d+/\?inline=1$")
BOARD_START_RE = re.compile(r"<div\b[^>]*\bdata-board=\"([^\"]*)\"[^>]*>", re.I)
DIV_TAG_RE = re.compile(r"<(/?)div\b[^>]*>", re.I)


def _num(value, low, high, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(default)
    if number != number:  # NaN
        return float(default)
    return float(round(min(high, max(low, number)), 4))


def clean(board):
    """Return a safe copy of a board (dict), or None if it is unusable."""
    if not isinstance(board, dict):
        return None
    ratio = board.get("ratio") if board.get("ratio") in RATIOS else "16:9"
    items = []
    for item in (board.get("items") or [])[:MAX_ITEMS]:
        if not isinstance(item, dict):
            continue
        kind = item.get("t")
        if kind == "img":
            src = str(item.get("src") or "")
            if not IMAGE_SRC_RE.match(src):
                continue
            items.append({"t": "img", "src": src,
                          "x": _num(item.get("x"), -0.5, 1, 0), "y": _num(item.get("y"), -0.5, 1, 0),
                          "w": _num(item.get("w"), 0.02, 1.5, 0.3), "h": _num(item.get("h"), 0.02, 1.5, 0.3)})
        elif kind == "text":
            text = str(item.get("text") or "")[:MAX_TEXT]
            if not text.strip():
                continue
            items.append({"t": "text", "text": text,
                          "x": _num(item.get("x"), -0.5, 1, 0), "y": _num(item.get("y"), -0.5, 1, 0),
                          "w": _num(item.get("w"), 0.03, 1.5, 0.3),
                          "size": _num(item.get("size"), 1, 12, 3),
                          "color": item.get("color") if item.get("color") in COLORS else COLORS[0],
                          "bg": bool(item.get("bg"))})
        elif kind == "arrow":
            items.append({"t": "arrow",
                          **{k: _num(item.get(k), 0, 1, 0.5) for k in ("x1", "y1", "x2", "y2")},
                          "width": _num(item.get("width"), 0.1, 2, 0.4),
                          "color": item.get("color") if item.get("color") in COLORS else COLORS[2]})
    # Size and place of the whole board in the entry (chosen like for images).
    width = _num(board.get("width"), 0.1, 1, 1)
    align = board.get("align") if board.get("align") in ("left", "center", "right") else "left"
    return {"v": 1, "ratio": ratio, "width": width, "align": align, "items": items}


def _pct(value):
    return f"{round(value * 100, 2):g}%"


def _arrow_svg(item, ratio):
    """One arrow, drawn in a 1000 x (1000 * h / w) coordinate system."""
    w, h = RATIOS[ratio]
    height = 1000 * h / w
    x1, y1, x2, y2 = item["x1"] * 1000, item["y1"] * height, item["x2"] * 1000, item["y2"] * height
    stroke = item["width"] * 10
    head = arrow_head(x1, y1, x2, y2, stroke)
    points = " ".join(f"{px:.1f},{py:.1f}" for px, py in head["points"])
    return (f'<svg class="fb-item fb-arrow" viewBox="0 0 1000 {height:g}" preserveAspectRatio="none" aria-hidden="true">'
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{head["x"]:.1f}" y2="{head["y"]:.1f}" stroke="{item["color"]}" '
            f'stroke-width="{stroke:g}" stroke-linecap="round"/>'
            f'<polygon points="{points}" fill="{item["color"]}"/></svg>')


def arrow_head(x1, y1, x2, y2, stroke):
    """Triangle at the end of an arrow (same maths as in figure-board.js)."""
    import math

    length = math.hypot(x2 - x1, y2 - y1) or 1
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    size = max(14, stroke * 3.5)
    half = size * 0.55
    bx, by = x2 - ux * size, y2 - uy * size
    return {"x": bx + ux * 1, "y": by + uy * 1,  # the line stops inside the head
            "points": [(x2, y2), (bx - uy * half, by + ux * half), (bx + uy * half, by - ux * half)]}


def _board_box(board):
    """Width and alignment of the board in the text (same rule as figure-board.js)."""
    style = f";width:{_pct(board['width'])}" if board["width"] < 1 else ""
    if board["align"] == "center":
        style += ";margin-left:auto;margin-right:auto"
    elif board["align"] == "right":
        style += ";margin-left:auto"
    return style


def render(board):
    """The HTML of a (cleaned) board. Shown in the notebook and loaded by the editor."""
    w, h = RATIOS[board["ratio"]]
    data = html.escape(json.dumps(board, separators=(",", ":")), quote=True)
    parts = [f'<div class="figure-board" contenteditable="false" data-board="{data}" '
             f'style="aspect-ratio: {w} / {h}{_board_box(board)}">']
    for item in board["items"]:
        if item["t"] == "img":
            parts.append(f'<img class="fb-item fb-img" src="{item["src"]}" alt="" draggable="false" '
                         f'style="left:{_pct(item["x"])};top:{_pct(item["y"])};'
                         f'width:{_pct(item["w"])};height:{_pct(item["h"])}">')
        elif item["t"] == "text":
            text = html.escape(item["text"]).replace("\n", "<br>")
            parts.append(f'<div class="fb-item fb-text{" fb-text-bg" if item["bg"] else ""}" '
                         f'style="left:{_pct(item["x"])};top:{_pct(item["y"])};width:{_pct(item["w"])};'
                         f'font-size:{item["size"]:g}cqw;color:{item["color"]}">{text}</div>')
        else:
            parts.append(_arrow_svg(item, board["ratio"]))
    parts.append("</div>")
    return "".join(parts)


def find_boards(value):
    """Yield (start, end, board_dict_or_None) for every figure board in an HTML string.

    The end is found by counting <div> and </div>, because a board contains
    other <div>s (its text labels).
    """
    position = 0
    while True:
        match = BOARD_START_RE.search(value, position)
        if not match:
            return
        depth, end = 0, None
        for tag in DIV_TAG_RE.finditer(value, match.start()):
            depth += -1 if tag.group(1) else 1
            if depth == 0:
                end = tag.end()
                break
        if end is None:
            end = len(value)
        try:
            board = clean(json.loads(html.unescape(match.group(1))))
        except (ValueError, TypeError):
            board = None
        yield match.start(), end, board
        position = end


def split(value):
    """Cut HTML into ("html", text) and ("board", dict) pieces, in order."""
    pieces, position = [], 0
    for start, end, board in find_boards(value or ""):
        if start > position:
            pieces.append(("html", value[position:start]))
        if board is not None:
            pieces.append(("board", board))
        position = end
    if position < len(value or ""):
        pieces.append(("html", value[position:]))
    return pieces


def to_text(board):
    labels = [i["text"].replace("\n", " ") for i in board["items"] if i["t"] == "text"]
    images = sum(1 for i in board["items"] if i["t"] == "img")
    summary = f"[figure: {images} image{'s' if images != 1 else ''}"
    return summary + (f"; labels: {', '.join(labels)}]" if labels else "]")
