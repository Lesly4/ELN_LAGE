"""Step 5 of the TNT workflow: count the nuclei on a Z projection of chosen slices.

The Fiji protocol: open the Hoechst stack (after the substrate slices were removed),
pick a few slices (one near the start, one in the middle, one near the end), merge
them with Image > Stacks > Z Project (Max, Sum, ...), open the membrane image (TRITC /
WGA) next to it so that cells cut by the edge are not counted, click each nucleus
with the Multi-point tool, then save the count (CSV), a PNG and the points (.roi).

This module holds the pure image work (no database): the projection, and the three
files written when a count is saved. The ImageJ .roi file is written by hand (the
format is small and documented in ImageJ's RoiDecoder/RoiEncoder), so no extra
package is needed; Fiji opens it as a Multi-point selection.
"""

import csv
import io
import json
import struct

import numpy as np
import tifffile
from PIL import Image, ImageDraw

from . import tiffview

# Same names and maths as Fiji's Image > Stacks > Z Project.
PROJECTIONS = {
    "max": "Max intensity",
    "sum": "Sum slices",
    "average": "Average intensity",
    "median": "Median",
    "sd": "Standard deviation",
    "min": "Min intensity",
}
NUCLEI_WORDS = ("hoechst", "dapi", "nuc")
MEMBRANE_WORDS = ("wga", "tritc", "membrane", "phalloidin")

COUNTED_RGB = (34, 211, 238)   # cyan points, as in the page
EXCLUDED_RGB = (245, 158, 11)  # orange crosses


class CountError(Exception):
    pass


def guess_channel(names, words):
    """Index of the first channel whose name contains one of `words`, else None."""
    for i, name in enumerate(names):
        if any(w in (name or "").lower() for w in words):
            return i
    return None


def project(path, slices, method="max", c=0, t=0):
    """Z projection of the chosen slices (numbers from 1), as Fiji computes it.

    Max, Min and Median keep the pixel type; Sum, Average and Standard deviation
    give 32-bit float (Fiji does the same, so values are never clipped).
    """
    if method not in PROJECTIONS:
        raise CountError(f"Unknown projection {method!r}.")
    info = tiffview.describe(path)
    slices = sorted({int(s) for s in slices})
    if not slices:
        raise CountError("Choose at least one slice.")
    if slices[0] < 1 or slices[-1] > info["z"]:
        raise CountError(f"Slices must be between 1 and {info['z']}.")
    if info["rgb"]:
        raise CountError("Colour (RGB) images cannot be projected; use a grey TIFF stack.")
    planes = np.stack([tiffview.read_plane(path, z=s - 1, c=c, t=t) for s in slices])
    if method == "max":
        return planes.max(axis=0)
    if method == "min":
        return planes.min(axis=0)
    if method == "median":
        return np.median(planes, axis=0).astype(planes.dtype)
    data = planes.astype(np.float32)
    if method == "sum":
        return data.sum(axis=0)
    if method == "average":
        return data.mean(axis=0)
    return data.std(axis=0, ddof=1) if len(slices) > 1 else np.zeros_like(data[0])  # Fiji: sample SD


def to_8bit(plane, low_pct=0.1, high_pct=99.9):
    """Display version of a projection (contrast window between two percentiles)."""
    norm, lo, hi = tiffview.scale(plane, low_pct, high_pct)
    return (norm * 255).astype(np.uint8), (lo, hi)


def render_png(plane, low_pct=0.1, high_pct=99.9, max_side=1600, tint=None):
    """PNG bytes of a projection for the page, and the value range shown."""
    image, limits = to_8bit(plane, low_pct, high_pct)
    if tint:  # e.g. the membrane in red, like TRITC
        rgb = np.stack([image * f for f in tint], axis=-1).astype(np.uint8)
        pil = Image.fromarray(rgb)
    else:
        pil = Image.fromarray(image)
    if max(pil.size) > max_side:
        pil.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    buffer = io.BytesIO()
    pil.save(buffer, "PNG", compress_level=1)
    return buffer.getvalue(), limits


def clean_points(raw, width, height):
    """Points sent by the page -> [{"x": float, "y": float, "excluded": bool}], inside the image."""
    try:
        points = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError as exc:
        raise CountError("The points could not be read.") from exc
    if not isinstance(points, list):
        raise CountError("The points could not be read.")
    clean = []
    for p in points:
        try:
            x, y = float(p["x"]), float(p["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CountError("The points could not be read.") from exc
        if not (0 <= x < width and 0 <= y < height):
            raise CountError(f"A point ({x:.0f}, {y:.0f}) is outside the image ({width} × {height} px).")
        clean.append({"x": round(x, 2), "y": round(y, 2), "excluded": bool(p.get("excluded"))})
    return clean


def numbered(points):
    """(number, point) for the counted points, in click order (as Fiji numbers them)."""
    k = 0
    for p in points:
        if not p["excluded"]:
            k += 1
            yield k, p


def counts_csv(points, pixel_size_um, meta):
    """CSV text: a few '#' lines saying what was counted, then one row per point."""
    out = io.StringIO()
    for key, value in meta.items():
        out.write(f"# {key}: {value}\n")
    writer = csv.writer(out)
    writer.writerow(["n", "status", "x_px", "y_px", "x_um", "y_um"])
    k = 0
    for p in points:
        if p["excluded"]:
            n, status = "", "excluded"
        else:
            k += 1
            n, status = k, "counted"
        um = (lambda v: f"{v * pixel_size_um:.4f}") if pixel_size_um else (lambda v: "")
        writer.writerow([n, status, f"{p['x']:.2f}", f"{p['y']:.2f}", um(p["x"]), um(p["y"])])
    return out.getvalue()


def counted_png(plane, points, low_pct, high_pct, pixel_size_um=None):
    """The projection with numbered points (cyan) and excluded cells (orange cross), full size."""
    image, _ = to_8bit(plane, low_pct, high_pct)
    pil = Image.fromarray(image).convert("RGB")
    draw = ImageDraw.Draw(pil)
    side = max(pil.size)
    r = max(4, round(side / 160))
    size = max(13, round(side / 45))
    font = tiffview._label_font(size)
    if font is None:
        from PIL import ImageFont
        font = ImageFont.load_default(size=size)
    for n, p in numbered(points):
        x, y = p["x"], p["y"]
        draw.ellipse((x - r, y - r, x + r, y + r), fill=COUNTED_RGB, outline=(0, 0, 0))
        draw.text((x + r + 2, y - r - 2), str(n), fill=COUNTED_RGB, font=font, anchor="ls",
                  stroke_width=2, stroke_fill=(0, 0, 0))
    for p in points:
        if p["excluded"]:
            x, y, d = p["x"], p["y"], r * 2
            draw.line((x - d, y - d, x + d, y + d), fill=EXCLUDED_RGB, width=max(2, r // 2))
            draw.line((x - d, y + d, x + d, y - d), fill=EXCLUDED_RGB, width=max(2, r // 2))
    if pixel_size_um:
        pil, _ = tiffview.burn_scale_bar(pil, pixel_size_um)
    buffer = io.BytesIO()
    pil.save(buffer, "PNG")
    return buffer.getvalue()


def multipoint_roi(points, name=""):
    """An ImageJ Multi-point .roi (counted points only), as written by ImageJ's RoiEncoder.

    Layout: 64-byte header ("Iout", version, type 10 = point, bounding box, number of
    points), then the x and y offsets from the box as 16-bit integers, then (because
    our points can be sub-pixel) the absolute x and y as 32-bit floats.
    """
    pts = [p for _, p in numbered(points)]
    if not pts:
        raise CountError("No counted point to save.")
    if len(pts) > 65535:
        raise CountError("Too many points for one .roi file.")
    xs = [p["x"] for p in pts]
    ys = [p["y"] for p in pts]
    left, top = int(min(xs)), int(min(ys))
    right, bottom = int(max(xs)) + 1, int(max(ys)) + 1
    SUB_PIXEL = 128  # ImageJ option flag: float coordinates follow the integer ones
    header = bytearray(64)
    header[0:4] = b"Iout"
    struct.pack_into(">h", header, 4, 228)            # version
    header[6] = 10                                    # type: point
    struct.pack_into(">hhhh", header, 8, top, left, bottom, right)
    struct.pack_into(">H", header, 16, len(pts))      # number of coordinates
    struct.pack_into(">h", header, 50, SUB_PIXEL)     # options
    body = b"".join(struct.pack(">h", int(x) - left) for x in xs)
    body += b"".join(struct.pack(">h", int(y) - top) for y in ys)
    body += b"".join(struct.pack(">f", x) for x in xs)
    body += b"".join(struct.pack(">f", y) for y in ys)
    data = bytes(header) + body
    # header2 (ImageJ 1.48+): roi name, so Fiji's ROI Manager shows it
    if name:
        header2_offset = len(data)
        name_bytes = name.encode("utf-16-be")
        header2 = bytearray(64)
        struct.pack_into(">i", header2, 16, header2_offset + 64)   # name offset
        struct.pack_into(">i", header2, 20, len(name))              # name length (chars)
        data += bytes(header2) + name_bytes
        data = bytearray(data)
        struct.pack_into(">i", data, 60, header2_offset)
        data = bytes(data)
    return data


def read_multipoint_roi(data):
    """Read back the points of a .roi written above (used by the tests)."""
    if data[:4] != b"Iout" or data[6] != 10:
        raise CountError("Not a point .roi file.")
    top, left = struct.unpack_from(">hh", data, 8)
    n = struct.unpack_from(">H", data, 16)[0]
    options = struct.unpack_from(">h", data, 50)[0]
    base = 64
    if options & 128:
        xs = struct.unpack_from(f">{n}f", data, base + 4 * n)
        ys = struct.unpack_from(f">{n}f", data, base + 8 * n)
    else:
        xs = [left + v for v in struct.unpack_from(f">{n}h", data, base)]
        ys = [top + v for v in struct.unpack_from(f">{n}h", data, base + 2 * n)]
    return list(zip(xs, ys))


def write_projection_tiff(path, plane, pixel_size_um, record):
    """The projection as an ImageJ TIFF (pixel values as computed, calibration kept)."""
    data = plane if plane.dtype != np.float64 else plane.astype(np.float32)
    kwargs = {"imagej": True, "metadata": {"axes": "YX", "Info": json.dumps(record)}}
    if pixel_size_um:
        kwargs["resolution"] = (1 / pixel_size_um, 1 / pixel_size_um)
        kwargs["metadata"]["unit"] = "um"
    tifffile.imwrite(path, data, **kwargs)
    return list(data.shape), str(data.dtype)
