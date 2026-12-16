"""Export one experiment as JSON (machine-readable) or PDF (human-readable).

Kept separate from views.py so the same functions can later be reused by a
command-line tool, an API, or an RO-Crate export.
"""

import io
import re
from html.parser import HTMLParser
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import figureboard
from .richtext import sanitize, to_text

EXPORT_FORMAT_VERSION = "1.8"  # 1.1: entry revisions; 1.2: files; 1.3: file revisions; 1.4: content_html; 1.5: equipment; 1.6: project; 1.7: analysis runs; 1.8: substrate marks  # increase when the JSON structure changes


def _person(user):
    if user is None:
        return None
    return {"username": user.username, "name": user.get_full_name() or None, "orcid": user.orcid or None}


def _dt(value):
    """Datetime -> ISO 8601 string with time-zone offset (unambiguous)."""
    return timezone.localtime(value).isoformat() if value else None


def experiment_to_dict(experiment, exported_by=None):
    """Everything we know about an experiment, as plain Python data."""
    entries = experiment.entries.active().select_related("author").prefetch_related("samples", "revisions__edited_by")
    return {
        "export": {
            "format": "eln-lage-experiment",
            "format_version": EXPORT_FORMAT_VERSION,
            "exported_at": _dt(timezone.now()),
            "exported_by": _person(exported_by),
        },
        "project": {
            "identifier": experiment.project.identifier,
            "title": experiment.project.title,
            "description": experiment.project.description,
            "aims": experiment.project.aims,
            "status": experiment.project.status,
            "responsible": _person(experiment.project.responsible),
            "funding": experiment.project.funding,
        },
        "experiment": {
            "identifier": experiment.identifier,
            "title": experiment.title,
            "summary": experiment.summary,
            "objective": experiment.objective,
            "hypothesis": experiment.hypothesis,
            "status": experiment.status,
            "start_date": experiment.start_date.isoformat() if experiment.start_date else None,
            "end_date": experiment.end_date.isoformat() if experiment.end_date else None,
            "location": experiment.location,
            "responsible": _person(experiment.responsible),
            "created_by": _person(experiment.created_by),
            "created_at": _dt(experiment.created_at),
            "updated_at": _dt(experiment.updated_at),
        },
        "samples": [
            {
                "label": s.label,
                "sample_type": s.sample_type,
                "condition": s.condition,
                "description": s.description,
                "created_at": _dt(s.created_at),
            }
            for s in experiment.samples.all()
        ],
        "equipment": [
            {
                "name": u.equipment.name,
                "category": u.equipment.category,
                "manufacturer": u.equipment.manufacturer,
                "model": u.equipment.model,
                "serial_number": u.equipment.serial_number,
                "inventory_number": u.equipment.inventory_number,
                "software": u.equipment.software,
                "software_version": u.effective_software_version,
                "last_calibration": u.equipment.last_calibration.isoformat() if u.equipment.last_calibration else None,
                "purpose": u.purpose,
                "entry": u.entry_id if u.entry and not u.entry.is_deleted else None,
                "settings": [{"name": st.name, "value": st.value, "unit": st.unit or None} for st in u.settings.all()],
                "notes": u.notes,
                "added_by": _person(u.added_by),
                "added_at": _dt(u.added_at),
            }
            for u in experiment.equipment_used.select_related("equipment", "entry", "added_by").prefetch_related("settings")
        ],
        "analysis_runs": [
            {
                "id": r.pk,
                "workflow": r.workflow,
                "status": r.status,
                "started_by": _person(r.started_by),
                "started_at": _dt(r.started_at),
                "finished_at": _dt(r.finished_at),
                "parameters": r.parameters,
                "software": r.software,
                "prior_steps": r.prior_steps,
                "notes": r.notes,
                # Files are named by checksum, so they can be matched with "files" below.
                "inputs": [{"name": a.original_name, "sha256": a.sha256, "metadata": r.input_info.get(str(a.pk), {})}
                           for a in r.inputs.all()],
                "outputs": [{"name": o.file.original_name, "sha256": o.file.sha256, "kind": o.kind,
                             "channel": o.channel, "position": o.position,
                             "derived_from_sha256": o.source.sha256 if o.source else None, **o.image_info}
                            for o in r.outputs.all()],
                "entry": r.entry_id if r.entry and not r.entry.is_deleted else None,
                "log": r.log,
            }
            for r in experiment.analysis_runs.select_related("started_by", "entry")
                .prefetch_related("inputs", "outputs__file", "outputs__source")
        ],
        "substrate_marks": [
            {
                "file": m.file.original_name,
                "file_sha256": m.file.sha256,
                "substrate_start": m.substrate_start,
                "total_slices": m.total_slices,
                "slices_removed": m.removed,
                "slices_kept": m.kept,
                "channel": m.channel,
                "notes": m.notes,
                "marked_by": _person(m.marked_by),
                "marked_at": _dt(m.marked_at),
            }
            for m in experiment.substrate_marks.select_related("file", "marked_by").filter(file__is_deleted=False)
        ],
        "files": [
            {
                "name": a.original_name,
                "category": a.category,
                "description": a.description,
                "content_type": a.content_type,
                "size_bytes": a.size,
                "sha256": a.sha256,
                "entry": a.entry_id if a.entry and not a.entry.is_deleted else None,
                "uploaded_by": _person(a.uploaded_by),
                "uploaded_at": _dt(a.uploaded_at),
                "last_edited_at": _dt(a.last_edited_at),
                "revisions": [
                    {"replaced_at": _dt(r.edited_at), "replaced_by": _person(r.edited_by),
                     "category": r.category, "description": r.description, "entry": r.entry_label}
                    for r in a.revisions.all()
                ],
            }
            for a in experiment.attachments.active().select_related("uploaded_by", "entry").prefetch_related("revisions__edited_by")
        ],
        "entries": [
            {
                "id": e.pk,  # lets "amends" point to another entry in this file
                "entry_type": e.entry_type,
                "occurred_at": _dt(e.occurred_at),
                "recorded_at": _dt(e.recorded_at),
                "author": _person(e.author),
                "content": to_text(e.content),          # plain text, easy to reuse
                "content_html": sanitize(e.content),    # with formatting
                "samples": [s.label for s in e.samples.all()],
                "amends": e.amends_id,
                "last_edited_at": _dt(e.last_edited_at),
                # Previous versions, newest first (provenance of every change).
                "revisions": [
                    {
                        "replaced_at": _dt(r.edited_at),
                        "replaced_by": _person(r.edited_by),
                        "reason": r.reason,
                        "entry_type": r.entry_type,
                        "occurred_at": _dt(r.occurred_at),
                        "content": to_text(r.content),
                        "content_html": sanitize(r.content),
                        "samples": r.sample_labels.split(", ") if r.sample_labels else [],
                    }
                    for r in e.revisions.all()
                ],
            }
            for e in entries
        ],
    }


def _para(text, style):
    """Paragraph() reads a small HTML-like markup, so user text must be escaped."""
    return Paragraph(escape(text or "").replace("\n", "<br/>"), style)


class _TableParser(HTMLParser):
    """Reads one HTML table into rows of cells: text lines, colspan, rowspan, header."""

    def __init__(self):
        super().__init__()
        self.rows, self.cell, self.in_thead = [], None, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "thead":
            self.in_thead = True
        elif tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self.cell = {
                "lines": [""],
                "colspan": max(int(attrs.get("colspan") or 1), 1),
                "rowspan": max(int(attrs.get("rowspan") or 1), 1),
                "header": tag == "th" or self.in_thead,
            }
            self.rows[-1].append(self.cell)
        elif tag in ("p", "br", "li") and self.cell and self.cell["lines"][-1]:
            self.cell["lines"].append("")  # a new line inside the cell

    def handle_endtag(self, tag):
        if tag == "thead":
            self.in_thead = False
        elif tag in ("td", "th"):
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["lines"][-1] += data


def _pdf_table(table_html, style, header_style, width):
    """Draw an HTML table as a ReportLab Table, with merged cells and header rows."""
    parser = _TableParser()
    parser.feed(table_html)
    rows = [r for r in parser.rows if r]
    if not rows:
        return None
    # Place every cell on a grid. A cell with rowspan=2 also occupies the
    # same column(s) in the next row, so later cells move to the right.
    occupied, placed = set(), []
    for r, row in enumerate(rows):
        c = 0
        for cell in row:
            while (r, c) in occupied:
                c += 1
            for dr in range(cell["rowspan"]):
                for dc in range(cell["colspan"]):
                    occupied.add((r + dr, c + dc))
            placed.append((r, c, cell))
            c += cell["colspan"]
    n_rows = max(r for r, _ in occupied) + 1
    n_cols = max(c for _, c in occupied) + 1
    grid = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c9d0d8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]
    for r, c, cell in placed:
        text = "<br/>".join(escape(line.strip()) for line in cell["lines"] if line.strip())
        grid[r][c] = Paragraph(text, header_style if cell["header"] else style)
        end = (c + cell["colspan"] - 1, r + cell["rowspan"] - 1)
        if end != (c, r):
            commands.append(("SPAN", (c, r), end))  # merged cell
        if cell["header"]:
            commands.append(("BACKGROUND", (c, r), end, colors.HexColor("#eef1f5")))
    table = Table(grid, colWidths=[width / n_cols] * n_cols, repeatRows=0)
    table.setStyle(TableStyle(commands))
    table.hAlign = "LEFT"
    return table


# Formatting kept in the PDF: HTML tag -> ReportLab Paragraph markup.
_MARKUP = {"strong": ("<b>", "</b>"), "b": ("<b>", "</b>"), "em": ("<i>", "</i>"), "i": ("<i>", "</i>"),
           "u": ("<u>", "</u>"), "s": ("<strike>", "</strike>"), "sub": ("<sub>", "</sub>"),
           "sup": ("<super>", "</super>"), "h1": ('<font size="15"><b>', "</b></font>"),
           "h2": ('<font size="13"><b>', "</b></font>"), "h3": ('<font size="11.5"><b>', "</b></font>")}
_MARKUP_RE = re.compile(r"<(/?)(strong|b|em|i|u|s|sub|sup|h1|h2|h3)\b[^>]*>", re.I)
_IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
_IMG_SRC_RE = re.compile(r'src="/(\d+)/files/(\d+)/\?inline=1"')
_IMG_WIDTH_RE = re.compile(r'\bwidth="(\d+%?)"')
_IMG_CLASS_RE = re.compile(r'\bclass="[^"]*\b(img-align-center|img-align-right|img-wrap-left|img-wrap-right)\b')


def _image_bytes(src_text, experiment):
    """The bytes of an image shown in an entry (src="/<exp>/files/<id>/?inline=1"),
    read from the experiment's files. None if it is not one of this experiment's files."""
    match = _IMG_SRC_RE.search(src_text)
    if not match or experiment is None or int(match.group(1)) != experiment.pk:
        return None
    attachment = experiment.attachments.filter(pk=int(match.group(2)), is_deleted=False).first()
    if attachment is None:
        return None
    try:
        with attachment.file.open("rb") as handle:
            return io.BytesIO(handle.read())
    except Exception:  # missing file: the PDF is still produced
        return None


def _pdf_image(img_tag, experiment, width):
    """The picture of an <img> in an entry, read from the experiment's files."""
    data = _image_bytes(img_tag, experiment)
    if data is None:
        return None
    try:
        w, h = ImageReader(data).getSize()
    except Exception:  # unreadable image: the PDF is still produced
        return None
    chosen = _IMG_WIDTH_RE.search(img_tag)
    if chosen:  # size chosen in the editor: same share of the text width as on screen
        value = chosen.group(1)
        target = width * int(value[:-1]) / 100 if value.endswith("%") else int(value) * 0.75  # CSS px -> pt
        scale = min(target / w, width / w, (22 * cm) / h)  # never wider than the page or taller than 22 cm
    else:
        scale = min(1.0, width / w, (9 * cm) / h)  # fit the page width, at most 9 cm high
    data.seek(0)
    # Position chosen in the editor. ReportLab cannot flow text around a picture,
    # so "wrap" images are simply placed on their side, between paragraphs.
    position = _IMG_CLASS_RE.search(img_tag)
    align = {"img-align-center": "CENTER", "img-align-right": "RIGHT", "img-wrap-right": "RIGHT"}.get(
        position.group(1) if position else "", "LEFT")
    return Image(data, width=w * scale, height=h * scale, hAlign=align)


def _rich_text_flowables(html, style, width, experiment):
    """Text (not tables) of an entry: paragraphs that keep bold, italic,
    underline, strike, sub/superscript and headings, plus the images.

    The HTML tags are first swapped for markers that survive to_text() and
    escape(); then the markers become ReportLab's own markup or pictures.
    """
    images = []

    def keep_image(match):
        images.append(match.group(0))
        return f"<span>\x03{len(images) - 1}\x03</span>"

    marked = _IMG_RE.sub(keep_image, html)
    # Keep each tag (to_text() needs the structure) and add a marker inside it.
    marked = _MARKUP_RE.sub(
        lambda m: (f"\x01/{m.group(2).lower()}\x02{m.group(0)}" if m.group(1)
                   else f"{m.group(0)}\x01{m.group(2).lower()}\x02"),
        marked,
    )
    text = escape(to_text(marked))

    def markup(match):
        opening, closing = _MARKUP[match.group(2)]
        return closing if match.group(1) else opening

    text = re.sub(r"\x01(/?)(\w+)\x02", markup, text)
    flowables = []
    for i, chunk in enumerate(re.split(r"\x03(\d+)\x03", text)):
        if i % 2:  # an image
            picture = _pdf_image(images[int(chunk)], experiment, width)
            flowables.append(picture if picture is not None else _para("[image]", style))
            continue
        chunk = chunk.strip("\n")
        if not re.sub(r"<[^>]+>", "", chunk).strip():
            continue
        try:
            flowables.append(Paragraph(chunk.replace("\n", "<br/>"), style))
        except ValueError:  # unbalanced markup (an image inside bold text...): plain text instead
            flowables.append(_para(re.sub(r"<[^>]+>", "", chunk), style))
    return flowables


def _pdf_board(board, experiment, width):
    """A figure board drawn as a vector drawing: same positions as on screen."""
    from PIL import Image as PILImage
    from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
    from reportlab.graphics.shapes import Image as DrawingImage
    from reportlab.lib.utils import simpleSplit

    rw, rh = figureboard.RATIOS[board["ratio"]]
    W = width * board["width"]  # same share of the text width as on screen
    H = W * rh / rw
    if H > 20 * cm:  # a tall (3:4) board must still fit on a page
        H, W = 20 * cm, 20 * cm * rw / rh
    drawing = Drawing(W, H)
    drawing.add(Rect(0, 0, W, H, strokeColor=colors.HexColor("#d0d7de"), strokeWidth=0.5, fillColor=colors.white))
    for item in board["items"]:
        if item["t"] == "img":
            data = _image_bytes(f'src="{item["src"]}"', experiment)
            if data is None:
                continue
            try:
                picture = PILImage.open(data)
                picture.load()
            except Exception:
                continue
            drawing.add(DrawingImage(item["x"] * W, H - (item["y"] + item["h"]) * H,
                                     item["w"] * W, item["h"] * H, picture))
        elif item["t"] == "text":
            size = item["size"] / 100 * W  # same rule as CSS "cqw": % of the board width
            pad = size * 0.25
            lines = []
            for paragraph in item["text"].split("\n"):
                lines += simpleSplit(paragraph, "Helvetica", size, max(item["w"] * W - 2 * pad, size)) or [""]
            top = H - item["y"] * H
            height = len(lines) * size * 1.25 + 2 * pad * 0.4
            if item["bg"]:
                drawing.add(Rect(item["x"] * W, top - height, item["w"] * W, height,
                                 fillColor=colors.Color(1, 1, 1, alpha=0.88), strokeColor=None))
            for n, line in enumerate(lines):
                drawing.add(String(item["x"] * W + pad, top - size * (1.05 + 1.25 * n), line,
                                   fontName="Helvetica", fontSize=size, fillColor=colors.HexColor(item["color"])))
        else:
            x1, y1, x2, y2 = item["x1"] * W, H - item["y1"] * H, item["x2"] * W, H - item["y2"] * H
            stroke = item["width"] / 100 * W
            scale = W / 1000  # the head is computed in board units (1000 wide), as on screen
            head = figureboard.arrow_head(x1 / scale, y1 / scale, x2 / scale, y2 / scale, stroke / scale)
            color = colors.HexColor(item["color"])
            drawing.add(Line(x1, y1, head["x"] * scale, head["y"] * scale, strokeColor=color,
                             strokeWidth=stroke, strokeLineCap=1))
            drawing.add(Polygon([c * scale for point in head["points"] for c in point],
                                fillColor=color, strokeColor=None))
    drawing.hAlign = {"center": "CENTER", "right": "RIGHT"}.get(board["align"], "LEFT")
    return drawing


def _rich_flowables(content_html, style, header_style, width, experiment=None):
    """Entry content for the PDF: tables as real tables, images as pictures,
    figure boards as drawings, text with its formatting."""
    flowables = []
    for kind, piece in figureboard.split(content_html or ""):
        if kind == "board":
            flowables += [Spacer(1, 4), _pdf_board(piece, experiment, width), Spacer(1, 4)]
        else:
            flowables += _rich_flowables_no_board(piece, style, header_style, width, experiment)
    return flowables


def _rich_flowables_no_board(content_html, style, header_style, width, experiment):
    flowables = []
    for part in re.split(r"(<table\b.*?</table>)", content_html or "", flags=re.S | re.I):
        if part.lower().startswith("<table"):
            table = _pdf_table(part, style, header_style, width)
            if table is not None:
                flowables += [table, Spacer(1, 4)]
        elif part.strip():
            flowables += _rich_text_flowables(part, style, width, experiment)
    return flowables


def experiment_to_pdf(experiment, exported_by=None):
    """Return the PDF report of an experiment as bytes."""
    data = experiment_to_dict(experiment, exported_by)
    exp = data["experiment"]
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    small = ParagraphStyle("small", parent=body, fontSize=8, textColor=colors.HexColor("#6b7380"))
    cell_header = ParagraphStyle("cell_header", parent=body, fontName="Helvetica-Bold")
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], textColor=colors.HexColor("#14324a"), spaceBefore=12)

    def who(person):
        return (person["name"] or person["username"]) if person else "-"

    story = [
        Paragraph(f"{escape(exp['identifier'])}", small),
        Paragraph(escape(exp["title"]), styles["Title"]),
    ]
    meta = [
        ["Project", f"{experiment.project.identifier} · {experiment.project.title}"],
        ["Status", experiment.get_status_display()],
        ["Responsible", who(exp["responsible"])],
        ["Dates", f"{exp['start_date']}" + (f" to {exp['end_date']}" if exp["end_date"] else "")],
        ["Location", exp["location"] or "-"],
        ["Created", f"{who(exp['created_by'])}, {timezone.localtime(experiment.created_at):%Y-%m-%d %H:%M}"],
        ["Last modified", f"{timezone.localtime(experiment.updated_at):%Y-%m-%d %H:%M}"],
    ]
    table = Table(meta, colWidths=[3.5 * cm, 13 * cm])
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#6b7380")),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story += [table]

    for heading, key in [("Description", "summary"), ("Objective / rationale", "objective"), ("Hypothesis", "hypothesis")]:
        if exp[key]:
            story += [Paragraph(heading, h2), _para(exp[key], body)]

    story.append(Paragraph("Samples", h2))
    if data["samples"]:
        rows = [["Label", "Type", "Condition", "Description"]] + [
            [_para(s["label"], body), _para(s["sample_type"], body), _para(s["condition"], body), _para(s["description"], body)]
            for s in data["samples"]
        ]
        samples_table = Table(rows, colWidths=[3 * cm, 4 * cm, 4.5 * cm, 5 * cm], repeatRows=1)
        samples_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5dc")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.append(samples_table)
    else:
        story.append(Paragraph("No samples.", small))

    story.append(Paragraph("Equipment and settings", h2))
    for u in data["equipment"]:
        details = [x for x in [u["manufacturer"], u["model"]] if x]
        if u["serial_number"]:
            details.append(f"S/N {u['serial_number']}")
        if u["software"]:
            details.append(f"{u['software']} {u['software_version']}".strip())
        if u["last_calibration"]:
            details.append(f"calibrated {u['last_calibration']}")
        block = [Paragraph(f"<b>{escape(u['name'])}</b>", body)]
        if details:
            block.append(Paragraph(escape(" · ".join(details)), small))
        if u["purpose"]:
            block.append(_para(u["purpose"], body))
        if u["settings"]:
            rows = [[_para(st["name"], body), _para(f"{st['value']} {st['unit'] or ''}".strip(), body)] for st in u["settings"]]
            settings_table = Table(rows, colWidths=[5 * cm, 6 * cm])
            settings_table.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5dc")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4f6f9")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            settings_table.hAlign = "LEFT"
            block.append(settings_table)
        if u["notes"]:
            block.append(_para(u["notes"], small))
        block.append(Spacer(1, 6))
        story.append(KeepTogether(block))
    if not data["equipment"]:
        story.append(Paragraph("No equipment recorded.", small))

    story.append(Paragraph("Notebook entries", h2))
    type_labels = dict(experiment.entries.model.EntryType.choices)
    occurred = {e["id"]: e["occurred_at"][:16].replace("T", " ") for e in data["entries"]}
    for e in data["entries"]:
        head = (
            f"<b>{occurred[e['id']]}</b> · <b>{escape(type_labels.get(e['entry_type'], e['entry_type']))}</b>"
            f" · {escape(who(e['author']))}"
        )
        block = [Paragraph(head, body)]
        extra = [f"recorded {e['recorded_at'][:16].replace('T', ' ')}"]
        if e["samples"]:
            extra.append("samples: " + ", ".join(e["samples"]))
        if e["revisions"]:
            n = len(e["revisions"])
            extra.append(f"edited {n} time{'s' if n > 1 else ''}, last {e['last_edited_at'][:16].replace('T', ' ')}")
        if e["amends"]:
            extra.append(f"amends the entry of {occurred.get(e['amends'], '?')}")
        block += [Paragraph(escape(" · ".join(extra)), small),
                  *_rich_flowables(e["content_html"], body, cell_header, 16 * cm, experiment), Spacer(1, 6)]
        story.append(KeepTogether(block))  # never split an entry header from its text
    if not data["entries"]:
        story.append(Paragraph("No entries.", small))

    story.append(Paragraph("Files", h2))
    if data["files"]:
        rows = [["File", "Category", "Size", "SHA-256"]] + [
            [_para(f["name"], body), _para(f["category"].replace("_", " "), body),
             _para(f"{f['size_bytes']:,} B", body), Paragraph(f"<font size=6>{f['sha256']}</font>", body)]
            for f in data["files"]
        ]
        files_table = Table(rows, colWidths=[5 * cm, 3 * cm, 2.5 * cm, 6 * cm], repeatRows=1)
        files_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5dc")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story += [files_table, Paragraph("The files themselves are not included in this PDF.", small)]
    else:
        story.append(Paragraph("No files.", small))

    exported = f"Exported {data['export']['exported_at'][:16].replace('T', ' ')}"
    if exported_by:
        exported += f" by {who(data['export']['exported_by'])}"

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#6b7380"))
        canvas.drawString(2 * cm, 1.2 * cm, f"{exp['identifier']} · {exported} · ELN LAGE")
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm,
                            topMargin=2 * cm, bottomMargin=2 * cm,
                            title=f"{exp['identifier']} {exp['title']}", author=who(exp["responsible"]))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
